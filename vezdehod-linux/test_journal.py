import unittest
from concurrent.futures import Future
from unittest.mock import Mock, patch

import app
import journal


def usage(process='chrome', pid=42, route='vpn', network='tcp', down=0, up=0, active=1):
    return dict(process=process, pid=pid, route=route, network=network, down=down, up=up, active=active)


def packet(stamp, *rows, flows=()):
    return dict(time=stamp, usage=list(rows), connections=list(flows))


class TrafficTests(unittest.TestCase):
    def test_exact_elapsed_time_and_new_short_flows(self):
        first = packet(40, usage(down=3000, up=600))
        second = packet(42.5, usage(down=5500, up=1100), usage(route='direct', network='udp', down=250, active=0))
        measured = journal.with_rates(second, first)['usage']
        self.assertEqual((measured[0]['down_rate'], measured[0]['up_rate']), (1000, 200))
        self.assertEqual(measured[1]['down_rate'], 100)
        self.assertTrue(journal.active(measured[1]))
        self.assertEqual(journal.total(measured)['active'], 1)
        later = journal.with_rates(packet(44, *second['usage']), second)['usage']
        self.assertFalse(journal.active(later[1]))
        self.assertNotIn('down_rate', second['usage'][0])

    def test_counter_reset_and_first_sample_do_not_cause_a_spike(self):
        initial = packet(1, usage(down=8000000))
        for before in (None, initial, packet(.5, usage(down=9000000))):
            self.assertEqual(journal.with_rates(initial, before)['usage'][0]['down_rate'], 0)

    def test_mixed_app_filters_before_aggregation(self):
        data = packet(2, usage(down=500), usage(network='udp', route='direct', up=800),
                      usage(pid=99, route='server', down=1000), usage('', 0, active=0))
        rows = journal.with_rates(data, packet(1))['usage']
        by_speed = journal.grouped_usage(rows)
        self.assertEqual([key for key, _, _ in by_speed], [('chrome', 42), ('chrome', 99)])
        self.assertEqual({journal.direction(r) for r in by_speed[0][2]}, {'direct', 'vpn'})
        self.assertEqual(journal.grouped_usage(rows, order=1)[0][0], ('chrome', 99))
        self.assertEqual(journal.grouped_usage(rows, query='42', route='vpn')[0][1]['up'], 0)
        self.assertEqual(journal.grouped_usage(rows, protocol='udp')[0][1]['up'], 800)
        self.assertEqual(len(journal.grouped_usage(rows, route='vpn')), 2)
        self.assertEqual(len(journal.grouped_usage(rows, live=False)), 3)

    def test_connection_speed_uses_stable_ids_not_positions(self):
        first = packet(1, flows=[dict(usage(down=40), id=6)])
        second = packet(2, flows=[dict(usage(down=90), id=7), dict(usage(down=45), id=6)])
        self.assertEqual([r['down_rate'] for r in journal.with_rates(second, first)['connections']], [90, 5])

    @unittest.skipUnless(app.Gdk.Display.get_default(), 'Requires GTK')
    def test_drill_down_pause_and_router_change(self):
        w = Mock(events=[], journal_version=0, journal_router=None, busy=False, exiting=False)
        w.session = app.Session()
        router = w.session.router = Mock()
        view = w.journal = journal.JournalView(w)
        with patch.object(view.page, 'get_mapped', return_value=True):
            view.sync_router(router)
            for step in (1, 2):
                result = Future()
                result.set_result(packet(step, usage(down=1024 * step), usage(route='direct', up=512 * step)))
                view.ready(router, 0, result)
            self.assertIn((0, ('chrome', 42)), view.cache)
            view.toggle(('chrome', 42))
            self.assertIn(('chrome', 42), view.expanded)
            self.assertEqual(len(list(view.rows.get_first_child())), 2)
            view.pause.set_active(True)
            view.sample()
            w.probes.submit.assert_not_called()
            view.connections(('chrome', 42))
            self.assertEqual(view.mode, 1)
            self.assertEqual(view.selected, ('chrome', 42))
            self.assertTrue(view.chip.get_visible())
            view.unselect()
            self.assertIsNone(view.selected)
            w.session.router = None
            view.sync_router(None)
            view.ready(router, 0, result)
            self.assertIsNone(view.previous)
            self.assertFalse(view.usage)
            self.assertFalse(view.flows)


