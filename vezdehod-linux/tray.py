"""The GTK3 AppIndicator lives outside the GTK4 application process."""
import json
import re
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

import gi
from gi.repository import GLib, Gio

import i18n
from i18n import tr


class TrayActivation:
    """Bridge the GNOME indicator's one-shot Wayland token to the GTK4 window."""
    pending = None

    def receive(self, bus, message, incoming, _data):
        # Ayatana 0.1 exports the indicator but lacks this StatusNotifierItem method.
        if not (incoming and message.get_message_type() == Gio.DBusMessageType.METHOD_CALL
                and message.get_path() == '/org/ayatana/NotificationItem/vezdehod_next'
                and message.get_interface() == 'org.kde.StatusNotifierItem'
                and message.get_member() == 'ProvideXdgActivationToken'
                and message.get_signature() == 's'):
            return message
        token, = message.get_body().unpack()
        self.pending = (time.monotonic(), token)
        if not message.get_flags() & Gio.DBusMessageFlags.NO_REPLY_EXPECTED:
            bus.send_message(message.new_method_reply(), Gio.DBusSendMessageFlags.NONE)
        return None

    def take(self):
        value, self.pending = self.pending, None
        if value and time.monotonic() - value[0] < 3:
            return value[1]


def rate(value):
    if value >= 1048576:
        return tr('{:.1f} МБ/с', value / 1048576)
    if value >= 1024:
        return tr('{:.0f} КБ/с', value / 1024)
    return tr('{:.0f} Б/с', value)


def volume(value):
    for suffix in (tr('Б'), tr('КБ'), tr('МБ'), tr('ГБ')):
        if value < 1024 or suffix == tr('ГБ'):
            return f'{value:.1f} {suffix}'
        value /= 1024


