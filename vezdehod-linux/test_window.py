import time
import unittest
from concurrent.futures import Future
from unittest.mock import Mock, patch

import app
from tray import TrayActivation


class TestWindow:
    sub = app.Window.sub
    can_remove = app.Window.can_remove
    selected = app.Window.selected
    cancel_checks = app.Window.cancel_checks
    ping_done = app.Window.ping_done

    def __init__(self):
        now = time.time()
        self.nodes = [dict(id='a', name='Paris', ms=2, checked=now - 3600),
                      dict(id='b', name='Paris', ms=51, checked=now)]
        self.subs = [dict(name='Demo', nodes=self.nodes, url='https://example.org')]
        self.index = 0
        self.active_index = None
        self.state = {'subscriptions': self.subs, 'selected': 'a'}
        self.prefs = {'stars': ['a'], 'wifi': {'net': 'a'}, 'show_offline': True}
        self.busy = self.session = self.cancel = self.ping_sub = None
        self.exiting = False
        self.rows = {}
        self.ping_jobs = {}
        self.probes = Mock()
        self.probes.submit.side_effect = lambda *a, **kw: Future()
        for key in ('note', 'summary', 'form', 'result', 'controls', 'ping_progress', 'sort_results',
                    'update_summary', 'choose_subscription', 'combo', 'select', 'job'):
            setattr(self, key, Mock())


class WindowTests(unittest.TestCase):
    @patch('app.label')
    @patch('app.save')
    def test_active_subscription_cannot_be_removed(self, save, label):
        w = TestWindow()
        w.session, w.active_index = Mock(), 0
        w.dialog = Mock()
        app.Window.remove_dialog(w)
        w.dialog.assert_not_called()
        save.assert_not_called()

    @patch('app.label')
    @patch('app.save')
    def test_remove_before_or_after_active(self, save, label):
        for index in (0, 2):
            w = TestWindow()
            active = w.sub
            w.subs[:] = [dict(active, name='First'), active, dict(active, name='Last')]
            w.session, w.active_index, w.index = Mock(), 1, index
            w.dialog = lambda title, action, content, accept: accept()
            app.Window.remove_dialog(w)
            self.assertEqual(len(w.subs), 2)
            self.assertIs(w.subs[w.active_index], active)
            w.choose_subscription.assert_called_once_with(w.active_index)
            self.assertFalse(w.session.mock_calls)

    @patch('app.label')
    @patch('app.save')
    def test_stale_delete_confirmation(self, save, label):
        w = TestWindow()
        w.subs.append(dict(w.sub, name='Other'))
        w.dialog = Mock()
        app.Window.remove_dialog(w)
        confirm = w.dialog.call_args.args[-1]
        w.index = 1
        confirm()
        self.assertEqual(len(w.subs), 2)
        w.index = 0
        w.session, w.active_index = Mock(), 0
        confirm()
        self.assertEqual(len(w.subs), 2)
        save.assert_not_called()

    @patch('app.save')
    def test_refresh_keeps_same_name_references(self, save):
        w = TestWindow()
        app.Window.download(w)
        w.job.call_args.args[2](dict(w.sub, nodes=[n.copy() for n in w.nodes]))
        self.assertEqual(w.prefs['stars'], ['a'])
        self.assertEqual(w.prefs['wifi']['net'], 'a')

    def test_blank_subscription_is_not_refresh(self):
        w = TestWindow()
        app.Window.download(w, '')
        w.subs.clear()
        app.Window.download(w, '')
        w.job.assert_not_called()

    def test_tray_prefers_recent_ping(self):
        w = TestWindow()
        w.session = True
        app.Window.tray_action(w, ['profiles', 0])
        w.select.assert_called_once_with(w.nodes[1])

    def test_expired_ping_resorts_list(self):
        w = TestWindow()
        w.next_expiry = time.time() - 1
        app.Window.tick(w)
        w.sort_results.assert_called_once()

    @patch('app.GLib.idle_add')
    @patch('app.save')
    def test_cancel_keeps_pending_and_saves_finished(self, save, idle):
        w = TestWindow()
        pending = w.nodes[1].copy()
        app.Window.batch(w)
        job = w.ping_jobs['a']
        job.set_result(75)
        w.ping_done(w.nodes[0], job)
        w.cancel_checks()
        self.assertEqual(w.nodes[1], pending)
        self.assertEqual(w.nodes[0]['ms'], 75)
        save.assert_called_once_with(w.state)

    @patch('app.label')
    @patch('app.GLib.idle_add')
    @patch('app.save')
    def test_delete_subscription_ignores_late_ping(self, save, idle, label):
        w = TestWindow()
        app.Window.batch(w, [w.nodes[0]])
        job = w.ping_jobs['a']
        job.set_result(75)
        w.dialog = lambda title, action, content, accept: accept()
        app.Window.remove_dialog(w)
        w.ping_done(w.nodes[0], job)
        self.assertEqual(w.nodes[0]['ms'], 2)
        self.assertFalse(w.ping_jobs)

    def test_activation_is_single_use(self):
        activation = TrayActivation()
        with patch('tray.time.monotonic', return_value=101):
            activation.pending = (100, 'test')
            self.assertEqual(activation.take(), 'test')
            self.assertIsNone(activation.take())
            activation.pending = (95, 'expired')
            self.assertIsNone(activation.take())

    def test_ping_age(self):
        node = {'ms': 73, 'checked': 100}
        self.assertTrue(app.recent(node, now=999))
        self.assertFalse(app.recent(node, now=1000))
        self.assertFalse(app.recent(node, now=99))
        self.assertFalse(app.recent({}, now=1000))
        self.assertIn('73 мс', app.ping_text(node))

    def test_old_ping_not_ranked_as_live(self):
        fast_old = {'ms': 2, 'checked': 100}
        current = {'ms': 210, 'checked': 990}
        timeout = {'ms': None, 'checked': 990}
        self.assertLess(app.ping_order(current, 1000), app.ping_order(fast_old, 1000))
        self.assertEqual(app.ping_order(fast_old, 1000), app.ping_order({}, 1000))
        self.assertGreater(app.ping_order(timeout, 1000), app.ping_order({}, 1000))
