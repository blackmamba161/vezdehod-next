import json
import subprocess
from pathlib import Path

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
from gi.repository import Gdk, Gtk, Pango

import i18n
from i18n import tr
import profiles
import routes


def box(vertical=False, spacing=10, style=None):
    w = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                spacing=spacing)
    if style:
        w.add_css_class(style)
    return w


def label(text='', style=None, expand=False):
    w = Gtk.Label(label=text, xalign=0 if expand else .5, hexpand=expand)
    if style:
        w.add_css_class(style)
    if expand:
        w.set_ellipsize(Pango.EllipsizeMode.END)
    return w


def clickable(w, children=False):
    if isinstance(w, (Gtk.Button, Gtk.Switch, Gtk.DropDown, Gtk.MenuButton)):
        def pointer(widget, *_):
            widget.set_cursor_from_name('pointer' if widget.is_sensitive() else 'default')
        pointer(w)
        w.connect('notify::sensitive', pointer)
    if children:
        child = w.get_first_child()
        while child:
            clickable(child, True)
            child = child.get_next_sibling()
    return w


def button(text, call, icon=None, style=None):
    b = Gtk.Button(valign=Gtk.Align.CENTER)
    if icon:
        b.set_icon_name(icon)
        b.set_tooltip_text(text)
    else:
        b.set_label(text)
    if style:
        b.add_css_class(style)
    b.connect('clicked', lambda _: call())
    return clickable(b)


def preferences():
    try:
        return json.loads((profiles.HOME / 'preferences.json').read_text())
    except FileNotFoundError:
        items = routes.legacy()
        prefs = {'policy': {'enabled': False, 'default': 'direct' if items else 'vpn', 'items': items},
                 'mtu': 1500, 'port': 20808, 'dns': 0, 'tray_close': True, 'speed': True,
                 'wifi': {}, 'stars': [], 'sort': 0, 'show_offline': True}
        profiles.save(prefs, 'preferences.json')
        return prefs


