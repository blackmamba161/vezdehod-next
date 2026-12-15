import copy
import json
import ipaddress
import subprocess
import time
from functools import cache
from pathlib import Path

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
from gi.repository import Gdk, Gio, GLib, Gtk, Pango

import i18n
from i18n import tr
import profiles
import routes
import tunnel
from tray import rate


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


def page_heading(title, subtitle, *actions):
    heading = box(style='page-heading')
    heading.append(label(title, 'page-title', True))
    heading.set_tooltip_text(subtitle)
    for action in actions:
        heading.append(action)
    return heading


def icon_label(text, icon):
    face = box(spacing=7)
    face.set_halign(Gtk.Align.CENTER)
    face.append(Gtk.Image(icon_name=f'vz-{icon}-symbolic', pixel_size=17))
    face.append(label(text))
    return face


def action_button(text, call, icon, style=None):
    result = button('', call, style=style)
    result.set_child(icon_label(text, icon))
    return result


APP_ICONS = {'google-chrome': 'chrome', 'google-chrome-stable': 'chrome', 'chrome': 'chrome',
             'brave-browser': 'brave', 'brave': 'brave', 'codex': 'openai', 'claude': 'claude',
             'telegram': 'telegram', 'telegram-desktop': 'telegram',
             'firefox': 'firefoxbrowser', 'firefox-bin': 'firefoxbrowser', 'firefox-esr': 'firefoxbrowser',
             'thunderbird': 'thunderbird', 'thunderbird-bin': 'thunderbird',
             'code': 'visualstudiocode', 'code-insiders': 'visualstudiocode',
             'msedge': 'microsoftedge', 'microsoft-edge': 'microsoftedge', 'opera': 'opera',
             'signal-desktop': 'signal', 'discord': 'discord', 'slack': 'slack',
             'spotify': 'spotify', 'steam': 'steam', 'anydesk': 'anydesk', 'tailscaled': 'tailscale',
             'tailscale': 'tailscale', 'zoom': 'zoom', 'docker': 'docker', 'dockerd': 'docker',
             'yandex-browser': 'yandex', 'yandex-browser-stable': 'yandex', 'vk-messenger': 'vk',
             'whatsapp': 'whatsapp'}
SITE_ICONS = {'gemini.google.com': 'googlegemini', 'aistudio.google.com': 'googlegemini',
              'google.com': 'google', 'google.ru': 'google', 'googleapis.com': 'google',
              'gstatic.com': 'google', 'googleusercontent.com': 'google', 'google.co.uk': 'google',
              'yandex.ru': 'yandex', 'yandex.com': 'yandex', 'ya.ru': 'yandex', 'yastatic.net': 'yandex',
              'vk.com': 'vk', 'vk.ru': 'vk', 'vkvideo.ru': 'vk', 'vkuseraudio.net': 'vk',
              'mail.ru': 'maildotru', 'ok.ru': 'odnoklassniki', 'gitlab.com': 'gitlab',
              'posthog.com': 'posthog', 'tailscale.com': 'tailscale', 'anydesk.com': 'anydesk',
              'docker.com': 'docker', 'docker.io': 'docker', 'cloudflare.com': 'cloudflare',
              'whatsapp.com': 'whatsapp', 'whatsapp.net': 'whatsapp', 'zoom.us': 'zoom',
              'twitch.tv': 'twitch', 'discord.com': 'discord', 'discord.gg': 'discord',
              'steamcommunity.com': 'steam', 'steampowered.com': 'steam', 'spotify.com': 'spotify',
              'signal.org': 'signal', 'slack.com': 'slack', 'brave.com': 'brave', 'github.com': 'github', 'youtube.com': 'youtube', 'youtu.be': 'youtube',
              'googlevideo.com': 'youtube', 'ytimg.com': 'youtube', 'hostinger.com': 'hostinger',
              'openai.com': 'openai', 'chatgpt.com': 'openai', 'claude.ai': 'claude',
              'oaistatic.com': 'openai', 'oaiusercontent.com': 'openai', 'oaistatsig.com': 'openai',
              'claude.com': 'claude', 'anthropic.com': 'claude', 'reddit.com': 'reddit',
              'telegram.org': 'telegram', 'telegram.me': 'telegram', 't.me': 'telegram',
              'telegram.dog': 'telegram', 'telegra.ph': 'telegram', 'tdesktop.com': 'telegram',
              'cdn-telegram.org': 'telegram', 'telegram-cdn.org': 'telegram'}


@cache
def desktop_icons():
    icons = {}
    for app in Gio.AppInfo.get_all():
        exe = Path(app.get_executable() or '').name.lower()
        if exe and exe not in ('env', 'flatpak', 'snap', 'sh', 'bash', 'python', 'python3') and app.should_show():
            if icon := app.get_icon():
                icons.setdefault(exe, icon)
    return icons


def rule_icon(rule):
    value = rule.get('value', '').lower()
    process = rule['kind'] == 'process'
    if process:
        exe = Path(value).name.removesuffix('.exe')
        name = APP_ICONS.get(exe)
    else:
        name = next((brand for domain, brand in SITE_ICONS.items()
                     if value == domain or value.endswith('.' + domain)), None)
    if name:
        image = Gtk.Image.new_from_file(str(Path(__file__).parent / 'assets' / f'brand-{name}.svg'))
        if name in ('github', 'openai'):
            image.add_css_class('mono-brand')
    elif process and exe in ('nextbox', 'vezdehod-next', 'vezdehod'):
        image = Gtk.Image.new_from_file(str(Path(__file__).parent / 'vezdehod-next.svg'))
    elif process and exe == 'ssh':
        image = Gtk.Image.new_from_icon_name('utilities-terminal-symbolic')
    elif process and (icon := desktop_icons().get(exe)):
        image = Gtk.Image.new_from_gicon(icon)
    else:
        image = Gtk.Image.new_from_icon_name('vz-screen-symbolic' if process else 'vz-globe-symbolic')
    image.set_pixel_size(20 if process else 16)
    return image


