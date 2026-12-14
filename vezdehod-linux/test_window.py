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
        self.active_prefs = {'policy': {}}
        self.state = {'subscriptions': self.subs, 'selected': 'a'}
        self.prefs = {'stars': ['a'], 'wifi': {'net': 'a'}, 'show_offline': True, 'policy': {'items': []}}
        self.busy = self.session = self.cancel = self.ping_sub = None
        self.exiting = False
        self.health_pending = None
        self.wake_pending = False
        self.log_event = Mock()
        self.notify_connection = Mock()
        self.rows = {}
        self.ping_jobs = {}
        self.probes = Mock()
        self.probes.submit.side_effect = lambda *a, **kw: Future()
        for key in ('note', 'summary', 'form', 'result', 'controls', 'ping_progress', 'sort_results',
                    'update_summary', 'choose_subscription', 'combo', 'select', 'job'):
            setattr(self, key, Mock())


class WindowTests(unittest.TestCase):
    def test_ip_result_cannot_replace_new_session_address(self):
        w = TestWindow()
        w.session = Mock()
        w.exit_address = '203.0.113.8'
        old = Future()
        old.set_result('192.0.2.7')
        app.Window.ip_ready(w, w.session, object(), old)
        self.assertEqual(w.exit_address, '203.0.113.8')
        app.Window.ip_ready(w, w.session, w.session.proc, old)
        self.assertEqual(w.exit_address, '192.0.2.7')

    def test_copy_subscription_only_on_request(self):
        w = TestWindow()
        w.get_clipboard = Mock()
        app.Window.copy_subscription(w)
        w.get_clipboard.return_value.set.assert_called_once_with(w.sub['url'])
        self.assertNotIn(w.sub['url'], w.note.set_text.call_args.args[0])

    def test_tun_recovery_on_exit_or_three_failures(self):
        for cause in ('transport', 'router', 'checks'):
            w = TestWindow()
            w.next_expiry = None
            w.recover_connection = Mock()
            w.session = app.Session()
            w.session.tun_fd = 20
            w.session.proc = Mock()
            w.session.proc.poll.return_value = 1 if cause == 'transport' else None
            w.session.router = Mock()
            w.session.router.proc.poll.return_value = 1 if cause == 'router' else None
            if cause == 'checks':
                for _ in range(3):
                    w.session.checked(None, 'offline')
            app.Window.tick(w)
            w.recover_connection.assert_called_once()
            self.assertEqual(w.session.tun_fd, 20)
            w.session.proc.poll.assert_called_once()

    def test_health_status_rejects_stale_check(self):
        w = TestWindow()
        w.session = app.Session()
        w.session.proc = Mock()
        failed = Future()
        failed.set_exception(app.Problem('offline'))
        w.health_pending = failed
        app.Window.health_ready(w, w.session, object(), failed)
        self.assertEqual(w.session.failures, 0)
        w.health_pending = failed
        app.Window.health_ready(w, w.session, w.session.proc, failed)
        self.assertEqual(w.session.failures, 1)
        success = Future()
        success.set_result((40, {'lookups': 8}, ''))
        w.health_pending = success
        app.Window.health_ready(w, w.session, w.session.proc, failed)
        self.assertIs(w.health_pending, success)
        app.Window.health_ready(w, w.session, w.session.proc, success)
        self.assertEqual((w.session.failures, w.session.last_error, w.session.last_delay), (0, '', 40))
        self.assertEqual(w.session.stats, {'lookups': 8})

    def test_recovery_keeps_saved_primary_and_displays_active_backup(self):
        w = TestWindow()
        primary, backup = w.nodes
        w.subs = [dict(w.sub, nodes=[primary]), dict(w.sub, nodes=[backup])]
        w.active_index, w.active_node = 0, primary
        w.active_prefs = {'backup_node': backup['id']}
        w.session = Mock()
        w.session.restore.return_value = backup, 42
        app.Window.recover_connection(w)
        _, work, done = w.job.call_args.args
        done(work())
        w.session.restore.assert_called_once_with(primary, w.active_prefs, backup)
        self.assertEqual((w.active_index, w.active_node['id'], w.state['selected']), (1, 'b', 'a'))

    @patch('app.GLib.idle_add', side_effect=lambda callback, *args: callback(*args))
    def test_only_diagnostics_needs_stats_not_the_rule_list(self, _):
        w = TestWindow()
        w.stats_pending, w.next_stats = None, 0
        w.get_visible = Mock(return_value=True)
        w.stack = Mock()
        w.stack.get_visible_child_name.return_value = 'rules'
        w.session = app.Session()
        w.session.router = Mock()
        w.session.stats = {'vpn-primary': 40}
        app.Window.sample_rules(w, w.session, 100)
        w.probes.submit.assert_not_called()
        w.stack.get_visible_child_name.return_value = 'settings'
        w.settings_section = 'diagnostics'
        app.Window.sample_rules(w, w.session, 100)
        w.probes.submit.assert_called_once_with(w.session.router.report)
        w.stats_pending.set_result({'hits': {'4': 2}})
        self.assertEqual(w.session.stats, {'vpn-primary': 40, 'hits': {'4': 2}})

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
