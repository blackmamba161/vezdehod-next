"""Live TUN usage, optional connection history and local client events."""
import os
import time
from collections import defaultdict
from pathlib import Path

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import GLib, Gtk, Pango

import routes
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


def route_badge(route):
    title = {'vpn': 'VPN', 'server': tr('Отдельный VPN'), 'direct': tr('Напрямую'), 'block': tr('Блокировка')}[route]
    badge = label(title, 'route-badge')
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


def flow_badge(item):
    badge = box(True, 2)
    badge.set_size_request(140, -1)
    badge.set_valign(Gtk.Align.CENTER)
    route = route_badge(item['route'])
    route.set_halign(Gtk.Align.START)
    badge.append(route)
    if item.get('rule') is not None:
        badge.append(cell(tr('Правило №{}', item['rule'] + 1), 140, 'muted', 0))
    return badge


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
        self.block_pending = set()
        self.running = (None, [])
        self.mode = 0
        self.stale = False
        self.ready_for_speed = False
        self.pause = Gtk.ToggleButton(label=tr('Пауза'), valign=Gtk.Align.CENTER)
        self.pause.connect('toggled', self.pause_changed)
        self.status = label('', 'setting-detail')
        self.page.append(page_heading(tr('Журнал'), tr('Трафик приложений внутри TUN'), self.status, clickable(self.pause)))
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
            self.block_pending.clear()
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
        for item in snapshot['connections']:
            item['rule'] = w.session.hit_map.get(str(item['index']))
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

    def change_block(self, item):
        router = self.router
        pid, started = item['pid'], item['started']
        identity = pid, started
        enable = not item.get('blocked')
        def apply():
            if self.router is not router or identity in self.block_pending or self.window.exiting:
                return
            self.block_pending.add(identity)
            self.refresh()
            job = self.window.probes.submit(router.block_process, pid, started, enable)
            job.add_done_callback(lambda future: GLib.idle_add(finish, future))
        def finish(future):
            if self.window.exiting or self.window.journal is not self or self.router is not router:
                return
            self.block_pending.discard(identity)
            try:
                future.result()
            except (OSError, ValueError, Problem) as exc:
                reason = str(exc) if isinstance(exc, Problem) else tr('Не удалось изменить блокировку.')
                Gtk.AlertDialog(message=reason).show(self.window)
            else:
                # Invalidate any snapshot taken before the acknowledgement. A
                # service row and its parent editor can share the same sockets.
                self.pending = None
                for row in self.usage:
                    if (row['pid'], row.get('started')) == identity:
                        row['blocked'] = enable
                self.sample()
            self.refresh()
        if not enable:
            apply()
            return
        detail = tr('Закроются соединения всех сервисов этого PID в TUN. Новые соединения будут заблокированы до разблокировки или перезапуска маршрутизатора.')
        if item['process'] in ('code', 'code-insiders'):
            detail += '\n' + tr('Это может прервать чат и другие расширения VS Code.')
        dialog = Gtk.AlertDialog(message=tr('Заблокировать {} · PID {}?', app_title(item['process']), pid),
                                 detail=detail, buttons=[tr('Отмена'), tr('Заблокировать процесс')],
                                 cancel_button=0, default_button=0)
        def confirmed(source, result):
            if source.choose_finish(result) == 1:
                apply()
        dialog.choose(self.window, None, confirmed)

    def process_actions(self, parent, key, item):
        if not key[1] or not key[2]:
            return button(tr('Все соединения процесса'), lambda: self.connections(key), style='mini')
        popover = Gtk.Popover()
        actions = box(True, 4, 'process-options')
        def show_connections():
            popover.popdown()
            self.connections(key)
        def block():
            popover.popdown()
            self.change_block(item)
        actions.append(button(tr('Все соединения процесса'), show_connections, style='process-history'))
        actions.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        blocked = item.get('blocked')
        title = tr('Разблокировать') if blocked else tr('Заблокировать процесс')
        parent.block_button = button(title, block, style='process-allow' if blocked else 'process-block')
        actions.append(parent.block_button)
        popover.set_child(actions)
        menu = Gtk.MenuButton(label=tr('Действия'), popover=popover, always_show_arrow=True)
        menu.add_css_class('process-actions')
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
                detail.append(columns)
                parent.destinations = box(True, 0)
                parent.address_rows = {}
                area = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=54)
                area.set_child(parent.destinations)
                parent.area = area
                detail.append(area)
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
        # Keep the viewport height and existing rows stable as transfers arrive.
        if not hasattr(parent, 'slots'):
            parent.slots = min(4, max(1, len(entries)))
            parent.area.set_min_content_height(parent.slots * 54)
        known = sum(bool(r['active'] and r['address']) for r in entries)
        summary = tr('Открыто сейчас: {} · Из них с адресом: {} · Записей в журнале: {}', opened, known, len(entries))
        parent.summary.set_text(summary)
        parent.summary.set_tooltip_text(summary)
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
                row.append(flow_badge(r))
                row.values = []
                for style in ('traffic-down', 'traffic-up'):
                    column = box(True, 2)
                    for css in (style, 'muted'):
                        value = cell('', 108, css)
                        row.values.append(value)
                        column.append(value)
                    row.append(column)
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
        row.append(flow_badge(item))
        traffic = box(True, 2)
        parent.metrics = [cell('', 118, 'traffic-down'), cell('', 118, 'traffic-up')]
        for value in parent.metrics:
            traffic.append(value)
        row.append(traffic)
        choose = button('', lambda: self.toggle(key), style='traffic-row')
        choose.set_child(row)
        parent.append(choose)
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
                row.block_button.set_sensitive(owner(data[1][0])[1:] not in self.block_pending)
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
            elif key is not None and self.mode == 1:
                shape = data[1], data[0]['active']
            if old and old[0] == shape:
                row = old[1]
            else:
                if old:
                    self.rows.remove(old[1])
                if key is None:
                    row = label(data, 'traffic-empty')
                    row.set_wrap(True)
                elif self.mode == 0:
                    row = self.process_row(key, data[1])
                    if old and data[2] and hasattr(old[1], 'slots') and hasattr(row, 'area'):
                        row.slots = old[1].slots
                        row.area.set_min_content_height(row.slots * 54)
                elif self.mode == 1:
                    row = self.flow_row(data[0])
                else:
                    row = box(spacing=10, style='journal-row')
                    row.append(cell(time.strftime('%H:%M:%S', time.localtime(key)), 70, 'journal-time', 0))
                    row.append(label(data, 'heading', True))
                self.rows.insert_child_after(row, previous)
                self.cache[item] = shape, row
            if key is not None and self.mode != 2:
                self.update_metrics(row, data)
                if self.mode == 0 and data[2]:
                    self.show_destinations(row, details[key], data[0]['active'])
            if row.get_prev_sibling() != previous:
                self.rows.reorder_child_after(row, previous)
            previous = row
