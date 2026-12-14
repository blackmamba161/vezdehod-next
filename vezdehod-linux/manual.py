"""User-selected TUN blocks shared by the journal and the filter settings."""
import ipaddress
import time
from pathlib import Path

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import GLib, Gtk

import profiles
import routes
from i18n import tr
from views import box, button, dropdown, label, rule_icon


def titles():
    return {'process': tr('Приложение'), 'domain': tr('Точный домен'), 'suffix': tr('Домен и поддомены'),
            'ip': tr('IP-адрес'), 'pid': 'PID'}


def create(kind, value='', process='', duration=0, source=None):
    value, process = value.strip(), process.strip()
    if kind == 'process':
        process, value = value, ''
    if process and ('/' in process or len(process.encode()) > 255 or not process.isprintable()):
        raise ValueError(tr('Укажи имя процесса без пути.'))
    if kind in ('process', 'pid') and not process:
        raise ValueError(tr('Укажи имя процесса без пути.'))
    if kind == 'ip':
        try:
            address = ipaddress.ip_address(value)
            if '%' in value:
                raise ValueError
            value = str(getattr(address, 'ipv4_mapped', None) or address)
        except ValueError:
            raise ValueError(tr('Укажи один IPv4 или IPv6.')) from None
    elif kind in ('domain', 'suffix'):
        value = routes.domain(value)
        try:
            ipaddress.ip_address(value)
        except ValueError:
            pass
        else:
            raise ValueError(tr('Для IP выбери тип «IP-адрес».'))
    entry = dict(kind=kind, process=process, value=value)
    if duration > 0:
        entry['until'] = int(time.time()) + duration
    if duration < 0 or kind == 'pid':
        entry['session'] = True
    if duration == -2 or kind == 'pid':
        if not source or not source.get('pid') or not source.get('started') or process != source['process']:
            raise ValueError(tr('Процесс завершился или его PID изменился.'))
        entry.update(pid=source['pid'], started=source['started'])
    return entry


def same_target(a, b):
    return all(a.get(k) == b.get(k) for k in ('kind', 'value', 'process', 'pid', 'started'))


def current(entry, now):
    if entry.get('until') and entry['until'] <= now:
        return False
    if entry.get('pid'):
        try:
            stat = Path('/proc', str(entry['pid']), 'stat').read_bytes().rsplit(b')', 1)[1].split()
            return int(stat[19]) == entry['started'] and stat[0] != b'Z'
        except (OSError, IndexError, ValueError):
            return False
    return True


def applies(entry, row):
    if entry['process'] and entry['process'] != row['process']:
        return False
    if entry.get('pid') and (entry['pid'], entry['started']) != (row['pid'], row.get('started')):
        return False
    if entry['kind'] in ('process', 'pid'):
        return True
    if entry['kind'] == 'ip':
        return entry['value'] == row.get('address')
    host = row.get('domain', '')
    return host == entry['value'] or (entry['kind'] == 'suffix' and host.endswith('.' + entry['value']))


def target(entry):
    if entry['kind'] == 'pid':
        return f"{entry['process']} · PID {entry['pid']}"
    if entry['kind'] == 'process':
        return entry['process']
    return ('*.' if entry['kind'] == 'suffix' else '') + entry['value']


def scope(entry):
    if entry.get('pid'):
        return f"{entry['process']} · PID {entry['pid']}"
    return entry['process'] or tr('Все приложения')


def lifetime(entry):
    if entry.get('pid'):
        return tr('До завершения процесса')
    if entry.get('session'):
        return tr('До отключения VPN')
    if entry.get('until'):
        return tr('До {}', time.strftime('%d.%m %H:%M', time.localtime(entry['until'])))
    return tr('До снятия')


