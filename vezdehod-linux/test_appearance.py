import ast
import tempfile
import unittest
from pathlib import Path
from string import Formatter
from unittest.mock import Mock, patch

import app
import i18n
import profiles
import routes
import views
from gi.repository import Gio
from test_client import LINK


class AppearanceTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(i18n.set_language, i18n.language)
        # Do not leave real system-bus callbacks queued for later GTK tests.
        bus = patch.object(Gio, 'bus_get')
        bus.start()
        self.addCleanup(bus.stop)

    def test_catalog(self):
        for module in ('app', 'views', 'tray', 'routes', 'engine', 'profiles', 'tunnel', 'journal', 'manual'):
            tree = ast.parse((app.ROOT / (module + '.py')).read_text())
            for call in ast.walk(tree):
                if isinstance(call, ast.Call) and getattr(call.func, 'id', '') == 'tr':
                    if isinstance(call.args[0], ast.Constant):
                        self.assertIn(call.args[0].value, i18n.MESSAGES)
        for key in (*routes.TARGETS.values(), *routes.KINDS.values(), *routes.FILTERS.values(),
                    routes.GEMINI_PRESET, routes.GEMINI_EXTENDED, routes.GOOGLE_PRESET):
            self.assertIn(key, i18n.MESSAGES)
        def fields(s):
            return [(name, fmt) for _, name, fmt, _ in Formatter().parse(s) if name is not None]
        for key, translations in i18n.MESSAGES.items():
            self.assertEqual(len(translations), len(i18n.LANGUAGES) - 1, key)
            for text in translations:
                self.assertTrue(text.strip(), key)
                self.assertEqual(fields(text), fields(key), key)

    def test_localized_units_and_fallback(self):
        for lang, unit in zip(i18n.LANGUAGES, ('МБ/с', 'MB/s', 'MB/s', 'MB/s', 'MB/秒')):
            i18n.set_language(lang)
            self.assertEqual(app.rate(2 ** 20), '1.0 ' + unit)
        i18n.set_language('unsupported')
        self.assertEqual(i18n.tr('Настройки'), 'Settings')

    @unittest.skipUnless(app.Gdk.Display.get_default(), 'Requires a GTK display')
    def test_settings_sections_and_tun_values_are_persisted(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(profiles, 'HOME', Path(directory)), \
             patch.object(app, 'Tray', return_value=None):
            application = app.Gtk.Application(flags=Gio.ApplicationFlags.NON_UNIQUE)
            application.register()
            window = app.Window(application)
            try:
                row = window.settings.get_child().get_last_child()
                sidebar, deck, footer = list(row)
                self.assertEqual(len(list(sidebar)), 7)
                for child, key in zip(sidebar, ('connection', 'dns', 'security', 'servers', 'filters', 'diagnostics', 'appearance')):
                    tab = child.get_child()
                    tab.set_active(True)
                    self.assertEqual(deck.get_visible_child_name(), key)
                    self.assertTrue(tab.get_label())
                    self.assertEqual(footer.get_last_child().get_visible(), key == 'connection')
                sidebar.get_first_child().get_child().set_active(True)
                columns = deck.get_child_by_name('connection').get_child().get_child().get_first_child()
                mode = columns.get_first_child().get_first_child()
                route = list(mode)[2].get_last_child()
                original = window.prefs['policy']['enabled']
                route.set_selected(int(original))
                self.assertEqual(window.prefs['policy']['enabled'], original)
                footer.get_last_child().get_prev_sibling().emit('clicked')
                self.assertEqual(route.get_selected(), int(not original))
                route.set_selected(int(original))
                footer.get_last_child().emit('clicked')
                self.assertEqual(views.preferences()['policy']['enabled'], not original)
                self.assertEqual(window.rules.enabled.get_active(), not original)
                search = window.settings.get_child().get_first_child().get_last_child()
                search.set_text('IPv6')
                search.emit('search-changed')
                search.emit('activate')
                self.assertEqual(deck.get_visible_child_name(), 'security')
                dns = deck.get_child_by_name('dns').get_child().get_child().get_first_child()
                list(dns)[1].get_last_child().set_selected(1)
                security = deck.get_child_by_name('security').get_child().get_child().get_first_child()
                list(security)[1].get_last_child().set_selected(2)
                self.assertEqual(views.preferences()['dns_mode'], 'manual')
                self.assertEqual(views.preferences()['kill'], 'full')
                self.assertIsNone(window.session)
            finally:
                window.destroy()

    @unittest.skipUnless(app.Gdk.Display.get_default(), 'Requires a GTK display')
    def test_journal_filters_and_private_report(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(profiles, 'HOME', Path(directory)), \
             patch.object(app, 'Tray', return_value=None), patch.object(app.GLib, 'timeout_add_seconds'), \
             patch('views.routes.legacy', return_value=[]):
            gtk = app.Gtk.Application(application_id='local.blackmamba.VezdehodNext.JournalTest',
                                      flags=Gio.ApplicationFlags.NON_UNIQUE)
            gtk.register()
            window = app.Window(gtk)
            try:
                window.log_event('Ready')
                journal = window.journal
                self.assertIs(window.stack.get_child_by_name('journal'), journal.page)
                window.journal_lifetime.set_selected(2)
                self.assertEqual(views.preferences()['journal_ttl'], 900)
                window.journal_lifetime.set_selected(0)
                self.assertEqual(views.preferences()['journal_ttl'], 0)
                window.stack.set_visible_child_name('journal')
                journal.tabs[2].set_active(True)
                with patch.object(journal.page, 'get_mapped', return_value=True):
                    journal.refresh()
                    self.assertIn('Ready', journal.rows.get_first_child().get_last_child().get_text())
                    journal.tabs[1].set_active(True)
                    journal.router = Mock()
                    with patch.object(window.worker, 'submit'):
                        journal.record.set_active(True)
                    journal.flows = [dict(id=1, time=123, process='chrome', pid=17, network='tcp', domain='private.test',
                                          route='vpn', rule=1, address='192.0.2.1', port=443, active=1,
                                          down=45, up=12, down_rate=45, up_rate=12)]
                    journal.search.set_text('private.test')
                    journal.search.emit('search-changed')
                    self.assertIn((1, 1), journal.cache)
                    journal.route.set_selected(2)
                    self.assertNotIn((1, 1), journal.cache)
                    journal.route.set_selected(1)
                    self.assertIn((1, 1), journal.cache)
                    deck = window.settings.get_child().get_last_child().get_first_child().get_next_sibling()
                    panel = deck.get_child_by_name('diagnostics').get_child().get_child().get_last_child()
                    with patch.object(window, 'get_clipboard') as clipboard:
                        panel.get_last_child().get_last_child().emit('clicked')
                        report = clipboard.return_value.set.call_args.args[0]
                        self.assertIn('Ready', report)
                        self.assertNotIn('private.test', report)
                    self.assertTrue(journal.clear.get_label())
                    journal.clear.emit('clicked')
                    self.assertFalse(window.events or journal.flows)
            finally:
                window.exiting = True
                window.destroy()

    @unittest.skipUnless(app.Gdk.Display.get_default(), 'Requires a GTK display')
    def test_filter_library_controls(self):
        prefs = {'policy': {'enabled': False, 'items': []}}
        w = Mock(prefs=prefs)
        w.manual = app.ManualFilters(w)
        panel = views.protection_panel(w)
        nav, overview, personal, book, imports = list(panel)
        head, columns = list(overview)
        master = head.get_last_child()
        self.assertFalse(master.get_active())
        self.assertNotIn('protection', prefs['policy'])
        master.set_active(True)
        list(nav)[3].set_active(True)
        categories = columns.get_first_child().get_first_child()
        library = book.get_first_child()
        _, search, results, toolbar = list(library)
        settings = prefs['policy']['protection']
        search.set_text('ad.doubleclick.net')
        search.emit('search-changed')
        self.assertEqual(results.get_first_child().get_first_child().get_text(), 'doubleclick.net')
        results.get_first_child().get_last_child().emit('clicked')
        self.assertIsNone(routes.blocked_by(settings, 'ad.doubleclick.net'))
        list(nav)[2].set_active(True)
        results.get_first_child().get_last_child().emit('clicked')
        self.assertEqual(routes.blocked_by(settings, 'ad.doubleclick.net'), 'ads')
        list(categories)[2].get_last_child().set_active(False)
        self.assertIsNone(routes.blocked_by(settings, 'mc.yandex.ru'))
        self.assertEqual(prefs['policy']['items'], [])
        self.assertEqual(w.persist.call_count, 4)

    @unittest.skipUnless(app.Gdk.Display.get_default(), 'Requires a GTK display')
    @patch('views.routes.running', return_value=['Discord', 'firefox', 'thunderbird'])
    def test_running_app_icons_and_selection(self, _):
        for exe, brand in views.APP_ICONS.items():
            image = views.rule_icon(routes.item('process', '/opt/' + exe, 'vpn'))
            self.assertEqual(Path(image.props.file).name, f'brand-{brand}.svg')
            self.assertIsNotNone(image.get_paintable())
        window = Mock(prefs={'policy': dict(enabled=True, default='direct', items=[])}, subs=[], session=None)
        view = views.RulesView(window)
        view.edit()
        form = view.form.get_child()
        picker = form.get_last_child().get_first_child()
        self.assertTrue(picker.get_enable_search())
        self.assertIsNotNone(picker.get_expression())
        picker.set_selected(2)
        self.assertEqual(picker.get_selected_item().get_string(), 'firefox')
        form.get_last_child().get_last_child().emit('clicked')
        self.assertEqual(view.items, [routes.item('process', 'firefox', 'vpn')])
        self.assertEqual(routes.preview(view.items, 'example.org', '/snap/firefox/123/usr/lib/firefox/firefox'), 0)
        view.edit()
        form = view.form.get_child()
        form.get_last_child().get_first_child().set_selected(1)
        form.get_last_child().get_last_child().emit('clicked')
        self.assertEqual(view.items[0]['value'], 'Discord')

    @unittest.skipUnless(app.Gdk.Display.get_default(), 'Requires a GTK display')
    def test_server_flag_is_a_color_image(self):
        node = {'name': '🇪🇪 Tallinn'}
        widget = app.location_widget(node).get_first_child()
        self.assertIsInstance(widget, app.Gtk.Image)
        self.assertTrue(widget.has_css_class('country-flag'))
        pix = app.flag_image('🇪🇪')
        pixels = pix.get_pixels()
        self.assertTrue(any(max(pixels[i:i+3]) - min(pixels[i:i+3]) > 25
                            for y in range(pix.get_height())
                            for i in range(y * pix.get_rowstride(), y * pix.get_rowstride() +
                                           pix.get_width() * pix.get_n_channels(), pix.get_n_channels())))

    @unittest.skipUnless(app.Gdk.Display.get_default(), 'Requires a GTK display')
    def test_mixed_rule_expands_inside_application_row(self):
        gtk = app.Gtk.Application(application_id='local.blackmamba.VezdehodNext.MixedRulesTest',
                                  flags=Gio.ApplicationFlags.NON_UNIQUE)
        gtk.register(None)
        with tempfile.TemporaryDirectory() as d, patch.object(profiles, 'HOME', Path(d)), \
             patch('views.routes.legacy', return_value=[]), patch('app.Tray'), \
             patch.object(app.GLib, 'timeout_add_seconds'):
            w = app.Window(gtk)
            try:
                w.stack.set_visible_child_name('rules')
                view = w.rules
                view.edit()
                kind = view.form.get_child().get_first_child().get_first_child()
                entry = kind.get_next_sibling().get_next_sibling()
                target = entry.get_next_sibling()
                self.assertEqual(kind.get_model().get_n_items(), 2)
                self.assertEqual(target.get_model().get_n_items(), 4)
                kind.set_selected(1)
                self.assertFalse(target.get_visible())
                kind.set_selected(0)
                self.assertTrue(target.get_visible())
                target.set_selected(3)
                entry.set_text('firefox')
                entry.emit('activate')

                row = view.content.get_first_child()
                panel = row.get_next_sibling()
                toggle = row.get_first_child().get_next_sibling()
                self.assertIn('0 conditions', toggle.get_tooltip_text())
                self.assertTrue(panel.get_reveal_child())
                toggle.emit('clicked')
                self.assertFalse(panel.get_reveal_child())
                toggle.emit('clicked')
                toolbar = panel.get_child().get_last_child()
                toolbar.get_last_child().emit('clicked')
                nested_form = panel.get_child().get_first_child().get_next_sibling()
                kind = nested_form.get_child().get_first_child().get_first_child()
                self.assertEqual(kind.get_model().get_n_items(), 3)
                entry = kind.get_next_sibling()
                entry.set_text('example.org')
                entry.emit('activate')

                rule = views.preferences()['policy']['items'][0]
                self.assertEqual((rule['value'], rule['target'], rule['default']), ('firefox', 'mixed', 'direct'))
                self.assertEqual(rule['items'], [routes.item('suffix', 'example.org', 'vpn')])
                row = view.content.get_first_child()
                self.assertTrue(row.get_next_sibling().get_reveal_child())
                self.assertIn('1 condition', row.get_first_child().get_next_sibling().get_tooltip_text())
                for n in range(3):
                    view.items[0]['items'].append(routes.item('domain', f'test{n}.example.org', 'direct'))
                view.render()
                more = view.content.get_first_child().get_next_sibling().get_child().get_last_child().get_prev_sibling()
                self.assertEqual(more.get_label(), '1 more')
                more.emit('clicked')
                self.assertEqual(view.content.get_first_child().get_next_sibling().get_child()
                                 .get_last_child().get_prev_sibling().get_label(), 'Show first three')

                # Switching to a whole-app route must not erase the user's conditions.
                expected = list(view.items[0]['items'])
                view.items[0]['default'] = 'block'
                for target_index in (0, 3):
                    view.edit(0)
                    body = view.form.get_child()
                    body.get_first_child().get_last_child().get_prev_sibling().set_selected(target_index)
                    body.get_last_child().get_last_child().emit('clicked')
                    if not target_index:
                        self.assertEqual(routes.matched_target(view.items[0], 'other.example'), 'vpn')
                restored = views.preferences()['policy']['items'][0]
                self.assertEqual(restored['items'], expected)
                self.assertEqual(restored['default'], 'block')

                view.edit()
                body = view.form.get_child()
                body.get_first_child().get_first_child().set_selected(1)
                body.get_last_child().get_last_child().emit('clicked')
                self.assertEqual(view.items[0], routes.any_application())
                self.assertIn('Any app', view.content.get_first_child().get_first_child().get_next_sibling().get_tooltip_text())
            finally:
                w.exiting = True
                w.close_request()
                w.destroy()

    @unittest.skipUnless(app.Gdk.Display.get_default(), 'Requires a GTK display')
    def test_language_and_scene_keep_session(self):
        gtk = app.Gtk.Application(application_id='local.blackmamba.VezdehodNext.AppearanceTest',
                                  flags=Gio.ApplicationFlags.NON_UNIQUE)
        gtk.register(None)
        with tempfile.TemporaryDirectory() as d, patch.object(profiles, 'HOME', Path(d)), \
             patch('views.routes.legacy', return_value=[]), patch('app.Tray'), \
             patch.object(app.GLib, 'timeout_add_seconds'):
            nodes = profiles.parse(LINK)[0]
            profiles.save(dict(subscriptions=[dict(name='Demo', nodes=nodes, updated=1)],
                               mode='socks', selected=nodes[0]['id']))
            w = app.Window(gtk)
            try:
                self.assertEqual(i18n.language, 'en')
                self.assertTrue(w.language_picker.is_ancestor(w.get_titlebar()))
                w.stack.set_visible_child_name('settings')
                session = w.session = Mock()
                w.active_index, w.active_node = 0, w.sub['nodes'][0]
                w.active_prefs = w.prefs.copy()
                w.traffic.down = 2 ** 20
                w.change_scene('downhill')
                for idx, lang in enumerate(i18n.LANGUAGES):
                    w.language_picker.set_selected(idx)
                    self.assertIs(w.session, session)
                    self.assertEqual(w.stack.get_visible_child_name(), 'settings')
                    self.assertEqual(w.tray.send.call_args.args[0]['language'], lang)
                    self.assertIn('1.0', w.readout.get_text())
                    self.assertFalse(w.board.get_visible())
                    self.assertTrue(w.scale_ring.get_visible())
                self.assertFalse(session.mock_calls)
                self.assertEqual(views.preferences()['scene'], 'downhill')
                self.assertEqual(views.preferences()['language'], 'zh')
                w.change_scene('snow')
                self.assertTrue(w.board.get_visible())
                self.assertFalse(w.scale_ring.get_visible())
            finally:
                w.session = None
                w.exiting = True
                w.close_request()
                w.destroy()

    @unittest.skipUnless(app.Gdk.Display.get_default(), 'Requires a GTK display')
    def test_sidebar_chart_stays_compact_when_resized(self):
        gtk = app.Gtk.Application(application_id='local.blackmamba.VezdehodNext.GraphTest',
                                  flags=Gio.ApplicationFlags.NON_UNIQUE)
        gtk.register(None)
        with tempfile.TemporaryDirectory() as d, patch.object(profiles, 'HOME', Path(d)), \
             patch('views.routes.legacy', return_value=[]), patch('app.Tray'), \
             patch.object(app.GLib, 'timeout_add_seconds'), patch.object(app.Window, 'lookup_ip'):
            nodes = profiles.parse(LINK)[0]
            profiles.save(dict(subscriptions=[dict(name='Demo', nodes=nodes, updated=1)],
                               mode='tun', selected=nodes[0]['id']))
            w = app.Window(gtk)
            try:
                w.session = app.Session()
                w.session.proc = Mock()
                w.active_index, w.active_node = 0, w.sub['nodes'][0]
                w.active_prefs = w.prefs.copy()
                w.traffic.history.extend([(300, 30), (1000, 80), (500, 60)])
                w.controls()
                side = w.get_child().get_first_child()
                for height in (1344, 800, 1680):
                    side.allocate(280, height, -1, None)
                    self.assertGreaterEqual(w.graph.get_height(), 38)
                    self.assertLessEqual(w.graph.get_height(), 120)
                    address = w.address_bar.compute_bounds(side)[1]
                    timer = w.timer.compute_bounds(side)[1]
                    self.assertLessEqual(timer.get_y() - address.get_y() - address.get_height(), 20)
                    graph = w.graph.compute_bounds(side)[1]
                    rates = w.rates.compute_bounds(side)[1]
                    gap = rates.get_y() - graph.get_y() - graph.get_height()
                    self.assertTrue(0 <= gap <= 16, gap)
                w.prefs['sidebar_chart'] = False
                w.controls()
                self.assertFalse(w.graph.get_visible())
                self.assertTrue(w.rates.get_visible())
                w.state['mode'] = 'socks'
                w.controls()
                self.assertTrue(w.copy_proxy.get_visible())
                self.assertFalse(w.graph.get_visible())
            finally:
                w.session = None
                w.exiting = True
                w.close_request()
                w.destroy()
