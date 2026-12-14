import json
import subprocess
from functools import cache
from pathlib import Path

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
from gi.repository import Gdk, Gio, Gtk, Pango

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
             'spotify': 'spotify', 'steam': 'steam'}
SITE_ICONS = {'github.com': 'github', 'youtube.com': 'youtube', 'youtu.be': 'youtube',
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
    elif process and (icon := desktop_icons().get(exe)):
        image = Gtk.Image.new_from_gicon(icon)
    else:
        image = Gtk.Image.new_from_icon_name('vz-screen-symbolic' if process else 'vz-globe-symbolic')
    image.set_pixel_size(20 if process else 16)
    return image


def process_picker():
    prompt = tr('Из запущенных…')
    picker = Gtk.DropDown.new_from_strings([prompt, *routes.running()])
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


def line(title, hint, widget, icon, detail=''):
    row = box(spacing=12, style='setting')
    row.append(Gtk.Image.new_from_icon_name(icon))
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
    if hint:
        row.set_tooltip_text(hint)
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
        mode.append(switch(self.policy['enabled'], lambda v: self.set_mode('enabled', v)))
        mode.append(label(tr('По правилам'), 'heading'))
        mode.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        mode.append(label(tr('Общий маршрут'), 'muted'))
        mode.append(dropdown(map(tr, routes.TARGETS.values()), list(routes.TARGETS).index(self.policy['default']),
                             lambda i: self.set_mode('default', list(routes.TARGETS)[i])))
        mode.append(label('', expand=True))
        mode.append(action_button(tr('Проверить маршрут'), self.preview, 'search'))
        self.page.append(mode)
        self.form = Gtk.Revealer()
        self.page.append(self.form)
        columns = box(spacing=8, style='columns')
        for text, width in [('№', 40), (tr('Приложение или сайт'), 0), (tr('Маршрут'), 214)]:
            field = label(text, 'caption', True)
            if width:
                field.set_hexpand(False)
                field.set_size_request(width, -1)
            columns.append(field)
        self.page.append(columns)
        self.listing = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.content = box(True, 0)
        self.listing.set_child(self.content)
        self.page.append(self.listing)
        self.render()

    def set_mode(self, key, value):
        self.policy[key] = value
        self.save()

    def save(self):
        self.form.set_reveal_child(False)
        self.window.persist()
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

    def edit(self, index=None, items=None, form=None):
        nested = items is not None
        items = items if nested else self.items
        r = items[index] if index is not None else dict(kind='suffix' if nested else 'process', value='', target='vpn', on=True)
        kinds = routes.DESTINATIONS if nested else ('process', 'any')
        kinds_labels = {**routes.KINDS, 'any': routes.ANY_APP}
        kind = dropdown([tr(kinds_labels[k]) for k in kinds], kinds.index(r['kind']))
        targets = {**routes.TARGETS, 'mixed': routes.MIXED}
        normal = list(routes.TARGETS)
        target = dropdown([tr(targets[k]) for k in (normal if nested else targets)],
                          list(targets).index(r['target']))
        entry = Gtk.Entry(text=r.get('value', ''), hexpand=True, placeholder_text=tr('Домен или IP' if nested else 'Имя или путь приложения'))
        warning = label('', 'warning', True)
        def commit(*_):
            scope = kinds[kind.get_selected()]
            try:
                rule = (routes.any_application(r.get('items', []), r['on']) if scope == 'any' else
                        routes.item(scope, entry.get_text(), list(targets)[target.get_selected()], r['on']))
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
            if rule['target'] == 'mixed':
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
        for widget in (kind, entry, target, self.cancel(form)):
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
        self.panel(first, second, form=form)
        (entry if entry.get_visible() else kind).grab_focus()

    def presets(self):
        row = box()
        service = dropdown([*routes.PRESETS, routes.GEMINI_PRESET])
        service.set_hexpand(True)
        target = dropdown(map(tr, routes.TARGETS.values()))
        def commit():
            name = service.get_selected_item().get_string()
            route = list(routes.TARGETS)[target.get_selected()]
            if name == routes.GEMINI_PRESET:
                try:
                    chrome, count = routes.add_gemini(self.policy, route)
                except ValueError as exc:
                    self.window.note.set_text(str(exc))
                    return
                self.expanded.add(id(chrome['items']))
                self.full.add(id(chrome['items']))
            else:
                apps, domains = routes.PRESETS[name]
                result = []
                known = {(r['kind'], r['value']) for row in self.items
                         for r in (row['items'] if row['kind'] == 'any' else (row,))}
                for kind, values in [('process', apps), ('suffix', domains)]:
                    for value in values.split():
                        if (kind, value) not in known:
                            result.append(routes.item(kind, value, route))
                            known.add((kind, value))
                count = len(result)
                self.items.extend(routes.group_destinations(result))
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
            name, address = proc.get_text().strip(), host.get_text()
            try:
                if self.window.state['mode'] == 'tun':
                    category = routes.blocked_by(self.policy.get('protection', {}), address)
                    if category:
                        answer.set_text(tr('Заблокировано фильтром: {}', tr(routes.FILTERS[category])))
                        return
                i = routes.preview(self.items, address, name)
                route = routes.matched_target(self.items[i], address) if i is not None else self.policy['default']
            except ValueError as exc:
                answer.set_text(str(exc))
                return
            if i is None:
                text = tr('Остальной трафик  →  ') + tr(routes.TARGETS[route])
            else:
                r = self.items[i]
                text = f"№ {i + 1}   {self.rule_name(r)}  →  {tr(routes.TARGETS[route])}"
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

    def rule_menu(self, i, nested=None, form=None):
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
        popover.set_child(items)
        menu = Gtk.MenuButton(icon_name='view-more-symbolic', popover=popover, valign=Gtk.Align.CENTER)
        menu.set_tooltip_text(tr('Действия с правилом'))
        return clickable(menu)

    def mixed_panel(self, rule):
        children = rule['items']
        key = id(children)
        reveal = Gtk.Revealer(reveal_child=key in self.expanded)
        block = box(True, 0, 'rule-children')
        reveal.set_child(block)
        form = Gtk.Revealer()
        limit = len(children) if key in self.full else 3
        header = box(spacing=8, style='rule-group-header')
        header.append(label(tr('Условия для {}', self.rule_name(rule)), 'rule-group-title', True))
        if len(children) > 3 and key not in self.full:
            header.append(label(tr('Первые {} из {}', min(limit, len(children)), len(children)), 'muted'))
        block.append(header)
        block.append(form)
        for i, child in enumerate(children[:limit]):
            row = box(spacing=8, style='rule-child')
            row.append(label(str(i + 1), 'number'))
            row.append(rule_icon(child))
            row.append(label(child['value'], 'heading', True))
            row.append(label(tr(routes.KINDS[child['kind']]), 'muted'))
            row.append(self.route_badge(child['target'], lambda n=i: self.edit(n, children, form)))
            row.append(switch(child['on'], lambda v, r=child: (r.update(on=v), self.window.persist())))
            row.append(self.rule_menu(i, children, form))
            block.append(row)
        if len(children) > 3:
            def show_more():
                (self.full.discard if key in self.full else self.full.add)(key)
                self.render()
            more = button(tr('Показать первые три') if key in self.full else tr('Ещё {}', len(children) - 3),
                          show_more, style='mini')
            more.add_css_class('rule-more')
            more.set_halign(Gtk.Align.START)
            block.append(more)
        toolbar = box(spacing=8, style='rule-fallback')
        if rule['kind'] == 'any':
            toolbar.append(label(tr('Если не совпало — дальше по списку'), 'muted', True))
        else:
            toolbar.append(label(tr('Остальное в приложении'), 'rule-group-title', True))

            def fallback(i):
                rule['default'] = list(routes.TARGETS)[i]
                self.window.persist()

            toolbar.append(dropdown(map(tr, routes.TARGETS.values()), list(routes.TARGETS).index(rule['default']), fallback))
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

    @staticmethod
    def route_badge(target, action=None):
        title = tr(routes.MIXED if target == 'mixed' else routes.TARGETS[target])
        icons = {'vpn': 'shield', 'mixed': 'rules', 'direct': 'direct'}
        if action and target in icons:
            w = action_button(title, action, icons[target])
        else:
            w = button(title, action) if action else label(title)
        w.add_css_class('route-badge')
        w.add_css_class('route-' + target)
        w.set_halign(Gtk.Align.START)
        return w

    def render(self):
        keys = {id(r['items']) for r in self.items if r['target'] == 'mixed'}
        self.expanded.intersection_update(keys)
        self.full.intersection_update(keys)
        content = self.content
        while (child := content.get_first_child()) is not None:
            content.remove(child)
        for i, r in enumerate(self.items):
            row = box(spacing=8, style='rule')
            grip = label('⠿  ' + str(i + 1).zfill(2), 'number')
            grip.set_size_request(40, -1)
            grip.set_cursor_from_name('grab')
            grip.set_tooltip_text(tr('Перетащи, чтобы изменить приоритет'))
            drag = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
            drag.connect('prepare', lambda *_, n=i: Gdk.ContentProvider.new_for_value(n))
            grip.add_controller(drag)
            drop = Gtk.DropTarget.new(int, Gdk.DragAction.MOVE)
            drop.connect('drop', lambda w, src, x, y, n=i: self.drop(src, n))
            row.add_controller(drop)
            row.append(grip)
            reveal = self.mixed_panel(r) if r['target'] == 'mixed' else None
            arrow = Gtk.Image()
            arrow.set_pixel_size(14)
            name = self.rule_name(r)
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
            summary = self.condition_count(len(r['items'])) if reveal is not None else tr('Целиком')
            count = label(summary, 'rule-count' if reveal is not None else 'muted')
            count.set_valign(Gtk.Align.CENTER)
            fields.append(count)
            fields.append(label('', expand=True))
            choose.set_child(fields)
            choose.set_tooltip_text(name + ' · ' + summary)
            row.append(choose)
            target = box(style='rule-target')
            target.append(self.route_badge(r['target'], lambda n=i: self.edit(n)))
            row.append(target)
            row.append(switch(r['on'], lambda v, rule=r: (rule.update(on=v), self.window.persist())))
            row.append(self.rule_menu(i))
            content.append(row)
            if reveal is not None:
                content.append(reveal)
        if content.get_first_child() is None:
            content.append(label(tr('Здесь пока нет правил'), 'muted'))


def protection_panel(window):
    policy = window.prefs['policy']
    settings = policy.get('protection', {})
    library = routes.filter_library()
    exceptions = set(settings.get('except', []))
    panel = box(True, 0, 'settings-group')
    panel.add_css_class('protection')
    head = box(style='section')
    head.append(Gtk.Image(icon_name='vz-shield-symbolic', pixel_size=20))
    head.append(label(tr('Реклама и трекеры'), 'caption'))
    status = label('', 'setting-detail', True)
    head.append(status)
    details = Gtk.Revealer()
    expand = Gtk.ToggleButton(label=tr('Настроить'), valign=Gtk.Align.CENTER)
    expand.connect('toggled', lambda b: details.set_reveal_child(b.get_active()))
    head.append(clickable(expand))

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
    panel.append(head)
    panel.append(details)
    body = box(True, 8, 'filter-details')
    details.set_child(body)
    hint = label(tr('Для всех приложений в TUN, включая прямой маршрут. Изменения — при переподключении.'))
    hint.set_wrap(True)
    hint.set_xalign(0)
    hint.add_css_class('muted')
    body.append(hint)
    grid = Gtk.Grid(column_homogeneous=True, column_spacing=22)
    body.append(grid)
    descriptions = {'ads': ('layers', 'DoubleClick, AdFox, Taboola'),
                    'analytics': ('pulse', 'Google Analytics, Яндекс Метрика, Hotjar'),
                    'video': ('screen', tr('Отдельные домены, не вставки в сам ролик')),
                    'telemetry': ('servers', tr('Отчёты о сбоях и диагностике'))}
    for i, (key, title) in enumerate(routes.FILTERS.items()):
        icon, detail = descriptions[key]
        control = switch(routes.filter_enabled(settings, key), lambda v, k=key: change(k, v))
        control.set_tooltip_text(tr(title))
        grid.attach(line(tr(title), detail, control, f'vz-{icon}-symbolic', detail), i % 2, i // 2, 1, 1)

    toolbar = box(spacing=6)
    search = Gtk.SearchEntry(hexpand=True, placeholder_text=tr('Поиск по библиотеке доменов'))
    toolbar.append(search)
    only_exceptions = Gtk.ToggleButton(label=tr('Исключения'), valign=Gtk.Align.CENTER)
    toolbar.append(clickable(only_exceptions))
    pages = label('', 'muted')
    toolbar.append(pages)
    back = button(tr('Назад'), lambda: show(page - 1), 'go-previous-symbolic')
    forward = button(tr('Далее'), lambda: show(page + 1), 'go-next-symbolic')
    toolbar.append(back)
    toolbar.append(forward)
    body.append(toolbar)
    results = box(True, 0)
    body.append(results)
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
            row.append(label(host, 'heading', True))
            row.append(label(tr(routes.FILTERS[category]), 'muted'))
            row.append(label(tr('Домен и поддомены') if kind == 'domain' else tr('Точный домен'), 'muted'))
            action = tr('Вернуть') if host in exceptions else tr('Исключить')
            row.append(button(action, lambda h=host: toggle(h), style='mini'))
            results.append(row)

    summary()
    show()
    search.connect('search-changed', lambda *_: show())
    only_exceptions.connect('toggled', lambda *_: show())
    return panel


def settings_page(window):
    prefs = window.prefs
    page = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
    content = box(True, 0, 'settings')
    page.set_child(content)
    language = dropdown(i18n.LANGUAGES.values(), list(i18n.LANGUAGES).index(i18n.language),
                        window.language_picker.set_selected)
    language.set_tooltip_text(tr('Язык интерфейса'))
    content.append(page_heading(tr('Настройки'), tr('Внешний вид, подключение и поведение в системе'), language))
    content.append(protection_panel(window))
    grid = Gtk.Grid(column_homogeneous=True, column_spacing=14, row_spacing=14)
    content.append(grid)

    def section(title, icon, column, row, action=None):
        rows = box(True, 0, 'settings-group')
        header = box(style='section')
        header.append(Gtk.Image(icon_name=f'vz-{icon}-symbolic', pixel_size=19))
        header.append(label(title, 'caption', True))
        if action:
            header.append(action)
        rows.append(header)
        grid.attach(rows, column, row, 1, 1)
        return rows

    def change(key, value):
        prefs[key] = value
        window.persist()
        if key == 'show_offline':
            window.render()
    def option(group, key, title, hint, icon, detail=''):
        group.append(line(title, hint, switch(prefs[key], lambda v: change(key, v)), icon, detail))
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
    actions.append(button(tr('Запомнить текущий'), remember, 'document-save-symbolic', 'tool'))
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

    appearance = section(tr('Оформление'), 'image', 0, 0)
    scenes = box(spacing=9, style='scenes')
    scenes.set_valign(Gtk.Align.CENTER)
    scenes.set_homogeneous(True)
    first = None
    for key, name in [('snow', tr('Сноуборд')), ('downhill', tr('Даунхилл'))]:
        choice = Gtk.ToggleButton()
        face = box(True, 5)
        picture = box(style='scene-' + key)
        picture.set_size_request(-1, 74)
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

    network = section(tr('Подключение'), 'shield', 1, 0,
                      button(tr('Сбросить DNS, MTU и порт'), reset, 'edit-undo-symbolic', 'mini'))
    network.append(line(tr('Режим'), tr('Отключись для смены режима'), window.mode, 'network-vpn-symbolic'))
    network.append(line(tr('DNS туннеля'), tr('Применяется при новом подключении TUN'), dns,
                        'vz-globe-symbolic', tr('Применяется при новом подключении TUN')))
    network.append(line('MTU', tr('Размер пакетов TUN, 1280–1500 байт'), mtu,
                        'vz-arrows-symbolic', tr('Размер пакетов TUN, 1280–1500 байт')))

    servers = section(tr('Сеть и серверы'), 'servers', 1, 1)
    servers.append(line(tr('Сервер для Wi-Fi'), tr('Выбирать при запуске в текущей сети'), actions,
                        'vz-wifi-symbolic', tr('Выбирать при запуске в текущей сети')))
    option(servers, 'show_offline', tr('Показывать недоступные'), tr('Серверы без ответа при последнем замере'),
           'vz-servers-symbolic', tr('Серверы без ответа при последнем замере'))

    endpoint = box(spacing=7)
    def copy_address():
        window.get_clipboard().set(f'127.0.0.1:{port.get_value_as_int()}')
        window.note.set_text(tr('Адрес SOCKS5 скопирован'))
    endpoint.append(port)
    endpoint.append(button(tr('Копировать адрес'), copy_address, 'edit-copy-symbolic', 'mini'))
    servers.append(line(tr('Локальный прокси'), None, endpoint, 'vz-direct-symbolic', 'SOCKS5 · 127.0.0.1'))

    desktop = section(tr('Рабочий стол'), 'screen', 0, 1)
    option(desktop, 'tray_close', tr('Закрывать в трей'), tr('Крестик скроет окно. Для остановки выбери «Выйти».'),
           'vz-tray-symbolic', tr('Крестик скроет окно. Для остановки выбери «Выйти».'))
    start = profiles.HOME.parent / 'autostart/vezdehod-next.desktop'
    def autostart(enabled):
        if enabled:
            start.parent.mkdir(parents=True, exist_ok=True)
            start.write_text('[Desktop Entry]\nType=Application\nName=Vezdehod Next\nExec=/usr/bin/vezdehod-next --tray\nIcon=vezdehod-next\n')
        else:
            start.unlink(missing_ok=True)
    desktop.append(line(tr('Автозапуск'), tr('В трее без автоматического подключения'),
                        switch(start.exists(), autostart), 'vz-bolt-symbolic', tr('В трее без автоматического подключения')))
    option(desktop, 'speed', tr('Скорость в панели'), tr('Загрузка через TUN рядом со значком'),
           'vz-speed-symbolic', tr('Загрузка через TUN рядом со значком'))
    content.append(label(tr('Вездеход Next') + ' 0.3.16   ·   Xray 26.11.9', 'versions', True))
    return page
