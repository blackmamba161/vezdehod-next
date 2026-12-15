import copy
import json
import routes
from concurrent.futures import Future
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import app
import manual
import profiles
from gi.repository import Gio, GLib, Gtk


class Matching(unittest.TestCase):
    def test_scoped_domain_ip_and_subdomain_boundaries(self):
        exact = manual.create('domain', 'Site.EXAMPLE.', 'chrome')
        sub = manual.create('suffix', 'site.example')
        request = dict(process='chrome', pid=7, started=31, address='2001:db8::1', domain='site.example')
        self.assertTrue(manual.applies(exact, request))
        self.assertFalse(manual.applies(exact, dict(request, process='brave')))
        self.assertFalse(manual.applies(exact, dict(request, domain='img.site.example')))
        self.assertTrue(manual.applies(sub, dict(request, domain='img.site.example')))
        self.assertFalse(manual.applies(sub, dict(request, domain='notsite.example')))
        self.assertTrue(manual.applies(manual.create('ip', '2001:db8:0::1'), request))
        scoped = manual.create('ip', '2001:db8::1', 'chrome', -2, request)
        self.assertTrue(manual.applies(scoped, request))
        self.assertFalse(manual.applies(scoped, dict(request, started=32)))
        for kind, value in [('ip', '10.0.0.0/8'), ('domain', '192.0.2.1'), ('process', ''), ('process','/bin/chrome')]:
            with self.assertRaises(ValueError):
                manual.create(kind, value)

    def test_timed_persistence_session_and_undo(self):
        with tempfile.TemporaryDirectory() as d, patch.object(profiles, 'HOME', Path(d)), \
             patch.object(manual.time, 'time', return_value=2000) as now:
            w = Mock(prefs={}, busy=False, exiting=False, session=None)
            manager = manual.ManualFilters(w)
            manager.toast = Mock()
            app_rule = manual.create('process', 'chrome')
            temp = manual.create('ip', '192.0.2.3', duration=900)
            manager.add(app_rule)
            manager.add(temp)
            manager.add(dict(temp, until=3900))
            self.assertEqual(len(manager.items), 2)
            manager.revert()
            self.assertEqual(manager.items, [app_rule])
            manager.commit([app_rule, temp, manual.create('domain', 'session.test', duration=-1)])
            stored = json.loads((Path(d)/'preferences.json').read_text())
            self.assertEqual(stored['manual_filters'], [app_rule, temp])
            manager.disconnect()
            self.assertEqual(manager.items, [app_rule, temp])
            now.return_value = 2901
            reloaded = manual.ManualFilters(Mock(prefs=stored))
            self.assertEqual(reloaded.items, [app_rule])
            manager.tick()
            self.assertEqual(manager.items, [app_rule])

    def test_rejected_operation_does_not_change_saved_filters(self):
        w = Mock(prefs={}, busy=False, exiting=False)
        manager = manual.ManualFilters(w)
        result = Future()
        w.worker.submit.return_value = result
        with patch.object(GLib, 'idle_add', side_effect=lambda f,*args: f(*args)), patch.object(Gtk, 'AlertDialog') as alert:
            manager.add(manual.create('process', 'chrome'))
            self.assertTrue(manager.pending)
            result.set_exception(profiles.Problem('rejected'))
            self.assertFalse(manager.pending or manager.items or w.prefs)
            alert.return_value.show.assert_called_once_with(w)


