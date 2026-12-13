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

    def test_catalog(self):
        for module in ('app', 'views', 'tray', 'routes', 'engine', 'profiles'):
            tree = ast.parse((app.ROOT / (module + '.py')).read_text())
            for call in ast.walk(tree):
                if isinstance(call, ast.Call) and getattr(call.func, 'id', '') == 'tr':
                    if isinstance(call.args[0], ast.Constant):
                        self.assertIn(call.args[0].value, i18n.MESSAGES)
        for key in (*routes.TARGETS.values(), *routes.KINDS.values()):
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
