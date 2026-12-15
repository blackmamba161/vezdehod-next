import copy
import io
import itertools
import json
import runpy
import socket
import unittest
from unittest.mock import Mock, patch

import engine
import profiles
import routes
import tunnel


class Network(unittest.TestCase):
    def test_wrong_interface_or_dns_is_not_healthy(self):
        with patch.object(engine.subprocess, 'run', return_value=Mock(returncode=0, stdout=b'[{"dev":"wlan0"}]')):
            with self.assertRaises(profiles.Problem):
                engine.check_tun_routes(True)
        with patch.object(engine.subprocess, 'run') as command:
            command.return_value = Mock(returncode=0, stdout='Link 1: 8.8.8.8 8.8.4.4')
            with self.assertRaises(profiles.Problem):
                engine.check_system_dns(0, query=True)
            command.side_effect = [Mock(returncode=0, stdout='Link 1: 1.1.1.1 9.9.9.9'), Mock(returncode=1)]
            with self.assertRaises(profiles.Problem):
                engine.check_system_dns(0, query=True)

    def test_diagnostics_accepts_vpn_dns_backup_but_not_two_failures(self):
        router = Mock()
        values = {'vpn-primary': -1, 'vpn-backup': 20, 'local-primary': -1}
        router.report.return_value = values
        with patch.object(engine, 'kernel_routes', return_value={4: True, 6: True}), \
             patch.object(engine, 'check_system_dns'), patch.object(engine, 'measure', return_value=45):
            delay, stats, error = engine.tunnel_health((20222, 'secret'), True, 0, router)
            self.assertEqual((delay, stats['vpn-backup'], error), (45, 20, ''))
            values['vpn-backup'] = -1
            _, stats, error = engine.tunnel_health((20222, 'secret'), True, 0, router)
            self.assertTrue(error)
            self.assertTrue(stats['system_dns'])

    def test_provider_domains_only_include_exact_transport_endpoints(self):
        node = {'config': {'outbounds': [
            {'protocol': 'vless', 'settings': {'vnext': [{'address': 'Node.Example.org.'}, {'address': '192.0.2.3'}]},
             'streamSettings': {'tlsSettings': {'serverName': 'disguise.example'}}},
            {'protocol': 'hysteria', 'settings': {'address': 'hy.example'}},
            {'protocol': 'trojan', 'settings': {'servers': [{'address': 'bücher.example'}, {'address': '[2001:db8::1]'}]}},
            {'protocol': 'wireguard', 'settings': {'peers': [{'endpoint': 'wg.example:443'}, {'endpoint': '[::1]:443'}]}},
            {'protocol': 'freedom', 'settings': {'address': 'ordinary.example'}},
            {'protocol': 'dns', 'settings': {'address': 'dns.example'}},
            {'protocol': 'socks', 'settings': {'servers': [{'address': '*.example.org'}, {'address': 'bad/path'}]}}]}}
        self.assertEqual(engine.provider_domains(node), {'node.example.org', 'hy.example', 'xn--bcher-kva.example', 'wg.example'})
        self.assertFalse(engine.provider_domains({'config': {}}))

    def test_provider_dns_tracks_concurrent_probes_and_rejects_bad_updates(self):
        router = tunnel.Router.__new__(tunnel.Router)
        router.monitor_lock = tunnel.threading.Lock()
        router.monitor = Mock()
        router.provider_names = {}
        router.samples = io.BytesIO(b'ok\nok\nerror\nok\n')
        router.set_provider('vpn', {'first.test'})
        router.set_provider('probe1', {'probe.test'})
        router.set_provider('probe2', {'probe.test'})
        router.set_provider('probe1', set())
        with self.assertRaises(profiles.Problem):
            router.set_provider('vpn', {'wrong.test'})
        router.set_provider('probe2', set())
        self.assertEqual(router.monitor.sendall.call_args.args[0], b'providers ["first.test"]\n')
        self.assertEqual(router.provider_names, {'vpn': {'first.test'}})

    def test_provider_bounds_unacknowledged_data_not_idle_connections(self):
        node = {'config': {'outbounds': [
            {'tag': 'vpn', 'protocol': 'vless'},
            {'tag': 'explicit', 'protocol': 'trojan', 'streamSettings': {'sockopt': {'tcpUserTimeout': 45000}}},
            {'tag': 'chained', 'protocol': 'vless', 'streamSettings': {'sockopt': {'dialerProxy': 'vpn'}}},
            {'tag': 'direct', 'protocol': 'freedom'}]}}
        before = copy.deepcopy(node)
        profile = engine.provider_runtime(node, {}, 'uplink', 20220, 'pw', 20221, 'uuid')
        opts = [out['streamSettings']['sockopt'] for out in profile['outbounds']]
        self.assertEqual(opts[0], {'interface': 'uplink', 'tcpUserTimeout': 20000})
        self.assertEqual(opts[1]['tcpUserTimeout'], 45000)
        self.assertEqual(opts[2], {'dialerProxy': 'vpn'})
        self.assertEqual(opts[3], {'interface': 'uplink'})
        self.assertEqual(node, before)

    def test_provider_relay_never_hits_subscription_direct_rules(self):
        node = {'config': {'outbounds': [{'tag': 'vpn', 'protocol': 'vless'},
                                         {'tag': 'direct', 'protocol': 'freedom'}],
                           'routing': {'balancers': [{'tag': 'both', 'selector': ['vpn', 'direct']}],
                                       'rules': [{'type': 'field', 'network': 'tcp,udp', 'balancerTag': 'both'}]}}}
        profile = engine.provider_runtime(node, {}, 'uplink', 20220, 'pw', 20221, 'uuid')
        first = profile['routing']['rules'][0]
        self.assertEqual(first['inboundTag'], ['app-entry', 'app-probe'])
        self.assertEqual(first['outboundTag'], 'vpn')
        node['config']['routing']['balancers'][0]['selector'] = ['vpn']
        profile = engine.provider_runtime(node, {}, 'uplink', 20220, 'pw', 20221, 'uuid')
        self.assertEqual(profile['routing']['rules'][0]['balancerTag'], 'both')

    def test_strict_tun_has_no_direct_fallback(self):
        chrome = routes.item('process', 'chrome', 'mixed')
        chrome['items'] = [routes.item('suffix', 'denied.test', 'block')]
        policy = dict(enabled=True, default='direct', strict=True,
                      items=[chrome, routes.item('process', 'editor', 'direct')])
        node = {'config': {'outbounds': [{'tag': 'vpn', 'protocol': 'vless'}]}}
        saved = copy.deepcopy(policy)
        c = engine.runtime(node, 20558, 'test', True, policy)
        rules = c['routing']['rules']
        self.assertEqual(rules[-1]['outboundTag'], 'vpn')
        self.assertNotIn('next-direct', {r.get('outboundTag') for r in rules})
        self.assertTrue(any(r.get('domain') == ['domain:denied.test'] and r['outboundTag'] == 'next-block'
                            for r in rules))
        self.assertEqual(policy, saved)
        self.assertNotIn('fakedns', c)
        self.assertEqual(engine.runtime(node, 20558, '', False, policy)['routing']['rules'][-1]['outboundTag'],
                         'next-direct')

    def test_strict_without_user_rules_and_ambiguous_provider(self):
        policy = dict(enabled=False, strict=True)
        node = {'config': {'outbounds': [{'tag': 'vpn', 'protocol': 'vless'},
                                         {'tag': 'other', 'protocol': 'freedom'}],
                           'routing': {'rules': [{'network': 'tcp,udp', 'outboundTag': 'other'}]}}}
        c = engine.runtime(node, 20558, 'test', True, policy)
        self.assertEqual(c['routing']['rules'][0]['outboundTag'], 'vpn')
        node['config']['routing']['rules'][0] = {'network': 'tcp,udp', 'balancerTag': 'pool'}
        with self.assertRaises(profiles.Problem):
            engine.runtime(node, 20558, 'test', True, policy)

    def test_protected_dns_keeps_mixed_names_and_normal_direct_route(self):
        group = routes.item('process', 'chrome', 'mixed')
        group['items'].append(routes.item('suffix', 'selected.test', 'vpn'))
        policy = dict(enabled=True, default='direct', vpn_dns=True, items=[group])
        c = tunnel.configuration({'policy': policy}, 'lo', 20558, 'test')
        self.assertEqual(c['dns']['final'], 'vpn')
        self.assertTrue(c['dns']['independent_cache'])
        self.assertTrue(c['dns']['reverse_mapping'])
        self.assertEqual(c['route']['final'], 'direct')
        self.assertTrue(any(r.get('port') == 53 and r['action'] == 'hijack-dns' for r in c['route']['rules']))
        self.assertTrue(any(r.get('domain_suffix') == ['selected.test'] and r['outbound'] == 'vpn'
                            for r in c['route']['rules']))

    def test_recovery_keeps_fd_after_failure(self):
        session = engine.Session()
        session.tun_fd = socket.socket().detach()
        fd = session.tun_fd
        try:
            with patch.object(session, 'start', side_effect=[profiles.Problem('offline'), 76]), \
                 patch.object(engine, 'check_tun_routes') as check:
                with self.assertRaises(profiles.Problem):
                    session.recover('profile', {})
                self.assertEqual(session.tun_fd, fd)
                self.assertEqual(session.recover('profile', {}), 76)
                check.assert_called_once_with(False)
        finally:
            session.stop()

    def test_restore_keeps_router_between_primary_and_backup_attempts(self):
        session = engine.Session()
        primary, backup = {'id': 'main'}, {'id': 'spare'}
        with patch.object(session, 'recover', side_effect=[profiles.Problem('offline'), 76]) as recover, \
             patch.object(session, 'stop_core') as stop:
            self.assertEqual(session.restore(primary, {}, backup), (backup, 76))
            self.assertEqual([call.args for call in recover.call_args_list], [(primary, {}), (backup, {})])
            stop.assert_not_called()

    def test_switch_dns_flush_uses_independent_channel(self):
        router = tunnel.Router.__new__(tunnel.Router)
        router.monitor_lock = tunnel.threading.Lock()
        router.monitor = Mock()
        router.samples = io.BytesIO(b'ok\n')
        router.clear_dns()
        router.monitor.sendall.assert_called_once_with(b'flush-dns\n')

    def test_router_stats_can_carry_all_rule_hits(self):
        router = tunnel.Router.__new__(tunnel.Router)
        router.lock = tunnel.threading.Lock()
        router.channel = Mock()
        counts = {'hits': {str(i): 10 ** 12 for i in range(4096)}}
        router.stream = io.BytesIO(json.dumps(counts).encode() + b'\n')
        self.assertEqual(router.report(), counts)
        router.channel.sendall.assert_called_once_with(b'stats\n')

    def test_download_measurement_requires_complete_success_over_private_proxy(self):
        response = Mock(returncode=0, stdout='200 4194304 123456.5')
        with patch.object(engine.subprocess, 'run', return_value=response) as run:
            self.assertEqual(engine.download_speed(20222, 'secret'), 123456.5)
            self.assertNotIn('secret', str(run.call_args.args))
            self.assertIn('socks5h://127.0.0.1:20222', run.call_args.kwargs['input'])
            for output in ('200 4194303 123456.5', '302 4194304 123456.5', '200 4194304 nan'):
                response.stdout = output
                with self.assertRaises(profiles.Problem):
                    engine.download_speed(20222, 'secret')

    def test_domain_resolvers_bootstrap_on_the_same_detour(self):
        prefs = {'dns_custom': 'resolver.test', 'dns_primary': 'custom', 'dns_local': 'custom',
                 'dns_bootstrap': '192.0.2.12', 'dns_local_backup': 'Google'}
        roles = {r['tag']: r for r in tunnel.dns_servers(prefs, [])}
        for role, detour in (('vpn', 'vpn'), ('local', 'direct')):
            self.assertEqual(roles[role + '-primary']['domain_resolver'], role + '-bootstrap')
            self.assertEqual((roles[role + '-bootstrap']['server'], roles[role + '-bootstrap']['detour']),
                             ('192.0.2.12', detour))
        self.assertEqual(roles['vpn-primary']['tls']['server_name'], 'resolver.test')
        self.assertEqual(roles['local-backup']['server'], '8.8.8.8')
        prefs['dns_bootstrap'] = 'host.invalid'
        with self.assertRaises(profiles.Problem):
            tunnel.dns_servers(prefs, [])
        prefs['dns_mode'] = 'auto'
        prefs.pop('dns_local')
        self.assertTrue(all('bootstrap' not in r['tag'] for r in tunnel.dns_servers(prefs, [])))

    def test_optional_exit_metadata_is_validated_or_falls_back_through_same_proxy(self):
        reply = Mock(returncode=0, stdout=json.dumps({'success': True, 'ip': '2001:db8::1', 'country': 'Sample', 'country_code': 'EE',
                                                      'connection': {'isp': 'ISP\u202e', 'org': 'Other'}}))
        with patch.object(engine.subprocess, 'run', return_value=reply) as command:
            self.assertEqual(engine.exit_ip_info(20222, 'secret'), ('2001:db8::1', 'ee', 'Sample · ISP'))
            self.assertIn('socks5h://127.0.0.1:20222', command.call_args.kwargs['input'])
        with patch.object(engine.subprocess, 'run', return_value=Mock(returncode=0, stdout='{"success": false}')), \
             patch.object(engine, 'exit_ip', return_value='203.0.113.7') as fallback:
            self.assertEqual(engine.exit_ip_info(20222, 'secret'), ('203.0.113.7', '', ''))
            fallback.assert_called_once_with(20222, 'secret')

    def test_rule_aliases_and_missing_specific_server(self):
        rule = dict(routes.item('process', 'browser', 'vpn'), aliases=['browser-bin', '/opt/browser'], server='west')
        self.assertEqual(routes.preview([rule], 'example.test', '/usr/bin/browser-bin'), 0)
        prefs = {'policy': {'enabled': True, 'default': 'direct', 'items': [rule]}}
        c = tunnel.configuration(prefs, 'uplink', 20220, 'token')
        self.assertEqual([r['action'] for r in c['route']['rules'] if 'process_name' in r or 'process_path' in r],
                         ['reject', 'reject'])
        c = tunnel.configuration(prefs, 'uplink', 20220, 'token', extra={'server-west': (20221, 'other')})
        self.assertTrue(any(r.get('process_name') == ['browser', 'browser-bin'] and r['outbound'] == 'server-west'
                            for r in c['route']['rules']))
        self.assertTrue(any(r.get('process_path') == ['/opt/browser'] and r['outbound'] == 'server-west'
                            for r in c['route']['rules']))

    def test_exit_ip_uses_private_proxy_and_validates_address(self):
        with patch.object(engine.subprocess, 'run', return_value=Mock(returncode=0, stdout='203.0.113.7\n')) as run:
            self.assertEqual(engine.exit_ip(23456, 'secret'), '203.0.113.7')
            self.assertNotIn('secret', str(run.call_args.args))
            self.assertIn('socks5h://127.0.0.1:23456', run.call_args.kwargs['input'])
            run.return_value.stdout = '<html>login</html>'
            with self.assertRaises(profiles.Problem):
                engine.exit_ip(23456, 'secret')

    def test_grouped_rules_preserve_first_match(self):
        names = ('code', 'codex', 'brave', 'SunBrowser', 'adspower_global', 'other')
        hosts = ('mail.example.org', 'a.mail.example.org', 'test.net', 'unrelated.org', '')
        items = [routes.item('process', 'code', 'vpn'), routes.item('domain', 'test.net', 'vpn'),
                 routes.item('process', 'codex', 'vpn'), routes.item('process', 'brave', 'vpn'),
                 routes.item('process', 'adspower_global', 'direct'),
                 routes.item('suffix', 'mail.example.org', 'vpn'), routes.item('process', 'SunBrowser', 'vpn')]
        for order in (items, list(reversed(items)), items[:4]):
            c = {'outbounds': [{'tag': 'vpn', 'protocol': 'vless'}], 'inbounds': []}
            routes.apply(c, dict(items=order, enabled=True, default='direct'))
            for host, proc in itertools.product(hosts, names):
                index = routes.preview(order, host, proc)
                expected = order[index]['target'] if index is not None else 'direct'
                count = 0
                for rule in c['routing']['rules']:
                    if 'domain' in rule and not any(d == 'full:'+host or d.startswith('domain:') and
                            (host == d[7:] or host.endswith('.'+d[7:])) for d in rule['domain']):
                        continue
                    if 'process' in rule:
                        count += 1
                        if proc not in rule['process']:
                            continue
                    self.assertEqual(expected, rule['outboundTag'].removeprefix('next-'), (host, proc))
                    break
                self.assertLessEqual(count, 1, (host, proc))

    def test_vision_udp443_is_runtime_only(self):
        link = 'vless://00000000-0000-4000-8000-000000000001@example.org:443?security=tls&type=tcp&flow=xtls-rprx-vision#Demo'
        node = profiles.parse(link)[0][0]
        saved = copy.deepcopy(node)
        c = engine.runtime(node, 12345, 'test', True)
        self.assertEqual(c['outbounds'][0]['settings']['vnext'][0]['users'][0]['flow'], 'xtls-rprx-vision-udp443')
        self.assertEqual(node, saved)

    def test_ipv6_needs_a_real_uplink(self):
        helper = runpy.run_path(str(engine.ROOT/'tun-helper'))
        with patch('subprocess.check_output', return_value=b'[]'):
            self.assertFalse(helper['native_ipv6']())
        with patch('subprocess.check_output', return_value=b'[{"dev":"wlp0s20f3","gateway":"fe80::1"}]'):
            self.assertTrue(helper['native_ipv6']())
        with patch('subprocess.check_output', return_value=b'[{"dev":"tailscale0"},{"dev":"vhdnext0"}]'):
            self.assertFalse(helper['native_ipv6']())
