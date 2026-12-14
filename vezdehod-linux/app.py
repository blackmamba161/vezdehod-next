#!/usr/bin/python3
import concurrent.futures
import copy
from collections import Counter
from functools import lru_cache
import sys
import subprocess
import re
import threading
import time

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

import i18n
from i18n import tr
from engine import ROOT, Session, download, probe
from profiles import PING_LIFETIME, Problem, best_node, display_name, load, ping_order, recent, save
from tray import Traffic, Tray, volume, rate, proxy_counts
from chart import gauge, texture
from views import (RulesView, action_button, box, button, clickable, icon_label, label, language_dropdown,
                   page_heading, preferences, settings_page, wifi_id)


def stamp(seconds):
    return time.strftime('%d.%m, %H:%M', time.localtime(seconds))


def ping_text(node):
    if not node.get('checked'):
        return tr('Ещё не проверялся')
    result = tr('{} мс', node['ms']) if node.get('ms') else tr('Нет ответа')
    return tr('Последняя проверка: {} · {}', stamp(node['checked']), result)


FLAGS = re.compile('[🇦-🇿]{2}')


def location(node):
    return FLAGS.sub('', node['name']).strip() or node['name']


@lru_cache(maxsize=256)
def flag_image(flag):
    code = ''.join(chr(ord(c) - ord('🇦') + ord('a')) for c in flag)
    path = ROOT / 'assets/flags' / (code + '.png')
    if path.is_file():
        return GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 24, 18, False)


def location_widget(node):
    # Preserve each supplied flag and emoji in its original position.
    parts = re.split('([🇦-🇿]{2})', node['name'])
    field = box(spacing=5)
    texts = [i for i in range(0, len(parts), 2) if parts[i].strip()]
    widest = max(texts, key=lambda i: len(parts[i]), default=None)
    for i, part in enumerate(parts):
        if not part.strip():
            continue
        pix = flag_image(part) if i % 2 else None
        if pix:
            icon = Gtk.Image.new_from_pixbuf(pix)
            icon.set_pixel_size(24)
            icon.add_css_class('country-flag')
            field.append(icon)
        else:
            field.append(label(part.strip(), 'heading', i == widest))
    field.set_hexpand(True)
    return field


def details(node):
    outs = [o for o in node['config']['outbounds'] if o['protocol'] not in
            ('freedom', 'blackhole', 'loopback', 'dns')]
    protocols = list(dict.fromkeys(o['protocol'].upper() for o in outs))
    if len(outs) > 1:
        return ' / '.join(protocols), tr('Баланс · {} узл.', len(outs))
    stream = outs[0].get('streamSettings', {})
    net = stream.get('network', '')
    security = stream.get('security', '')
    return protocols[0], ' · '.join(x for x in (net.upper(), 'Reality' if security == 'reality'
                                             else security.upper() if security != 'none' else '') if x) or '—'