@unittest.skipUnless(app.Gdk.Display.get_default(), 'Requires GTK')
class JournalRefreshTests(unittest.TestCase):
    def setUp(self):
        w = self.w = Mock(events=[(1, 'first')], journal_version=0, journal_confirmed=0,
                          busy=False, exiting=False, session=app.Session())
        self.router = w.session.router = w.journal_router = Mock()
        self.view = w.journal = journal.JournalView(w)
        mapped = patch.object(self.view.page, 'get_mapped', return_value=True)
        mapped.start()
        self.addCleanup(mapped.stop)
        self.view.sync_router(self.router)

    def send(self, n):
        row = usage(down=n * 100)
        flow = dict(row, id=1, index=-1, time=1, address='192.0.2.1', domain='private.test', port=443)
        future = Future()
        future.set_result(packet(n, row, flows=[flow]))
        self.w.probes.submit.return_value = future
        with patch.object(journal.GLib, 'idle_add', side_effect=lambda fn, *args: fn(*args)):
            self.view.sample()

    def test_wait_for_clear_ack_before_accepting_destinations(self):
        self.view.tabs[1].set_active(True)
        self.send(1)
        self.assertIn((1, 1), self.view.cache)
        self.w.journal_version += 1
        self.view.reset_details()
        self.send(2)
        self.assertFalse(self.view.flows or self.view.previous['connections'])
        self.assertNotIn((1, 1), self.view.cache)
        self.w.journal_confirmed = self.w.journal_version
        self.send(3)
        self.assertIn((1, 1), self.view.cache)

    def test_pause_freezes_events_and_clear_still_works(self):
        self.view.tabs[2].set_active(True)
        self.view.pause.set_active(True)
        self.w.events.append((2, 'second'))
        self.view.refresh()
        self.assertNotIn((2, 2), self.view.cache)
        self.w.journal_router = None
        app.Window.clear_journal(self.w)
        self.assertNotIn((2, 1), self.view.cache)

    def test_update_in_place_preserves_selection(self):
        self.send(1)
        self.send(2)
        process = self.view.rows.get_first_child()
        self.send(3)
        self.assertIs(self.view.rows.get_first_child(), process)
        self.view.tabs[1].set_active(True)
        self.view.toggle(1)
        window = app.Gtk.Window(default_width=950, default_height=620)
        self.addCleanup(window.destroy)
        window.set_child(self.view.page)
        with patch.object(self.view, 'sample'):
            window.present()
            context = journal.GLib.MainContext.default()
            while not self.view.rows.get_width():
                context.iteration(True)
        address = self.view.rows.get_first_child().get_last_child().get_first_child()
        address.select_region(0, 7)
        self.assertEqual(address.get_selection_bounds(), (True, 0, 7))
        self.send(4)
        self.assertIs(self.view.rows.get_first_child().get_last_child().get_first_child(), address)
        self.assertEqual(address.get_selection_bounds(), (True, 0, 7))

    def test_pre_pause_sample_cannot_replace_new_baseline(self):
        self.send(1)
        old, new = Future(), Future()
        self.w.probes.submit.side_effect = [old, new]
        with patch.object(journal.GLib, 'idle_add', side_effect=lambda fn, *args: fn(*args)):
            self.view.sample()
            self.view.pause.set_active(True)
            self.view.pause.set_active(False)
            old.set_result(packet(2, usage(down=300)))
            self.assertIs(self.view.pending, new)
            new.set_result(packet(15, usage(down=1000000)))
        self.assertFalse(self.view.ready_for_speed)
        self.assertEqual(self.view.usage[0]['down_rate'], 0)

    def test_default_order_keeps_rows_after_speed_reversal_close_and_arrival(self):
        def show(n, *rows):
            result = Future()
            result.set_result(packet(n, *rows))
            self.view.ready(self.router, 0, result)
        code = usage('code', 12, down=400)
        codex = usage('codex', 23, down=100)
        show(1, code, codex)
        first = list(self.view.rows)
        self.assertEqual(len(first), 2)
        show(2, dict(codex, down=10000), code, usage('another', 4, down=999999))
        self.assertEqual(list(self.view.rows)[:2], first)
        show(3, dict(codex, down=10000, active=0), code, usage('another', 4, down=999999))
        self.assertEqual(list(self.view.rows)[:2], first)
        self.assertIn((0, ('codex', 23)), self.view.cache)
        self.view.live.set_active(True)
        self.assertNotIn((0, ('codex', 23)), self.view.cache)

    def test_search_distinguishes_codex_from_vs_code(self):
        data = packet(1, usage('code', 12, route='direct'), usage('codex', 23, route='vpn'))
        rows = journal.with_rates(data, None)['usage']
        self.assertEqual([k for k, _, _ in journal.grouped_usage(rows, 'vs code')], [('code', 12)])
        self.assertEqual([k for k, _, _ in journal.grouped_usage(rows, 'codex')], [('codex', 23)])

    def test_editor_codex_and_unrelated_traffic_share_pid_not_totals(self):
        editor = usage('code', 12, route='direct', down=1200)
        chat = dict(usage('code', 12, route='vpn', down=300), service='ChatGPT / Codex')
        result = Future()
        result.set_result(packet(3, editor, chat))
        self.view.ready(self.router, 0, result)
        self.assertEqual(len(self.view.cache), 2)
        self.view.search.set_text('codex')
        self.view.refresh()
        self.assertEqual(list(self.view.cache), [(0, ('ChatGPT / Codex · VS Code', 12))])
        self.assertEqual(self.view.rows.get_first_child().metrics[3].get_text(), journal.volume(300))
        self.view.route.set_selected(2)
        self.assertIn((0, None), self.view.cache)

    def test_idle_process_search_is_not_a_measured_vpn_route(self):
        self.w.active_prefs = {'policy': {'enabled': True, 'items': [journal.routes.item('process', 'codex', 'vpn')]}}
        self.view.search.set_text('codex')
        self.router.traffic.return_value = packet(1)
        def submit(fn):
            job = Future()
            job.set_result(fn())
            return job
        self.w.probes.submit.side_effect = submit
        with patch.object(journal, 'running_matches', return_value=[('/bin/codex', 55)]), \
             patch.object(journal.GLib, 'idle_add', side_effect=lambda fn, *args: fn(*args)):
            self.view.sample()
        text = self.view.rows.get_first_child().get_text()
        self.assertIn('Codex', text)
        self.assertIn('55', text)
        self.assertIn('VPN', text)
        self.assertFalse(self.view.usage)