@unittest.skipUnless(app.Gdk.Display.get_default(), 'Requires GTK')
class FilterActions(unittest.TestCase):
    def setUp(self):
        self.addCleanup(app.i18n.set_language, app.i18n.language)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for mock in (patch.object(profiles, 'HOME', Path(directory.name)), patch('app.Tray'),
                     patch('app.Gio.bus_get'), patch('app.GLib.timeout_add_seconds', return_value=0),
                     patch('views.routes.legacy', return_value=[]), patch('views.wifi_id', return_value='')):
            mock.start()
            self.addCleanup(mock.stop)
        gtk = Gtk.Application(application_id='local.blackmamba.VezdehodNext.FiltersTest.' + self._testMethodName,
                              flags=Gio.ApplicationFlags.NON_UNIQUE)
        gtk.register(None)
        self.w = app.Window(gtk)
        self.addCleanup(self.close)
        self.manager = self.w.manual
        self.row = dict(process='chrome', pid=91, started=95, domain='example.org', address='192.0.2.1',
                        network='tcp', index=1, active=1, id=1, up=1, down=7, time=10, route='vpn')

    def close(self):
        self.w.exiting = True
        self.w.session = None
        self.w.close_request()
        self.w.destroy()

    def test_browser_preset_preview_and_group_selection(self):
        w = self.w
        w.state['mode'] = 'tun'
        w.subs = [dict(nodes=[dict(id='fr', name='Paris')])]
        w.prefs['policy'].update(enabled=True, default='direct')
        def editor():
            dialog = w.rules.presets()
            self.addCleanup(dialog.destroy)
            rows = list(dialog.get_child())
            return [rows[n].get_last_child() for n in (0, 2, 4, 5, 6, 7)], rows[-1].get_last_child(), rows[-2]
        with patch.object(w, 'controls'):
            (service, browser, group, name, action, server), submit, notice = editor()
            service.set_selected(1)
            browser.set_selected(2)
            server.set_selected(1)
            name.set_text('My AI')
            self.assertEqual(w.rules.items, [])
            self.assertTrue(submit.get_sensitive(), notice.get_text())
            submit.emit('clicked')
            rule, = w.rules.items
            self.assertEqual(rule['value'], 'firefox')
            self.assertEqual(rule['items'][0]['server'], 'fr')
            self.assertEqual(routes.lookup(w.rules.items, 'accounts.google.com', 'firefox')[1]['server'], 'fr')
            first = copy.deepcopy(rule)
            (service, browser, group, name, action, server), submit, notice = editor()
            browser.set_selected(2)
            service.set_selected(1)
            self.assertFalse(submit.get_sensitive())
            service.set_selected(3)
            group.set_selected(1)
            self.assertFalse(action.get_sensitive() or server.get_sensitive())
            self.assertEqual(server.get_selected(), 1)
            self.assertTrue(submit.get_sensitive(), notice.get_text())
            submit.emit('clicked')
            self.assertEqual(len(w.rules.items[0]['items']), 1)
            self.assertEqual(routes.lookup(w.rules.items, 'i.ytimg.com', 'firefox')[1]['server'], 'fr')
            self.assertEqual(w.rules.items[0]['items'][0]['items'][:28], first['items'][0]['items'])
            self.assertEqual(json.loads((profiles.HOME/'preferences.json').read_text())['policy'], w.rules.policy)
            (service, browser, group, name, action, server), submit, notice = editor()
            service.set_selected(2)
            submit.get_prev_sibling().emit('clicked')
            self.assertEqual(len(w.rules.items), 1)

    def test_journal_to_settings_and_back(self):
        menu = self.w.journal.destination_menu(self.row)
        box = Gtk.Window(child=menu)
        self.addCleanup(box.destroy)
        box.present()
        while not menu.get_width():
            GLib.MainContext.default().iteration(True)
        pop = menu.get_popover()
        with patch.object(self.manager, 'editor') as editor:
            menu.popup()
            next(b for b in pop.get_child() if isinstance(b, Gtk.Button) and list(b.get_child())[1].get_text() == app.tr('Добавить в фильтры…')).emit('clicked')
            editor.assert_called_once_with('domain', self.row)
        dialog = self.manager.editor('domain', self.row)
        dialog.get_child().get_last_child().get_last_child().emit('clicked')
        self.assertEqual(self.manager.items, [manual.create('domain', 'example.org', 'chrome')])
        self.w.clear_journal()
        self.w.filters_tab.set_active(True)
        self.w.manual_tab.set_active(True)
        panel = self.w.manual_tab.get_parent().get_parent()
        listing = list(panel)[2].get_last_child()
        listing.get_first_child().get_last_child().emit('clicked')
        self.assertFalse(self.manager.items)
        self.manager.add(manual.create('suffix','example.org'))
        menu.popup()
        next(b for b in pop.get_child() if isinstance(b, Gtk.Button) and b.has_css_class('process-allow')).emit('clicked')
        self.assertFalse(self.manager.items)
        self.assertEqual(json.loads((profiles.HOME/'preferences.json').read_text())['manual_filters'], [])

    def test_live_route_group_apply_undo_and_rejection(self):
        w = self.w
        w.prefs['policy'].update(enabled=True, default='direct')
        w.active_prefs = copy.deepcopy(w.prefs)
        w.active_prefs['dns'] = 123
        w.session = app.Session()
        w.session.router = w.journal.router = Mock()
        w.session.apply_routes = Mock()
        def sync(fn):
            job = Future()
            try:
                job.set_result(fn())
            except Exception as exc:
                job.set_exception(exc)
            return job
        with patch.object(w, 'controls'), patch.object(w.worker, 'submit', side_effect=sync), \
                patch.object(GLib, 'idle_add', side_effect=lambda f,*args: f(*args)), patch('app.Gtk.AlertDialog') as alert:
            dialog = w.journal.route_editor(self.row, 'vpn')
            form = list(dialog.get_child())
            group = form[4].get_last_child()
            group.set_selected(1)
            form[5].set_text('Research')
            submit = form[-1].get_last_child()
            self.assertTrue(submit.get_sensitive(), form[-3].get_text())
            submit.emit('clicked')
            self.assertEqual(w.session.apply_routes.call_args.args[0]['dns'], 123)
            rules = w.rules.items
            self.assertEqual(rules[0]['items'][0]['value'], 'Research')
            self.assertEqual(w.active_prefs['policy']['items'], rules)
            self.assertIn((0, 0, 0), w.rules.rule_rows)
            self.assertTrue(w.route_toast.get_visible())
            w.undo_routes()
            self.assertEqual(rules, [])
            self.assertEqual(json.loads((profiles.HOME/'preferences.json').read_text())['policy']['items'], [])
            draft = [routes.item('process', 'test', 'vpn')]
            w.session.apply_routes.reset_mock()
            with patch('profiles.os.fsync', side_effect=OSError('full')):
                w.apply_items(draft)
            w.session.apply_routes.assert_not_called()
            with patch('profiles.os.replace', side_effect=OSError('read only')):
                w.apply_items(draft)
            self.assertEqual([call.args[0]['policy']['items'] for call in w.session.apply_routes.call_args_list], [draft, []])
            self.assertEqual(json.loads((profiles.HOME/'preferences.json').read_text())['policy']['items'], [])
            alert.reset_mock()
            w.session.apply_routes.side_effect = profiles.Problem('rejected')
            w.apply_items([routes.item('process', 'test', 'vpn')])
            self.assertEqual(rules, [])
            self.assertFalse(w.active_prefs['policy']['items'])
            alert.return_value.show.assert_called_once_with(w)

    def test_ack_only_and_overlap(self):
        w = self.w
        w.session = app.Session()
        w.session.router = Mock()
        w.active_prefs = {}
        w.journal.usage = [self.row]
        block = manual.create('process', 'chrome')
        specific = manual.create('domain', 'example.org', 'chrome')
        with patch.object(w.worker, 'submit') as submit, patch.object(GLib, 'idle_add', side_effect=lambda f,*args: f(*args)):
            for change, expected in [(lambda: self.manager.add(block), [block]), (lambda: self.manager.add(specific), [block, specific]),
                                     (lambda: self.manager.remove(block), [specific])]:
                pending = Future()
                submit.return_value = pending
                change()
                self.assertNotEqual(self.manager.items, expected)
                submit.assert_called_with(w.session.router.set_manual, expected)
                pending.set_result(None)
                self.assertEqual(self.manager.items, expected)
                self.assertEqual(w.active_prefs['manual_filters'], expected)
            self.assertTrue(manual.applies(self.manager.items[0], self.row))
            self.assertFalse(manual.applies(self.manager.items[0], dict(self.row, process='brave')))

    def test_preview_includes_only_applicable_manual_entries(self):
        exact = manual.create('domain', 'site.example', 'chrome')
        address = manual.create('ip', '2001:db8::1')
        self.manager.items = [exact, address, manual.create('pid', process='chrome', source=self.row)]
        self.assertEqual(self.manager.preview('/opt/chrome', 'https://site.example/page'), 'site.example')
        self.assertIsNone(self.manager.preview('brave', 'site.example'))
        self.assertIsNone(self.manager.preview('chrome', 'other.example'))
        self.assertEqual(self.manager.preview('brave', '2001:0db8::1'), '2001:db8::1')