def column(text, width, style):
    w = label(text, style)
    w.set_size_request(width, -1)
    w.set_max_width_chars(1)
    w.set_ellipsize(Pango.EllipsizeMode.END)
    w.set_xalign(0)
    return w


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, default_width=1200, default_height=684)
        self.state = load()
        self.prefs = preferences()
        i18n.set_language(self.prefs.get('language'))
        self.downhill = self.prefs.get('scene') == 'downhill'
        if self.downhill:
            self.add_css_class('downhill')
        for name in ('selected', 'mode'):
            if name in self.prefs:
                self.state[name] = self.prefs[name]
        self.subs = self.state['subscriptions']
        if self.prefs['wifi']:
            saved = self.prefs['wifi'].get(wifi_id())
            if saved and any(n['id'] == saved for s in self.subs for n in s['nodes']):
                self.state['selected'] = saved
        self.active_prefs = self.active_node = self.active_index = None
        self.ping_sub = None
        self.exiting = False
        self.traffic = Traffic()
        self.tray = None
        self.session = self.busy = self.cancel = None
        # Linux parent-death signals follow the spawning thread, not just its process.
        self.worker = concurrent.futures.ThreadPoolExecutor(1)
        self.probes = concurrent.futures.ThreadPoolExecutor(4)
        self.ping_jobs = {}
        self.rows = {}
        self.fill_job = None
        self.next_expiry = None
        self.proxy_pending = False
        self.set_icon_name('vezdehod-next')
        Gtk.IconTheme.get_for_display(self.get_display()).add_search_path(str(ROOT / 'assets'))
        header = Gtk.HeaderBar()
        title = box()
        logo = Gtk.Image.new_from_file(str(ROOT / 'vezdehod-next.svg'))
        logo.set_pixel_size(32)
        title.append(logo)
        self.brand = label('', 'brand')
        title.append(self.brand)
        header.pack_start(title)
        self.nav = Gtk.StackSwitcher()
        self.nav.add_css_class('tabs')
        header.set_title_widget(self.nav)
        self.theme_button = button(tr('Сменить тему'), self.change_theme, 'weather-clear-symbolic', 'mini')
        header.pack_end(self.theme_button)
        self.language_picker = language_dropdown(self.change_language)
        header.pack_end(self.language_picker)
        self.set_titlebar(header)
        self.connect('close-request', self.close_request)
        self.build_content(next((i for i, sub in enumerate(self.subs) if self.selected(sub)), 0))
        clickable(header, children=True)
        self.tray = Tray(self.tray_action)
        self.update_tray()
        GLib.timeout_add_seconds(1, self.tick)

    def change_language(self, index):
        code = list(i18n.LANGUAGES)[index]
        if code == i18n.language:
            return
        self.prefs['language'] = code
        save(self.prefs, 'preferences.json')
        i18n.set_language(code)
        if self.note_timer:
            GLib.source_remove(self.note_timer)
        page = self.stack.get_visible_child_name()
        self.build_content(self.index, self.only_stars.get_active(), (self.rules.expanded, self.rules.full))
        self.stack.set_visible_child_name(page)

    def build_content(self, index, stars=False, rule_groups=None):
        self.set_title(tr('Вездеход Next'))
        self.brand.set_text(tr('Вездеход'))
        self.language_picker.set_tooltip_text(tr('Язык интерфейса'))
        self.row_cache = {}
        self.stack = Gtk.Stack(hexpand=True, vexpand=True, transition_type=Gtk.StackTransitionType.NONE)
        self.nav.set_stack(self.stack)
        layout = box(spacing=0)
        self.set_child(layout)
        side = box(True, 0, 'side')
        side.set_hexpand(False)
        side.set_size_request(280, -1)
        layout.append(side)
        artwork = Gtk.Overlay(halign=Gtk.Align.CENTER)
        artwork.set_vexpand(False)
        art = box(True, 0, 'art')
        art.set_size_request(280, 365)
        art.set_halign(Gtk.Align.CENTER)
        self.power = button(tr('Подключить'), self.toggle, style='power')
        dial = Gtk.Overlay(can_target=False)
        dial.set_child(box(style='sweep'))
        self.scale_ring = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN)
        dial.add_overlay(self.scale_ring)
        self.readout = label('', 'readout')
        self.readout.set_justify(Gtk.Justification.CENTER)
        dial.add_overlay(self.readout)
        self.power.set_child(dial)
        self.power.set_halign(Gtk.Align.CENTER)
        self.power.set_valign(Gtk.Align.END)
        self.power.set_vexpand(True)
        self.power.update_property([Gtk.AccessibleProperty.LABEL], [tr('Подключить VPN')])
        art.append(self.power)
        artwork.set_child(art)
        self.board = label('', 'board')
        self.board.set_halign(Gtk.Align.START)
        self.board.set_valign(Gtk.Align.START)
        self.board.set_can_target(False)
        self.board.set_margin_start(85)
        self.board.set_margin_top(183)
        self.board.set_visible(False)
        artwork.add_overlay(self.board)
        side.append(artwork)
        self.status = label(tr('Отключено'), 'status')
        self.status.set_halign(Gtk.Align.CENTER)
        side.append(self.status)
        self.current = label('', 'current')
        self.current.set_ellipsize(Pango.EllipsizeMode.END)
        self.current.set_max_width_chars(26)
        side.append(self.current)
        self.idle_panel = box(True, 6, 'idle-panel')
        self.idle_panel.set_vexpand(True)
        self.idle_panel.set_valign(Gtk.Align.CENTER)
        for tab, icon, key in [('settings', 'network-vpn-symbolic', 'mode_info'), ('rules', 'network-wired-symbolic', 'route_info')]:
            jump = button('', lambda dest=tab: self.stack.set_visible_child_name(dest), style='jump')
            inner = box(spacing=10)
            inner.append(Gtk.Image.new_from_icon_name(icon))
            text = label('', 'heading', True)
            setattr(self, key, text)
            inner.append(text)
            inner.append(Gtk.Image.new_from_icon_name('go-next-symbolic'))
            jump.set_child(inner)
            self.idle_panel.append(jump)
        side.append(self.idle_panel)
        self.timer = label('00:00:00', 'clock')
        side.append(self.timer)
        self.graph_slot = graph_slot = Gtk.Overlay(vexpand=True)
        graph_slot.set_size_request(-1, 44)
        self.graph = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.FILL)
        self.graph.add_css_class('graph')
        graph_slot.add_overlay(self.graph)
        self.copy_proxy = button(tr('Копировать адрес'), self.copy_address, 'edit-copy-symbolic', 'mini')
        self.copy_proxy.set_halign(Gtk.Align.CENTER)
        graph_slot.add_overlay(self.copy_proxy)
        side.append(graph_slot)
        self.rates = label('', 'rates')
        self.total = label('', 'total')
        side.append(self.rates)
        side.append(self.total)
        self.mode = Gtk.DropDown.new_from_strings([tr('Системный VPN · TUN'), tr('Локальный SOCKS5')])
        self.mode.set_selected(int(self.state['mode'] == 'socks'))
        self.mode.connect('notify::selected', self.mode_changed)
        overlay = Gtk.Overlay(hexpand=True)
        layout.append(overlay)
        overlay.set_child(self.stack)
        self.note = label('', 'message')
        self.note.set_wrap(True)
        self.note.set_max_width_chars(60)
        self.note.set_valign(Gtk.Align.END)
        self.note.set_halign(Gtk.Align.CENTER)
        self.note.set_can_target(False)
        self.note.set_visible(False)
        self.note_timer = None
        self.note.connect('notify::label', self.show_note)
        overlay.add_overlay(self.note)
        main = box(True, 0, 'main')
        main.add_css_class('servers-page')
        self.add = action_button(tr('Добавить подписку'), self.add_dialog, 'add', 'blue')
        self.check = action_button(tr('Обновить пинг'), self.batch, 'pulse', 'pulse')
        self.check_caption = self.check.get_child().get_last_child()
        main.append(page_heading(tr('Серверы'), tr('Подписка и задержка соединения'), self.check, self.add))
        self.stack.add_titled(main, 'servers', tr('Серверы'))
        self.rules = RulesView(self, rule_groups)
        self.stack.add_titled(self.rules.page, 'rules', tr('Правила'))
        self.settings = Gtk.Frame()
        self.settings.set_child(settings_page(self))
        self.stack.add_titled(self.settings, 'settings', tr('Настройки'))
        tab = self.nav.get_first_child()
        for key, title in [('servers', tr('Серверы')), ('rules', tr('Правила')), ('settings', tr('Настройки'))]:
            tab.set_child(icon_label(title, key))
            tab = tab.get_next_sibling()
        self.theme(self.prefs.get('light', False))
        bar = box(spacing=8, style='actions')
        main.append(bar)
        bar.append(Gtk.Image(icon_name='vz-layers-symbolic', pixel_size=25, css_classes=['subscription-icon']))
        subscription = box(True, 2)
        subscription.set_hexpand(True)
        bar.append(subscription)
        self.combo = Gtk.DropDown(halign=Gtk.Align.START)
        self.combo.set_size_request(148, -1)
        self.combo.add_css_class('subscription')
        self.combo.connect('notify::selected', self.change_sub)
        subscription.append(self.combo)
        meta = box(spacing=8, style='meta')
        self.loading = Gtk.Spinner(visible=False)
        meta.append(self.loading)
        self.summary = label('', 'server-summary-text', True)
        self.expiry = label('', 'muted')
        meta.append(self.summary)
        meta.append(self.expiry)
        subscription.append(meta)
        self.refresh = button(tr('Обновить подписку'), self.download, 'view-refresh-symbolic', 'tool')
        bar.append(self.refresh)
        self.remove = button(tr('Удалить подписку'), self.remove_dialog, 'user-trash-symbolic', 'tool')
        bar.append(self.remove)
        self.form = Gtk.Revealer()
        main.append(self.form)
        filters = box(spacing=6, style='filters')
        all_servers = Gtk.ToggleButton(valign=Gtk.Align.CENTER)
        all_servers.set_child(icon_label(tr('Все серверы'), 'servers'))
        filters.append(clickable(all_servers))
        self.only_stars = Gtk.ToggleButton(tooltip_text=tr('Только избранные'), valign=Gtk.Align.CENTER)
        stars_face = box(spacing=5)
        stars_face.append(Gtk.Image.new_from_icon_name('starred-symbolic'))
        stars_face.append(label(tr('Избранные')))
        self.only_stars.set_child(stars_face)
        self.only_stars.add_css_class('favorites')
        self.only_stars.set_group(all_servers)
        (self.only_stars if stars else all_servers).set_active(True)
        self.only_stars.connect('toggled', lambda *_: self.render())
        self.sort = Gtk.DropDown.new_from_strings([tr('По пингу'), tr('По подписке'), tr('По имени')])
        self.sort.set_selected(self.prefs['sort'])
        self.sort.connect('notify::selected', self.sort_changed)
        filters.append(self.only_stars)
        filters.append(label('', expand=True))
        filters.append(self.sort)
        main.append(filters)
        columns = box(spacing=0, style='columns')
        columns.append(column('', 45, 'caption'))
        columns.append(label(tr('Локация'), 'caption', True))
        for title, width in [(tr('Протокол'), 115), (tr('Транспорт'), 164), (tr('Пинг'), 116)]:
            heading = column(title, width, 'caption')
            if title == tr('Пинг'):
                heading.set_xalign(.65)
            columns.append(heading)
        main.append(columns)
        self.scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        main.append(self.scroll)
        self.choose_subscription(index)
        for w in (self.mode, self.combo, self.sort, self.only_stars):
            clickable(w)

    def show_note(self, *_):
        if self.note_timer:
            GLib.source_remove(self.note_timer)
            self.note_timer = None
        def hide():
            self.note_timer = None
            self.note.set_text('')
        self.note.set_visible(bool(self.note.get_text()))
        if self.note.get_visible():
            self.note_timer = GLib.timeout_add_seconds(5, hide)

    def change_theme(self):
        self.theme(not self.prefs.get('light', False))

    def change_scene(self, scene):
        self.prefs['scene'] = scene
        self.downhill = scene == 'downhill'
        if self.downhill:
            self.add_css_class('downhill')
        else:
            self.remove_css_class('downhill')
        self.graph.set_paintable(texture(self.traffic.history, self.prefs['light'], self.downhill))
        self.persist()

    def show_speed(self, speed):
        text = rate(speed)
        self.board.set_text('↓ ' + text)
        if self.downhill:
            value, unit = text.split()
            size = min(22, 75 // len(value))
            self.readout.set_markup(f'<span size="{size}pt" foreground="#f5fbff">{value}</span>\n↓ {unit}')
            self.scale_ring.set_paintable(gauge(speed))

    def theme(self, light):
        changed = light != self.prefs.get('light', False)
        self.prefs['light'] = light
        if light:
            self.add_css_class('light')
        else:
            self.remove_css_class('light')
        self.theme_button.set_icon_name('weather-clear-night-symbolic' if light else 'weather-clear-symbolic')
        self.theme_button.set_tooltip_text(tr('Тёмная тема') if light else tr('Светлая тема'))
        self.light_switch.set_active(light)
        Gtk.Settings.get_default().set_property('gtk-application-prefer-dark-theme', not light)
        self.graph.set_paintable(texture(self.traffic.history, light, self.downhill))
        if changed:
            save(self.prefs, 'preferences.json')
            self.update_tray()

    def persist(self):
        save(self.prefs, 'preferences.json')
        if self.session and any(self.active_prefs[k] != self.prefs[k] for k in ('policy', 'mtu', 'port', 'dns')):
            self.note.set_text(tr('Сетевые изменения применятся при переподключении.'))
        self.controls()

    def sort_changed(self, *_):
        self.prefs['sort'] = self.sort.get_selected()
        self.persist()
        self.render()

    def star(self, node):
        stars = self.prefs['stars']
        key = node['id']
        if key in stars:
            stars.remove(key)
        else:
            stars.append(key)
        self.persist()
        if self.only_stars.get_active():
            self.render()
        else:
            if key in self.rows:
                self.update_star(self.rows[key][0], key in stars)

    def selected(self, sub):
        return next((n for n in sub['nodes'] if n['id'] == self.state['selected']), None)

    @property
    def sub(self):
        return self.subs[self.index] if self.subs else None

    def choose_subscription(self, i):
        valid = {id(n) for sub in self.subs for n in sub['nodes']}
        self.row_cache = {k: v for k, v in self.row_cache.items() if k in valid}
        self.index = i
        self.changing = True
        self.combo.set_model(Gtk.StringList.new([display_name(s)[:24] for s in self.subs]))
        self.combo.set_selected(i)
        self.changing = False
        self.change_sub(self.combo, None)

    def change_sub(self, widget, _):
        if self.changing:
            return
        self.form.set_reveal_child(False)
        self.index = widget.get_selected() if self.subs else 0
        if not self.session and self.sub and not self.selected(self.sub):
            self.select(best_node(self.sub['nodes']))
        elif not self.sub:
            self.state['selected'] = None
        self.scroll.get_vadjustment().set_value(0)
        self.render()

    def current_node(self):
        if self.session:
            return self.active_node
        return self.selected(self.sub) if self.sub else None

    def remember(self, node):
        self.state['selected'] = self.prefs['selected'] = node['id']
        save(self.prefs, 'preferences.json')

    def select(self, node):
        if self.busy:
            return
        if not self.session:
            self.remember(node)
            self.note.set_text('')
            self.controls()
            return
        if self.index == self.active_index and node['id'] == self.active_node['id']:
            return
        session, old = self.session, self.active_node
        mode, prefs = self.state['mode'], self.active_prefs

        def switched(delay):
            self.active_node, self.active_index = node, self.index
            self.remember(node)
            node.update(ms=delay, checked=time.time())
            self.result(node)
            self.update_summary()
            self.sort_results()
            self.started = time.monotonic()
            self.note.set_text(tr('Подключено: ') + node['name'])

        self.job(tr('Переключение…'), lambda: session.switch(node, old, mode, prefs), switched)

    def disconnected(self, *_):
        self.session = self.active_node = self.active_index = None
        if self.sub and not self.selected(self.sub):
            self.remember(best_node(self.sub['nodes']))

    def mode_changed(self, *_):
        self.state['mode'] = self.prefs['mode'] = 'socks' if self.mode.get_selected() else 'tun'
        save(self.prefs, 'preferences.json')
        self.note.set_text('')
        self.controls()

    def copy_address(self):
        prefs = self.active_prefs if self.session else self.prefs
        self.get_clipboard().set(f"127.0.0.1:{prefs['port']}")
        self.note.set_text(tr('Адрес SOCKS5 скопирован'))

    def controls(self):
        idle = not self.busy and not self.session
        current = self.active_prefs if self.session else self.prefs
        policy = current['policy']
        live = bool(self.session)
        tun = self.state['mode'] == 'tun'
        self.mode_info.set_text(tr('Системный VPN · TUN') if tun else tr('Локальный SOCKS5'))
        self.route_info.set_text(tr('По правилам') if policy['enabled'] else tr('Маршруты подписки'))
        self.idle_panel.set_visible(not live)
        for w in (self.timer, self.graph_slot, self.rates, self.total):
            w.set_visible(live)
        self.copy_proxy.set_visible(live and not tun)
        self.graph.set_visible(live and tun and len(self.traffic.history) >= 2)
        self.board.set_visible(live and not self.downhill)
        self.readout.set_visible(live and self.downhill)
        self.scale_ring.set_visible(live and self.downhill)
        if not live:
            self.board.set_text('')
        node = self.current_node()
        delay = node.get('ms') if node and recent(node) else None
        title = node['name'] if node else tr('Нет сервера')
        if live:
            title = display_name(self.subs[self.active_index]) + ' · ' + title
        self.current.set_text(title + ('  ·  ' + tr('{} мс', delay) if delay else ''))
        self.current.set_tooltip_text(ping_text(node) if node else None)
        self.power.set_sensitive(bool(node) and not self.busy)
        self.power.set_tooltip_text(tr('Отключить') if self.session else tr('Подключить'))
        self.power.update_property([Gtk.AccessibleProperty.LABEL], [self.power.get_tooltip_text()])
        moving = self.busy in (tr('Подключение…'), tr('Отключение…'), tr('Переключение…'))
        if moving:
            self.power.add_css_class('moving')
        else:
            self.power.remove_css_class('moving')
        self.status.set_text(self.busy if moving else
                             (tr('Прокси включён') if self.state['mode'] == 'socks' else tr('VPN подключён'))
                             if self.session else tr('Отключено'))
        if self.session:
            self.power.add_css_class('live')
            self.status.add_css_class('ok')
            self.show_speed(self.traffic.down)
            if tun:
                self.rates.set_text(f'↓ {rate(self.traffic.down)}    ↑ {rate(self.traffic.up)}')
                self.total.set_text(f'↓ {volume(self.traffic.received)}          ↑ {volume(self.traffic.sent)}')
            if self.state['mode'] == 'socks':
                self.rates.set_text(f"SOCKS5    127.0.0.1:{current['port']}")
                self.total.set_text(tr('По правилам') if policy['enabled'] else tr('Маршруты подписки'))
        else:
            self.power.remove_css_class('live')
            self.status.remove_css_class('ok')
            self.timer.set_text('00:00:00')
            self.rates.set_text(f"SOCKS5    127.0.0.1:{current['port']}" if self.state['mode'] == 'socks'
                                else '↓  —                  ↑  —')
            self.total.set_text(tr('По правилам') if policy['enabled'] else tr('Маршруты подписки'))
            if self.traffic.history or self.traffic.previous:
                self.traffic = Traffic()
                self.graph.set_paintable(texture([], self.prefs['light'], self.downhill))
        self.combo.set_sensitive(bool(self.sub) and not self.busy)
        self.refresh.set_sensitive(bool(self.sub) and not self.busy)
        self.remove.set_sensitive(self.can_remove())
        self.remove.set_tooltip_text(tr('Активную подписку удалить нельзя') if self.index == self.active_index
                                     else tr('Удалить подписку'))
        self.mode.set_sensitive(idle)
        self.language_picker.set_sensitive(not self.busy)
        self.add.set_sensitive(not self.busy)
        checking = self.cancel is not None and self.sub is self.ping_sub
        self.check.set_sensitive(bool(self.sub) and not self.busy)
        if not checking:
            self.check_caption.set_text(tr('Обновить пинг'))
        self.check.set_tooltip_text(tr('Отменить проверку') if checking else tr('Обновить пинг всей подписки'))
        for ident, (row, _, _) in self.rows.items():
            self.row_controls(ident, row)
        self.update_tray()

    def row_controls(self, ident, row):
        selected = ident == self.state['selected'] and (not self.session or self.index == self.active_index)
        state = (not self.busy, bool(self.session), selected)
        if row.control_state == state:
            return
        row.set_sensitive(not self.busy)
        row.connected.set_visible(selected and bool(self.session))
        row.control_state = state
        if state[2]:
            row.add_css_class('selected')
        else:
            row.remove_css_class('selected')

    def update_tray(self):
        if not self.tray:
            return
        live = bool(self.session)
        tun = self.state['mode'] == 'tun'
        mode = 'VPN' if tun else 'SOCKS5'
        node = self.current_node()
        server = node['name'][:48] if node else ''
        if node and recent(node) and node.get('ms'):
            server += '  ·  ' + tr('{} мс', node['ms'])
        self.favorites = [(i, n) for i, s in enumerate(self.subs) for n in s['nodes']
                          if n['id'] in self.prefs['stars']]
        text = ' OFF' if not live else ' ON' if tun else ' SOCKS'
        if live and tun and self.prefs['speed']:
            speed = self.traffic.down
            text = f' ↓{speed / 1048576:.1f}M' if speed >= 1048576 else f' ↓{speed / 1024:.0f}K'
        self.tray.send(dict(language=i18n.language, live=live, status=self.status.get_text(), busy=bool(self.busy), mode=mode,
                            light=self.prefs['light'], moving=self.power.has_css_class('moving'),
                            server=server, label=text, rates=self.rates.get_text() if live and tun else '',
                            index=self.active_index if live else self.index, profiles=[display_name(s)[:38] for s in self.subs],
                            stars=[self.subs[i]['name'][:18] + ' · ' + n['name'][:40] for i, n in self.favorites]))

    def show_now(self, token=None):
        self.unminimize()
        if token:
            # Activate this surface with the shell's user gesture, not a second
            # unrelated focus request from the background GTK process.
            self.set_visible(True)
            self.get_surface().set_startup_id(token)
        else:
            self.present()

    def tray_action(self, message):
        if self.exiting:
            return
        action = message[0]
        if action in ('ready', 'unavailable'):
            self.tray.ready = action == 'ready'
            if not self.tray.ready:
                self.present()
        elif action in ('open', 'servers', 'settings', 'rules'):
            if action != 'open':
                self.stack.set_visible_child_name(action)
            self.show_now(message[1] if len(message) > 1 else None)
        elif action == 'theme':
            self.change_theme()
        elif action == 'quit':
            if self.busy:
                self.present()
                self.note.set_text(tr('Дождись завершения операции перед выходом.'))
                return
            self.exiting = True
            self.close()
        elif not self.busy and action == 'toggle' and self.sub:
            self.toggle()
        elif not self.busy and action in ('profiles', 'stars'):
            idx = message[1]
            options = self.favorites if action == 'stars' else self.subs
            if not 0 <= idx < len(options):
                return
            index, node = self.favorites[idx] if action == 'stars' else (idx, None)
            self.combo.set_selected(index)
            if node is not None:
                self.select(node)
            elif self.session:
                self.select(best_node(self.sub['nodes']))

    def cached_row(self, node):
        if id(node) not in self.row_cache:
            row = box(spacing=0, style='row')
            choose = button('', lambda n=node: self.select(n), style='choose')
            choose.set_hexpand(True)
            info = box(spacing=0)
            proto, transport = details(node)
            info.append(location_widget(node))
            row.connected = label(tr('Подключён'), 'connected-badge')
            row.connected.set_valign(Gtk.Align.CENTER)
            info.append(row.connected)
            info.append(column(proto, 115, 'proto'))
            info.append(column(transport, 164, 'transport'))
            choose.set_child(info)
            choose.set_tooltip_text(f"{node['name']}  ·  {proto}  ·  {transport}")
            row.append(choose)
            test = button(tr('Проверить сервер'), lambda n=node: self.batch([n]), style='ping')
            test.set_hexpand(False)
            latency = box(spacing=6)
            latency.set_hexpand(False)
            latency.set_size_request(116, -1)
            bars = box(spacing=2)
            bars.set_valign(Gtk.Align.CENTER)
            for h in (4, 7, 10, 13):
                bar = box(style='signal')
                bar.set_size_request(3, h)
                bar.set_valign(Gtk.Align.END)
                bars.append(bar)
            latency.append(bars)
            slot = Gtk.Stack(hexpand=True, transition_type=Gtk.StackTransitionType.NONE)
            ms = label('', 'latency')
            slot.add_named(ms, 'value')
            radar = Gtk.Overlay(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
            radar.set_size_request(40, 40)
            radar.set_can_target(False)
            radar.add_css_class('radar')
            for part in ('wave first', 'wave second', 'wave third', 'core'):
                layer = box()
                layer.set_css_classes(part.split())
                radar.add_overlay(layer)
            slot.add_named(radar, 'radar')
            latency.append(slot)
            test.set_child(latency)
            test.update_property([Gtk.AccessibleProperty.LABEL], [tr('Обновить пинг: ') + node['name']])
            row.append(test)
            fav = button(tr('В избранное'), lambda n=node: self.star(n), 'non-starred-symbolic', 'mini')
            fav.set_size_request(45, -1)
            row.prepend(fav)
            row.control_state = None
            self.row_cache[id(node)] = (row, ms, node)
        return self.row_cache[id(node)]

    def update_star(self, row, active):
        fav = row.get_first_child()
        if fav.has_css_class('gold') == active:
            return
        fav.set_icon_name('starred-symbolic' if active else 'non-starred-symbolic')
        fav.set_tooltip_text(tr('Убрать из избранного') if active else tr('В избранное'))
        if active:
            fav.add_css_class('gold')
        else:
            fav.remove_css_class('gold')

    def update_summary(self):
        if self.cancel and self.ping_sub is self.sub:
            self.ping_progress()
            return
        if self.loading.get_visible():
            return
        nodes = self.sub['nodes']
        now = time.time()
        fresh = [n for n in nodes if recent(n, now)]
        self.next_expiry = min((n['checked'] + PING_LIFETIME for n in fresh), default=None)
        if fresh:
            good = sum(bool(n.get('ms')) for n in fresh)
            text = tr('Ответили {} из {} проверенных', good, len(fresh))
        else:
            text = tr('Серверов: {}', len(nodes))
        last = max((n.get('checked', 0) for n in nodes), default=0)
        when = tr('Последний замер: ') + stamp(last) if last else tr('Пинги не проверялись')
        self.summary.set_text(text + '    ·    ' + when)
        self.summary.set_tooltip_text(tr('Пинги отображаются 15 минут. Наведи на прочерк, чтобы увидеть прошлый замер.')
                                      + tr('\nПодписка обновлена: {}. Пропущено: {}', stamp(self.sub['updated']), self.sub.get('skipped', 0)))
        if self.sub.get('expires'):
            date = time.strftime('%d.%m.%Y', time.localtime(self.sub['expires']))
            self.expiry.set_text((tr('До ') if self.sub['expires'] > now else tr('Истекла ')) + date)
        else:
            self.expiry.set_text(tr('Обновлено ') + stamp(self.sub['updated']))

    def render(self):
        if self.fill_job:
            GLib.source_remove(self.fill_job)
            self.fill_job = None
        self.rows = {}
        listing = box(True, 0)
        self.scroll.set_child(listing)
        if not self.sub:
            self.expiry.set_text('')
            self.next_expiry = None
            self.summary.set_text('')
            listing.append(label(tr('Нажми «＋», чтобы добавить подписку.'), 'muted'))
            self.controls()
            return
        nodes = self.sub['nodes']
        self.update_summary()
        now = time.time()
        keys = [lambda n: ping_order(n, now), None,
                lambda n: location(n).casefold()]
        key = keys[self.sort.get_selected()]
        ordered = sorted(nodes, key=key) if key else nodes
        stars = set(self.prefs['stars'])
        visible = iter(n for n in ordered
                       if (not self.only_stars.get_active() or n['id'] in stars)
                       and (self.prefs['show_offline'] or not recent(n, now) or n.get('ms')
                            or (self.ping_sub is self.sub and n['id'] in self.ping_jobs)))

        def fill():
            deadline = time.monotonic() + .007
            for node in visible:
                row, ms, _ = self.cached_row(node)
                self.update_star(row, node['id'] in stars)
                self.rows[node['id']] = (row, ms, node)
                self.row_controls(node['id'], row)
                self.result(node)
                if row.get_parent() is not None:
                    row.get_parent().remove(row)
                listing.append(row)
                if time.monotonic() >= deadline:
                    return True
            self.fill_job = None
            if self.ping_jobs:
                self.sort_results()
            if not self.rows:
                listing.append(label(tr('Нет избранных серверов') if self.only_stars.get_active() else tr('Нет доступных серверов'), 'muted'))
            return False

        self.controls()
        if fill():
            self.fill_job = GLib.idle_add(fill)

    def result(self, node):
        if node['id'] not in self.rows:
            return
        ms = self.rows[node['id']][1]
        slot = ms.get_parent()
        field = slot.get_parent()
        bars = slot.get_prev_sibling()
        if self.ping_sub is self.sub and node['id'] in self.ping_jobs:
            slot.set_visible_child_name('radar')
            field.add_css_class('measuring')
            bars.set_opacity(0)
            field.get_parent().set_tooltip_text(tr('Проверка пинга'))
            return
        field.remove_css_class('measuring')
        slot.set_visible_child_name('value')
        fresh = recent(node)
        delay = node.get('ms') if fresh else None
        bars.set_opacity(1 if delay else 0)
        if delay:
            bar = bars.get_first_child()
            for limit in (float('inf'), 600, 300, 150):
                bar.set_opacity(1 if delay < limit else .2)
                bar = bar.get_next_sibling()
        ms.set_text(tr('{} мс', delay) if delay else tr('Нет ответа') if fresh else '—')
        ms.set_css_classes(['latency', 'ok' if delay and delay < 400 else 'gold' if delay else 'warning' if fresh else 'muted'])
        field.get_parent().set_tooltip_text(ping_text(node) + tr('\nНажми для проверки'))

    def job(self, title, work, done, *, subscription=False):
        self.cancel_checks()
        self.form.set_reveal_child(False)
        self.busy = title
        self.note.set_text('' if subscription else title)
        if subscription:
            self.loading.set_visible(True)
            self.loading.start()
            self.summary.set_text(title)
            self.expiry.set_text('')
        self.controls()

        def finish(value, error):
            self.busy = None
            if error and self.session and self.session.proc is None:
                self.disconnected()
            if subscription:
                self.loading.stop()
                self.loading.set_visible(False)
                if error:
                    self.summary.set_text(error)
                    self.summary.set_tooltip_text(error)
            else:
                self.note.set_text(error)
            if not error:
                done(value)
            elif not self.get_visible():
                self.present()
            self.controls()

        def run():
            try:
                value = work()
            except Exception as exc:
                error = str(exc) if isinstance(exc, Problem) else tr('Ошибка операции: ') + type(exc).__name__
                GLib.idle_add(finish, None, error)
            else:
                GLib.idle_add(finish, value, '')
        self.worker.submit(run)

    def ping_progress(self):
        finished = self.ping_total - len(self.ping_jobs)
        self.check_caption.set_text(tr('Отмена · {}/{}', finished, self.ping_total))
        self.summary.set_text(tr('Ответили: {}    ·    Нет ответа: {}', self.ping_ok, finished - self.ping_ok))
        self.expiry.set_text(tr('Проверка пинга'))

    def sort_results(self):
        if self.sort.get_selected() != 0 or self.fill_job:
            return
        now = time.time()
        ordered = sorted(self.sub['nodes'], key=lambda n: ping_order(n, now))
        previous = None
        for node in ordered:
            item = self.rows.get(node['id'])
            if item is None:
                continue
            row = item[0]
            if row.get_prev_sibling() != previous:
                row.get_parent().reorder_child_after(row, previous)
            previous = row

    def cancel_checks(self):
        if self.cancel is None:
            return
        self.cancel.set()
        completed = self.ping_total - len(self.ping_jobs)
        for future in self.ping_jobs.values():
            future.cancel()
        self.ping_jobs.clear()
        same = self.ping_sub is self.sub
        self.ping_sub = self.cancel = None
        if completed:
            save(self.state)
        if same and not self.prefs['show_offline']:
            self.render()
            return
        if same:
            self.update_summary()
            for _, _, n in self.rows.values():
                self.result(n)
        self.controls()

    def batch(self, targets=None):
        if self.busy or not self.sub:
            return
        if self.cancel and (self.ping_sub is not self.sub or targets is None):
            stop_only = self.ping_sub is self.sub
            self.cancel_checks()
            if stop_only:
                return
        if self.cancel is None:
            self.cancel = threading.Event()
            self.ping_sub = self.sub
            self.ping_total = self.ping_ok = 0
            self.note.set_text('')
            self.form.set_reveal_child(False)
        direct = bool(self.session and self.state['mode'] == 'tun')
        for node in targets if targets is not None else self.sub['nodes']:
            if node['id'] in self.ping_jobs:
                continue
            self.ping_total += 1
            job = self.probes.submit(probe, node, self.cancel, direct=direct)
            self.ping_jobs[node['id']] = job
            job.add_done_callback(lambda future, n=node: GLib.idle_add(self.ping_done, n, future))
            self.result(node)
        if not self.prefs['show_offline']:
            self.render()
        self.ping_progress()
        self.controls()

    def ping_done(self, node, job):
        if self.ping_jobs.get(node['id']) is not job:
            return
        del self.ping_jobs[node['id']]
        try:
            delay = job.result()
        except (Problem, OSError, subprocess.SubprocessError):
            delay = None
        except Exception as exc:
            delay = None
            self.summary.set_tooltip_text(tr('Ошибка проверки: ') + type(exc).__name__)
        node.pop('error', None)
        node.update(ms=delay, checked=time.time())
        self.ping_ok += int(bool(delay))
        if self.ping_sub is self.sub:
            self.result(node)
            self.ping_progress()
            self.sort_results()
        if self.ping_jobs:
            return
        self.cancel = self.ping_sub = None
        save(self.state)
        self.update_summary()
        if self.prefs['show_offline']:
            self.controls()
        else:
            self.render()

    def toggle(self):
        if self.session:
            self.job(tr('Отключение…'), self.session.stop, self.disconnected)
            return
        node = self.selected(self.sub)
        session = Session()
        self.active_prefs = copy.deepcopy(self.prefs)

        def connect():
            try:
                return session.start(node, self.state['mode'], prefs=self.active_prefs)
            except Exception:
                session.stop()
                raise

        def connected(delay):
            self.session = session
            self.active_node, self.active_index = node, self.index
            self.traffic = Traffic()
            self.started = time.monotonic()
            node.update(ms=delay, checked=time.time())
            self.result(node)
            self.update_summary()
            self.note.set_text(tr('HTTPS проверен  ·  {} мс', delay))
        self.job(tr('Подключение…'), connect, connected)

    def tick(self):
        if not self.busy and self.next_expiry and time.time() >= self.next_expiry:
            self.update_summary()
            if not self.prefs['show_offline']:
                self.render()
            else:
                for _, _, node in self.rows.values():
                    self.result(node)
                self.sort_results()
                self.controls()
        if self.session and not self.busy:
            if self.session.proc.poll() is not None:
                self.session.stop()
                self.disconnected()
                self.note.set_text(tr('Соединение прервано: Xray остановился.'))
                self.present()
                self.controls()
            else:
                seconds = int(time.monotonic() - self.started)
                self.timer.set_text(f'{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}')
                if self.state['mode'] == 'tun':
                    self.rates.set_text(self.traffic.sample())
                    self.graph.set_visible(len(self.traffic.history) >= 2)
                    self.total.set_text(f'↓ {volume(self.traffic.received)}          ↑ {volume(self.traffic.sent)}')
                    if self.get_visible():
                        self.show_speed(self.traffic.down)
                        self.graph.set_paintable(texture(self.traffic.history, self.prefs['light'], self.downhill))
                    self.update_tray()
                elif self.get_visible() and not self.proxy_pending:
                    self.proxy_pending = True
                    session = self.session
                    future = self.worker.submit(proxy_counts, self.active_prefs['port'])
                    future.add_done_callback(lambda f: GLib.idle_add(self.proxy_speed, session, f.result()))
        return True

    def proxy_speed(self, session, counts):
        self.proxy_pending = False
        if self.session is session and not self.exiting:
            self.traffic.down = self.traffic.proxy_rate(counts)
            self.show_speed(self.traffic.down)

    def download(self, url=None):
        if url is not None:
            url = url.strip()
            if not url:
                self.note.set_text(tr('Нужна HTTPS-ссылка на подписку.'))
                return
        previous = self.sub if url is None else None
        if url and any(s['url'] == url for s in self.subs):
            self.note.set_text(tr('Эта подписка уже добавлена.'))
            return

        def done(sub):
            if previous:
                self.subs[self.index] = sub
                before = Counter(n['name'] for n in previous['nodes'])
                after = Counter(n['name'] for n in sub['nodes'])
                names = {n['name']: n['id'] for n in sub['nodes']}
                remap = {n['id']: names[n['name']] for n in previous['nodes']
                         if before[n['name']] == after[n['name']] == 1}
                self.prefs['stars'] = [remap.get(k, k) for k in self.prefs['stars']]
                self.prefs['wifi'] = {k: remap.get(v, v) for k, v in self.prefs['wifi'].items()}
                if self.session and self.active_index == self.index:
                    self.active_node = self.selected(sub) or self.active_node
                if not self.session and self.state['selected'] in remap:
                    self.state['selected'] = remap[self.state['selected']]
            else:
                self.subs.append(sub)
                self.index = len(self.subs) - 1
            self.choose_subscription(self.index)
            self.prefs['selected'] = self.state['selected']
            save(self.prefs, 'preferences.json')
            save(self.state)
            self.summary.set_text(tr('Подписка обновлена · Серверов: {}', len(sub['nodes'])))
        self.job(tr('Обновление подписки…') if previous else tr('Добавление подписки…'),
                 lambda: download(url or previous['url'], previous), done, subscription=True)

    def dialog(self, title, action, content, accept):
        body = box()
        content.set_hexpand(True)
        content.set_tooltip_text(title)
        body.append(content)
        body.append(button(tr('Отмена'), lambda: self.form.set_reveal_child(False)))
        body.append(button(action, accept, style='blue'))
        self.form.set_child(body)
        self.form.set_reveal_child(True)
        content.grab_focus()

    def add_dialog(self):
        self.stack.set_visible_child_name('servers')
        entry = Gtk.Entry(placeholder_text=tr('HTTPS-ссылка на подписку'), visibility=False)
        self.dialog(tr('Новая подписка'), tr('Добавить'), entry, lambda: self.download(entry.get_text()))

    def can_remove(self):
        return bool(self.sub) and not self.busy and self.index != self.active_index

    def remove_dialog(self):
        if not self.can_remove():
            return
        target = self.sub

        def remove():
            if not self.can_remove() or self.sub is not target:
                return
            if self.ping_sub is target:
                self.cancel_checks()
            self.subs.pop(self.index)
            if self.active_index is not None and self.index < self.active_index:
                self.active_index -= 1
            self.choose_subscription(self.active_index if self.session else max(0, self.index - 1))
            save(self.state)
        self.dialog(tr('Удаление'), tr('Удалить'), label(tr('Удалить «{}» из Next?', target['name'][:38])), remove)

    def close_request(self, *_):
        if not self.exiting and self.prefs['tray_close'] and self.tray.ready:
            self.set_visible(False)
            return True
        if self.busy:
            if self.cancel:
                self.cancel.set()
            self.note.set_text(tr('Дождись завершения операции перед выходом.'))
            return True
        self.cancel_checks()
        if self.session:
            self.session.stop()
        self.exiting = True
        if self.fill_job:
            GLib.source_remove(self.fill_job)
        self.tray.stop()
        self.probes.shutdown(wait=False, cancel_futures=True)
        self.worker.shutdown(wait=False)
        return False


def activate(app):
    if app.get_windows():
        app.get_windows()[0].show_now()
        return
    provider = Gtk.CssProvider()
    provider.load_from_path(str(ROOT / 'style.css'))
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider, 700)
    Gtk.Settings.get_default().set_property('gtk-application-prefer-dark-theme', True)
    window = Window(app)
    if '--tray' in sys.argv:
        def fallback():
            if not window.tray.ready and not window.exiting:
                window.present()
        GLib.timeout_add_seconds(4, fallback)
    else:
        window.present()


if __name__ == '__main__':
    app = Gtk.Application(application_id='local.blackmamba.VezdehodNext')
    app.connect('activate', activate)
    raise SystemExit(app.run([arg for arg in sys.argv if arg != '--tray']))