def proxy_counts(port):
    # Bytes written to local SOCKS clients, not the machine's global network traffic.
    try:
        output = subprocess.check_output(['/usr/bin/ss', '-ntiHeO', 'state', 'established',
                                         f'sport = :{int(port)}'], text=True, timeout=.6,
                                         stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return {}
    return {match[1]: int(match[2]) for line in output.splitlines()
            if line.split()[2:3] == [f'127.0.0.1:{port}'] and
            (match := re.search(r'\bino:(\d+).*?\bbytes_acked:(\d+)', line))}


class Traffic:
    def __init__(self):
        self.previous = None
        self.down = self.up = 0
        self.received = self.sent = 0
        self.history = deque(maxlen=60)
        self.proxy_sample = None

    def proxy_rate(self, counts):
        now = time.monotonic()
        if self.proxy_sample:
            last, old = self.proxy_sample
            if 0 < now - last < 3:
                diff = sum(max(0, v - old.get(k, 0)) for k, v in counts.items())
                self.proxy_sample = now, counts
                return diff / (now - last)
        self.proxy_sample = now, counts
        return 0

    def sample(self):
        base = Path('/sys/class/net/vhdnext0/statistics')
        try:
            rx, tx = [int((base / name).read_text()) for name in ('rx_bytes', 'tx_bytes')]
        except (OSError, ValueError):
            self.previous = None
            self.up = self.down = 0
            return '↓  —      ↑  —'
        now = time.monotonic()
        if self.previous:
            last, a, b = self.previous
            self.down = max(0, rx - a) / (now - last)
            self.up = max(0, tx - b) / (now - last)
        self.received, self.sent = rx, tx
        self.history.append((self.down, self.up))
        self.previous = now, rx, tx
        return f'↓ {rate(self.down)}    ↑ {rate(self.up)}'


class Tray:
    def __init__(self, callback):
        self.ready = self.closed = False
        self.last = None
        self.proc = subprocess.Popen([sys.executable, '-u', str(Path(__file__).resolve())],
                                     text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)

        def listen():
            for line in self.proc.stdout:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                GLib.idle_add(callback, message, priority=GLib.PRIORITY_HIGH)
            self.proc.wait()
            if not self.closed:
                GLib.idle_add(callback, ['unavailable'])
        threading.Thread(target=listen, daemon=True).start()

    def send(self, state):
        if self.closed or state == self.last or self.proc.poll() is not None:
            return
        try:
            self.proc.stdin.write(json.dumps(state, ensure_ascii=False) + '\n')
            self.proc.stdin.flush()
            self.last = state
        except BrokenPipeError:
            self.ready = False

    def stop(self):
        self.closed = True
        try:
            self.proc.stdin.close()
        except BrokenPipeError:
            pass


if __name__ == '__main__':
    gi.require_version('Gtk', '3.0')
    gi.require_version('AyatanaAppIndicator3', '0.1')
    from gi.repository import Gtk, AyatanaAppIndicator3 as API

    activation = TrayActivation()
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    bus.add_filter(activation.receive, None)

    def emit(*values):
        if values[0] not in ('ready', 'unavailable'):
            token = activation.take()
            if token and values[0] in ('open', 'rules', 'settings'):
                values = (*values, token)
        print(json.dumps(values), flush=True)

    assets = Path(__file__).resolve().with_name('assets')
    indicator = API.Indicator.new('vezdehod-next', str(assets / 'panel-off.png'), API.IndicatorCategory.APPLICATION_STATUS)
    indicator.connect('connection-changed', lambda _, connected: emit('ready' if connected else 'unavailable'))
    menu = Gtk.Menu()
    indicator.set_menu(menu)
    indicator.set_status(API.IndicatorStatus.ACTIVE)
    previous = None

    def entry(menu, text, *action):
        w = Gtk.MenuItem(label=text)
        if action:
            w.connect('activate', lambda _: emit(*action))
        else:
            w.set_sensitive(False)
        menu.append(w)
        return w

    def apply(state):
        global previous, menu, traffic
        i18n.set_language(state.get('language'))
        indicator.set_label(state.pop('label'), '')
        rates = state.pop('rates')
        indicator.set_title(tr('Вездеход Next') + ' · ' + state['status'] + '  ' + rates)
        if state == previous:
            traffic.set_label(rates)
            return
        previous = state
        live, busy = state['live'], state['busy']
        phase = 'busy' if state['moving'] else 'live' if live else 'off'
        indicator.set_icon_full(str(assets / f'panel-{phase}.png'), tr('Вездеход Next'))
        menu = Gtk.Menu()
        entry(menu, ('● ' if live else '○ ') + state['status'])
        if state['profiles']:
            entry(menu, tr('Профиль: ') + state['profiles'][state['index']])
            entry(menu, tr('Сервер: ') + state['server'])
        traffic = entry(menu, rates)
        traffic.set_no_show_all(not bool(rates))
        menu.append(Gtk.SeparatorMenuItem())
        entry(menu, tr('Открыть Вездеход Next'), 'open')
        action = tr('Отключить {}', state['mode']) if live else tr('Подключить {}', state['mode'])
        toggle = entry(menu, action, 'toggle')
        toggle.set_sensitive(not busy and bool(state['profiles']))
        for key, title in [('profiles', tr('Переключить подписку')), ('stars', tr('★ Избранные серверы'))]:
            parent = entry(menu, title)
            parent.set_sensitive(not busy and bool(state[key]))
            choices = Gtk.Menu()
            for i, name in enumerate(state[key]):
                active = key == 'profiles' and i == state['index']
                entry(choices, ('✓ ' if active else '') + name, key, i).set_sensitive(not active)
            parent.set_submenu(choices)
        menu.append(Gtk.SeparatorMenuItem())
        entry(menu, tr('Правила'), 'rules')
        entry(menu, tr('Настройки'), 'settings')
        entry(menu, tr('☾  Тёмная тема') if state['light'] else tr('☀  Светлая тема'), 'theme')
        entry(menu, tr('Выйти'), 'quit')
        menu.show_all()
        indicator.set_menu(menu)

    def receive():
        try:
            for line in sys.stdin:
                GLib.idle_add(apply, json.loads(line))
        finally:
            GLib.idle_add(Gtk.main_quit)

    threading.Thread(target=receive, daemon=True).start()
    Gtk.main()
