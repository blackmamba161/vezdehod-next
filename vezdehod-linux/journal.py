"""Live TUN usage, optional connection history and local client events."""
import copy
import os
import time
from collections import defaultdict
from pathlib import Path

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import GLib, Gtk, Pango

import routes
import manual
from i18n import tr
from profiles import Problem
from tray import rate, volume
from views import box, button, clickable, dropdown, label, page_heading, rule_icon, switch


def owner(row):
    name = routes.CODEX_EDITOR if row.get('service') == routes.CODEX_SERVICE else row['process']
    return name, row['pid'], row.get('started', 0)


def app_title(name):
    return {'code': 'VS Code', 'code-insiders': 'VS Code Insiders', 'codex': 'Codex',
            routes.CODEX_EDITOR: routes.CODEX_SERVICE}.get(name, name) or tr('Неизвестный процесс')


def matches(row, query):
    name, pid, _ = owner(row)
    return query in f"{name} {app_title(name)} {row['process']} {pid}".casefold()


def running_matches(query):
    # Only for an explicit name/PID search with no TUN data. Never read arguments.
    result = []
    for exe in Path('/proc').glob('[0-9]*/exe'):
        try:
            if exe.parent.stat().st_uid != os.getuid():
                continue
            path = str(exe.readlink()).removesuffix(' (deleted)')
            name = Path(path).name
            if query in (name.casefold(), app_title(name).casefold(), exe.parent.name):
                result.append((path, int(exe.parent.name)))
        except OSError:
            continue
    return sorted(result)


def direction(row):
    return 'vpn' if row['route'] == 'server' else row['route']


def usage_key(row):
    return (*owner(row), row['network'], row['route'])


def with_rates(snapshot, previous):
    # Measure at the router, not at GTK repaint time. A new socket created
    # between samples had zero bytes at the beginning of that interval.
    elapsed = snapshot['time'] - previous['time'] if previous else 0
    result = {}
    for field, key in [('usage', usage_key), ('connections', lambda row: row['id'])]:
        before = {key(row): row for row in previous[field]} if previous else {}
        result[field] = []
        for row in snapshot[field]:
            old = before.get(key(row), {})
            speeds = {k + '_rate': max(0, row[k] - old.get(k, 0)) / elapsed if elapsed > 0 else 0
                      for k in ('down', 'up')}
            result[field].append({**row, **speeds})
    return result


def total(rows):
    return {field: sum(row[field] for row in rows) for field in ('down_rate', 'up_rate', 'down', 'up', 'active')}


def active(row):
    return bool(row['active'] or row['down_rate'] or row['up_rate'])


def grouped_usage(rows, query='', route='all', protocol='all', live=True, order=0):
    groups = defaultdict(list)
    for row in rows:
        if route == 'block' and not row.get('blocked'):
            continue
        if route not in ('all', 'block') and direction(row) != route:
            continue
        if protocol != 'all' and row['network'] != protocol:
            continue
        if query and not matches(row, query):
            continue
        groups[owner(row)].append(row)
    result = []
    for process, parts in groups.items():
        parts.sort(key=lambda r: (r['route'], r['network']))
        summed = total(parts)
        if live and not active(summed) and not parts[0].get('blocked'):
            continue
        result.append((process, summed, parts))
    def sort_key(group):
        (name, pid, _), values, _ = group
        scores = (values['down_rate'] + values['up_rate'], values['down_rate'], values['up_rate'],
                  values['down'] + values['up'], values['active'])
        return -scores[order], name.casefold(), pid
    return sorted(result, key=sort_key)


def cell(text, width, style='journal-cell', align=1):
    value = label(text, style)
    value.set_xalign(align)
    value.set_ellipsize(Pango.EllipsizeMode.END)
    value.set_max_width_chars(1)
    value.set_size_request(width, -1)
    value.set_tooltip_text(text)
    return value


def route_name(route):
    return {'vpn': 'VPN', 'server': tr('Отдельный VPN'), 'direct': tr('Напрямую'), 'block': tr('Блокировка')}[route]


def route_badge(route):
    badge = label(route_name(route), 'route-badge')
    badge.add_css_class('route-' + ('vpn' if route == 'server' else route))
    badge.set_valign(Gtk.Align.CENTER)
    return badge


def route_strip(rows):
    strip = box(spacing=4)
    strip.set_size_request(154, -1)
    routes = {direction(r) for r in rows}
    for route in ('vpn', 'direct', 'block'):
        if route in routes:
            strip.append(route_badge(route))
    return strip


def endpoint_text(item):
    address = item['address'] or '—'
    if ':' in address:
        address = f'[{address}]'
    return f"{address}:{item['port']}"


def flow_state(item):
    if item['route'] == 'block':
        return tr('Блокировка')
    return tr('Открыто') if item['active'] else tr('Закрыто')


def rule_title(item):
    number = item['rule'] + 1
    return f"№{number} · {item['group']}" if item.get('group') else tr('Правило №{}', number)


def flow_badge(item, navigate=None):
    badge = box(True, 2)
    badge.set_size_request(140, -1)
    badge.set_valign(Gtk.Align.CENTER)
    route = route_badge(item['route'])
    if item.get('server_name'):
        route.set_text('VPN · ' + item['server_name'])
        route.set_tooltip_text(route.get_text())
        route.set_max_width_chars(16)
        route.set_ellipsize(Pango.EllipsizeMode.END)
    route.set_halign(Gtk.Align.START)
    badge.append(route)
    if item.get('reason'):
        text = manual.titles()[item['reason']]
        if item.get('until'):
            text = tr('До {}', time.strftime('%H:%M', time.localtime(item['until'])))
        elif item.get('scoped') and item['reason'] not in ('pid', 'process'):
            text = item['process']
        badge.append(cell(tr('Мой фильтр · {}', text), 140, 'muted', 0))
    elif item.get('category'):
        badge.append(cell(tr(routes.FILTERS[item['category']]), 140, 'muted', 0))
    elif item.get('rule') is not None:
        title = rule_title(item)
        if navigate:
            link = button('', lambda: navigate(item), style='route-source')
            link.set_child(cell(title, 140, 'muted', 0))
            link.set_tooltip_text(title)
            badge.append(link)
        else:
            badge.append(cell(title, 140, 'muted', 0))
    elif item['route'] == 'block':
        badge.append(cell(tr('Политика TUN'), 140, 'muted', 0))
    return badge


def menu_action(popover, icon, text, callback, style='process-history'):
    def activate():
        popover.popdown()
        callback()
    control = button('', activate, style=style)
    face = box(spacing=10)
    face.append(Gtk.Image(icon_name=icon, pixel_size=16))
    title = label(text, 'action-title', True)
    title.set_max_width_chars(40)
    title.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
    face.append(title)
    control.set_child(face)
    control.update_property([Gtk.AccessibleProperty.LABEL], [text])
    popover.get_child().append(control)
    return control