def process_picker():
    prompt = tr('Из запущенных и установленных…')
    programs = dict.fromkeys([*routes.running(), *sorted(desktop_icons())])
    picker = Gtk.DropDown.new_from_strings([prompt, *programs])
    picker.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, 'string'))
    picker.set_enable_search(True)
    factory = Gtk.SignalListItemFactory()

    def bind(_, item):
        name = item.get_item().get_string()
        row = box(spacing=8)
        if name != prompt:
            row.append(rule_icon({'kind': 'process', 'value': name}))
        row.append(label(name))
        item.set_child(row)

    factory.connect('bind', bind)
    picker.set_factory(factory)
    picker.set_list_factory(factory)
    return picker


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
        prefs = json.loads((profiles.HOME / 'preferences.json').read_text())
        migrated = routes.migrate_chrome_sites(prefs)
        policy = prefs['policy']
        if any(r['kind'] in routes.DESTINATIONS for r in policy['items']):
            policy['items'] = routes.group_destinations(policy['items'])
            migrated = True
        if migrated:
            profiles.save(prefs, 'preferences.json')
        return prefs
    except FileNotFoundError:
        items = routes.group_destinations(routes.legacy())
        prefs = {'policy': {'enabled': False, 'default': 'direct' if items else 'vpn', 'items': items},
                 'mtu': 1400, 'mtu_auto': True, 'port': 20808, 'dns': 3, 'dns_mode': 'auto',
                 'tray_close': True, 'speed': True,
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


def line(title, hint, widget, icon, detail=''):
    row = box(spacing=12, style='setting')
    symbol = Gtk.Image(icon_name=icon, pixel_size=17, valign=Gtk.Align.CENTER)
    symbol.set_size_request(20, -1)
    row.append(symbol)
    copy = box(True, 2)
    copy.set_valign(Gtk.Align.CENTER)
    heading = label(title, 'heading', True)
    heading.set_wrap(True)
    heading.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    heading.set_ellipsize(Pango.EllipsizeMode.NONE)
    copy.append(heading)
    if detail:
        description = label(detail, 'setting-detail', True)
        description.set_wrap(True)
        description.set_lines(2)
        copy.append(description)
    row.append(copy)
    if hint and hint != detail:
        row.set_tooltip_text(hint)
    widget.set_valign(Gtk.Align.CENTER)
    row.append(widget)
    return row


class RulesView:
    def __init__(self, window, groups=None):
        self.window = window
        self.policy = window.prefs['policy']
        self.items = self.policy['items']
        self.expanded, self.full = groups if groups is not None else (set(), set())
        self.page = box(True, 0, 'main')
        self.page.add_css_class('rules-page')
        self.page.append(page_heading(tr('Правила'), tr('Сверху вниз: первое совпадение выбирает маршрут'),
                                      action_button(tr('Наборы'), self.presets, 'layers'),
                                      action_button(tr('Добавить правило'), self.edit, 'add', 'blue')))
        mode = box(spacing=9, style='actions')
        self.enabled = switch(self.policy['enabled'], lambda v: self.set_mode('enabled', v))
        mode.append(self.enabled)
        mode.append(label(tr('По правилам'), 'heading'))
        mode.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        mode.append(label(tr('Общий маршрут'), 'muted'))
        self.default = dropdown(map(tr, routes.TARGETS.values()), list(routes.TARGETS).index(self.policy['default']),
                                lambda i: self.set_mode('default', list(routes.TARGETS)[i]))
        mode.append(self.default)
        mode.append(label('', expand=True))
        mode.append(action_button(tr('Проверить маршрут'), self.preview, 'search'))
        self.page.append(mode)
        self.search = Gtk.SearchEntry(placeholder_text=tr('Найти приложение, домен или маршрут'), hexpand=True)
        self.search.add_css_class('rule-search')
        self.search.connect('search-changed', lambda *_: self.render())
        self.page.append(self.search)
        self.form = Gtk.Revealer()
        self.page.append(self.form)
        columns = box(spacing=8, style='columns')
        self.columns = {}
        for key, text, width in [('ordinal', '№', 40), ('subject', tr('Приложение или сайт'), 0),
                                 ('route', tr('Маршрут'), 148),
                                 ('enabled', '', 44), ('menu', '', 26)]:
            field = label(text, 'caption', True)
            if width:
                field.set_hexpand(False)
                field.set_size_request(width, -1)
                group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
                group.add_widget(field)
                self.columns[key] = group
            columns.append(field)
        self.page.append(columns)
        self.listing = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.content = box(True, 0)
        self.listing.set_child(self.content)
        self.page.append(self.listing)
        self.render()

    def set_mode(self, key, value):
        if self.policy[key] == value:
            return
        self.policy[key] = value
        self.window.persist()
        self.render()

    def save(self):
        self.form.set_reveal_child(False)
        w = self.window
        active = (w.active_prefs or {}).get('policy', {}) if w.session else {}
        if w.session and w.session.router and active.get('enabled') and self.policy['enabled']:
            draft = self.items.copy()
            self.items[:] = copy.deepcopy(active['items'])
            if draft != self.items:
                w.apply_items(draft)
                return
        else:
            w.persist()
        self.render()

    def panel(self, *rows, form=None):
        form = self.form if form is None else form
        body = box(True, 7, 'editor')
        for r in rows:
            body.append(r)
        form.set_child(body)
        form.set_reveal_child(True)

    def cancel(self, form=None):
        form = self.form if form is None else form
        return button(tr('Закрыть'), lambda: form.set_reveal_child(False), 'window-close-symbolic')

    def edit(self, index=None, items=None, form=None, new_group=False):
        nested = items is not None
        items = items if nested else self.items
        r = items[index] if index is not None else dict(kind='suffix' if nested else 'process', value='', target='vpn', on=True)
        if new_group:
            r['kind'] = 'group'
        grouped = r['kind'] == 'group'
        owner = next((child for rule in self.items for child in rule.get('items', [])
                      if nested and child.get('items') is items), None)
        kinds = ('group',) if grouped else routes.DESTINATIONS if nested else ('process', 'any')
        kinds_labels = {**routes.KINDS, 'any': routes.ANY_APP, 'group': 'Группа'}
        kind = dropdown([tr(kinds_labels[k]) for k in kinds], kinds.index(r['kind']))
        targets = {**routes.TARGETS, 'mixed': routes.MIXED}
        normal = list(routes.TARGETS)
        target = dropdown([tr(targets[k]) for k in (normal if nested else targets)],
                          list(targets).index(r['target']))
        icons = ['folder-symbolic', 'vz-globe-symbolic', 'vz-shield-symbolic', 'vz-screen-symbolic', 'vz-layers-symbolic']
        if grouped:
            icon = dropdown([tr('Группа'), tr('Сайты'), tr('Защита'), tr('Приложение'), tr('Наборы')],
                            icons.index(r['icon']) if r.get('icon') in icons else 0)
        endpoints = {None: tr('Текущий сервер')}
        for sub in self.window.subs:
            endpoints.update((n['id'], n['name']) for n in sub['nodes'])
        if r.get('server') and r['server'] not in endpoints:
            endpoints[r['server']] = tr('Сервер недоступен')
        ids = list(endpoints)
        server = dropdown(endpoints.values(), ids.index(r.get('server')))
        server.set_enable_search(True)
        pick_server = line(tr('VPN-сервер для правила'), None, server, 'vz-servers-symbolic')
        alias = Gtk.Entry(text='; '.join(r.get('aliases', [])), placeholder_text=tr('Имя или путь; второе имя'), hexpand=True)
        aliases_row = line(tr('Псевдонимы процесса'), None, alias, 'vz-screen-symbolic')
        def update_server(*_):
            pick_server.set_visible(not owner and len(endpoints) > 1 and kinds[kind.get_selected()] != 'any' and target.get_selected() == 0)
            aliases_row.set_visible(kinds[kind.get_selected()] == 'process')
        kind.connect('notify::selected', update_server)
        target.connect('notify::selected', update_server)
        update_server()
        entry = Gtk.Entry(text=r.get('value', ''), hexpand=True, placeholder_text=tr('Домен или IP' if nested else 'Имя или путь приложения'))
        if grouped:
            entry.set_placeholder_text(tr('Название группы'))
        if owner:
            target.set_visible(False)
        warning = label('', 'warning', True)
        def commit(*_):
            scope = kinds[kind.get_selected()]
            try:
                if grouped:
                    rule = routes.named_group(entry.get_text(), normal[target.get_selected()], ids[server.get_selected()],
                                              icons[icon.get_selected()])
                    rule.update(items=r.get('items', []), on=r['on'])
                elif scope == 'any':
                    rule = routes.any_application(r.get('items', []), r['on'])
                else:
                    rule = routes.item(scope, entry.get_text(), list(targets)[target.get_selected()], r['on'])
                if scope == 'process':
                    names = {routes.item('process', name, 'vpn')['value'] for name in alias.get_text().split(';') if name.strip()}
                    names.discard(rule['value'])
                    if names:
                        rule['aliases'] = sorted(names)
            except ValueError as exc:
                warning.set_text(str(exc))
                return
            if scope != 'any' and any(j != index and (v['kind'], v.get('value')) == (scope, rule['value'])
                   for j, v in enumerate(items)):
                warning.set_text(tr('Такое условие уже есть'))
                return
            # Keep dormant conditions when switching to a whole-application route.
            if scope == 'process' and 'items' in r:
                rule.update(default=r.get('default', 'direct'), items=r['items'])
                if r.get('default_server'):
                    rule['default_server'] = r['default_server']
            if scope == 'process' and rule['target'] == 'mixed' and 'items' not in r and index is not None:
                rule['default'] = r['target']
                rule.pop('default_server', None)
                if r.get('server'):
                    rule['default_server'] = r['server']
            if owner:
                rule['target'] = owner['target']
            elif rule['target'] == 'vpn' and (ident := ids[server.get_selected()]):
                rule['server'] = ident
            if rule['target'] == 'mixed' or grouped:
                self.expanded.add(id(rule['items']))
            if index is None:
                if nested:
                    items.append(rule)
                    if len(items) > 3:
                        self.full.add(id(items))
                else:
                    items.insert(0, rule)
            else:
                items[index] = rule
            self.save()
        entry.connect('activate', commit)
        first, second = box(), box()
        for widget in (icon if grouped else kind, entry, target, self.cancel(form)):
            first.append(widget)
        if not nested:
            process = process_picker()
            scope_hint = label(tr('Условия добавляются внутри строки правила.'), 'muted', True)

            def copy_process(w, _):
                if w.get_selected():
                    entry.set_text(w.get_selected_item().get_string())
                    kind.set_selected(0)

            def update_scope(*_):
                specific = kind.get_selected() == 0
                for w in (entry, target, process):
                    w.set_visible(specific)
                scope_hint.set_visible(not specific)

            process.connect('notify::selected', copy_process)
            second.append(clickable(process))
            first.insert_child_after(scope_hint, kind)
            kind.connect('notify::selected', update_scope)
            update_scope()
        for widget in (warning, button(tr('Сохранить'), commit, style='blue')):
            second.append(widget)
        self.panel(first, pick_server, aliases_row, second, form=form)
        (entry if entry.get_visible() else kind).grab_focus()

    def presets(self):
        w = self.window
        self.form.set_reveal_child(False)
        dialog = Gtk.Window(title=tr('Наборы'), transient_for=w, modal=True, default_width=620,
                            destroy_with_parent=True, resizable=False)
        form = box(True, 10, 'manual-form')
        dialog.set_child(form)
        services = [*routes.BROWSER_PRESETS, *routes.PRESETS, routes.CODEX_EDITOR]
        descriptions = {
            routes.GEMINI_PRESET: tr('Gemini и AI Studio. Без общего правила для входа в Google и Поиска.'),
            routes.GEMINI_EXTENDED: tr('Gemini, вход в Google и API. Общие адреса затрагивают и Поиск.'),
            routes.GOOGLE_PRESET: tr('Поиск, Gmail, Диск, Карты и общие API. Для видео добавь YouTube отдельно.'),
            'YouTube': tr('Видео, музыка, встраивание и API YouTube. Некоторые адреса общие с Google.'),
        }
        def field(text, widget):
            line = box(spacing=10)
            title = label(text, 'setting-detail')
            title.set_size_request(142, -1)
            title.set_xalign(0)
            widget.set_hexpand(True)
            line.append(title)
            line.append(widget)
            form.append(line)
            return widget
        service = field(tr('Набор'), dropdown([tr(s) for s in services]))
        intro = label('', 'setting-detail')
        intro.set_wrap(True)
        intro.set_xalign(0)
        intro.set_max_width_chars(66)
        form.append(intro)
        apps = {'chrome': 'Google Chrome', 'brave': 'Brave', 'firefox': 'Firefox', 'chromium': 'Chromium',
                'msedge': 'Microsoft Edge', 'opera': 'Opera', 'vivaldi-bin': 'Vivaldi', 'yandex-browser': 'Yandex Browser'}
        for rule in self.items:
            if rule['kind'] == 'process':
                apps.setdefault(rule['value'], rule['value'])
        for exe, title in apps.items():
            index = routes.preset_parent(self.items, exe)
            if index is not None and index < len(self.items):
                apps[exe] = f"№{index+1} · {title}"
        apps[None] = tr(routes.ANY_APP)
        apps[''] = tr('Другое приложение…')
        browser = field(tr('Приложение'), dropdown([name[:44] for name in apps.values()]))
        browser.set_enable_search(True)
        custom = field(tr('Имя процесса'), Gtk.Entry(placeholder_text=tr('Имя или путь приложения')))
        group = field(tr('Группа'), dropdown([]))
        name = field(tr('Название группы'), Gtk.Entry(max_length=60))
        action = field(tr('Маршрут'), dropdown(map(tr, routes.TARGETS.values())))
        servers = {None: tr('Текущий сервер')}
        for sub in w.subs:
            servers.update((n['id'], n['name']) for n in sub['nodes'])
        ids = list(servers)
        server = field(tr('VPN-сервер'), dropdown([title[:44] for title in servers.values()]))
        server.set_enable_search(True)
        summary = label('', 'heading', True)
        form.append(summary)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=180)
        scroll.add_css_class('preset-preview')
        form.append(scroll)
        notice = label('', 'setting-detail')
        notice.set_wrap(True)
        notice.set_max_width_chars(68)
        notice.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        notice.set_lines(3)
        notice.set_ellipsize(Pango.EllipsizeMode.END)
        notice.set_xalign(0)
        form.append(notice)
        footer = box()
        footer.set_halign(Gtk.Align.END)
        footer.append(button(tr('Отмена'), dialog.destroy))
        submit = button(tr('Добавить'), lambda: update(commit=True), style='blue')
        footer.append(submit)
        form.append(footer)
        groups = []
        tun = w.state['mode'] == 'tun'
        filters = {host: kind for host, _, kind in routes.active_filters(self.policy.get('protection', {}))} if tun else {}

        def filtered(process, host):
            if not tun:
                return False
            if w.manual.preview(process or '', host):
                return True
            suffix = host
            while suffix:
                if filters.get(suffix) == 'domain' or suffix == host and suffix in filters:
                    return True
                suffix = suffix.partition('.')[2]
            return False

        def show_rows(rows, process):
            listing = box(True, 0)
            added = sum(row['add'] for row in rows)
            summary.set_text(tr('Будет добавлено: {} · Пропущено: {}', added, len(rows) - added))
            detailed = [(r, filtered(process, r['value'])) for r in rows]
            for row, blocked in sorted(detailed, key=lambda pair: (not pair[1], not pair[0]['note'], pair[0]['add'])):
                line = box(spacing=8, style='preset-row')
                line.append(Gtk.Image(icon_name='list-add-symbolic' if row['add'] else 'list-remove-symbolic', pixel_size=14))
                host = row['value']
                text = ('*.' if row['kind'] == 'suffix' else '') + host
                address = label(text, 'heading', True)
                address.set_tooltip_text(text + ' · ' + tr(routes.KINDS[row['kind']]))
                caption = box(True, 2)
                caption.set_valign(Gtk.Align.CENTER)
                caption.append(address)
                line.append(caption)
                note = row['note']
                if row['server']:
                    note += ' · ' + servers.get(row['server'], tr('Сервер недоступен'))
                if blocked:
                    note = ' · '.join(filter(None, (tr('Блокировка фильтром'), note)))
                if note:
                    info = label(note, 'warning' if blocked or not row['add'] else 'muted', True)
                    info.set_wrap(True)
                    info.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                    info.set_lines(2)
                    info.set_tooltip_text(note)
                    caption.append(info)
                listing.append(line)
            scroll.set_child(listing)
            scroll.get_vadjustment().set_value(0)

        def application():
            value = list(apps)[browser.get_selected()]
            return custom.get_text().strip() if value == '' else value

        def update(*_, commit=False):
            if group.get_selected() >= len(groups):
                return
            preset = services[service.get_selected()]
            scoped = preset in routes.BROWSER_PRESETS
            process = application()
            dest = groups[group.get_selected()]
            target = list(routes.TARGETS)[action.get_selected()]
            ident = ids[server.get_selected()] if scoped and target == 'vpn' else None
            intro.set_text(descriptions.get(preset, tr('Новые условия добавятся в конец. Существующие не изменятся.')))
            browser.get_parent().set_visible(scoped)
            custom.get_parent().set_visible(scoped and list(apps)[browser.get_selected()] == '')
            group.get_parent().set_visible(scoped and len(groups) > 1)
            name.get_parent().set_visible(scoped and dest is None)
            action.set_sensitive(not scoped or dest is None)
            server.get_parent().set_visible(scoped and target == 'vpn' and tun)
            server.set_sensitive(dest is None)
            submit.set_sensitive(False)
            summary.set_visible(False)
            scroll.set_visible(False)
            notice.set_text('')
            notice.set_tooltip_text(None)
            notice.remove_css_class('warning')
            active = (w.active_prefs or {}).get('policy', {}) if w.session else {}
            live = bool(w.session and w.session.router and active.get('enabled') and self.policy['enabled'])
            submit.set_label(tr('Сохранить и применить') if live else tr('Добавить'))
            try:
                if w.busy or w.manual.pending:
                    raise ValueError(tr('Дождись завершения текущей операции.'))
                if live and (active['items'] != self.items or bool(active.get('strict')) != bool(self.policy.get('strict'))):
                    raise ValueError(tr('Список правил изменился после подключения.'))
                if not scoped:
                    submit.set_sensitive(True)
                    if commit:
                        self.add_standard_preset(preset, target)
                        dialog.destroy()
                    return
                if dest is not None:
                    parent = self.items[routes.preset_parent(self.items, process)]
                    if parent['items'][dest].get('server') not in ids:
                        raise ValueError(tr('Сервер недоступен'))
                if not tun and ident:
                    raise ValueError(tr('Правила с отдельным сервером работают только в TUN.'))
                policy = self.policy if tun else dict(self.policy, strict=False)
                draft, index, pos, rows = routes.preset_draft(policy, preset, process, target, ident, name.get_text(), dest)
                if not commit:
                    show_rows(rows, process)
                    summary.set_visible(True)
                    scroll.set_visible(True)
                if pos is None:
                    notice.set_text(tr('Нет новых условий. Существующие маршруты не изменены.'))
                    return
                if ident and len({t for _, t in tunnel.conditions(draft) if t.startswith('server-')}) > 4:
                    raise ValueError(tr('Одновременно в правилах можно использовать до четырёх отдельных серверов.'))
                parent = draft[index]
                if process is None:
                    detail = tr('Общие условия проверяются после правил выше по списку.')
                else:
                    fallback = parent['default']
                    if policy.get('strict') and fallback == 'direct':
                        fallback = 'vpn'
                    title = tr(routes.TARGETS[fallback])
                    if fallback == 'vpn' and parent.get('default_server'):
                        title = servers.get(parent['default_server'], tr('Сервер недоступен'))
                    scope = '; '.join((parent['value'], *parent.get('aliases', [])))
                    detail = scope + ' · ' + tr('Остальной трафик приложения: {}', title)
                if not self.policy['enabled']:
                    detail += '\n' + tr('Правила выключены. Набор будет сохранён.')
                elif w.session and not live:
                    detail += '\n' + tr('Сетевые изменения применятся при переподключении.')
                notice.set_text(detail)
                notice.set_tooltip_text(detail)
                submit.set_sensitive(True)
                if commit:
                    self.items[:] = draft
                    self.expanded.update((id(parent['items']), id(parent['items'][pos]['items'])))
                    self.full.add(id(parent['items']))
                    self.search.set_text('')
                    self.save()
                    dialog.destroy()
            except ValueError as exc:
                notice.add_css_class('warning')
                notice.set_text(str(exc))

        def select_group(*_):
            if group.get_selected() >= len(groups):
                return
            dest = groups[group.get_selected()]
            if dest is not None:
                parent = self.items[routes.preset_parent(self.items, application())]
                selected = parent['items'][dest]
                action.set_selected(list(routes.TARGETS).index(selected['target']))
                server.set_selected(ids.index(selected['server']) if selected.get('server') in ids and selected.get('server') else 0)
            update()

        def refresh_groups(*_):
            groups.clear()
            choices = {None: tr('Новая группа…')}
            index = routes.preset_parent(self.items, application())
            if index is not None and index < len(self.items):
                for i, child in enumerate(self.items[index].get('items', [])):
                    if child['kind'] == 'group' and child['on']:
                        choices[i] = child['value'] + ' · ' + tr(routes.TARGETS[child['target']])
            group.set_model(Gtk.StringList.new(list(choices.values())))
            group.set_selected(0)
            groups.extend(choices)
            select_group()

        def select_service(*_):
            groups.clear()
            name.set_text(tr(services[service.get_selected()]))
            server.set_selected(0)
            action.set_selected(0)
            refresh_groups()

        service.connect('notify::selected', select_service)
        browser.connect('notify::selected', refresh_groups)
        custom.connect('changed', refresh_groups)
        group.connect('notify::selected', select_group)
        name.connect('changed', update)
        action.connect('notify::selected', update)
        server.connect('notify::selected', update)
        select_service()
        dialog.present()
        return dialog

    def add_standard_preset(self, name, route):
        if name == routes.CODEX_EDITOR:
            group, count = routes.add_editor_codex(self.policy, route)
            self.expanded.add(id(group['items']))
            self.full.add(id(group['items']))
        else:
            apps, domains = routes.PRESETS[name]
            result = []
            known = {(r['kind'], r['value']) for row in self.items
                     for _, r in (routes.leaves(row['items'], disabled=True) if row['kind'] == 'any' else [((), row)])}
            for kind, values in [('process', apps), ('suffix', domains)]:
                for value in values.split():
                    if (kind, value) not in known:
                        result.append(routes.item(kind, value, route))
                        known.add((kind, value))
            count = len(result)
            self.items.extend(routes.group_destinations(result))
        self.save()
        self.window.note.set_text(tr('Добавлено: {}. Существующие правила сохранены.', count))

    def preview(self):
        row = box()
        host = Gtk.Entry(placeholder_text=tr('Домен или IP'), hexpand=True)
        proc = Gtk.Entry(placeholder_text=tr('Процесс'), hexpand=True)
        answer = label(tr('Предпросмотр списка без сетевого запроса'), 'accent', True)
        def check(*_):
            name, address = proc.get_text().strip(), host.get_text()
            strict = self.window.state['mode'] == 'tun' and self.policy.get('strict')
            try:
                if self.window.state['mode'] == 'tun':
                    category = routes.blocked_by(self.policy.get('protection', {}), address)
                    if category:
                        answer.set_text(tr('Заблокировано фильтром: {}', tr(routes.FILTERS[category])))
                        return
                    match = self.window.manual.preview(name, address)
                    if match:
                        answer.set_text(tr('Заблокировано фильтром: {}', match))
                        return
                path, match = routes.lookup(self.items, address, name)
                i = path[0] if path else None
                route = match['target'] if match else self.policy['default']
            except ValueError as exc:
                answer.set_text(str(exc))
                return
            if strict and (not self.policy['enabled'] or route == 'direct'):
                answer.set_text(tr('Строгий режим TUN') + '  →  ' + tr(routes.TARGETS['vpn']))
                return
            if i is None:
                text = tr('Остальной трафик  →  ') + tr(routes.TARGETS[route])
            else:
                r = self.items[i]
                group = ' · ' + r['items'][path[1]]['value'] if len(path) == 3 else ''
                target = tr(routes.TARGETS[route])
                if match.get('server') and route == 'vpn':
                    target += ' · ' + next((n['name'] for sub in self.window.subs for n in sub['nodes']
                                           if n['id'] == match['server']), tr('Сервер недоступен'))
                text = f"№ {i + 1}   {self.rule_name(r)}{group}  →  {target}"
            answer.set_text(text if self.policy['enabled'] else tr('Правила выключены. При включении: ') + text)
        for w in (host, proc, button(tr('Проверить'), check, style='blue'), self.cancel()):
            row.append(w)
        for e in (host, proc):
            e.connect('activate', check)
        self.panel(row, answer)
        host.grab_focus()

    def move(self, i, offset, items=None):
        rules = self.items if items is None else items
        if 0 <= i < len(rules) and 0 <= i + offset < len(rules):
            rules.insert(i + offset, rules.pop(i))
            self.save()

    def drop(self, i, dest):
        if not 0 <= i < len(self.items) or i == dest:
            return False
        self.move(i, dest - i)
        return True

    def delete(self, i, items=None, form=None):
        rules = self.items if items is None else items
        row = box()
        row.append(label(tr('Удалить «{}»?', self.rule_name(rules[i])), 'heading', True))
        row.append(button(tr('Удалить'), lambda: (rules.pop(i), self.save()), style='danger'))
        row.append(self.cancel(form))
        self.panel(row, form=form)

    def transfer(self, source, index, root, form):
        options = [(None, tr('Без группы'))] + [(g, g['value'] + ' · ' + tr(routes.TARGETS[g['target']]))
                                               for g in root if g['kind'] == 'group']
        options = [(g, name) for g, name in options if (g['items'] if g else root) is not source]
        pick = dropdown([name for _, name in options])
        pick.set_hexpand(True)
        warning = label('', 'warning', True)
        def move():
            group = options[pick.get_selected()][0]
            dest = group['items'] if group else root
            rule = source[index]
            if any((r['kind'], r['value']) == (rule['kind'], rule['value']) for r in dest):
                warning.set_text(tr('Такое условие уже есть'))
                return
            old = next((g for g in root if g.get('items') is source), rule)
            target = group or old
            rule['target'] = target['target']
            rule.pop('server', None)
            if not group and target.get('server'):
                rule['server'] = target['server']
            dest.append(source.pop(index))
            self.expanded.add(id(dest))
            self.full.add(id(dest))
            self.save()
        row = box()
        for control in (pick, button(tr('Перенести'), move, style='blue'), self.cancel(form)):
            row.append(control)
        self.panel(row, warning, form=form)

    def rule_menu(self, i, nested=None, form=None, root=None):
        popover = Gtk.Popover()
        items = box(True, 2)
        size = len(self.items if nested is None else nested)
        for title, action, enabled in [(tr('Изменить'), lambda: self.edit(i, nested, form), True),
                                       (tr('Выше'), lambda: self.move(i, -1, nested), i > 0),
                                       (tr('Ниже'), lambda: self.move(i, 1, nested), i + 1 < size),
                                       (tr('Удалить'), lambda: self.delete(i, nested, form), True)]:
            b = button(title, lambda f=action: (popover.popdown(), f()), style='mini')
            b.set_sensitive(enabled)
            items.append(b)
        if root is not None and nested[i]['kind'] != 'group' and any(r['kind'] == 'group' for r in root):
            items.append(button(tr('Перенести…'), lambda: (popover.popdown(), self.transfer(nested, i, root, form)), style='mini'))
        popover.set_child(items)
        menu = Gtk.MenuButton(icon_name='view-more-symbolic', popover=popover, valign=Gtk.Align.CENTER)
        menu.set_tooltip_text(tr('Действия с правилом'))
        return clickable(menu)

    def mixed_panel(self, rule, query, path, root=None):
        children = rule['items']
        key = id(children)
        if root is None:
            root = children
        matches = [i for i, item in enumerate(children) if query and
                   (query in item['value'].casefold() or any(query in sub['value'].casefold() for sub in item.get('items', [])))]
        reveal = Gtk.Revealer(reveal_child=key in self.expanded or bool(matches))
        block = box(True, 0, 'rule-children')
        reveal.set_child(block)
        form = Gtk.Revealer()
        limit = len(children) if key in self.full else 3
        header = box(spacing=8, style='rule-group-header')
        header.append(label(tr('Условия для {}', self.rule_name(rule)), 'rule-group-title', True))
        if len(children) > 3 and key not in self.full and not matches:
            header.append(label(tr('Первые {} из {}', min(limit, len(children)), len(children)), 'muted'))
        block.append(header)
        block.append(form)
        for i in matches or range(min(limit, len(children))):
            child = children[i]
            row = box(spacing=8, style='rule-child')
            self.rule_rows[(*path, i)] = row
            grip = label('⠿  ' + str(i + 1), 'number')
            grip.set_cursor_from_name('grab')
            drag = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
            drag.connect('prepare', lambda *_, n=i: Gdk.ContentProvider.new_for_value(f'{key}:{n}'))
            grip.add_controller(drag)
            drop = Gtk.DropTarget.new(str, Gdk.DragAction.MOVE)
            def reorder(widget, data, x, y, n=i):
                parent, _, src = data.partition(':')
                if parent != str(key) or not src.isdecimal() or not 0 <= int(src) < len(children):
                    return False
                self.move(int(src), n - int(src), children)
                return True
            drop.connect('drop', reorder)
            row.add_controller(drop)
            row.append(grip)
            nested = None
            if child['kind'] == 'group':
                nested = self.mixed_panel(child, query, (*path, i), root)
                face = box(spacing=8)
                arrow = Gtk.Image(icon_name='pan-down-symbolic' if nested.get_reveal_child() else 'pan-end-symbolic')
                face.append(arrow)
                face.append(Gtk.Image(icon_name=child['icon'], pixel_size=17))
                face.append(label(child['value'], 'heading', True))
                face.append(label(str(len(child['items'])), 'rule-count'))
                def toggle(view=nested, indicator=arrow, group=child):
                    opened = not view.get_reveal_child()
                    view.set_reveal_child(opened)
                    (self.expanded.add if opened else self.expanded.discard)(id(group['items']))
                    indicator.set_from_icon_name('pan-down-symbolic' if opened else 'pan-end-symbolic')
                choose = button('', toggle, style='choose')
                choose.set_child(face)
                choose.set_hexpand(True)
                row.append(choose)
            else:
                row.append(rule_icon(child))
                row.append(label(child['value'], 'heading', True))
                row.append(label(tr(routes.KINDS[child['kind']]), 'muted'))
            if rule['kind'] != 'group':
                row.append(self.route_badge(child['target'], lambda n=i: self.edit(n, children, form), child.get('server')))
            row.append(switch(child['on'], lambda v, r=child: (r.update(on=v), self.save())))
            row.append(self.rule_menu(i, children, form, root))
            block.append(row)
            if nested is not None:
                block.append(nested)
        if len(children) > 3 and not matches:
            def show_more():
                (self.full.discard if key in self.full else self.full.add)(key)
                self.render()
            more = button(tr('Показать первые три') if key in self.full else tr('Ещё {}', len(children) - 3),
                          show_more, style='mini')
            more.add_css_class('rule-more')
            more.set_halign(Gtk.Align.START)
            block.append(more)
        toolbar = box(spacing=8, style='rule-fallback')
        if rule['kind'] == 'group':
            toolbar.append(label(tr('Маршрут группы'), 'muted', True))
        elif rule['kind'] == 'any':
            toolbar.append(label(tr('Если не совпало — дальше по списку'), 'muted', True))
        else:
            toolbar.append(label(tr('Остальное в приложении'), 'rule-group-title', True))

            def fallback(i):
                rule['default'] = list(routes.TARGETS)[i]
                rule.pop('default_server', None)
                self.save()

            toolbar.append(dropdown(map(tr, routes.TARGETS.values()), list(routes.TARGETS).index(rule['default']), fallback))
            if rule['default'] == 'vpn':
                nodes = {None: tr('Текущий сервер')}
                for sub in self.window.subs:
                    nodes.update((n['id'], n['name'][:20]) for n in sub['nodes'])
                pinned = rule.get('default_server')
                if pinned not in nodes:
                    nodes[pinned] = tr('Сервер недоступен')
                if len(nodes) > 1:
                    def pin(i):
                        rule.pop('default_server', None)
                        if i:
                            rule['default_server'] = list(nodes)[i]
                        self.save()
                    toolbar.append(dropdown(nodes.values(), list(nodes).index(pinned), pin))
        if rule['kind'] != 'group':
            toolbar.append(button(tr('＋ Группа'), lambda: self.edit(items=children, form=form, new_group=True), style='mini'))
        toolbar.append(button(tr('＋ Условие'), lambda: self.edit(items=children, form=form), style='mini'))
        block.append(toolbar)
        return reveal

    @staticmethod
    def rule_name(rule):
        return tr(routes.ANY_APP) if rule['kind'] == 'any' else rule['value']

    @staticmethod
    def condition_count(n):
        if i18n.language == 'ru' and 11 <= n % 100 <= 14:
            return tr('{} условий', n)
        if n == 1 or i18n.language == 'ru' and n % 10 == 1:
            return tr('{} условие', n)
        if i18n.language == 'ru' and n % 10 in (2, 3, 4):
            return tr('{} условия', n)
        return tr('{} условий', n)

    def route_badge(self, target, action=None, server=None):
        if target == 'vpn' and server:
            title = next((n['name'] for sub in self.window.subs for n in sub['nodes'] if n['id'] == server),
                         tr('Сервер недоступен'))
        else:
            title = tr(routes.MIXED if target == 'mixed' else routes.TARGETS[target])
        icons = {'vpn': 'shield', 'mixed': 'rules', 'direct': 'direct'}
        if action and target in icons:
            w = action_button(title, action, icons[target])
        else:
            w = button(title, action) if action else label(title)
        w.add_css_class('route-badge')
        w.add_css_class('route-' + target)
        w.set_halign(Gtk.Align.START)
        if action:
            face = w.get_child()
            name = face.get_last_child() if isinstance(face, Gtk.Box) else face
            name.set_max_width_chars(17)
            name.set_ellipsize(Pango.EllipsizeMode.END)
            w.set_tooltip_text(title)
        return w

    def reveal_rule(self, index, path=()):
        self.window.stack.set_visible_child_name('rules')
        self.search.set_text('')
        active = (self.window.active_prefs or {}).get('policy', {}).get('items', [])
        if index >= len(active) or index >= len(self.items) or self.items[index] != active[index]:
            self.window.note.set_text(tr('Список правил изменился после подключения.'))
            return
        if self.items[index]['target'] == 'mixed':
            rule = self.items[index]
            self.expanded.add(id(rule['items']))
            for i in path:
                self.full.add(id(rule['items']))
                self.expanded.add(id(rule['items']))
                rule = rule['items'][i]
        self.render()
        def locate(*_):
            row = self.rule_rows.get((index, *path) if path else index)
            if row and row.get_mapped():
                self.listing.get_vadjustment().set_value(row.compute_bounds(self.content)[1].get_y())
                row.add_css_class('search-match')
                GLib.timeout_add(1800, lambda: row.remove_css_class('search-match'))
            return False
        self.listing.add_tick_callback(locate)

    def render(self):
        keys = {id(r['items']) for r in self.items if r['target'] == 'mixed'}
        keys.update(id(g['items']) for r in self.items for g in r.get('items', []) if g['kind'] == 'group')
        self.expanded.intersection_update(keys)
        self.full.intersection_update(keys)
        content = self.content
        self.rule_rows = {}
        seen = set()
        query = self.search.get_text().strip().casefold()
        while (child := content.get_first_child()) is not None:
            content.remove(child)
        for i, r in enumerate(self.items):
            key = r['kind'], r.get('value', '')
            duplicate = r['on'] and key in seen and r['kind'] != 'any'
            if r['on'] and r['target'] != 'mixed':
                seen.add(key)
            name = self.rule_name(r)
            if query not in ' '.join((name, key[1], tr(routes.TARGETS.get(r['target'], 'Смешанный')), *r.get('aliases', []),
                                      *(item.get('value', '') for item in r.get('items', [])),
                                      *(sub['value'] for child in r.get('items', []) for sub in child.get('items', [])))).casefold():
                continue
            row = box(spacing=8, style='rule')
            self.rule_rows[i] = row
            grip = label('⠿  ' + str(i + 1).zfill(2), 'number')
            grip.set_size_request(40, -1)
            self.columns['ordinal'].add_widget(grip)
            grip.set_cursor_from_name('grab')
            grip.set_tooltip_text(tr('Перетащи, чтобы изменить приоритет'))
            drag = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
            drag.connect('prepare', lambda *_, n=i: Gdk.ContentProvider.new_for_value(n))
            grip.add_controller(drag)
            drop = Gtk.DropTarget.new(int, Gdk.DragAction.MOVE)
            drop.connect('drop', lambda w, src, x, y, n=i: self.drop(src, n))
            row.add_controller(drop)
            row.append(grip)
            reveal = self.mixed_panel(r, query, (i,)) if r['target'] == 'mixed' else None
            arrow = Gtk.Image()
            arrow.set_pixel_size(14)
            arrow.set_size_request(14, -1)
            def toggle_group(view=reveal, a=arrow, parent=row, rule=r, n=i):
                if view is None:
                    self.edit(n)
                    return
                visible = not view.get_reveal_child()
                view.set_reveal_child(visible)
                (self.expanded.add if visible else self.expanded.discard)(id(rule['items']))
                a.set_from_icon_name('pan-down-symbolic' if visible else 'pan-end-symbolic')
                (parent.add_css_class if visible else parent.remove_css_class)('rule-open')
            choose = button('', toggle_group, style='choose')
            choose.set_hexpand(True)
            fields = box(spacing=10)
            if reveal is not None:
                arrow.set_from_icon_name('pan-down-symbolic' if reveal.get_reveal_child() else 'pan-end-symbolic')
                if reveal.get_reveal_child():
                    row.add_css_class('rule-open')
            fields.append(arrow)
            fields.append(rule_icon(r))
            subject = label(name, 'heading')
            subject.set_ellipsize(Pango.EllipsizeMode.END)
            subject.set_max_width_chars(34)
            fields.append(subject)
            summary = self.condition_count(sum(1 for _ in routes.leaves(r['items'], disabled=True))) if reveal is not None else tr('Целиком')
            count = label(summary, 'rule-count' if reveal is not None else 'muted')
            count.set_valign(Gtk.Align.CENTER)
            fields.append(count)
            fields.append(label('', expand=True))
            if duplicate:
                conflict = Gtk.Image.new_from_icon_name('dialog-warning-symbolic')
                conflict.set_tooltip_text(tr('Такое условие уже есть выше. Побеждает первое совпадение.'))
                fields.append(conflict)
            choose.set_child(fields)
            choose.set_tooltip_text(name + ' · ' + summary)
            row.append(choose)
            target = box(style='rule-target')
            self.columns['route'].add_widget(target)
            target.append(self.route_badge(r['target'], lambda n=i: self.edit(n), r.get('server')))
            row.append(target)
            enabled = switch(r['on'], lambda v, rule=r: (rule.update(on=v), self.save()))
            menu = self.rule_menu(i)
            self.columns['enabled'].add_widget(enabled)
            self.columns['menu'].add_widget(menu)
            row.append(enabled)
            row.append(menu)
            content.append(row)
            if reveal is not None:
                content.append(reveal)
        if content.get_first_child() is None:
            content.append(label(tr('Правила не найдены') if query else tr('Здесь пока нет правил'), 'muted'))