class ManualFilters:
    def __init__(self, window):
        self.window = window
        self.pending = False
        now = time.time()
        self.items = [r for r in window.prefs.get('manual_filters', []) if not r.get('session') and current(r, now)]
        if window.prefs.get('manual_filters', []) != self.items:
            window.prefs['manual_filters'] = self.items.copy()
            profiles.save(window.prefs, 'preferences.json')
        self.undo = None
        self.lists = []

    def preview(self, process, address):
        # A name alone cannot identify a temporary PID-specific rule.
        row = dict(process=Path(process).name, pid=0, domain='', address='')
        if address.strip():
            try:
                ip = ipaddress.ip_address(address.strip())
                row['address'] = str(getattr(ip, 'ipv4_mapped', None) or ip)
            except ValueError:
                row['domain'] = routes.domain(address)
        return next((target(r) for r in self.items if applies(r, row)), None)

    def attach(self, overlay):
        self.lists.clear()
        self.toast = box(spacing=12, style='manual-toast')
        self.toast.set_halign(Gtk.Align.CENTER)
        self.toast.set_valign(Gtk.Align.END)
        self.toast.append(label(tr('Блокировка добавлена')))
        self.toast.append(button(tr('Отменить'), self.revert, style='rule-link'))
        overlay.add_overlay(self.toast)
        self.toast.set_visible(self.undo is not None)

    def revert(self):
        if self.undo and time.monotonic() < self.undo[1]:
            self.remove(self.undo[0])

    def tick(self):
        w = self.window
        if w.exiting:
            return False
        if self.undo and time.monotonic() >= self.undo[1]:
            self.undo = None
            self.toast.set_visible(False)
        if self.items and not self.pending and not w.busy:
            now = time.time()
            kept = [entry for entry in self.items if current(entry, now)]
            if len(kept) != len(self.items):
                self.commit(kept)
        return True

    def disconnect(self):
        if any(r.get('session') for r in self.items):
            self.commit([r for r in self.items if not r.get('session')])

    def commit(self, items, added=None):
        w = self.window
        persistent = [r for r in items if not r.get('session')]
        if persistent != w.prefs.get('manual_filters', []):
            w.prefs['manual_filters'] = persistent
            try:
                profiles.save(w.prefs, 'preferences.json')
            except OSError:
                Gtk.AlertDialog(message=tr('Не удалось сохранить фильтры на диск.')).show(w)
        self.items = items
        if w.session and w.active_prefs is not None:
            w.active_prefs['manual_filters'] = items.copy()
        if added:
            self.undo = (added, time.monotonic() + 10)
        elif self.undo and self.undo[0] not in self.items:
            self.undo = None
        self.toast.set_visible(self.undo is not None)
        for refresh in self.lists:
            refresh()
        w.journal.manual_changed()

    def replace(self, entries, added=None):
        w = self.window
        if self.pending or w.busy:
            w.note.set_text(tr('Дождись завершения текущей операции.'))
            return
        router = w.session.router if w.session else None
        if not router:
            if added and added.get('session'):
                w.note.set_text(tr('Для временной блокировки подключи TUN.'))
                return
            self.commit(entries, added)
            return
        self.pending = True
        def finish(future):
            self.pending = False
            if w.exiting or not w.session or w.session.router is not router:
                return
            try:
                future.result()
            except (OSError, ValueError, profiles.Problem):
                Gtk.AlertDialog(message=tr('Не удалось изменить блокировку.')).show(w)
                return
            self.commit(entries, added)
        w.worker.submit(router.set_manual, entries).add_done_callback(lambda f: GLib.idle_add(finish, f))

    def add(self, entry):
        if any(same_target(entry, r) for r in self.items):
            self.window.note.set_text(tr('Такая блокировка уже есть.'))
            return
        self.replace([*self.items, entry], entry)

    def remove(self, entry):
        if entry in self.items:
            self.replace([r for r in self.items if r != entry])

    def clear(self, parent):
        dialog = Gtk.AlertDialog(message=tr('Снять все ручные блокировки?'),
                                 detail=tr('Правила маршрутизации и библиотека фильтров не изменятся.'),
                                 buttons=[tr('Отмена'), tr('Снять все')], cancel_button=0, default_button=0)
        def finish(source, result):
            if source.choose_finish(result) == 1:
                self.replace([])
        dialog.choose(parent, None, finish)

    def editor(self, kind='domain', row=None, parent=None):
        w = self.window
        row = row or {}
        dialog = Gtk.Window(transient_for=parent or w, modal=True, title=tr('Добавить в фильтры'),
                            default_width=460, resizable=False, destroy_with_parent=True)
        form = box(True, 10, 'manual-form')
        dialog.set_child(form)
        form.append(label(tr('Что заблокировать'), 'heading', True))
        kinds = [k for k in titles() if k != 'pid']
        kind_box = dropdown([titles()[k] for k in kinds], kinds.index(kind))
        form.append(kind_box)
        value = Gtk.Entry(hexpand=True)
        form.append(value)
        app_label = label(tr('Для приложения'), 'heading', True)
        form.append(app_label)
        app = Gtk.Entry(text=row.get('process', ''), placeholder_text=tr('Имя процесса'))
        all_apps = Gtk.CheckButton(label=tr('Все приложения'), active=not bool(row.get('process')))
        form.append(app)
        form.append(all_apps)
        form.append(label(tr('Срок блокировки'), 'heading', True))
        options = [(0, tr('До снятия')), (900, tr('{} мин', 15)), (3600, tr('1 час')), (86400, tr('24 часа'))]
        if w.session and w.session.router:
            options.append((-1, tr('До отключения VPN')))
            if row.get('pid') and row.get('started') and row.get('process'):
                options.append((-2, tr('До завершения процесса')))
        duration = dropdown([title for _, title in options])
        form.append(duration)
        notice = label('', 'setting-detail')
        notice.set_wrap(True)
        notice.set_max_width_chars(48)
        notice.set_xalign(0)
        form.append(notice)
        def update(*_):
            selected = kinds[kind_box.get_selected()]
            for field in (app_label, app, all_apps):
                field.set_visible(selected != 'process')
            app.set_sensitive(not all_apps.get_active())
            warning = tr('IP может обслуживать несколько сайтов. Блокируются все порты этого адреса.') if selected == 'ip' else ''
            if selected == 'process':
                warning = tr('Все процессы с этим именем, включая следующие запуски.')
            if row.get('process') in ('code', 'code-insiders') and selected == 'process':
                warning += ' ' + tr('Это может прервать чат и другие расширения VS Code.')
            seconds = options[duration.get_selected()][0]
            memory = tr('Только в памяти.') if seconds < 0 else tr('Фильтр сохранится на этом устройстве.')
            notice.set_text(' '.join(filter(None, (warning, tr('Только TUN. Подходящие соединения будут закрыты.'), memory))))
        def populate(*_):
            selected = kinds[kind_box.get_selected()]
            field = {'ip':'address', 'process':'process'}.get(selected, 'domain')
            if row:
                value.set_text(row.get(field, ''))
            value.set_placeholder_text({'ip':'192.0.2.1', 'process':'chrome'}.get(selected, 'example.org'))
            update()
        def submit():
            try:
                selected = kinds[kind_box.get_selected()]
                process = '' if all_apps.get_active() else app.get_text().strip()
                if selected != 'process' and not all_apps.get_active() and not process:
                    raise ValueError(tr('Укажи имя процесса без пути.'))
                seconds = options[duration.get_selected()][0]
                rule = create(selected, value.get_text(), process, seconds, row)
                if selected == 'process' and seconds == -2:
                    rule['kind'] = 'pid'
                if any(same_target(rule, item) for item in self.items):
                    raise ValueError(tr('Такая блокировка уже есть.'))
            except ValueError as exc:
                notice.set_text(str(exc))
                return
            dialog.destroy()
            self.add(rule)
        kind_box.connect('notify::selected', populate)
        all_apps.connect('toggled', update)
        duration.connect('notify::selected', update)
        populate()
        actions = box(spacing=8)
        actions.set_halign(Gtk.Align.END)
        actions.append(button(tr('Отмена'), dialog.destroy))
        actions.append(button(tr('Заблокировать'), submit, style='process-block'))
        form.append(actions)
        dialog.present()
        return dialog

    def panel(self, parent=None):
        area = box(True, 10, 'manual-panel')
        tools = box(spacing=8)
        search = Gtk.SearchEntry(hexpand=True, placeholder_text=tr('Приложение, домен, IP или PID'))
        kinds = list(titles())
        kind = dropdown([tr('Все типы'), *titles().values()])
        clear = button(tr('Снять все'), lambda: self.clear(parent or self.window), style='mini')
        for child in (search, kind, button(tr('Добавить'), lambda: self.editor(parent=parent)), clear):
            tools.append(child)
        area.append(tools)
        rows = box(True, 0, 'settings-group')
        area.append(rows)
        def refresh(*_):
            while (child := rows.get_first_child()) is not None:
                rows.remove(child)
            clear.set_sensitive(bool(self.items))
            query = search.get_text().strip().casefold()
            choice = kind.get_selected()
            for entry in self.items:
                if choice and entry['kind'] != kinds[choice-1]:
                    continue
                if query not in (target(entry) + ' ' + scope(entry)).casefold():
                    continue
                row = box(spacing=10, style='manual-row')
                is_app = entry['kind'] in ('process','pid')
                row.append(rule_icon({'kind':'process' if is_app else 'domain', 'value':entry['process'] if is_app else entry['value']}))
                caption = box(True, 3)
                name = label(target(entry), 'heading', True)
                name.set_tooltip_text(target(entry))
                caption.append(name)
                caption.append(label(titles()[entry['kind']] if is_app else titles()[entry['kind']] + ' · ' + scope(entry), 'muted', True))
                row.append(caption)
                row.append(label(lifetime(entry), 'muted'))
                row.append(button(tr('Разблокировать'), lambda e=entry: self.remove(e), style='process-allow'))
                rows.append(row)
            if not rows.get_first_child():
                rows.append(label(tr('Нет совпадений') if self.items else tr('Ручных блокировок нет.'), 'manual-empty'))
        search.connect('search-changed', refresh)
        kind.connect('notify::selected', refresh)
        refresh()
        self.lists.append(refresh)
        if parent:
            parent.connect('unmap', lambda *_: self.lists.remove(refresh) if refresh in self.lists else None)
        return area

    def show(self):
        dialog = Gtk.Window(transient_for=self.window, modal=True, title=tr('Мои блокировки'),
                            default_width=730, default_height=420, destroy_with_parent=True)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(self.panel(dialog))
        dialog.set_child(scroll)
        dialog.present()
        return dialog