def wifi_id():
    try:
        text = subprocess.check_output(['/usr/bin/nmcli', '-t', '-f', 'TYPE,UUID', 'connection',
                                       'show', '--active'], timeout=2, text=True, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return next((s.split(':')[1] for s in text.splitlines() if s.startswith(('802-11-wireless:', 'wifi:'))), None)


def switch(active, callback):
    w = Gtk.Switch(active=active, valign=Gtk.Align.CENTER)
    w.connect('notify::active', lambda w, _: callback(w.get_active()))
    return clickable(w)


def dropdown(choices, index=0, callback=None):
    w = Gtk.DropDown.new_from_strings(list(choices))
    w.set_selected(index)
    w.set_valign(Gtk.Align.CENTER)
    if callback:
        w.connect('notify::selected', lambda w, _: callback(w.get_selected()))
    return clickable(w)


def language_dropdown(callback):
    codes = list(i18n.LANGUAGES)
    picker = dropdown(i18n.LANGUAGES.values(), codes.index(i18n.language), callback)
    picker.add_css_class('language')
    picker.set_list_factory(picker.get_factory())
    short = Gtk.SignalListItemFactory()
    short.connect('setup', lambda _, item: item.set_child(label()))
    short.connect('bind', lambda _, item: item.get_child().set_text(codes[item.get_position()].upper()))
    picker.set_factory(short)
    return picker


def line(title, hint, widget, icon):
    row = box(spacing=12, style='setting')
    row.append(Gtk.Image.new_from_icon_name(icon))
    row.append(label(title, 'heading', True))
    if hint:
        row.set_tooltip_text(hint)
    row.append(widget)
    return row


class RulesView:
    def __init__(self, window, active_filter=0):
        self.window = window
        self.policy = window.prefs['policy']
        self.items = self.policy['items']
        self.page = box(True, 0, 'main')
        mode = box(spacing=9, style='actions')
        mode.append(switch(self.policy['enabled'], lambda v: self.set_mode('enabled', v)))
        mode.append(label(tr('По правилам'), 'heading'))
        mode.append(label(tr('Остальное'), 'muted'))
        mode.append(dropdown(map(tr, routes.TARGETS.values()), list(routes.TARGETS).index(self.policy['default']),
                             lambda i: self.set_mode('default', list(routes.TARGETS)[i])))
        mode.append(label('', expand=True))
        mode.append(button(tr('Наборы'), self.presets))
        mode.append(button(tr('＋ Правило'), self.edit, style='blue'))
        self.page.append(mode)
        toolbar = box(spacing=3, style='filters')
        self.filters = []
        self.active_filter = active_filter
        for i in range(4):
            b = button('', lambda n=i: self.filter_by(n), style='filter')
            self.filters.append(b)
            toolbar.append(b)
        toolbar.append(label('', expand=True))
        toolbar.append(button(tr('Проверить маршрут'), self.preview, 'network-workgroup-symbolic', 'mini'))
        self.page.append(toolbar)
        self.form = Gtk.Revealer()
        self.page.append(self.form)
        columns = box(spacing=8, style='columns')
        for text, width in [('№', 53), (tr('Условие'), 0), (tr('Тип'), 146), (tr('Маршрут'), 216)]:
            field = label(text, 'caption', True)
            if width:
                field.set_hexpand(False)
                field.set_size_request(width, -1)
            columns.append(field)
        self.page.append(columns)
        self.listing = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.page.append(self.listing)
        self.render()

    def filter_by(self, i):
        self.active_filter = i
        self.form.set_reveal_child(False)
        self.listing.get_vadjustment().set_value(0)
        self.render()

    def set_mode(self, key, value):
        self.policy[key] = value
        self.save()

    def save(self):
        self.form.set_reveal_child(False)
        self.window.persist()
        self.render()

    def panel(self, *rows):
        body = box(True, 7, 'editor')
        for r in rows:
            body.append(r)
        self.form.set_child(body)
        self.form.set_reveal_child(True)

    def cancel(self):
        return button(tr('Закрыть'), lambda: self.form.set_reveal_child(False), 'window-close-symbolic')

    def edit(self, index=None):
        r = self.items[index] if index is not None else {'kind': 'suffix', 'value': '', 'target': 'vpn', 'on': True}
        kind = dropdown(map(tr, routes.KINDS.values()), list(routes.KINDS).index(r['kind']))
        target = dropdown(map(tr, routes.TARGETS.values()), list(routes.TARGETS).index(r['target']))
        entry = Gtk.Entry(text=r['value'], hexpand=True, placeholder_text=tr('Домен, имя процесса или IP'))
        warning = label('', 'warning', True)
        process = Gtk.DropDown(enable_search=True, model=Gtk.StringList.new([tr('Из запущенных…'), *routes.running()]))
        clickable(process)
        def copy_process(w, _):
            if w.get_selected():
                entry.set_text(w.get_selected_item().get_string())
                kind.set_selected(0)
        process.connect('notify::selected', copy_process)
        def commit(*_):
            try:
                rule = routes.item(list(routes.KINDS)[kind.get_selected()], entry.get_text(),
                                   list(routes.TARGETS)[target.get_selected()], r['on'])
            except ValueError as exc:
                warning.set_text(str(exc))
                return
            if any(j != index and (v['kind'], v['value']) == (rule['kind'], rule['value'])
                   for j, v in enumerate(self.items)):
                warning.set_text(tr('Такое условие уже есть'))
                return
            if index is None:
                self.items.insert(0, rule)
            else:
                self.items[index] = rule
            self.save()
        entry.connect('activate', commit)
        first, second = box(), box()
        for widget in (kind, entry, target, self.cancel()):
            first.append(widget)
        for widget in (process, warning, button(tr('Сохранить'), commit, style='blue')):
            second.append(widget)
        self.panel(first, second)
        entry.grab_focus()

    def presets(self):
        row = box()
        service = dropdown(routes.PRESETS)
        service.set_hexpand(True)
        target = dropdown(map(tr, routes.TARGETS.values()))
        def commit():
            apps, domains = list(routes.PRESETS.values())[service.get_selected()]
            result = list(self.items)
            for kind, values in [('process', apps), ('suffix', domains)]:
                for value in values.split():
                    if not any(r['kind'] == kind and r['value'] == value for r in result):
                        result.append(routes.item(kind, value, list(routes.TARGETS)[target.get_selected()]))
            count = len(result) - len(self.items)
            self.items[:] = result
            self.save()
            self.window.note.set_text(tr('Добавлено: {}. Существующие правила сохранены.', count))
        for w in (service, target, button(tr('Добавить'), commit, style='blue'), self.cancel()):
            row.append(w)
        self.panel(row, label(tr('Новые условия добавятся в конец. Существующие не изменятся.'), 'muted', True))

    def preview(self):
        row = box()
        host = Gtk.Entry(placeholder_text=tr('Домен или IP'), hexpand=True)
        proc = Gtk.Entry(placeholder_text=tr('Процесс'), hexpand=True)
        answer = label(tr('Предпросмотр списка без сетевого запроса'), 'accent', True)
        def check(*_):
            try:
                i = routes.preview(self.items, host.get_text(), proc.get_text().strip())
            except ValueError as exc:
                answer.set_text(str(exc))
                return
            if i is None:
                text = tr('Остальной трафик  →  ') + tr(routes.TARGETS[self.policy['default']])
            else:
                r = self.items[i]
                text = f"№ {i + 1}   {r['value']}  →  {tr(routes.TARGETS[r['target']])}"
            answer.set_text(text if self.policy['enabled'] else tr('Правила выключены. При включении: ') + text)
        for w in (host, proc, button(tr('Проверить'), check, style='blue'), self.cancel()):
            row.append(w)
        for e in (host, proc):
            e.connect('activate', check)
        self.panel(row, answer)
        host.grab_focus()

    def move(self, i, offset):
        if 0 <= i < len(self.items) and 0 <= i + offset < len(self.items):
            self.items.insert(i + offset, self.items.pop(i))
            self.save()

    def drop(self, i, dest):
        if not 0 <= i < len(self.items) or i == dest:
            return False
        self.move(i, dest - i)
        return True

    def delete(self, i):
        row = box()
        row.append(label(tr('Удалить «{}»?', self.items[i]['value']), 'heading', True))
        row.append(button(tr('Удалить'), lambda: (self.items.pop(i), self.save()), style='danger'))
        row.append(self.cancel())
        self.panel(row)

    def rule_menu(self, i):
        popover = Gtk.Popover()
        items = box(True, 2)
        for title, action, enabled in [(tr('Изменить'), lambda: self.edit(i), True),
                                       (tr('Выше'), lambda: self.move(i, -1), i > 0),
                                       (tr('Ниже'), lambda: self.move(i, 1), i + 1 < len(self.items)),
                                       (tr('Удалить'), lambda: self.delete(i), True)]:
            b = button(title, lambda f=action: (popover.popdown(), f()), style='mini')
            b.set_sensitive(enabled)
            items.append(b)
        popover.set_child(items)
        menu = Gtk.MenuButton(icon_name='view-more-symbolic', popover=popover, valign=Gtk.Align.CENTER)
        menu.set_tooltip_text(tr('Действия с правилом'))
        return clickable(menu)

    def render(self):
        groups = [set(routes.KINDS), {'process'}, {'suffix', 'domain'}, {'ip'}]
        for j, (b, text) in enumerate(zip(self.filters, [tr('Все'), tr('Приложения'), tr('Домены'), 'IP'])):
            b.set_label(f"{text}  {sum(r['kind'] in groups[j] for r in self.items)}")
            if self.active_filter == j:
                b.add_css_class('chosen')
            else:
                b.remove_css_class('chosen')
        content = box(True, 0)
        self.listing.set_child(content)
        for i, r in enumerate(self.items):
            if r['kind'] not in groups[self.active_filter]:
                continue
            row = box(spacing=8, style='rule')
            grip = label('⠿  ' + str(i + 1).zfill(2), 'number')
            grip.set_size_request(53, -1)
            grip.set_cursor_from_name('grab')
            grip.set_tooltip_text(tr('Перетащи, чтобы изменить приоритет'))
            drag = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
            drag.connect('prepare', lambda *_, n=i: Gdk.ContentProvider.new_for_value(n))
            grip.add_controller(drag)
            drop = Gtk.DropTarget.new(int, Gdk.DragAction.MOVE)
            drop.connect('drop', lambda w, src, x, y, n=i: self.drop(src, n))
            row.add_controller(drop)
            row.append(grip)
            edit = button('', lambda n=i: self.edit(n), style='choose')
            edit.set_hexpand(True)
            fields = box(spacing=10)
            icon = {'process':'application-x-executable-symbolic', 'ip':'network-wired-symbolic'}.get(r['kind'], 'web-browser-symbolic')
            fields.append(Gtk.Image.new_from_icon_name(icon))
            fields.append(label(r['value'], 'heading', True))
            edit.set_child(fields)
            edit.set_tooltip_text(tr('Изменить: ') + r['value'])
            row.append(edit)
            field = label({'process':tr('Процесс'),'suffix':tr('Домен'),'domain':tr('Точный домен'),'ip':tr('IP / сеть')}[r['kind']], 'muted')
            field.set_xalign(0)
            field.set_size_request(146, -1)
            field.set_tooltip_text(tr(routes.KINDS[r['kind']]))
            row.append(field)
            target = button(tr(routes.TARGETS[r['target']]), lambda n=i: self.edit(n), style=r['target'])
            target.set_size_request(120, -1)
            row.append(target)
            row.append(switch(r['on'], lambda v, rule=r: (rule.update(on=v), self.window.persist())))
            row.append(self.rule_menu(i))
            content.append(row)
        if content.get_first_child() is None:
            content.append(label(tr('Здесь пока нет правил'), 'muted'))


def settings_page(window):
    prefs = window.prefs
    page = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
    content = box(True, 0, 'settings')
    page.set_child(content)

    def section(title, action=None):
        header = box(style='section')
        header.append(label(title, 'caption', True))
        if action:
            header.append(action)
        content.append(header)
        rows = box(True, 0, 'settings-group')
        content.append(rows)
        return rows

    def change(key, value):
        prefs[key] = value
        window.persist()
        if key == 'show_offline':
            window.render()
    def option(group, key, title, hint, icon):
        group.append(line(title, hint, switch(prefs[key], lambda v: change(key, v)), icon))
    def number(key, low, high):
        spin = Gtk.SpinButton.new_with_range(low, high, 1)
        spin.set_width_chars(5)
        spin.set_value(prefs[key])
        spin.set_valign(Gtk.Align.CENTER)
        spin.connect('value-changed', lambda w: change(key, w.get_value_as_int()))
        return clickable(spin, children=True)
    def remember():
        network = wifi_id()
        if not network or not window.sub:
            window.note.set_text(tr('Нужны активная сеть Wi-Fi и выбранный сервер.'))
            return
        prefs['wifi'][network] = window.state['selected']
        window.persist()
        window.note.set_text(tr('Для этой сети сохранён сервер: ') + window.current.get_text())
    def forget():
        prefs['wifi'].pop(wifi_id(), None)
        window.persist()
        window.note.set_text(tr('Привязки к текущей сети нет.'))
    actions = box(spacing=6)
    actions.append(button(tr('Запомнить текущий'), remember, style='mini'))
    actions.append(button(tr('Забыть для этой сети'), forget, 'edit-clear-symbolic', 'mini'))
    dns = dropdown(['Cloudflare + Quad9', 'Cloudflare', 'Quad9', 'Google', 'AdGuard DNS'],
                   prefs['dns'], lambda v: change('dns', v))
    mtu = number('mtu', 1280, 1500)
    port = number('port', 1024, 65535)
    def reset():
        dns.set_selected(0)
        mtu.set_value(1500)
        port.set_value(20808)
        window.note.set_text(tr('DNS, MTU и порт сброшены'))

    appearance = section(tr('Оформление'))
    scenes = box(spacing=2, style='scenes')
    scenes.set_valign(Gtk.Align.CENTER)
    scenes.set_homogeneous(True)
    first = None
    for key, name in [('snow', tr('Сноуборд')), ('downhill', tr('Даунхилл'))]:
        choice = Gtk.ToggleButton(label=name)
        if first is None:
            first = choice
        else:
            choice.set_group(first)
        choice.set_active(window.downhill == (key == 'downhill'))
        choice.connect('toggled', lambda w, scene=key: w.get_active() and window.change_scene(scene))
        scenes.append(clickable(choice))
    appearance.append(line(tr('Тема'), None, scenes, 'preferences-desktop-wallpaper-symbolic'))
    window.light_switch = switch(prefs.get('light', False), window.theme)
    appearance.append(line(tr('Светлая тема'), tr('Переключается без переподключения'), window.light_switch, 'weather-clear-symbolic'))
    option(appearance, 'show_offline', tr('Показывать недоступные'), tr('Серверы без ответа при последнем замере'), 'view-reveal-symbolic')

    network = section(tr('Подключение'), button(tr('Сбросить DNS, MTU и порт'), reset, 'edit-undo-symbolic', 'mini'))
    network.append(line(tr('Режим'), tr('Отключись для смены режима'), window.mode, 'network-vpn-symbolic'))
    network.append(line(tr('Сервер для Wi-Fi'), tr('Выбирать при запуске в текущей сети'), actions, 'network-wireless-symbolic'))
    network.append(line(tr('DNS туннеля'), tr('Применяется при новом подключении TUN'), dns, 'web-browser-symbolic'))
    network.append(line('MTU', tr('Размер пакетов TUN, 1280–1500 байт'), mtu, 'network-transmit-receive-symbolic'))
    endpoint = box(spacing=7)
    def copy_address():
        window.get_clipboard().set(f'127.0.0.1:{port.get_value_as_int()}')
        window.note.set_text(tr('Адрес SOCKS5 скопирован'))
    endpoint.append(button(tr('Копировать адрес'), copy_address, 'edit-copy-symbolic', 'mini'))
    endpoint.append(label('127.0.0.1 :', 'muted'))
    endpoint.append(port)
    network.append(line('SOCKS5', tr('Локальный прокси'), endpoint, 'network-wired-symbolic'))

    desktop = section(tr('Рабочий стол'))
    option(desktop, 'tray_close', tr('Закрывать в трей'), tr('Крестик скроет окно. Для остановки выбери «Выйти».'), 'go-bottom-symbolic')
    start = profiles.HOME.parent / 'autostart/vezdehod-next.desktop'
    def autostart(enabled):
        if enabled:
            start.parent.mkdir(parents=True, exist_ok=True)
            start.write_text('[Desktop Entry]\nType=Application\nName=Vezdehod Next\nExec=/usr/bin/vezdehod-next --tray\nIcon=vezdehod-next\n')
        else:
            start.unlink(missing_ok=True)
    desktop.append(line(tr('Автозапуск'), tr('В трее без автоматического подключения'),
                        switch(start.exists(), autostart), 'system-shutdown-symbolic'))
    option(desktop, 'speed', tr('Скорость в панели'), tr('Загрузка через TUN рядом со значком'), 'go-down-symbolic')
    content.append(label(tr('Вездеход Next') + ' 0.3.8   ·   Xray 26.11.9', 'versions'))
    return page