def settings_columns(parent):
    columns = box(spacing=16, style='settings-columns')
    columns.set_homogeneous(True)
    parent.append(columns)
    left, right = box(True, 14), box(True, 14)
    columns.append(left)
    columns.append(right)
    return left, right


def settings_group(parent, title, icon, action=None):
    rows = box(True, 0, 'settings-group')
    header = box(style='section')
    header.append(Gtk.Image(icon_name=f'vz-{icon}-symbolic', pixel_size=19))
    header.append(label(title, 'caption', True))
    if action:
        header.append(action)
    rows.append(header)
    parent.append(rows)
    return rows


def protection_panel(window):
    policy = window.prefs['policy']
    settings = policy.get('protection', {})
    library = routes.configured_filters(settings)
    exceptions = set(settings.get('except', []))
    panel = box(True, 12)
    nav = box(spacing=4, style='filters')
    panel.append(nav)
    overview = box(True, 12)
    book = box(True, 12)
    imports = box(True, 12)
    personal = window.manual.panel()
    for child in (overview, personal, book, imports):
        panel.append(child)
    head = box(style='settings-strip')
    head.append(Gtk.Image(icon_name='vz-shield-symbolic', pixel_size=20))
    head.append(label(tr('Реклама и трекеры'), 'caption'))
    status = label('', 'setting-detail', True)
    head.append(status)

    def summary():
        count = sum(1 for _ in routes.active_filters(settings))
        status.set_text(tr('TUN · включено {} из {}', count, len(library))
                        if settings.get('enabled') else tr('Выключено · только для TUN'))

    def change(key, value):
        settings[key] = value
        policy['protection'] = settings
        summary()
        window.persist()

    master = switch(settings.get('enabled', False), lambda value: change('enabled', value))
    master.set_tooltip_text(tr('Реклама и трекеры'))
    head.append(master)
    overview.append(head)
    left, window.filter_log_slot = settings_columns(overview)
    categories = settings_group(left, tr('Категории'), 'layers')
    body = settings_group(book, tr('Библиотека фильтров'), 'search')
    body.set_vexpand(True)
    descriptions = {'ads': ('layers', 'DoubleClick, AdFox, Taboola'),
                    'analytics': ('pulse', 'Google Analytics, Яндекс Метрика, Hotjar'),
                    'video': ('screen', tr('Отдельные домены, не вставки в сам ролик')),
                    'telemetry': ('servers', tr('Отчёты о сбоях и диагностике')),
                    'custom': ('layers', tr('Имена из подключённых списков.')),
                    'malware': ('shield', tr('Домены из источников, помеченных тобой как списки угроз.'))}
    for key, title in routes.FILTERS.items():
        icon, detail = descriptions[key]
        control = switch(routes.filter_enabled(settings, key), lambda v, k=key: change(k, v))
        control.set_tooltip_text(tr(title))
        categories.append(line(tr(title), detail, control, f'vz-{icon}-symbolic', detail))

    toolbar = box(spacing=6)
    search = Gtk.SearchEntry(hexpand=True, placeholder_text=tr('Поиск по библиотеке доменов'))
    search.add_css_class('library-search')
    body.append(search)
    only_exceptions = Gtk.ToggleButton(label=tr('Исключения'))
    pages = label('', 'muted')
    toolbar.append(pages)
    back = button(tr('Назад'), lambda: show(page - 1), 'go-previous-symbolic')
    forward = button(tr('Далее'), lambda: show(page + 1), 'go-next-symbolic')
    toolbar.append(back)
    toolbar.append(forward)
    results = box(True, 0)
    results.set_vexpand(True)
    body.append(results)
    body.append(toolbar)
    page = 0

    def toggle(host):
        exceptions.symmetric_difference_update([host])
        change('except', sorted(exceptions))
        show(page)

    def show(index=0):
        nonlocal page
        query = search.get_text().strip().lower()
        matches = [host for host, (_, kind) in library.items()
                   if (not only_exceptions.get_active() or host in exceptions)
                   and (query in host or (kind == 'domain' and query.endswith('.' + host)))]
        last = max(0, (len(matches) - 1) // 5)
        page = min(max(0, index), last)
        pages.set_text(f'{page + 1} / {last + 1}' if matches else '0 / 0')
        back.set_sensitive(page > 0)
        forward.set_sensitive(page < last)
        while (child := results.get_first_child()) is not None:
            results.remove(child)
        if not matches:
            results.append(label(tr('Нет совпадений'), 'muted'))
        for host in matches[page * 5:page * 5 + 5]:
            category, kind = library[host]
            row = box(style='filter-entry')
            name = label(host, 'heading', True)
            name.set_tooltip_text(host + ' · ' + tr(routes.FILTERS[category]) + ' · ' +
                                  (tr('Домен и поддомены') if kind == 'domain' else tr('Точный домен')))
            row.append(name)
            action = tr('Вернуть') if host in exceptions else tr('Исключить')
            row.append(button(action, lambda h=host: toggle(h), style='mini'))
            results.append(row)

    summary()
    show()
    search.connect('search-changed', lambda *_: show())
    only_exceptions.connect('toggled', lambda *_: show())
    sources = settings_group(imports, tr('Пользовательские списки'), 'layers',
                             button(tr('Импортировать'), lambda: import_source()))
    files = box(True, 0)
    feed = Gtk.Entry(placeholder_text='https://example.org/hosts.txt', hexpand=True)
    feed_actions = box(spacing=6)
    feed_actions.append(feed)
    feed_actions.append(button(tr('Добавить'), lambda: refresh_source(feed.get_text().strip())))
    sources.append(feed_actions)
    sources.append(files)

    def replace(name, domains=None, remote=False):
        lists = dict(settings.get('sources', {}))
        if domains is None:
            lists.pop(name, None)
            settings['remote_sources'] = [key for key in settings.get('remote_sources', []) if key != name]
            settings['malware_sources'] = [key for key in settings.get('malware_sources', []) if key != name]
        elif name not in lists and len(lists) >= 8:
            window.note.set_text(tr('Допускается до 8 пользовательских списков.'))
            return
        else:
            lists[name] = domains
            if remote:
                settings['remote_sources'] = sorted(set(settings.get('remote_sources', [])) | {name})
        library.clear()
        change('sources', lists)
        library.update(routes.configured_filters(settings))
        summary()
        show(page)
        list_sources()

    def mark_threat(name, value):
        selected = set(settings.get('malware_sources', []))
        (selected.add if value else selected.discard)(name)
        change('malware_sources', sorted(selected))
        library.clear()
        library.update(routes.configured_filters(settings))
        show(page)

    def refresh_source(url):
        if window.busy:
            return
        def read():
            try:
                return routes.fetch_filter(url)
            except UnicodeError as exc:
                raise profiles.Problem(tr('Список должен быть текстовым файлом UTF-8.')) from exc
            except ValueError as exc:
                raise profiles.Problem(str(exc)) from exc
        window.job(tr('Обновление списка…'), read, lambda domains: replace(url, domains, remote=True))

    def list_sources():
        while (child := files.get_first_child()) is not None:
            files.remove(child)
        for name, domains in settings.get('sources', {}).items():
            actions = box(spacing=6)
            remote = name in settings.get('remote_sources', [])
            if remote:
                actions.append(button(tr('Обновить список'), lambda n=name: refresh_source(n), 'view-refresh-symbolic', 'mini'))
            threat = switch(name in settings.get('malware_sources', []), lambda v, n=name: mark_threat(n, v))
            threat.set_tooltip_text(tr('Список опасных доменов'))
            actions.append(threat)
            actions.append(button(tr('Удалить'), lambda n=name: replace(n), 'edit-delete-symbolic', 'mini'))
            title = name.split('/', 3)[2] if remote else name
            files.append(line(title, None, actions, 'text-x-generic-symbolic', tr('Доменов: {}', len(domains))))

    def import_source():
        if window.busy:
            return
        dialog = Gtk.FileDialog(title=tr('Импортировать список доменов'))

        def loaded(source, result):
            try:
                file = source.open_finish(result)
                path = file.get_path()
            except GLib.Error:
                return
            if not path or window.exiting or window.busy:
                return

            def read():
                try:
                    return routes.import_filter(path)
                except UnicodeError as exc:
                    raise profiles.Problem(tr('Список должен быть текстовым файлом UTF-8.')) from exc
                except ValueError as exc:
                    raise profiles.Problem(str(exc)) from exc

            window.job(tr('Импорт списка…'), read, lambda domains: replace(file.get_basename(), domains))

        dialog.open(window, None, loaded)

    list_sources()
    def add_exception(host):
        if host not in exceptions:
            toggle(host)
        window.note.set_text(tr('Исключение сохранено. Переподключи VPN для применения.'))
    window.exclude_domain = add_exception
    sections = [(tr('Обзор'), overview), (tr('Мои блокировки'), personal),
                (tr('Исключения'), book), (tr('Библиотека'), book), (tr('Источники'), imports)]
    def select(tab, child):
        if not tab.get_active():
            return
        for section in (overview, personal, book, imports):
            section.set_visible(section is child)
        if child is book:
            search.set_text('')
            body.get_first_child().get_first_child().get_next_sibling().set_text(
                tr('Исключения') if tab is only_exceptions else tr('Библиотека фильтров'))
            show()
    first = None
    for n, (title, child) in enumerate(sections):
        tab = only_exceptions if n == 2 else Gtk.ToggleButton(label=title)
        if first:
            tab.set_group(first)
        else:
            first = tab
        if n == 1:
            window.manual_tab = tab
        tab.connect('toggled', select, child)
        nav.append(clickable(tab))
    first.set_active(True)
    return panel


def diagnostic_text(session, events):
    activity = (['\n' + tr('События')] + [time.strftime('%H:%M:%S', time.localtime(when)) + '  ' + message
                                       for when, message in reversed(events)]) if events else []
    if session is None:
        return '\n'.join([tr('Проверка доступна при подключённом TUN.'), *activity])
    yes, no = tr('Работает'), tr('Нет ответа')
    data = session.stats
    lines = [session.last_error] if session.last_error else []
    for key, title in (('ipv4', tr('Маршрут IPv4')), ('ipv6', tr('Маршрут IPv6')),
                       ('system_dns', tr('Настройка системного DNS')), ('system_query', tr('Запрос системного DNS'))):
        state = data.get(key)
        if key == 'system_query' and key not in data:
            continue
        lines.append(f'{title}: {yes if state is True else no if state is False else "—"}')
    for key, title in (('vpn-primary', tr('Основной DNS через VPN')), ('vpn-backup', tr('Резервный DNS через VPN')),
                       ('local-primary', tr('DNS для прямого маршрута')), ('local-backup', tr('Резервный прямой DNS')),
                       ('https', 'HTTPS')):
        delay = session.last_delay if key == 'https' else data.get(key)
        lines.append(f'{title}: {"—" if delay is None else no if delay < 0 else tr("{} мс", delay)}')
    if session.last_speed is not None:
        lines.append(tr('Скачивание через VPN: {}', rate(session.last_speed)))
    lines.extend(('', tr('Определение приложений: {} проверок, {} без совпадения', data.get('lookups', 0), data.get('misses', 0)),
                  tr('Решения маршрутизатора: VPN {}, напрямую {}, блокировки {}', data.get('vpn', 0),
                     data.get('direct', 0), data.get('rejects', 0)),
                  tr('Срабатывания фильтра без DNS: {}', session.filter_blocks),
                  tr('Переходы на резервный DNS: {} · Восстановлений: {}', data.get('fallbacks', 0), session.restarts)))
    lines.extend(activity)
    return '\n'.join(lines)


def settings_page(window):
    prefs = window.prefs
    policy = prefs['policy']
    page = box(True, 14, 'settings')
    language = dropdown(i18n.LANGUAGES.values(), list(i18n.LANGUAGES).index(i18n.language),
                        window.language_picker.set_selected)
    language.set_tooltip_text(tr('Язык интерфейса'))
    header = box(spacing=12, style='settings-title')
    header.append(label(tr('Настройки'), 'page-title', True))
    search = Gtk.SearchEntry(placeholder_text=tr('Поиск в настройках'), valign=Gtk.Align.CENTER)
    search.set_size_request(252, -1)
    header.append(search)
    page.append(header)
    results = box(True, 2, 'settings-results')
    results.set_visible(False)
    page.append(results)
    deck = box(True, 12)
    page.append(deck)
    section_tabs = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                               min_children_per_line=1, max_children_per_line=7,
                               column_spacing=4, row_spacing=4)
    section_tabs.add_css_class('settings-nav')
    deck.append(section_tabs)
    panels = Gtk.Stack(hexpand=True, vexpand=True, hhomogeneous=False, vhomogeneous=False)
    deck.append(panels)
    pages = {}
    tabs = {}
    first_tab = None
    for key, title, icon in (
            ('connection', tr('Подключение'), 'bolt'), ('dns', 'DNS', 'globe'),
            ('security', tr('Защита'), 'shield'), ('servers', tr('Серверы'), 'servers'),
            ('filters', tr('Фильтры'), 'layers'), ('diagnostics', tr('Диагностика'), 'pulse'),
            ('appearance', tr('Вид и язык'), 'image')):
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_width=325)
        content = box(True, 14)
        content.set_margin_end(4)
        scroller.set_child(content)
        pages[key] = content
        panels.add_named(scroller, key)
        tab = Gtk.ToggleButton(label=title)
        tabs[key] = tab
        if first_tab is None:
            first_tab = tab
        else:
            tab.set_group(first_tab)
        tab.set_active(key == getattr(window, 'settings_section', 'connection'))
        if tab.get_active():
            panels.set_visible_child_name(key)

        def open_section(control, name=key):
            if control.get_active():
                panels.set_visible_child_name(name)
                window.settings_section = name
            elif panels.get_visible_child_name() == name:
                # Another grouped toggle may be in the middle of becoming active.
                def keep_selection():
                    if panels.get_visible_child_name() == name and not control.get_active():
                        control.set_active(True)
                    return False
                GLib.idle_add(keep_selection)

        tab.connect('toggled', open_section)
        section_tabs.append(clickable(tab))

    window.filters_tab = tabs['filters']

    def section(title, icon, name, action=None, container=None):
        return settings_group(pages[name] if container is None else container, title, icon, action)

    def change(key, value):
        prefs[key] = value
        window.persist()
        if key == 'show_offline':
            window.render()
    def option(group, key, title, hint, icon, detail='', default=False):
        group.append(line(title, hint, switch(prefs.get(key, default), lambda v: change(key, v)), icon, detail))
    def number(key, low, high, default=None):
        spin = Gtk.SpinButton.new_with_range(low, high, 1)
        spin.set_width_chars(5)
        spin.set_value(prefs.get(key, default))
        spin.set_valign(Gtk.Align.CENTER)
        spin.connect('value-changed', lambda w: change(key, w.get_value_as_int()))
        return clickable(spin, children=True)
    def pick(values, current, store):
        keys, captions = zip(*values)
        return dropdown(captions, keys.index(current) if current in keys else 0, lambda v: store(keys[v]))
    def select(group, key, title, values, icon, hint='', default=None, store=None):
        control = pick(values, prefs.get(key, default), store or (lambda v: change(key, v)))
        group.append(line(title, hint, control, f'vz-{icon}-symbolic', hint))
        return control
    automatic = tr('Автоматически')
    def wifi_status(*_):
        network = wifi_id()
        ident = prefs['wifi'].get(network)
        name = next((n['name'] for sub in window.subs for n in sub['nodes'] if n['id'] == ident), None)
        text = (tr('Нет активной сети Wi-Fi') if not network else tr('Привязки к текущей сети нет.') if not ident
                else tr('При запуске: {}', name or tr('Сервер недоступен')))
        wifi_detail.set_text(text)
        wifi_detail.set_tooltip_text(text)
        remember_button.set_sensitive(bool(network and window.state['selected']))
        forget_button.set_sensitive(bool(network and ident))

    def remember():
        network = wifi_id()
        node = window.current_node()
        if not network or not node:
            window.note.set_text(tr('Нужны активная сеть Wi-Fi и выбранный сервер.'))
            return
        prefs['wifi'][network] = node['id']
        window.persist()
        wifi_status()
        window.note.set_text(tr('Для этой сети сохранён сервер: ') + node['name'])
    def forget():
        prefs['wifi'].pop(wifi_id(), None)
        window.persist()
        wifi_status()
        window.note.set_text(tr('Привязки к текущей сети нет.'))
    actions = box(spacing=6)
    remember_button = button(tr('Запомнить'), remember, style='wifi-action')
    forget_button = button(tr('Забыть'), forget, style='wifi-action')
    actions.append(remember_button)
    actions.append(forget_button)
    port = number('port', 1024, 65535)

    style_side, desktop_side = settings_columns(pages['appearance'])
    appearance = settings_group(style_side, tr('Оформление'), 'image')
    desktop = settings_group(desktop_side, tr('Рабочий стол'), 'screen')
    scenes = box(spacing=9, style='scenes')
    scenes.set_valign(Gtk.Align.CENTER)
    scenes.set_homogeneous(True)
    first = None
    for key, name in [('snow', tr('Сноуборд')), ('downhill', tr('Даунхилл'))]:
        choice = Gtk.ToggleButton()
        face = box(True, 5)
        picture = box(style='scene-' + key)
        picture.set_size_request(-1, 112)
        face.append(picture)
        face.append(label(name))
        choice.set_child(face)
        if first is None:
            first = choice
        else:
            choice.set_group(first)
        choice.set_active(window.downhill == (key == 'downhill'))
        choice.connect('toggled', lambda w, scene=key: w.get_active() and window.change_scene(scene))
        scenes.append(clickable(choice))
    appearance.append(scenes)
    window.light_switch = switch(prefs.get('light', False), window.theme)
    appearance.append(line(tr('Светлая тема'), tr('Переключается без переподключения'), window.light_switch,
                           'weather-clear-symbolic', tr('Переключается без переподключения')))
    desktop.append(line(tr('Язык интерфейса'), None, language, 'vz-globe-symbolic'))

    connection = pages['connection']
    connection.add_css_class('connection-form')
    left, right = settings_columns(connection)
    dirty = {}
    setters = {}
    defaults = {'stack': 'auto', 'udp': True, 'mtu_auto': False, 'mtu': 1400, 'lan': True,
                'restore_wake': True, 'connect_start': False, 'check_network': True}
    def saved(key):
        if key == 'mode':
            return window.state['mode']
        if key in ('enabled', 'default', 'unknown'):
            return policy.get(key, 'vpn' if policy['default'] == 'direct' else 'default')
        return prefs.get(key, defaults[key])

    def stage(key, value):
        if saved(key) == value:
            dirty.pop(key, None)
        else:
            dirty[key] = value
        apply.set_sensitive(bool(dirty) and not window.busy)
        reset.set_sensitive(bool(dirty))

    def restore():
        dirty.clear()
        for key, setter in setters.items():
            setter(saved(key))
        reset.set_sensitive(False)
        apply.set_sensitive(False)

    def commit():
        if window.busy or (window.session and 'mode' in dirty):
            return
        for key, value in dirty.items():
            if key in ('enabled', 'default', 'unknown'):
                policy[key] = value
            else:
                prefs[key] = value
        if 'mode' in dirty:
            window.state['mode'] = prefs['mode']
        dirty.clear()
        window.rules.enabled.set_active(policy['enabled'])
        window.rules.default.set_selected(list(routes.TARGETS).index(policy['default']))
        window.persist()
        restore()
        if not window.session:
            window.note.set_text(tr('Настройки сохранены'))

    footer = box(spacing=10, style='settings-footer')
    footer.append(Gtk.Image(icon_name='dialog-information-symbolic', pixel_size=16))
    note = label(tr('Сетевые изменения применятся при переподключении.'), 'setting-detail', True)
    note.set_wrap(True)
    note.set_ellipsize(Pango.EllipsizeMode.NONE)
    footer.append(note)
    reset = button(tr('Сбросить'), restore)
    reset.set_tooltip_text(tr('Отменить несохранённые изменения'))
    apply = button(tr('Применить'), commit, style='blue')
    footer.append(reset)
    footer.append(apply)
    deck.append(footer)
    def footer_visible(*_):
        key = panels.get_visible_child_name()
        reset.set_visible(key == 'connection')
        apply.set_visible(key == 'connection')
        hints = {'connection': tr('Сетевые изменения применятся при переподключении.'),
                 'dns': tr('DNS браузера может обходить перехват. Изменения — при переподключении.'),
                 'security': tr('Сетевые изменения применятся при переподключении.'),
                 'servers': tr('Резервный сервер проверяется перед переключением.'),
                 'filters': tr('TUN: ручные блокировки действуют сразу, библиотека и исключения — после переподключения.'),
                 'diagnostics': tr('IP и ссылки не попадают в отчёт.'),
                 'appearance': tr('Тема и язык меняются без перезапуска VPN.')}
        note.set_text(hints[key])
    panels.connect('notify::visible-child-name', footer_visible)
    footer_visible()

    def form_row(group, title, detail, widget):
        row = line(title, None, widget, 'vz-settings-symbolic', detail)
        row.remove(row.get_first_child())
        group.append(row)
        return row

    def field(group, key, title, detail, choices=None):
        if choices is None:
            control = switch(saved(key), lambda value: stage(key, value))
            setters[key] = control.set_active
        else:
            keys = [k for k, _ in choices]
            control = pick(choices, saved(key), lambda value: stage(key, value))
            setters[key] = lambda v: control.set_selected(keys.index(v) if v in keys else 0)
        form_row(group, title, detail, control)
        return control

    mode = section(tr('Режим работы'), 'shield', 'connection', container=left)
    form_row(mode, tr('Подключение'), tr('Системный VPN или прокси'), window.mode)
    setters['mode'] = lambda value: window.mode.set_selected(int(value == 'socks'))
    window.mode.connect('notify::selected', lambda w, _: stage('mode', 'socks' if w.get_selected() else 'tun'))
    routing = field(mode, 'enabled', tr('Маршрутизация'), tr('Как направлять трафик'),
                    [(True, tr('По правилам')), (False, tr('Весь трафик'))])
    targets = [(key, tr(name)) for key, name in routes.TARGETS.items()]
    fallback = field(mode, 'default', tr('Общий маршрут'), tr('Если нет совпадения'), targets)
    routing.connect('notify::selected', lambda w, _: fallback.set_sensitive(w.get_selected() == 0))
    fallback.set_sensitive(policy['enabled'])

    network = section(tr('Параметры туннеля'), 'settings', 'connection', container=right)
    field(network, 'stack', tr('Сетевой стек'), tr('Автоматический выбор'),
          [('auto', tr('Авто · gVisor')), ('gvisor', 'gVisor'), ('system', 'System')])
    mtu_group = box(spacing=6)
    mtu = Gtk.SpinButton.new_with_range(1280, 1500, 1)
    mtu.set_width_chars(4)
    mtu.set_value(saved('mtu'))
    mtu.connect('value-changed', lambda w: stage('mtu', w.get_value_as_int()))
    setters['mtu'] = mtu.set_value
    auto = switch(saved('mtu_auto'), lambda active: (stage('mtu_auto', active), mtu.set_visible(not active)))
    setters['mtu_auto'] = auto.set_active
    mtu.set_visible(not saved('mtu_auto'))
    mtu_group.append(mtu)
    mtu_group.append(label(tr('Авто'), 'setting-detail'))
    mtu_group.append(auto)
    form_row(network, 'MTU', tr('Авто или вручную, в байтах'), mtu_group)
    field(network, 'udp', tr('Трафик UDP'), tr('Звонки, игры и видеосвязь'))

    launch = section(tr('Запуск и возобновление'), 'bolt', 'connection', container=left)
    field(launch, 'connect_start', tr('Подключаться при запуске'), tr('Использовать последний сервер'))
    field(launch, 'restore_wake', tr('Восстанавливать после сна'), tr('Проверять сеть после пробуждения'))
    field(launch, 'check_network', tr('При смене Wi-Fi'), tr('Проверка соединения'),
          [(True, automatic), (False, tr('Вручную'))])

    apps = section(tr('Приложения и сайты'), 'rules', 'connection', container=right)
    link = button(tr('Открыть правила') + '  ›', lambda: window.stack.set_visible_child_name('rules'), style='rule-link')
    rules_row = form_row(apps, tr('Правила маршрутизации'), ' ', link)
    rule_count = rules_row.get_first_child().get_last_child()
    field(apps, 'unknown', tr('Неизвестный процесс'), tr('Если приложение не найдено'),
          [('default', tr('Общий маршрут')), *targets])
    field(apps, 'lan', tr('Локальная сеть'), tr('Принтеры, роутер и хранилища'))

    def sync_connection():
        for key in ('enabled', 'default', 'unknown'):
            if key not in dirty:
                setters[key](saved(key))
        if window.session and 'mode' in dirty:
            setters['mode'](saved('mode'))
        apply.set_sensitive(bool(dirty) and not window.busy)
        rule_count.set_text(tr('Правил: {} · Условий: {}', len(policy['items']),
                               sum(1 for r in policy['items'] if r['target'] == 'mixed' for _ in routes.leaves(r['items'], disabled=True))))
    window.sync_connection = sync_connection
    restore()

    dns = section(tr('Раздельный DNS'), 'globe', 'dns')
    vpn_side, local_side = settings_columns(pages['dns'])
    encrypted = settings_group(vpn_side, tr('Через VPN'), 'shield')
    direct_dns = settings_group(local_side, tr('Прямые соединения'), 'direct')
    handling = settings_group(vpn_side, tr('Обработка запросов'), 'settings')
    window.dns_check = action_button(tr('Проверить'), window.check_connection, 'pulse')
    dns_results = settings_group(local_side, tr('Проверка DNS'), 'pulse', window.dns_check)
    window.dns_values = {}
    for key, title in [('vpn-primary', tr('Основной DNS через VPN')), ('vpn-backup', tr('Резервный DNS через VPN')),
                       ('local-primary', tr('DNS для прямого маршрута')), ('local-backup', tr('Резервный прямой DNS'))]:
        value = label('—', 'metric-value')
        window.dns_values[key] = value
        form_row(dns_results, title, '', value)
    manual = box(True, 0)
    preset = box(True, 0)
    for title, text in [(tr('Основной DNS через VPN'), 'Google'), (tr('Резервный DNS через VPN'), 'Cloudflare'),
                        (tr('Протокол'), 'DoH')]:
        form_row(preset, title, '', label(text, 'metric-value'))
    def dns_mode(value):
        manual.set_visible(value == 'manual')
        preset.set_visible(value == 'auto')
        change('dns_mode', value)
    select(dns, 'dns_mode', tr('Режим'), [('auto', automatic), ('manual', tr('Вручную'))], 'settings',
           tr('Авто: Google → Cloudflare через DoH. DNS браузера может обходить эту настройку.'),
           default='manual', store=dns_mode)
    primary, spare = tunnel.LEGACY_DNS[prefs['dns']]
    resolvers = [(key, key) for key in tunnel.RESOLVERS] + [('custom', tr('Свой DNS'))]
    select(manual, 'dns_primary', tr('Основной DNS через VPN'), resolvers, 'globe', default=primary)
    select(manual, 'dns_backup', tr('Резервный DNS через VPN'), resolvers, 'globe', default=spare)
    protocols = [('https', 'DoH'), ('tls', 'DoT'), ('udp', 'UDP'), ('tcp', 'TCP')]
    select(manual, 'dns_protocol', tr('Протокол'), [('auto', automatic), *protocols], 'arrows')
    manual.set_visible(prefs.get('dns_mode', 'manual') == 'manual')
    preset.set_visible(not manual.get_visible())
    encrypted.append(manual)
    encrypted.append(preset)
    select(direct_dns, 'dns_local', tr('DNS для прямого маршрута'), [('', tr('Системный')), *resolvers], 'direct',
           tr('Системный DNS берётся из настроек интерфейса; при отсутствии используется Cloudflare.'))
    select(direct_dns, 'dns_local_backup', tr('Резервный прямой DNS'), [('', automatic), *resolvers], 'direct',
           tr('Авто: второй системный DNS, если доступен, иначе Quad9.'))
    select(direct_dns, 'dns_local_protocol', tr('Протокол прямого DNS'), [('udp', 'UDP'), *protocols[:2], ('tcp', 'TCP')],
           'arrows', tr('Для системного DNS используется UDP.'))
    custom = Gtk.Entry(text=prefs.get('dns_custom', ''), placeholder_text='dns.example.org', width_chars=13)
    def save_dns():
        value = custom.get_text().strip()
        try:
            tunnel.resolver('custom', value, 'https', 'vpn', 'test-bootstrap')
        except ValueError:
            window.note.set_text(tr('Укажи адрес DNS: имя, IP или IP#имя для TLS.'))
            return
        change('dns_custom', value)
    custom.connect('activate', lambda *_: save_dns())
    field = box(spacing=6)
    field.append(custom)
    field.append(button(tr('Сохранить'), save_dns, 'document-save-symbolic', 'mini'))
    form_row(handling, tr('Свой DNS'), tr('Имя, IP или IP#имя для TLS.'), field)
    boot_address = Gtk.Entry(text=prefs.get('dns_bootstrap', ''), placeholder_text='1.1.1.1', width_chars=13)
    def save_bootstrap():
        raw = boot_address.get_text().strip()
        try:
            change('dns_bootstrap', str(ipaddress.ip_address(raw)) if raw else '')
        except ValueError:
            window.note.set_text(tr('Для bootstrap нужен числовой IP-адрес.'))
    boot_address.connect('activate', lambda *_: save_bootstrap())
    bootstrap = box(spacing=6)
    bootstrap.append(boot_address)
    bootstrap.append(button(tr('Сохранить'), save_bootstrap, 'document-save-symbolic', 'mini'))
    form_row(handling, tr('Bootstrap DNS'), tr('Разрешает имя своего DNS через тот же маршрут. По умолчанию: 1.1.1.1.'), bootstrap)
    option(handling, 'dns_intercept', tr('Перехват обычного DNS'), None, 'vz-shield-symbolic',
           tr('DNS интерфейса TUN перехватывается всегда. Это не перехват DNS-over-HTTPS браузера.'), default=True)
    option(handling, 'dns_clear_on_switch', tr('Очищать DNS-кэш при смене сервера'), None, 'vz-arrows-symbolic',
           tr('Очищает кэш маршрутизатора, но не кэш браузера или системы.'), default=True)

    open_servers = lambda: window.stack.set_visible_child_name('servers')
    endpoints = section(tr('Серверы подключения'), 'servers', 'servers',
                        button(tr('Серверы') + '  ›', open_servers, style='rule-link'))
    primary_name = label('', 'metric-value')
    primary_name.set_ellipsize(Pango.EllipsizeMode.END)
    primary_name.set_max_width_chars(32)
    form_row(endpoints, tr('Основной сервер'), tr('Выбирается на вкладке «Серверы»'), primary_name)
    selection, updates = settings_columns(pages['servers'])
    servers = settings_group(selection, tr('Выбор и резервирование'), 'arrows')
    subscriptions = settings_group(updates, tr('Подписки и список'), 'layers',
                                   button(tr('Добавить подписку'), window.add_dialog, 'list-add-symbolic', 'mini'))
    order = dropdown([tr('По пингу'), tr('По подписке'), tr('По имени')], prefs['sort'],
                     lambda i: window.sort.set_selected(i))
    backup = dropdown([tr('Не выбрано')])
    backup.set_enable_search(True)
    compact = Gtk.SignalListItemFactory()
    def setup_backup(_, item):
        value = label(expand=True)
        value.set_max_width_chars(21)
        item.set_child(value)
    compact.connect('setup', setup_backup)
    compact.connect('bind', lambda _, item: item.get_child().set_text(item.get_item().get_string()))
    backup.set_list_factory(backup.get_factory())
    backup.set_factory(compact)
    choices = []
    def refresh_backup():
        order.set_selected(prefs['sort'])
        items = [(None, tr('Не выбрано'))]
        for sub in window.subs:
            items.extend((n['id'], profiles.display_name(sub) + ' · ' + n['name']) for n in sub['nodes'])
        selected = next((title for ident, title in items if ident == window.state['selected']), tr('Не выбрано'))
        primary_name.set_text(selected)
        primary_name.set_tooltip_text(selected)
        if prefs.get('backup_node') not in {ident for ident, _ in items}:
            items.append((prefs['backup_node'], tr('Сервер недоступен')))
        if choices == items:
            return
        backup.handler_block(backup_handler)
        choices[:] = items
        backup.set_model(Gtk.StringList.new([title for _, title in items]))
        backup.set_selected(next(i for i, (ident, _) in enumerate(items) if ident == prefs.get('backup_node')))
        backup.handler_unblock(backup_handler)
    backup_handler = backup.connect('notify::selected', lambda b, _: change('backup_node', choices[b.get_selected()][0]))
    window.refresh_backup = refresh_backup
    form_row(endpoints, tr('Резервный сервер'), tr('TUN: после неудачной попытки восстановить текущее подключение.'), backup)
    option(servers, 'return_primary', tr('Возвращаться на основной сервер'), None, 'vz-arrows-symbolic',
           tr('На резерве проверять основной сервер раз в 3 минуты.'))
    option(servers, 'fastest', tr('Выбирать по минимальной задержке'), None, 'vz-pulse-symbolic',
           tr('Использует свежие замеры выбранной подписки. Привязка Wi-Fi важнее.'))
    wifi_row = form_row(servers, tr('Сервер для Wi-Fi'), tr('Выбирать при запуске в текущей сети'), actions)
    wifi_detail = wifi_row.get_first_child().get_last_child()
    wifi_row.connect('map', wifi_status)
    window.refresh_wifi = wifi_status
    option(subscriptions, 'show_offline', tr('Показывать недоступные'), tr('Серверы без ответа при последнем замере'),
           'vz-servers-symbolic', tr('Серверы без ответа при последнем замере'))
    option(subscriptions, 'auto_subscriptions', tr('Автообновление подписок'), None, 'vz-arrows-symbolic')
    subscriptions.append(line(tr('Интервал обновления, ч'), None, number('subscription_hours', 1, 168, 24),
                              'vz-pulse-symbolic'))
    form_row(subscriptions, tr('Порядок серверов'), '', order)

    endpoint = box(spacing=7)
    def copy_address():
        window.get_clipboard().set(f'127.0.0.1:{port.get_value_as_int()}')
        window.note.set_text(tr('Адрес SOCKS5 скопирован'))
    endpoint.append(port)
    endpoint.append(button(tr('Копировать адрес'), copy_address, 'edit-copy-symbolic', 'mini'))
    proxy_row = line(tr('Локальный прокси'), None, endpoint, 'vz-direct-symbolic', 'SOCKS5 · 127.0.0.1')
    proxy_row.set_visible(window.mode.get_selected() == 1)
    window.mode.connect('notify::selected', lambda w, _: proxy_row.set_visible(w.get_selected() == 1))
    servers.append(proxy_row)

    option(desktop, 'tray_close', tr('Закрывать в трей'), tr('Крестик скроет окно. Для остановки выбери «Выйти».'),
           'vz-tray-symbolic', tr('Крестик скроет окно. Для остановки выбери «Выйти».'))
    start = profiles.HOME.parent / 'autostart/vezdehod-next.desktop'
    def autostart(enabled):
        if enabled:
            start.parent.mkdir(parents=True, exist_ok=True)
            start.write_text('[Desktop Entry]\nType=Application\nName=Vezdehod Next\nExec=/usr/bin/vezdehod-next --tray\nIcon=vezdehod-next\n')
        else:
            start.unlink(missing_ok=True)
    desktop.append(line(tr('Автозапуск'), None, switch(start.exists(), autostart), 'vz-bolt-symbolic',
                        tr('Запускать приложение в трее при входе в систему.')))
    option(desktop, 'speed', tr('Скорость в панели'), tr('Загрузка через TUN рядом со значком'),
           'vz-speed-symbolic', tr('Загрузка через TUN рядом со значком'))
    sidebar = settings_group(style_side, tr('Панель подключения'), 'pulse')
    option(sidebar, 'sidebar_stats', tr('Показывать таймер и трафик слева'), None, 'vz-pulse-symbolic', default=True)
    option(sidebar, 'sidebar_ip', tr('IP выхода и флаг страны'), None, 'vz-globe-symbolic',
           tr('Определять автоматически через VPN при подключении и смене сервера.'), default=True)
    option(sidebar, 'sidebar_chart', tr('График скорости'), None, 'vz-speed-symbolic', default=True)
    notifications = settings_group(desktop_side, tr('Уведомления'), 'tray')
    option(notifications, 'notifications', tr('Уведомления о подключении'), None, 'vz-bolt-symbolic')
    option(notifications, 'notify_loss', tr('Потеря соединения'), None, 'vz-shield-symbolic')
    option(notifications, 'notify_updates', tr('Обновление подписок'), None, 'vz-layers-symbolic')
    safety = section(tr('Защита при обрыве'), 'shield', 'security')
    select(safety, 'kill', 'Kill Switch', [('off', tr('Без дополнительной защиты')),
           ('protected', tr('Защищённые маршруты')), ('full', tr('Правила ядра для пользователя'))],
           'shield', tr('Дополнительные правила Linux действуют на текущего пользователя, не на всю систему.'),
           default='protected')
    secure_side, recovery_side = settings_columns(pages['security'])
    protection = settings_group(secure_side, tr('Защита от утечек'), 'shield')
    recovery = settings_group(recovery_side, tr('Восстановление'), 'arrows')
    recovery.append(line(tr('Интервал проверки'), None, number('interval', 10, 300, 30), 'vz-pulse-symbolic',
                       tr('Секунды между проверками.')))
    recovery.append(line(tr('Ошибок до восстановления'), None, number('health_errors', 1, 10, 3), 'vz-pulse-symbolic'))
    select(protection, 'ipv6', 'IPv6', [('auto', automatic), ('vpn', tr('Через VPN')), ('block', tr('Блокировать'))],
           'globe', tr('В автоматическом режиме IPv6 перехватывается, если доступен при подключении.'))

    def network_change(key, value):
        policy[key] = value
        window.persist()

    for key, title, detail, icon in (
            ('strict', tr('Строгий режим TUN'), tr('Весь трафик TUN через VPN, включая прямые правила. Блокировки сохраняются.'), 'shield'),
            ('vpn_dns', tr('DNS через VPN'), tr('В строгом режиме включено всегда. Имена самих VPN-узлов разрешаются напрямую.'), 'globe'),
            ('monitor', tr('Контроль связи'), tr('Проверяет маршруты, DNS и HTTPS; падение процессов отслеживается отдельно.'), 'pulse')):
        control = switch(policy.get(key, key == 'monitor'), lambda v, k=key: network_change(k, v))
        control.set_tooltip_text(title)
        group = recovery if key == 'monitor' else protection
        group.append(line(title, detail, control, f'vz-{icon}-symbolic', detail))
    window.release_guard_button = button(tr('Снять оставшуюся защиту'), window.clear_guard, style='mini')
    safety_tools = section(tr('Защита после аварийного выхода'), 'settings', 'security', window.release_guard_button)
    safety_tools.append(label(tr('Снять дополнительные правила Linux можно только после отключения TUN.'), 'setting-detail', True))
    pages['filters'].append(protection_panel(window))
    window.filter_status = label('', 'setting-detail', True)
    filter_log = settings_group(window.filter_log_slot, tr('Статистика за сеанс'), 'pulse')
    filter_log.append(window.filter_status)
    option(filter_log, 'filter_events', tr('Журнал фильтра'), None, 'vz-pulse-symbolic',
           tr('Добавляет в диагностику число блокировок без имён сайтов и IP.'))
    window.filter_detail_switch = switch(prefs.get('filter_details', False), window.filter_logging)
    filter_log.append(line(tr('Показывать заблокированные домены'), None, window.filter_detail_switch,
                           'vz-globe-symbolic', tr('До 64 записей в памяти. Не попадают в отчёт, выключение очищает журнал.')))
    window.filter_detail_view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                            left_margin=8, right_margin=8, top_margin=6, bottom_margin=6,
                                            wrap_mode=Gtk.WrapMode.WORD_CHAR)
    filter_log.append(window.filter_detail_view)
    window.check_now = action_button(tr('Проверить'), window.check_connection, 'pulse')
    diagnostics = section(tr('Диагностика TUN'), 'pulse', 'diagnostics', window.check_now)
    window.diagnostic_summary = label('', 'setting-detail', True)
    diagnostics.append(window.diagnostic_summary)
    exit_side, net_side = settings_columns(pages['diagnostics'])
    window.inspect_ip = button(tr('Проверить IP'), window.lookup_ip, style='rule-link')
    exit_group = settings_group(exit_side, tr('Выход VPN'), 'globe', window.inspect_ip)
    network_group = settings_group(net_side, tr('Состояние сети'), 'pulse')
    window.network_values = {}
    for key, title in [('ip', tr('IP выхода')), ('provider', tr('Страна и провайдер IP выхода')),
                       ('ipv4', tr('Маршрут IPv4')), ('ipv6', tr('Маршрут IPv6')),
                       ('system_dns', tr('Настройка системного DNS')), ('https', 'HTTPS')]:
        value = label('—', 'metric-value')
        value.set_ellipsize(Pango.EllipsizeMode.END)
        value.set_max_width_chars(22)
        window.network_values[key] = value
        form_row(exit_group if key in ('ip', 'provider') else network_group, title, '', value)
    window.speed_test = button(tr('Измерить скачивание'), window.measure_speed, style='mini')
    form_row(exit_group, tr('Тест скорости через VPN'), tr('По запросу скачивает 4 МиБ с Cloudflare через активный профиль.'), window.speed_test)
    option(exit_group, 'ip_location', tr('Показывать страну и провайдера текстом'), None, 'vz-globe-symbolic',
           tr('Данные IP выхода от ipwho.is через VPN.'))
    def route_preview():
        window.stack.set_visible_child_name('rules')
        window.rules.preview()
    tools = section(tr('Журнал событий'), 'pulse', 'diagnostics',
                    button(tr('Открыть журнал') + '  ›', lambda: window.stack.set_visible_child_name('journal'),
                           style='rule-link'))
    window.journal_lifetime = select(tools, 'journal_ttl', tr('Срок хранения журнала'), [
        (0, tr('До выхода')), (300, tr('{} мин', 5)), (900, tr('{} мин', 15)),
        (1800, tr('{} мин', 30)), (3600, tr('1 час'))], 'pulse',
        tr('Адреса и события удаляются автоматически, даже на паузе. До 128 записей каждого типа.'),
        default=0, store=window.set_journal_retention)
    def copy_report():
        session = window.session if window.state['mode'] == 'tun' else None
        window.get_clipboard().set(diagnostic_text(session, window.events))
    controls = box(spacing=8, style='diagnostic-actions')
    controls.append(button(tr('Проверка DNS'), lambda: tabs['dns'].set_active(True)))
    controls.append(button(tr('Проверить маршрут'), route_preview))
    controls.append(label('', expand=True))
    controls.append(button(tr('Копировать отчёт без IP и ссылок'), copy_report, style='rule-link'))
    tools.append(controls)
    pages['appearance'].append(label(tr('Вездеход Next') + ' 0.3.18~next16   ·   Xray 26.11.9   ·   sing-box 1.12.25',
                                     'versions', True))
    def align_values(container, group):
        for child in container:
            if child.has_css_class('setting'):
                value = child.get_last_child()
                if isinstance(value, (Gtk.DropDown, Gtk.SpinButton)) or value.has_css_class('setting-value'):
                    value.add_css_class('setting-value')
                    group.add_widget(value)
            elif isinstance(child, (Gtk.Box, Gtk.FlowBox, Gtk.FlowBoxChild)):
                align_values(child, group)
    for content in pages.values():
        for child in content:
            if child.has_css_class('settings-columns'):
                for column in child:
                    align_values(column, Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL))
            else:
                align_values(child, Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL))

    def searchable(container):
        for child in container:
            if child.has_css_class('setting') or child.has_css_class('section'):
                yield child
            elif isinstance(child, Gtk.Box):
                yield from searchable(child)

    def jump(key, row):
        search.set_text('')
        results.set_visible(False)
        tabs[key].set_active(True)
        if key == 'filters':
            panel = pages['filters'].get_first_child()
            nav, overview, personal, book, imports = list(panel)
            tab = 3 if row.is_ancestor(book) else 4 if row.is_ancestor(imports) else 0
            list(nav)[tab].set_active(True)
        def locate(*_):
            if row.get_mapped():
                ok, bounds = row.compute_bounds(pages[key])
                if ok:
                    panels.get_visible_child().get_vadjustment().set_value(max(0, bounds.get_y() - 10))
                row.add_css_class('search-match')
                GLib.timeout_add(1600, lambda: row.remove_css_class('search-match'))
            return False
        panels.add_tick_callback(locate)

    def find(*_):
        while (item := results.get_first_child()) is not None:
            results.remove(item)
        query = search.get_text().strip().casefold()
        results.set_visible(bool(query))
        if not query:
            return
        count = 0
        for key, content in pages.items():
            for row in searchable(content):
                if not row.get_visible():
                    continue
                names = [w.get_text() for w in row if isinstance(w, Gtk.Label)]
                if row.has_css_class('setting'):
                    names = [w.get_text() for c in row if isinstance(c, Gtk.Box) for w in c if isinstance(w, Gtk.Label)]
                if not names or query not in ' '.join(names).casefold():
                    continue
                result = button('', lambda k=key, r=row: jump(k, r), style='mini')
                result.set_child(label(tabs[key].get_label() + '   ›   ' + names[0], expand=True))
                results.append(result)
                count += 1
                if count == 5:
                    return
        if not count:
            results.append(label(tr('Нет совпадений'), 'muted'))
    search.connect('search-changed', find)
    search.connect('stop-search', lambda *_: search.set_text(''))
    search.connect('activate', lambda *_: results.get_first_child().emit('clicked')
                   if isinstance(results.get_first_child(), Gtk.Button) else None)
    keys = Gtk.EventControllerKey()
    def focus_search(_, key, code, mods):
        if key == Gdk.KEY_slash and not isinstance(window.get_focus(), Gtk.Editable):
            search.grab_focus()
            return True
        return False
    keys.connect('key-pressed', focus_search)
    page.add_controller(keys)
    return page