class JournalView:
    def __init__(self, window):
        self.window = window
        self.page = box(True, 0, 'main')
        self.page.add_css_class('journal-page')
        self.router = self.pending = self.previous = self.clearing = None
        self.paused_events = ()
        self.usage = []
        self.flows = []
        self.expanded = set()
        self.selected = None
        self.cache = {}
        self.positions = {}
        self.filter_domains = {}
        self.running = (None, [])
        self.mode = 0
        self.flow_limit = 16
        self.stale = False
        self.ready_for_speed = False
        self.pause = Gtk.ToggleButton(label=tr('Пауза'), valign=Gtk.Align.CENTER)
        self.pause.connect('toggled', self.pause_changed)
        self.status = label('', 'setting-detail')
        self.manage = button(tr('Мои блокировки'), window.manual.show, style='rule-link')
        self.page.append(page_heading(tr('Журнал'), tr('Трафик приложений внутри TUN'), self.manage,
                                      self.status, clickable(self.pause)))
        self.meters = {}
        summary = box(spacing=12, style='traffic-overview')
        summary.set_homogeneous(True)
        for key, title, icon in [('all', tr('Весь TUN'), 'pulse'), ('vpn', tr('Через VPN'), 'shield'),
                                 ('direct', tr('Напрямую'), 'direct')]:
            tile = box(True, 6, 'traffic-tile')
            tile.add_css_class('traffic-' + key)
            legend = box(spacing=7)
            legend.append(Gtk.Image(icon_name=f'vz-{icon}-symbolic', pixel_size=17))
            legend.append(label(title, 'heading', True))
            tile.append(legend)
            speeds = box(spacing=8)
            down, up = label('—', 'traffic-down', True), label('—', 'traffic-up', True)
            speeds.append(down)
            speeds.append(up)
            tile.append(speeds)
            amount = label('', 'setting-detail', True)
            tile.append(amount)
            self.meters[key] = (down, up, amount)
            summary.append(tile)
        self.page.append(summary)
        bar = box(spacing=5, style='filters')
        self.tabs = []
        for index, name in enumerate((tr('Сейчас'), tr('Соединения'), tr('События'))):
            tab = Gtk.ToggleButton(label=name)
            if self.tabs:
                tab.set_group(self.tabs[0])
            else:
                tab.set_active(True)
            tab.connect('toggled', self.tab_changed, index)
            self.tabs.append(tab)
            bar.append(clickable(tab))
        bar.append(label('', expand=True))
        self.record = switch(window.journal_router is not None, window.set_journal)
        self.record.set_tooltip_text(tr('До 128 записей в памяти. Домены исключены из отчёта. Выключение удаляет записи соединений.'))
        bar.append(label(tr('Запись адресов'), 'muted'))
        bar.append(self.record)
        self.clear = button(tr('Очистить журнал'), window.clear_journal, style='journal-clear')
        self.clear.set_tooltip_text(tr('Удалить историю и неактивные процессы, обнулить трафик журнала. Соединения и блокировки сохранятся.'))
        bar.append(self.clear)
        self.page.append(bar)
        tools = box(spacing=7, style='journal-tools')
        self.search = Gtk.SearchEntry(hexpand=True)
        self.search.connect('search-changed', self.filter_changed)
        tools.append(self.search)
        self.route = dropdown([tr('Все маршруты'), tr('Через VPN'), tr('Напрямую'), tr('Блокировки')])
        self.protocol = dropdown(['TCP + UDP', 'TCP', 'UDP'])
        self.order = dropdown([tr('Без скачков'), tr('По скорости'), tr('По приёму'), tr('По отдаче'),
                               tr('По объёму'), tr('По соединениям')])
        for control in (self.route, self.protocol, self.order):
            control.connect('notify::selected', self.filter_changed)
            tools.append(control)
        self.live = Gtk.CheckButton(label=tr('Активные'))
        self.live.connect('toggled', self.filter_changed)
        tools.append(self.live)
        self.page.append(tools)
        self.chip = button('', self.unselect, style='process-chip')
        self.chip.set_halign(Gtk.Align.START)
        self.chip.set_visible(False)
        self.page.append(self.chip)
        self.head = box(spacing=10, style='columns')
        self.page.append(self.head)
        self.scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.rows = box(True, 0, 'traffic-rows')
        self.scroll.set_child(self.rows)
        self.page.append(self.scroll)
        self.hint = label('', 'journal-hint', True)
        self.page.append(self.hint)
        self.page.connect('map', self.mapped)
        self.page.connect('unmap', self.unmapped)
        self.tab_changed(self.tabs[0], 0)

    def mapped(self, *_):
        self.refresh()
        self.sample()

    def unmapped(self, *_):
        self.pending = None
        self.previous = None
        self.ready_for_speed = False
        self.usage = []
        self.flows = []
        self.discard_rows()
        self.pause.set_active(False)

    def discard_rows(self):
        self.cache.clear()
        while (item := self.rows.get_first_child()) is not None:
            self.rows.remove(item)

    def pause_changed(self, control):
        control.set_label(tr('Продолжить') if control.get_active() else tr('Пауза'))
        if control.get_active():
            self.pending = None
            self.paused_events = tuple(self.window.events)
        else:
            self.paused_events = ()
            self.previous = None
            self.ready_for_speed = False
            self.usage = []
            self.flows = []
            self.sample()
        self.refresh()

    def filter_changed(self, *_):
        self.flow_limit = 16
        self.scroll.get_vadjustment().set_value(0)
        self.refresh()

    def tab_changed(self, tab, index):
        if not tab.get_active():
            return
        self.mode = index
        self.selected = None
        self.chip.set_visible(False)
        self.route.set_visible(index != 2)
        self.protocol.set_visible(index != 2)
        self.order.set_visible(index == 0)
        self.live.set_visible(index != 2)
        self.live.set_active(False)
        self.search.set_text('')
        self.search.set_placeholder_text((tr('Приложение или PID'), tr('Приложение, домен, IP или PID'), tr('Поиск по событиям'))[index])
        while (child := self.head.get_first_child()) is not None:
            self.head.remove(child)
        if index == 0:
            self.head.append(label(tr('Приложение'), 'caption', True))
            for title, width in [(tr('Маршрут'), 154), (tr('Открыто'), 65), ('↓ '+tr('Приём'), 100),
                                 ('↑ '+tr('Отдача'), 100), (tr('Объём'), 100)]:
                self.head.append(cell(title, width, 'caption', 0 if width == 154 else 1))
        else:
            self.head.append(cell(tr('Время'), 70, 'caption', 0))
            if index == 1:
                self.head.append(cell(tr('Приложение'), 161, 'caption', 0))
                self.head.append(label(tr('Назначение'), 'caption', True))
                self.head.append(cell(tr('Маршрут'), 140, 'caption', 0))
                self.head.append(cell(tr('Трафик'), 118, 'caption'))
                self.head.append(cell('', 26))
            else:
                self.head.append(label(tr('Событие'), 'caption', True))
        self.filter_changed()

    def unselect(self):
        self.selected = None
        self.chip.set_visible(False)
        self.filter_changed()

    def connections(self, key):
        self.tabs[1].set_active(True)
        self.selected = key
        self.route.set_selected(0)
        self.protocol.set_selected(0)
        self.chip.set_label(f"{app_title(key[0])} · PID {key[1] or '—'}   ×")
        self.chip.set_visible(True)
        self.filter_changed()

    def expire(self, seconds):
        if not seconds:
            return
        cutoff = time.time() - seconds
        events = self.window.events
        changed = False
        while events and events[0][0] <= cutoff:
            events.popleft()
            changed = True
        if self.paused_events and self.paused_events[0][0] <= cutoff:
            self.paused_events = tuple(e for e in self.paused_events if e[0] > cutoff)
            changed = True
        expired = {r['id'] for r in self.flows if r['time'] <= cutoff}
        if expired:
            self.flows = [r for r in self.flows if r['id'] not in expired]
            self.expanded.difference_update(expired)
            if self.previous:
                self.previous['connections'] = [r for r in self.previous['connections'] if r['id'] not in expired]
        if changed or expired:
            self.refresh()

    def clear_history(self, router):
        self.pending = None
        self.paused_events = ()
        self.running = (None, [])
        self.previous = None
        self.ready_for_speed = False
        self.selected = None
        self.chip.set_visible(False)
        self.reset_details()
        if not router or router is not self.router or self.clearing:
            return
        self.clear.set_sensitive(False)
        self.clearing = self.window.probes.submit(router.traffic, reset=True)
        def finish(future):
            if self.clearing is not future or self.window.exiting:
                return
            self.clearing = None
            self.clear.set_sensitive(True)
            try:
                snapshot = future.result()
            except (Problem, OSError, ValueError):
                self.stale = True
                self.refresh()
                Gtk.AlertDialog(message=tr('Не удалось сбросить счётчики журнала.')).show(self.window)
                return
            kept = {owner(row) for row in snapshot['usage']}
            self.positions = {key: i for i, key in enumerate(k for k in self.positions if k in kept)}
            if self.page.get_mapped():
                self.accept_snapshot(snapshot)
        self.clearing.add_done_callback(lambda future: GLib.idle_add(finish, future))

    def reset_details(self):
        self.flows = []
        if self.previous:
            self.previous['connections'] = []
        self.expanded = {k for k in self.expanded if isinstance(k, tuple)}
        self.discard_rows()
        self.refresh()

    def sync_router(self, router):
        if self.router is not router:
            self.router = router
            self.clearing = None
            self.clear.set_sensitive(True)
            self.positions.clear()
            self.filter_domains = {}
            if router and isinstance(self.window.active_prefs, dict):
                protection = self.window.active_prefs.get('policy', {}).get('protection', {})
                self.filter_domains = {host: (category, kind) for host, category, kind in routes.active_filters(protection)}
            self.running = (None, [])
            self.pending = None
            self.previous = None
            self.ready_for_speed = False
            self.usage = []
            self.flows = []
            self.expanded.clear()
            self.discard_rows()
            self.selected = None
            self.chip.set_visible(False)
            self.stale = False
            self.pause.set_active(False)
        self.record.set_sensitive(router is not None and not self.window.busy)
        self.pause.set_sensitive(router is not None)
        self.refresh()

    def sample(self):
        if (self.pending or self.clearing or not self.router or self.pause.get_active()
                or not self.page.get_mapped() or self.window.exiting):
            return
        # The control and traffic sockets are independent. Never accept addresses
        # sampled before the router acknowledged the last clear/enable command.
        router, version = self.router, self.window.journal_confirmed
        query = self.search.get_text().strip().casefold() if self.mode == 0 else ''
        def read():
            snapshot = router.traffic()
            if query and not any(matches(row, query) for row in snapshot['usage']):
                snapshot['running'] = query, running_matches(query)
            return snapshot
        self.pending = self.window.probes.submit(read)
        def deliver(future):
            if self.pending is future:
                self.ready(router, version, future)
        self.pending.add_done_callback(lambda future: GLib.idle_add(deliver, future))

    def ready(self, router, version, future):
        self.pending = None
        w = self.window
        if (w.exiting or w.journal is not self or self.router is not router or not self.page.get_mapped()
                or not w.session or w.session.router is not router or self.pause.get_active()):
            return
        try:
            snapshot = future.result()
        except (Problem, OSError, ValueError):
            self.stale = True
            self.previous = None
            self.ready_for_speed = False
            self.refresh()
            return
        if w.journal_router is not router or version != w.journal_version:
            snapshot['connections'] = []
        elif w.prefs.get('journal_ttl'):
            cutoff = time.time() - w.prefs['journal_ttl']
            snapshot['connections'] = [r for r in snapshot['connections'] if r['time'] > cutoff]
        history = getattr(w.session, 'route_history', {})
        for item in snapshot['connections']:
            index = str(item['index'])
            hits, paths, items = history.get(item.get('revision', 0), ({} if history else w.session.hit_map, {}, []))
            item['rule'] = hits.get(index)
            if index in paths:
                path = item['rule_path'] = paths[index]
                source = items[path[0]]
                if len(path) > 1:
                    source = source['items'][path[1]]
                if len(path) == 3:
                    item['group'] = source['value']
                if item['route'] == 'server':
                    node = source.get('default_server' if source['target'] == 'mixed' else 'server')
                    item['server_name'] = w.active_prefs.get('rule_nodes', {}).get(node, {}).get('name')
            if item['route'] == 'block' and index in hits and item['rule'] is None:
                host = item['domain']
                while host:
                    match = self.filter_domains.get(host)
                    if match and (match[1] == 'domain' or host == item['domain']):
                        item['category'], item['filter_host'] = match[0], host
                        break
                    host = host.partition('.')[2]
        self.accept_snapshot(snapshot)

    def accept_snapshot(self, snapshot):
        self.running = snapshot.pop('running', (None, []))
        self.ready_for_speed = self.previous is not None
        sampled = with_rates(snapshot, self.previous)
        self.usage, self.flows = sampled['usage'], sampled['connections']
        # Router snapshots come from a Go map, not a stable sequence. Rank once
        # per PID/service, even if a search or protocol filter currently hides it.
        new = [r for r in self.usage if owner(r) not in self.positions]
        for key, _, _ in grouped_usage(new, live=False, order=3):
            self.positions[key] = len(self.positions)
        self.expanded.intersection_update({owner(r) for r in self.usage} | {r['id'] for r in self.flows})
        self.previous = snapshot
        self.stale = False
        self.refresh()

    def toggle(self, key):
        self.expanded.symmetric_difference_update([key])
        self.refresh()

    def manual_changed(self):
        self.pending = None
        for row in self.usage:
            row['blocked'] = any(manual.applies(entry, row) for entry in self.window.manual.items)
        self.discard_rows()
        self.refresh()
        self.sample()

    def confirm_pid(self, item):
        router = self.router
        detail = tr('Закроются соединения всех сервисов этого PID в TUN. Новые соединения будут заблокированы до разблокировки, завершения процесса или отключения VPN.')
        if item['process'] in ('code', 'code-insiders'):
            detail += '\n' + tr('Это может прервать чат и другие расширения VS Code.')
        dialog = Gtk.AlertDialog(message=tr('Заблокировать {} · PID {}?', app_title(item['process']), item['pid']),
                                 detail=detail, buttons=[tr('Отмена'), tr('Заблокировать процесс')],
                                 cancel_button=0, default_button=0)
        def confirmed(source, result):
            if source.choose_finish(result) == 1 and self.router is router:
                self.window.manual.add(manual.create('pid', process=item['process'], source=item))
        dialog.choose(self.window, None, confirmed)

    def navigate(self, item):
        w = self.window
        history = getattr(w.session, 'route_history', {})
        source = history.get(item.get('revision', 0))
        index = item['rule']
        if history and not source:
            w.note.set_text(tr('Список правил изменился после подключения.'))
            return
        if source:
            old = source[2][index]
            current = w.rules.items
            if index >= len(current) or current[index] != old:
                matches = [i for i, rule in enumerate(current) if rule == old]
                if len(matches) != 1:
                    w.note.set_text(tr('Список правил изменился после подключения.'))
                    return
                index = matches[0]
        w.rules.reveal_rule(index, item.get('rule_path', ())[1:])

    def process_path(self, row):
        if row.get('path'):
            return row['path']
        if row.get('pid') and row.get('started'):
            return next((flow['path'] for flow in self.flows if flow.get('path') and
                         flow['process'] == row['process'] and owner(flow)[1:] == owner(row)[1:]), '')
        return ''

    def open_app(self, item):
        view = self.window.rules
        self.window.stack.set_visible_child_name('rules')
        path = self.process_path(item) or item['process']
        for i, rule in enumerate(view.items):
            if routes.process_matches(rule, path):
                view.reveal_rule(i)
                return
        self.route_editor(item, 'mixed', True)

    def route_editor(self, row, requested=None, whole=False):
        w = self.window
        router = self.router
        policy = copy.deepcopy(w.prefs['policy'])
        items = policy['items']
        process = row['process']
        path = self.process_path(row) or process
        if path == process and process and any(
                name.startswith('/') and Path(name).name == process
                for r in items if r['kind'] == 'process' and r['on']
                for name in (r['value'], *r.get('aliases', []))):
            Gtk.AlertDialog(message=tr('Есть правило по пути. Выбери записанное соединение приложения.')).show(w)
            return
        row = dict(row, path=path)
        host, ip = row.get('domain', ''), row.get('address', '')
        options = []
        if not whole and host:
            options.extend([('domain', host, tr('Точный домен')), ('suffix', host, tr('Домен и поддомены'))])
            parent = routes.parent_domain(host)
            if parent:
                options.append(('suffix', parent, '*.' + parent))
        if not whole and ip:
            options.append(('ip', ip, ip))
        if process:
            options.append(('process', process, tr('Всё приложение') + ' · ' + process))
        if not options:
            return
        parents = [(i, f"№{i+1} · " + r['value']) for i, r in enumerate(items)
                   if r['on'] and routes.process_matches(r, path)]
        if process and not parents:
            parents.append(('app', process))
        parents.extend((i, f"№{i+1} · " + tr(routes.ANY_APP)) for i, r in enumerate(items) if r['kind'] == 'any' and r['on'])
        parents.append(('any', tr('Любое приложение · новое правило')))
        try:
            hit, current = routes.lookup(items, host, path, ip)
        except ValueError:
            row['domain'] = host = ''
            options = [opt for opt in options if opt[0] in ('ip', 'process')]
            if not options:
                return
            hit, current = routes.lookup(items, host, path, ip)
        if not whole and hit and items[hit[0]]['kind'] == 'any' and not process:
            parents.sort(key=lambda pair: pair[0] != hit[0])
        targets = dict(routes.TARGETS)
        if whole:
            targets['mixed'] = routes.MIXED
        servers = {None: tr('Текущий сервер')}
        for sub in w.subs:
            servers.update((n['id'], n['name']) for n in sub['nodes'])
        ids = list(servers)
        if not current and not process and policy.get('unknown', 'vpn' if policy['default'] == 'direct' else 'default') != 'default':
            current = {'target': policy.get('unknown', 'vpn')}
        current = current or {'target': policy['default']}
        if current['target'] == 'direct' and policy.get('strict'):
            current = {'target': 'vpn'}
        initial = 'vpn' if requested == 'server' else requested or current['target']
        dialog = Gtk.Window(title=tr('Настроить правило…').rstrip('…'), transient_for=w, modal=True,
                            default_width=510, resizable=False, destroy_with_parent=True)
        form = box(True, 9, 'manual-form')
        dialog.set_child(form)
        title = label(host or ip or app_title(process), 'heading', True)
        title.set_max_width_chars(55)
        form.append(title)
        form.append(label(f"{app_title(process)}  ·  PID {row['pid'] or '—'}", 'muted', True))
        def field(text, choices, index=0):
            line = box(spacing=10)
            caption = label(text, 'setting-detail')
            caption.set_xalign(0)
            caption.set_size_request(132, -1)
            line.append(caption)
            control = dropdown(choices, index)
            control.set_hexpand(True)
            line.append(control)
            form.append(line)
            return control
        scope = field(tr('Область'), [v[:44] for _, _, v in options])
        parent = field(tr('Правило'), [v[:44] for _, v in parents])
        group = field(tr('Группа'), [])
        name = Gtk.Entry(placeholder_text=tr('Название группы'), max_length=60, margin_start=142)
        form.append(name)
        action = field(tr('Маршрут'), [tr(v) for v in targets.values()], list(targets).index(initial))
        pinned = current.get('server') if requested in (None, 'server') else None
        server = field(tr('VPN-сервер'), [v[:44] for v in servers.values()], ids.index(pinned) if pinned in ids else 0)
        server.set_enable_search(True)
        preview = label('', 'heading', True)
        preview.set_max_width_chars(54)
        form.append(preview)
        notice = label('', 'setting-detail')
        notice.set_wrap(True)
        notice.set_xalign(0)
        notice.set_max_width_chars(55)
        form.append(notice)
        consent = Gtk.CheckButton(label=tr('Изменить приоритет'))
        form.append(consent)
        footer = box()
        footer.set_halign(Gtk.Align.END)
        footer.append(button(tr('Отмена'), dialog.destroy))
        submit = button(tr('Сохранить и применить'), lambda: update(apply=True), style='blue')
        footer.append(submit)
        form.append(footer)
        groups = []
        def update(*_, apply=False):
            if group.get_selected() >= len(groups):
                return
            kind, value, _ = options[scope.get_selected()]
            app = kind == 'process'
            dest = parents[0 if app else parent.get_selected()][0]
            selected = None if app else groups[group.get_selected()]
            parent.get_parent().set_visible(not app)
            group.get_parent().set_visible(not app)
            name.set_visible(selected == 'new')
            target = list(targets)[action.get_selected()]
            ident = ids[server.get_selected()] if target == 'vpn' else None
            server.get_parent().set_visible(target == 'vpn')
            before = tr(routes.MIXED) if whole and hit and items[hit[0]]['target'] == 'mixed' else tr(routes.TARGETS[current['target']])
            if current.get('server') and not whole:
                before = servers.get(current['server'], tr('Сервер недоступен'))
            after = servers[ident] if ident else tr(targets[target])
            preview.set_text(tr('Было: {}   →   Станет: {}', before, after))
            submit.set_sensitive(False)
            consent.set_visible(False)
            try:
                live = (w.active_prefs or {}).get('policy', {})
                if (not router or not w.session or w.session.router is not router or w.journal is not self or
                        policy != w.prefs['policy'] or live.get('items') != items):
                    raise ValueError(tr('Список правил изменился после подключения.'))
                if not live.get('enabled') or not policy.get('enabled'):
                    raise ValueError(tr('Включи «По правилам» и переподключи TUN.'))
                if any(manual.applies(entry, row) for entry in w.manual.items) or routes.blocked_by(live.get('protection', {}), host):
                    raise ValueError(tr('Сначала сними блокировку или добавь исключение в фильтрах.'))
                if requested == 'server' and target == 'vpn' and not ident:
                    raise ValueError(tr('Выбери отдельный VPN-сервер.'))
                if selected == 'new':
                    selected = routes.named_group(name.get_text(), target, ident)
                draft, warnings, conflict = routes.plan(live, row, kind, value, target, ident, dest, selected)
                if app:
                    warnings.append(tr('Все процессы и псевдонимы этого приложения.'))
                    if target == 'mixed':
                        warnings.append(tr('Добавь условия в «Правилах».'))
                elif dest == 'any' or isinstance(dest, int) and items[dest]['kind'] == 'any':
                    warnings.append(tr('Все приложения'))
                elif dest == 'app':
                    warnings.append(tr('Остальной трафик приложения: {}', tr(routes.TARGETS[live['default']])))
                else:
                    warnings.append(tr('Остальные условия сохранятся.'))
                if kind == 'ip':
                    warnings.append(tr('IP может обслуживать несколько сайтов.'))
                if kind == 'suffix':
                    warnings.append('*.' + value)
                consent.set_visible(conflict)
                notice.set_text(' · '.join(warnings))
                allowed = not conflict or consent.get_active()
                submit.set_sensitive(allowed)
                if apply and allowed:
                    if draft != items:
                        w.apply_items(draft)
                    dialog.destroy()
                    if target == 'mixed':
                        w.stack.set_visible_child_name('rules')
            except ValueError as exc:
                notice.set_text(str(exc))
        def choose(*_):
            if group.get_selected() >= len(groups):
                return
            selected = groups[group.get_selected()]
            if isinstance(selected, int):
                rule = items[parents[parent.get_selected()][0]]['items'][selected]
                action.set_selected(list(targets).index(rule['target']))
                server.set_selected(ids.index(rule['server']) if rule.get('server') in servers and rule.get('server') else 0)
            consent.set_active(False)
            update()
        def refresh_groups(*_):
            dest = parents[parent.get_selected()][0]
            choices = {None: tr('Без группы')}
            if isinstance(dest, int):
                for i, child in enumerate(items[dest].get('items', [])):
                    if child['kind'] == 'group' and child['on']:
                        choices[i] = child['value'] + ' · ' + tr(routes.TARGETS[child['target']])
            choices['new'] = tr('Новая группа…')
            groups.clear()
            group.set_model(Gtk.StringList.new(list(choices.values())))
            groups.extend(choices)
            if (len(hit) == 3 and hit[0] == dest and hit[1] in groups and initial == current['target'] and
                    current.get('server') == pinned and options[scope.get_selected()][:2] == (current['kind'], current['value'])):
                group.set_selected(groups.index(hit[1]))
            choose()
        parent.connect('notify::selected', refresh_groups)
        scope.connect('notify::selected', refresh_groups)
        group.connect('notify::selected', choose)
        name.connect('changed', update)
        action.connect('notify::selected', update)
        server.connect('notify::selected', update)
        consent.connect('toggled', update)
        refresh_groups()
        dialog.present()
        return dialog

    def process_actions(self, parent, key, item):
        if not item['process']:
            return button(tr('Все соединения процесса'), lambda: self.connections(key), style='mini')
        popover = Gtk.Popover(has_arrow=False, halign=Gtk.Align.END)
        actions = box(True, 2, 'process-options')
        popover.set_child(actions)
        manager = self.window.manual
        menu_action(popover, 'vz-pulse-symbolic', tr('Все соединения процесса'), lambda: self.connections(key))
        for title, icon, target in [(tr('Всё приложение через VPN'), 'vz-shield-symbolic', 'vpn'),
                                    (tr('Всё приложение напрямую'), 'vz-direct-symbolic', 'direct'),
                                    (tr('Смешанная маршрутизация'), 'vz-layers-symbolic', 'mixed'),
                                    (tr('Назначить VPN-сервер…'), 'vz-servers-symbolic', 'server')]:
            menu_action(popover, icon, title, lambda t=target: self.route_editor(item, t, True))
        menu_action(popover, 'vz-rules-symbolic', tr('Открыть правила приложения'), lambda: self.open_app(item))
        menu_action(popover, 'edit-copy-symbolic', tr('Копировать имя процесса'),
                    lambda: self.window.get_clipboard().set(item['process']))
        actions.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        matches = {r['kind']:r for r in manager.items if manual.applies(r, item)}
        if 'process' in matches:
            menu_action(popover, 'changes-allow-symbolic', tr('Снять фильтр приложения'),
                        lambda: manager.remove(matches['process']), 'process-allow')
        else:
            menu_action(popover, 'vz-shield-symbolic', tr('Добавить приложение в фильтры…'),
                        lambda: manager.editor('process', item))
        if key[1] and key[2]:
            if 'pid' in matches:
                parent.block_button = menu_action(popover, 'changes-allow-symbolic', tr('Разблокировать PID'),
                                                  lambda: manager.remove(matches['pid']), 'process-allow')
            else:
                parent.block_button = menu_action(popover, 'action-unavailable-symbolic',
                                                  tr('Блокировать процесс · PID {}', key[1]),
                                                  lambda: self.confirm_pid(item), 'process-block')
        menu = Gtk.MenuButton(label=tr('Действия'), popover=popover, always_show_arrow=True)
        menu.add_css_class('process-actions')
        return clickable(menu)

    def destination_menu(self, item):
        w = self.window
        popover = Gtk.Popover(has_arrow=False, halign=Gtk.Align.END)
        def populate(*_):
            actions = box(True, 2, 'process-options')
            popover.set_child(actions)
            title = label(item['domain'] or item['address'] or '—', 'heading', True)
            title.set_max_width_chars(36)
            title.set_margin_start(10)
            actions.append(title)
            current = item['route']
            route = item.get('server_name') or route_name(current)
            rule = rule_title(item) if item.get('rule') is not None else ''
            if (w.session and getattr(w.session, 'revision', 0) != item.get('revision', 0)
                    and not item.get('category') and not item.get('reason')):
                live = w.active_prefs['policy']
                try:
                    path, match = routes.lookup(live['items'], item['domain'], item.get('path') or item['process'], item['address'])
                except ValueError:
                    path, match = (), {'target': current}
                default = live['default']
                if not item['process']:
                    unknown = live.get('unknown', 'vpn' if default == 'direct' else 'default')
                    if unknown != 'default':
                        default = unknown
                match = match or {'target': default}
                current = 'server' if match.get('server') else match['target']
                if current == 'direct' and live.get('strict'):
                    current = 'vpn'
                route = w.active_prefs.get('rule_nodes', {}).get(match.get('server'), {}).get('name') or route_name(current)
                rule = tr('Правило №{}', path[0]+1) if path else ''
            detail = ' · '.join(filter(None, (app_title(item['process']), route, rule)))
            subtitle = label(detail, 'muted', True)
            subtitle.set_max_width_chars(42)
            subtitle.set_margin_start(10)
            actions.append(subtitle)
            actions.append(Gtk.Separator())
            if item['domain'] or item['address']:
                for text, icon, target in [(tr('Направить через VPN'), 'vz-shield-symbolic', 'vpn'),
                                           (tr('Направить напрямую'), 'vz-direct-symbolic', 'direct'),
                                           (tr('Выбрать VPN-сервер…'), 'vz-servers-symbolic', 'server'),
                                           (tr('Настроить правило…'), 'vz-rules-symbolic', None)]:
                    control = menu_action(popover, icon, text, lambda t=target: self.route_editor(item, t))
                    if target == current:
                        control.get_child().append(Gtk.Image(icon_name='object-select-symbolic', pixel_size=15))
            if item.get('rule') is not None:
                menu_action(popover, 'vz-rules-symbolic', tr('Перейти к правилу №{}', item['rule']+1),
                            lambda: self.navigate(item))
            actions.append(Gtk.Separator())
            for entry in w.manual.items:
                if manual.applies(entry, item):
                    title = tr('Снять: {}', manual.target(entry))
                    if entry['kind'] not in ('pid', 'process'):
                        title += ' · ' + manual.scope(entry)
                    menu_action(popover, 'changes-allow-symbolic', title, lambda e=entry: w.manual.remove(e), 'process-allow')
            if item.get('filter_host'):
                host = item['filter_host']
                def exclude():
                    dialog = Gtk.AlertDialog(message=tr('Исключить {} из библиотеки?', host),
                        detail=tr('Для всех приложений. Изменение вступит в силу после переподключения.'),
                        buttons=[tr('Отмена'), tr('Исключить')], cancel_button=0, default_button=0)
                    def finish(source, result):
                        if source.choose_finish(result) == 1:
                            w.exclude_domain(host)
                    dialog.choose(w, None, finish)
                if host not in w.prefs['policy'].get('protection', {}).get('except', []):
                    menu_action(popover, 'list-add-symbolic', tr('Добавить в исключения'), exclude)
            if item['domain'] or item['address']:
                menu_action(popover, 'list-add-symbolic', tr('Добавить в фильтры…'),
                            lambda: w.manual.editor('domain' if item['domain'] else 'ip', item))
                actions.append(Gtk.Separator())
            if item['domain']:
                menu_action(popover, 'edit-copy-symbolic', tr('Копировать домен'), lambda: w.get_clipboard().set(item['domain']))
            if item['address']:
                menu_action(popover, 'edit-copy-symbolic', tr('Копировать IP'), lambda: w.get_clipboard().set(item['address']))
            if not actions.get_first_child():
                menu_action(popover, 'vz-shield-symbolic', tr('Мои блокировки'), w.manual.show)
        popover.connect('show', populate)
        menu = Gtk.MenuButton(icon_name='view-more-symbolic', popover=popover, valign=Gtk.Align.CENTER)
        menu.add_css_class('destination-menu')
        menu.update_property([Gtk.AccessibleProperty.LABEL], [tr('Фильтры и действия')])
        return clickable(menu)

    def process_row(self, key, parts):
        parent = box(True, 0)
        main = box(spacing=10)
        main.append(Gtk.Image(icon_name='pan-down-symbolic' if key in self.expanded else 'pan-end-symbolic', pixel_size=13))
        main.append(rule_icon({'kind':'process', 'value':'codex' if parts[0].get('service') else key[0]}))
        caption = box(True, 2)
        caption.append(label(app_title(key[0]), 'heading', True))
        prefix = app_title(parts[0]['process']) + ' · ' if parts[0].get('service') else ''
        transport = ' / '.join(sorted({r['network'].upper() for r in parts}))
        caption.append(label(f"{prefix}PID {key[1] or '—'}  ·  {transport}", 'muted', True))
        main.append(caption)
        parent.badges = route_strip([{'route': 'block'}] if parts[0].get('blocked') else parts)
        main.append(parent.badges)
        parent.metrics = [cell('', 65), cell('', 100, 'traffic-down'), cell('', 100, 'traffic-up'), cell('', 100)]
        for value in parent.metrics:
            main.append(value)
        choose = button('', lambda: self.toggle(key), style='traffic-row')
        choose.set_child(main)
        parent.append(choose)
        if key in self.expanded:
            detail = box(True, 6, 'traffic-detail')
            header = box(spacing=8)
            parent.summary = label('', 'setting-detail', True)
            header.append(parent.summary)
            header.append(self.process_actions(parent, key, parts[0]))
            detail.append(header)
            breakdown = box(True, 4)
            if self.record.get_active():
                columns = box(spacing=10, style='destination-head')
                columns.append(label(tr('Сайт и IP'), 'caption', True))
                columns.append(cell(tr('Время'), 115, 'caption', 0))
                columns.append(cell(tr('Маршрут'), 140, 'caption', 0))
                columns.append(cell(tr('Приём'), 108, 'caption'))
                columns.append(cell(tr('Отдача'), 108, 'caption'))
                columns.append(cell('', 26))
                detail.append(columns)
                parent.destinations = box(True, 0)
                parent.address_rows = {}
                detail.append(parent.destinations)
                parent.limit = 5
                def show_more():
                    parent.limit += 5
                    self.refresh()
                parent.more = button('', show_more, style='mini')
                parent.more.set_halign(Gtk.Align.START)
                detail.append(parent.more)
                expander = Gtk.Expander(label=tr('По маршрутам и протоколам'))
                expander.set_child(breakdown)
                detail.append(expander)
            else:
                detail.append(breakdown)
            for item in parts:
                row = box(spacing=10)
                row.append(route_badge(item['route']))
                row.append(label(item['network'].upper(), 'muted', True))
                for _ in range(2):
                    value = cell('', 198)
                    parent.metrics.append(value)
                    row.append(value)
                breakdown.append(row)
            parent.append(detail)
        return parent

    def show_destinations(self, parent, entries, opened):
        if not self.record.get_active():
            parent.summary.set_text(tr('Для доменов и IP включи «Запись адресов».'))
            return
        known = sum(bool(r['active'] and r['address']) for r in entries)
        summary = tr('Открыто сейчас: {} · Из них с адресом: {} · Записей в журнале: {}', opened, known, len(entries))
        parent.summary.set_text(summary)
        parent.summary.set_tooltip_text(summary)
        remaining = len(entries) - parent.limit
        parent.more.set_visible(remaining > 0)
        if remaining > 0:
            parent.more.set_label(tr('Показать ещё {} · осталось {}', min(5, remaining), remaining))
        entries = entries[:parent.limit]
        items = parent.address_rows
        rows = parent.destinations
        keys = {r['id'] for r in entries} or {None}
        for key in items.keys() - keys:
            rows.remove(items.pop(key))
        if not entries and None not in items:
            empty = label(tr('Нет записей. Открой новое соединение после включения записи.'), 'setting-detail', True)
            empty.set_tooltip_text(empty.get_text())
            items[None] = empty
            rows.append(empty)
        for r in entries:
            key = r['id']
            if key not in items:
                row = box(spacing=10, style='destination-row')
                endpoint = box(True, 2)
                for text, style in [(r['domain'] or tr('Домен неизвестен'), 'heading'), (endpoint_text(r), 'journal-time')]:
                    value = label(text, style, True)
                    value.set_selectable(True)
                    value.set_tooltip_text(text)
                    endpoint.append(value)
                site = box(spacing=7)
                site.append(rule_icon({'kind': 'domain', 'value': r['domain']}))
                site.append(endpoint)
                row.append(site)
                info = box(True, 2)
                info.append(cell(time.strftime('%H:%M:%S', time.localtime(r['time'])), 115, 'journal-time', 0))
                row.state = cell('', 115, 'muted', 0)
                info.append(row.state)
                row.append(info)
                row.append(flow_badge(r, self.navigate))
                row.values = []
                for style in ('traffic-down', 'traffic-up'):
                    column = box(True, 2)
                    for css in (style, 'muted'):
                        value = cell('', 108, css)
                        row.values.append(value)
                        column.append(value)
                    row.append(column)
                row.append(self.destination_menu(r))
                items[key] = row
                rows.append(row)
            row = items[key]
            state = r['network'].upper() + ' · ' + flow_state(r)
            if row.state.get_text() != state:
                row.state.set_text(state)
                row.state.set_tooltip_text(state)
            for index, (field, arrow) in enumerate((('down', '↓ '), ('up', '↑ '))):
                speed = rate(r[field + '_rate']) if self.ready_for_speed else '—'
                for widget, text in zip(row.values[index*2:index*2+2], (arrow + speed, volume(r[field]))):
                    if widget.get_text() != text:
                        widget.set_text(text)
                        widget.set_tooltip_text(text)

    def flow_row(self, item):
        key = item['id']
        parent = box(True, 0)
        row = box(spacing=10)
        row.append(cell(time.strftime('%H:%M:%S', time.localtime(item['time'])), 70, 'journal-time', 0))
        app = box(spacing=7)
        icon = rule_icon({'kind': 'process', 'value': item['process']})
        icon.set_pixel_size(18)
        app.append(icon)
        source = box(True, 2)
        source.append(cell(app_title(owner(item)[0]), 136, 'heading', 0))
        prefix = app_title(item['process']) + ' · ' if item.get('service') else ''
        source.append(cell(prefix + 'PID ' + str(item['pid'] or '—'), 136, 'muted', 0))
        app.append(source)
        row.append(app)
        site = box(spacing=7)
        site.append(rule_icon({'kind': 'domain', 'value': item['domain']}))
        destination = box(True, 2)
        destination.append(label(item['domain'] or item['address'] or '—', 'heading', True))
        subtitle = f"{item['network'].upper()}  ·  {endpoint_text(item)}  ·  {flow_state(item)}"
        destination.append(label(subtitle, 'muted', True))
        site.append(destination)
        row.append(site)
        row.append(flow_badge(item, self.navigate))
        traffic = box(True, 2)
        parent.metrics = [cell('', 118, 'traffic-down'), cell('', 118, 'traffic-up')]
        for value in parent.metrics:
            traffic.append(value)
        row.append(traffic)
        choose = button('', lambda: self.toggle(key), style='traffic-row')
        row.set_margin_end(36)
        choose.set_child(row)
        line = Gtk.Overlay()
        line.set_child(choose)
        menu = self.destination_menu(item)
        menu.set_halign(Gtk.Align.END)
        menu.set_margin_end(12)
        line.add_overlay(menu)
        parent.append(line)
        if key in self.expanded:
            detail = box(spacing=10, style='traffic-detail')
            text = label('  ·  '.join(filter(None, (item['domain'], endpoint_text(item)))), 'heading', True)
            text.set_selectable(True)
            text.set_tooltip_text(text.get_text())
            detail.append(text)
            for style in ('traffic-down', 'traffic-up'):
                value = label('', style)
                parent.metrics.append(value)
                detail.append(value)
            parent.append(detail)
        return parent

    def update_metrics(self, row, data):
        def speed(item, field):
            return rate(item[field + '_rate']) if self.ready_for_speed else '—'
        values = data[0]
        if self.mode == 0:
            blocked = data[1][0].get('blocked')
            idle = not blocked and not active(values)
            shown = {'block'} if blocked else {direction(r) for r in data[1] if active(r)}
            if hasattr(row, 'block_button'):
                row.block_button.set_sensitive(not self.window.manual.pending)
            for badge in row.badges:
                badge.set_visible(idle or any(badge.has_css_class('route-' + route) for route in shown))
            row.badges.set_opacity(.64 if idle else 1)
            row.badges.set_tooltip_text(tr('Маршрут за сеанс. Сейчас нет активности.') if idle else None)
            texts = [str(values['active']), speed(values, 'down'), speed(values, 'up'),
                     volume(values['down'] + values['up'])]
            if data[2]:
                for part in data[1]:
                    for field, arrow in [('down', '↓'), ('up', '↑')]:
                        texts.append(f'{arrow} {speed(part, field)}  ·  {volume(part[field])}')
        else:
            texts = ['↓ '+volume(values['down']), '↑ '+volume(values['up'])]
            if data[1]:
                texts.extend(['↓ '+speed(values, 'down'), '↑ '+speed(values, 'up')])
        for widget, text in zip(row.metrics, texts, strict=True):
            if widget.get_text() != text:
                widget.set_text(text)
                widget.set_tooltip_text(text)

    def no_traffic(self, query):
        searched, found = self.running
        if not query or searched != query or not found:
            return tr('Нет совпадений')
        path = found[0][0]
        text = tr('{} запущен · PID {}. Трафик TUN не обнаружен.', app_title(Path(path).name),
                  ', '.join(str(pid) for _, pid in found[:5]))
        policy = self.window.active_prefs['policy']
        index = routes.preview(policy['items'], '', path) if policy['enabled'] else None
        if index is not None:
            rule = policy['items'][index]
            if rule['kind'] == 'process' and rule['target'] in routes.TARGETS:
                text += '\n' + tr('Правило №{}: {}. Это не измеренный маршрут.', index + 1, tr(routes.TARGETS[rule['target']]))
        return text

    def more_flows(self):
        self.flow_limit += 16
        self.refresh()

    def refresh(self):
        if not self.page.get_mapped() or self.route.get_selected() == Gtk.INVALID_LIST_POSITION:
            return
        query = self.search.get_text().strip().casefold()
        route = ('all', 'vpn', 'direct', 'block')[self.route.get_selected()]
        protocol = ('all', 'tcp', 'udp')[self.protocol.get_selected()]
        live = self.live.get_active()
        for name, (down, up, amount) in self.meters.items():
            data = total([r for r in self.usage if name == 'all' or direction(r) == name])
            down.set_text('↓ '+rate(data['down_rate']) if self.ready_for_speed else '↓ —')
            up.set_text('↑ '+rate(data['up_rate']) if self.ready_for_speed else '↑ —')
            amount.set_text(f"↓ {volume(data['down'])}     ↑ {volume(data['up'])}" if self.previous else '—')
        self.status.set_text(tr('Пауза') if self.pause.get_active() else tr('Нет данных') if self.stale else
                             tr('В реальном времени') if self.router else tr('Отключено'))
        hints = (tr('Нажми на процесс, чтобы увидеть разбивку по маршрутам и протоколам.'),
                 tr('Последние 128 решений TUN. Записи хранятся только в памяти.'),
                 tr('События подключения, восстановления и проверок.'))
        self.hint.set_text(hints[self.mode])
        display = []
        details = defaultdict(list)
        empty = tr('Нет совпадений')
        if self.mode == 2:
            events = self.paused_events if self.pause.get_active() else self.window.events
            for when, message in reversed(events):
                if query in message.casefold():
                    display.append((when, message))
            if not query:
                empty = tr('Пока нет записей.')
        elif not self.router:
            empty = tr('Для просмотра трафика подключи системный VPN · TUN.')
        elif self.stale:
            empty = tr('Не удалось получить статистику маршрутизатора.')
        elif self.mode == 0:
            if self.record.get_active() and self.expanded:
                for item in self.flows:
                    if (route == 'all' or direction(item) == route) and (protocol == 'all' or item['network'] == protocol):
                        details[owner(item)].append(item)
            sort = self.order.get_selected()
            groups = grouped_usage(self.usage, query, route, protocol, live, max(0, sort - 1))
            if not sort:
                groups.sort(key=lambda group: self.positions.get(group[0], len(self.positions)))
            display = [(key, (values, parts, key in self.expanded)) for key, values, parts in groups]
            if query and not display and not live and route == protocol == 'all':
                empty = self.no_traffic(query)
            if not query and route == protocol == 'all':
                empty = tr('Сейчас нет активных соединений.') if self.previous else tr('Получение данных…')
        elif not self.record.get_active():
            empty = tr('Включи «Запись адресов», затем открой сайт или приложение.')
        else:
            for r in self.flows:
                if self.selected and owner(r) != self.selected:
                    continue
                if (route != 'all' and direction(r) != route) or (protocol != 'all' and r['network'] != protocol):
                    continue
                if live and not r['active']:
                    continue
                if not matches(r, query) and query not in ' '.join((r['domain'], r['address'], str(r['port']))).casefold():
                    continue
                display.append((r['id'], (r, r['id'] in self.expanded)))
            if len(display) > self.flow_limit:
                remaining = len(display) - self.flow_limit
                display = display[:self.flow_limit] + [('more', tr('Показать ещё {} · осталось {}', min(16, remaining), remaining))]
            if not self.flows:
                empty = tr('Ожидание новых соединений…')
        # Keep unchanged GTK rows to preserve scroll position and text selection.
        if not display:
            display = [(None, empty)]
        keys = {(self.mode, key) for key, _ in display}
        for key in self.cache.keys() - keys:
            self.rows.remove(self.cache.pop(key)[1])
        previous = None
        for key, data in display:
            item = (self.mode, key)
            old = self.cache.get(item)
            shape = data
            if key is not None and self.mode == 0:
                parts = data[1]
                shape = data[2], [(r['route'], r['network']) for r in parts], self.record.get_active(), bool(parts[0].get('blocked'))
            elif key not in (None, 'more') and self.mode == 1:
                shape = data[1], data[0]['active']
            if old and old[0] == shape:
                row = old[1]
            else:
                if old:
                    self.rows.remove(old[1])
                if key == 'more':
                    row = button(data, self.more_flows, style='rule-link')
                elif key is None:
                    row = label(data, 'traffic-empty')
                    row.set_wrap(True)
                elif self.mode == 0:
                    row = self.process_row(key, data[1])
                    if old and hasattr(old[1], 'limit') and hasattr(row, 'limit'):
                        row.limit = old[1].limit
                elif self.mode == 1:
                    row = self.flow_row(data[0])
                else:
                    row = box(spacing=10, style='journal-row')
                    row.append(cell(time.strftime('%H:%M:%S', time.localtime(key)), 70, 'journal-time', 0))
                    row.append(label(data, 'heading', True))
                self.rows.insert_child_after(row, previous)
                self.cache[item] = shape, row
            if key not in (None, 'more') and self.mode != 2:
                self.update_metrics(row, data)
                if self.mode == 0 and data[2]:
                    self.show_destinations(row, details[key], data[0]['active'])
            if row.get_prev_sibling() != previous:
                self.rows.reorder_child_after(row, previous)
            previous = row
