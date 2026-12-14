import unittest
from collections import deque
from concurrent.futures import Future
from unittest.mock import Mock, patch

import app
import journal
import manual


def usage(process='chrome', pid=42, route='vpn', network='tcp', down=0, up=0, active=1):
    return dict(process=process, pid=pid, started=777 if pid else 0, route=route, network=network, down=down, up=up, active=active)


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
        self.assertEqual([key for key, _, _ in by_speed], [('chrome', 42, 777), ('chrome', 99, 777)])
        self.assertEqual({journal.direction(r) for r in by_speed[0][2]}, {'direct', 'vpn'})
        self.assertEqual(journal.grouped_usage(rows, order=1)[0][0], ('chrome', 99, 777))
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
        w = Mock(prefs={}, events=[], journal_version=0, journal_router=None, busy=False, exiting=False)
        w.session = app.Session()
        router = w.session.router = Mock()
        w.manual = manual.ManualFilters(w)
        view = w.journal = journal.JournalView(w)
        with patch.object(view.page, 'get_mapped', return_value=True):
            view.sync_router(router)
            for step in (1, 2):
                result = Future()
                result.set_result(packet(step, usage(down=1024 * step), usage(route='direct', up=512 * step)))
                view.ready(router, 0, result)
            self.assertIn((0, ('chrome', 42, 777)), view.cache)
            view.toggle(('chrome', 42, 777))
            self.assertIn(('chrome', 42, 777), view.expanded)
            self.assertEqual(len(list(view.rows.get_first_child())), 2)
            view.pause.set_active(True)
            view.sample()
            w.probes.submit.assert_not_called()
            view.connections(('chrome', 42, 777))
            self.assertEqual(view.mode, 1)
            self.assertEqual(view.selected, ('chrome', 42, 777))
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
        w = self.w = Mock(prefs={}, events=[(1, 'first')], journal_version=0, journal_confirmed=0,
                          busy=False, exiting=False, session=app.Session())
        self.router = w.session.router = w.journal_router = Mock()
        w.manual = manual.ManualFilters(w)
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
        self.assertIn((0, ('codex', 23, 777)), self.view.cache)
        self.view.live.set_active(True)
        self.assertNotIn((0, ('codex', 23, 777)), self.view.cache)

    def test_search_distinguishes_codex_from_vs_code(self):
        data = packet(1, usage('code', 12, route='direct'), usage('codex', 23, route='vpn'))
        rows = journal.with_rates(data, None)['usage']
        self.assertEqual([k for k, _, _ in journal.grouped_usage(rows, 'vs code')], [('code', 12, 777)])
        self.assertEqual([k for k, _, _ in journal.grouped_usage(rows, 'codex')], [('codex', 23, 777)])

    def test_editor_codex_and_unrelated_traffic_share_pid_not_totals(self):
        editor = usage('code', 12, route='direct', down=1200)
        chat = dict(usage('code', 12, route='vpn', down=300), service='ChatGPT / Codex')
        result = Future()
        result.set_result(packet(3, editor, chat))
        self.view.ready(self.router, 0, result)
        self.assertEqual(len(self.view.cache), 2)
        self.view.search.set_text('codex')
        self.view.refresh()
        self.assertEqual(list(self.view.cache), [(0, ('ChatGPT / Codex · VS Code', 12, 777))])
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

    def test_inline_destinations_pid_filter_ipv6_and_privacy(self):
        def show(n):
            tcp = usage(down=10*n)
            udp = usage(network='udp', route='direct', up=20*n)
            other = usage(pid=99)
            flows = [dict(tcp, id=1, time=121, domain='one.test', address='192.0.2.1', port=443, index=2),
                     dict(udp, id=2, time=122, domain='', address='2001:db8::1', port=53, index=-1),
                     dict(other, id=3, time=123, domain='other.test', address='192.0.2.3', port=80, index=-1)]
            result = Future()
            result.set_result(packet(n, tcp, udp, other, flows=flows))
            self.view.ready(self.router, 0, result)
        self.w.session.hit_map = {'2': 4}
        key = ('chrome', 42, 777)
        show(1)
        self.view.toggle(key)
        def rows():
            return self.view.cache[0, key][1].address_rows
        self.assertEqual(set(rows()), {1, 2})
        first = rows()[1]
        self.assertEqual(first.get_first_child().get_last_child().get_first_child().get_text(), 'one.test')
        self.assertEqual(first.get_first_child().get_last_child().get_last_child().get_text(), '192.0.2.1:443')
        self.assertEqual(rows()[2].get_first_child().get_last_child().get_last_child().get_text(), '[2001:db8::1]:53')
        self.assertEqual(list(first)[2].get_last_child().get_child().get_text(), journal.tr('Правило №{}', 5))
        show(2)
        self.assertIs(rows()[1], first)
        self.assertIn(journal.rate(10), first.values[0].get_text())
        self.view.protocol.set_selected(2)
        self.assertEqual(set(rows()), {2})
        self.view.protocol.set_selected(0)
        self.view.route.set_selected(1)
        self.assertEqual(set(rows()), {1})
        self.view.reset_details()
        self.assertEqual(set(rows()), {None})
        self.assertFalse(self.view.flows or self.view.previous['connections'])

    def test_retention_while_paused_removes_only_expired_data(self):
        self.w.events = deque([(1, 'old'), (390, 'recent')])
        self.send(1)
        self.view.toggle(('chrome', 42, 777))
        self.view.pause.set_active(True)
        with patch.object(journal.time, 'time', return_value=400):
            self.view.expire(300)
        self.assertEqual(list(self.w.events), [(390, 'recent')])
        self.assertEqual(self.view.paused_events, ((390, 'recent'),))
        self.assertFalse(self.view.flows or self.view.previous['connections'])
        self.assertEqual(self.view.usage[0]['down'], 100)
        self.assertEqual(set(self.view.rows.get_first_child().address_rows), {None})

    def test_blocked_process_survives_live_filter_and_does_not_follow_reused_pid(self):
        self.w.manual.items = [manual.create('pid', process='chrome', source=usage())]
        rows = [dict(usage(active=0), blocked=True), dict(usage(), started=778)]
        result = Future()
        result.set_result(packet(1, *rows))
        self.view.ready(self.router, 0, result)
        self.view.live.set_active(True)
        self.assertEqual(len(self.view.cache), 2)
        self.view.route.set_selected(3)
        key = ('chrome', 42, 777)
        self.assertEqual(list(self.view.cache), [(0, key)])
        self.view.toggle(key)
        row = self.view.cache[0, key][1]
        row.block_button.emit('clicked')
        self.w.worker.submit.assert_called_once_with(self.router.set_manual, [])

    def test_clear_while_paused_resets_totals_and_prunes_idle_processes(self):
        before = Future()
        before.set_result(packet(1, usage(down=3000), usage('ssh', 7, active=0, up=300),
                                 usage('ssh', 8, active=0, up=300)))
        self.view.ready(self.router, 0, before)
        self.view.pause.set_active(True)
        self.w.journal_router = None
        self.view.record.set_active(False)
        cleared = Future()
        cleared.set_result(packet(2, usage()))
        self.w.probes.submit.return_value = cleared
        with patch.object(journal.GLib, 'idle_add', side_effect=lambda fn, *args: fn(*args)):
            app.Window.clear_journal(self.w)
        self.w.probes.submit.assert_called_once_with(self.router.traffic, reset=True)
        self.assertTrue(self.view.pause.get_active())
        self.assertFalse(self.w.events or self.view.paused_events or self.view.flows)
        self.assertEqual(list(self.view.cache), [(0, ('chrome', 42, 777))])
        self.assertEqual(set(self.view.positions), {('chrome', 42, 777)})
        self.assertEqual(journal.total(self.view.usage)['down'], 0)
        self.assertEqual(journal.total(self.view.usage)['active'], 1)

    def test_clear_invalidates_inflight_sample_and_counts_only_new_bytes(self):
        self.send(1)
        previous, cleared, after = Future(), Future(), Future()
        self.w.probes.submit.side_effect = [previous, cleared, after]
        with patch.object(journal.GLib, 'idle_add', side_effect=lambda fn, *args: fn(*args)):
            self.view.sample()
            app.Window.clear_journal(self.w)
            self.view.sample()
            cleared.set_result(packet(4, usage()))
            previous.set_result(packet(3, usage('ssh', 7, down=40000), flows=[dict(usage(), id=8, index=2)]))
            self.assertFalse(self.view.flows or self.view.previous['connections'])
            self.assertEqual(self.view.usage[0]['down'], 0)
            self.view.sample()
            after.set_result(packet(6, usage(down=50)))
        self.assertEqual(self.view.usage[0]['down_rate'], 25)
        self.assertTrue(self.view.record.get_active())
        self.assertNotIn((0, ('ssh', 7, 777)), self.view.cache)

    def test_connections_pair_local_app_and_service_icons(self):
        for process, domain, app_icon, site_icon in [
                ('code', 'chatgpt.com', 'visualstudiocode', 'openai'),
                ('chrome', 'accounts.youtube.com', 'chrome', 'youtube'),
                ('telegram-desktop', 'api.telegram.org', 'telegram', 'telegram'),
                ('brave', 'gemini.google.com', 'brave', 'googlegemini'),
                ('firefox', 'cloud.mail.ru', 'firefoxbrowser', 'maildotru'),
                ('anydesk', 'vk.com', 'anydesk', 'vk'),
                ('codex', 'disk.yandex.ru', 'openai', 'yandex')]:
            flow = dict(usage(process), id=1, time=1, domain=domain, address='192.0.2.1', port=443)
            line = self.view.flow_row(flow).get_first_child().get_child().get_child()
            for column, brand, size in [(1, app_icon, 18), (2, site_icon, 16)]:
                icon = list(line)[column].get_first_child()
                self.assertTrue(icon.props.file.endswith('brand-' + brand + '.svg'))
                self.assertEqual(icon.get_pixel_size(), size)
                self.assertIsNotNone(icon.get_paintable())
        for host in ('', 'notchatgpt.com', 'google.com.example'):
            icon = journal.rule_icon({'kind': 'domain', 'value': host})
            self.assertEqual(icon.get_icon_name(), 'vz-globe-symbolic')

    def test_expanded_process_has_one_actions_menu_with_scoped_history(self):
        self.send(1)
        key = ('chrome', 42, 777)
        self.view.route.set_selected(1)
        self.view.protocol.set_selected(1)
        self.view.toggle(key)
        header = self.view.cache[0, key][1].get_last_child().get_first_child()
        self.assertEqual(len(list(header)), 2)
        menu = header.get_last_child()
        self.assertIsInstance(menu, app.Gtk.MenuButton)
        actions = menu.get_popover().get_child()
        for action in actions:
            if isinstance(action, app.Gtk.Button):
                icon, title = list(action.get_child())
                self.assertIsInstance(icon, app.Gtk.Image)
                self.assertEqual(title.get_xalign(), 0)
        self.assertIn('PID 42', actions.get_last_child().get_child().get_last_child().get_text())
        actions.get_first_child().emit('clicked')
        self.assertEqual(self.view.mode, 1)
        self.assertEqual(self.view.selected, key)
        self.assertIn((1, 1), self.view.cache)
        self.assertEqual(self.view.route.get_selected(), 0)
        self.assertEqual(self.view.protocol.get_selected(), 0)

    def test_expanded_addresses_grow_without_nested_scroll(self):
        def load(n):
            flow = dict(usage(), index=2, time=10, address='192.0.2.1', port=443)
            result = Future()
            result.set_result(packet(n, usage(active=n), flows=[dict(flow, id=i+1, domain=f'site{i}.test') for i in range(n)]))
            self.view.ready(self.router, 0, result)
        load(1)
        key = ('chrome', 42, 777)
        self.view.toggle(key)
        parent = self.view.cache[0, key][1]
        load(5)
        self.assertEqual(len(parent.address_rows), 5)
        self.assertIs(parent.destinations.get_parent(), parent.get_last_child())
        load(128)
        self.assertEqual(len(parent.address_rows), 5)
        parent.more.emit('clicked')
        self.assertEqual(len(parent.address_rows), 10)
        self.view.tabs[1].set_active(True)
        self.assertLess(len(self.view.cache), 30)
        self.view.search.set_text('site121.test')
        self.view.refresh()
        self.assertIn((1, 122), self.view.cache)

    def test_destination_menu_no_overlapping_tooltip(self):
        self.send(1)
        menu = self.view.destination_menu(self.view.flows[0])
        self.assertFalse(menu.get_has_tooltip())
