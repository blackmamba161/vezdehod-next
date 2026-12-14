import base64
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
import profiles

LINK = 'vless://00000000-0000-4000-8000-000000000001@example.org:443?security=tls&type=tcp#Paris'


class ClientTests(unittest.TestCase):
    def test_subscription_title_and_custom_name(self):
        title = 'base64:' + base64.b64encode('  Север  VPN  '.encode()).decode()
        headers = {'profile-title': title}
        self.assertEqual(profiles.subscription_name(headers, {}, 'example.org'), 'Север VPN')
        self.assertEqual(profiles.subscription_name(headers, {'name': 'Моя сеть'}, 'example.org'), 'Моя сеть')
        self.assertEqual(profiles.subscription_name(headers, {'name': 'example.org'}, 'example.org'), 'Север VPN')
        self.assertEqual(profiles.subscription_name({'profile-title': 'https://example.org/private'}, {},
                                                    'example.org'), 'example.org')

    def test_duplicates_on_import_and_load(self):
        nodes, skipped = profiles.parse(LINK + '\n' + LINK)
        self.assertEqual((len(nodes), skipped), (1, 1))
        with tempfile.TemporaryDirectory() as d, patch.object(profiles, 'HOME', Path(d)):
            old = dict(nodes[0], checked=10, ms=50)
            new = dict(nodes[0], checked=20, ms=70)
            profiles.save({'subscriptions': [{'nodes': [new, old]}]})
            self.assertEqual(profiles.load()['subscriptions'][0]['nodes'], [new])

    def test_flat_vision_runtime(self):
        cfg = profiles.from_link(LINK)
        out = cfg['outbounds'][0]
        server = out['settings']['vnext'][0]
        out['settings'] = dict(server.pop('users')[0], **server, flow='xtls-rprx-vision')
        node = profiles.parse(json.dumps(cfg))[0][0]
        live = engine.runtime(node, 20898, 'test', True)
        self.assertEqual(live['outbounds'][0]['settings']['flow'], 'xtls-rprx-vision-udp443')
        self.assertEqual(node['config']['outbounds'][0]['settings']['flow'], 'xtls-rprx-vision')

    def test_refresh_proxy_prefers_recent_ping(self):
        now = time.time()
        old = dict(id='old', ms=2, checked=now - 3600)
        fresh = dict(id='fresh', ms=70, checked=now)
        with patch.object(engine, 'Session') as session, patch.object(engine, 'fetch',
                side_effect=[profiles.NetworkError('offline'), {'nodes': []}]):
            engine.download('https://example.org', {'nodes': [old, fresh]})
            session.return_value.start.assert_called_once_with(fresh, 'refresh')

    def test_dead_candidate_does_not_stop_active_session(self):
        session = engine.Session()
        with patch.object(engine, 'probe', side_effect=profiles.Problem('offline')), \
             patch.object(session, 'stop_core') as stop:
            with self.assertRaises(profiles.Problem):
                session.switch({'id': 'new'}, {'id': 'old'}, 'tun', {})
            stop.assert_not_called()

    def test_failed_switch_restores_previous_profile(self):
        session = engine.Session()
        prefs = {'mtu': 1400}
        with patch.object(engine, 'probe', return_value=54), \
             patch.object(session, 'start', side_effect=[profiles.Problem('offline'), 76]) as start:
            with self.assertRaisesRegex(profiles.Problem, 'восстановлен'):
                session.switch('new', 'old', 'tun', prefs)
            self.assertEqual([c.args[0] for c in start.call_args_list], ['new', 'old'])
            self.assertTrue(all(c.kwargs['prefs'] is prefs for c in start.call_args_list))

    def test_switch_keeps_tun_descriptor(self):
        import socket
        session = engine.Session()
        node = profiles.parse(LINK)[0][0]
        with socket.socket() as sock, patch.object(engine, 'probe', return_value=40), \
             patch.object(engine, 'acquire_tun') as acquire, patch.object(engine, 'measure', return_value=78), \
             patch.object(engine.tunnel, 'Router') as router, patch.object(engine.tunnel, 'uplink', return_value='lo'), \
             patch.object(engine.tunnel, 'native_ipv6', return_value=False), \
             patch.object(engine.tunnel, 'system_dns', return_value=[]), patch.object(engine.socket, 'create_connection'), \
             patch.object(engine.subprocess, 'Popen') as launch:
            router.return_value.proc.poll.return_value = None
            fd = session.tun_fd = sock.detach()
            launch.return_value.poll.return_value = None
            try:
                self.assertEqual(session.switch(node, node, 'tun', {}), 78)
                self.assertEqual(router.call_args.args[0], fd)
                self.assertNotIn('pass_fds', launch.call_args.kwargs)
                acquire.assert_not_called()
            finally:
                session.stop()
            self.assertIsNone(session.tun_fd)

    def test_notices_and_equal_names(self):
        text = '\n'.join([LINK.replace('example.org', 'app.deprecated'), LINK,
                          LINK.replace('example.org', 'example.com')])
        nodes, skipped = profiles.parse(base64.b64encode(text.encode()).decode())
        self.assertEqual((len(nodes), skipped), (2, 1))
        self.assertNotEqual(nodes[0]['id'], nodes[1]['id'])

    def test_preserve_graph(self):
        c = profiles.from_link(LINK)
        c['inbounds'] = [{'tag': 'client', 'protocol': 'http', 'listen': '0.0.0.0'}]
        c['api'] = {'tag': 'admin'}
        c['routing'] = {'rules': [{'inboundTag': ['client', 'via'], 'balancerTag': 'group'}],
                        'balancers': [{'tag': 'group', 'selector': ['proxy']}]}
        c['outbounds'].append({'protocol': 'loopback', 'tag': 'relay', 'settings': {'inboundTag': 'via'}})
        c['outbounds'][0]['streamSettings']['finalmask'] = {'tcp': []}
        graph = profiles.graph(c)
        self.assertNotIn('inbounds', graph)
        self.assertNotIn('api', graph)
        self.assertEqual(graph['outbounds'], c['outbounds'])
        self.assertEqual(graph['routing']['balancers'], c['routing']['balancers'])
        self.assertEqual(graph['routing']['rules'][0]['inboundTag'], ['app-entry', 'via'])
        live = engine.runtime({'config': graph}, 20898, 'test', True)
        self.assertIn('app-probe', live['routing']['rules'][0]['inboundTag'])
        self.assertNotIn('app-probe', graph['routing']['rules'][0]['inboundTag'])

    def test_sentinel_is_not_a_server(self):
        c = profiles.from_link(LINK)
        c['routing'] = {'balancers': [{'tag': 'g', 'selector': ['other']}]}
        c['outbounds'][0]['settings']['vnext'][0]['address'] = '0.0.0.0'
        with self.assertRaises(profiles.NoServers):
            profiles.parse(json.dumps(c))
        c['outbounds'].append(dict(profiles.from_link(LINK)['outbounds'][0], tag='other'))
        self.assertEqual(profiles.graph(c)['outbounds'][0], {'protocol': 'blackhole', 'tag': 'proxy'})

    def test_xray_accepts_both_modes(self):
        node = profiles.parse(LINK)[0][0]
        for tun in (True, False):
            config = engine.runtime(node, 20898, 'test', tun)
            subprocess.run([engine.XRAY, 'run', '-test', '-format', 'json', '-c', 'stdin:'],
                           input=json.dumps(config), text=True, capture_output=True, check=True, timeout=8)

    def test_failed_update_does_not_replace_cache(self):
        with tempfile.TemporaryDirectory() as d, patch.object(profiles, 'HOME', Path(d)):
            sub = {'nodes': profiles.parse(LINK)[0], 'url': 'https://example.org/a'}
            profiles.save(sub)
            with patch.object(engine, 'fetch', side_effect=profiles.NetworkError('offline')):
                with self.assertRaises(profiles.NetworkError):
                    engine.download(sub['url'], sub)
            self.assertEqual(profiles.load(), sub)
            self.assertEqual((Path(d) / 'profiles.json').stat().st_mode & 0o777, 0o600)

    def test_refresh_proxy_stops_on_error(self):
        sub = {'nodes': [{'ms': 125}]}
        with patch.object(engine, 'Session') as session, patch.object(engine, 'fetch',
                side_effect=profiles.NetworkError('offline')) as fetch:
            with self.assertRaises(profiles.NetworkError):
                engine.download('https://example.org', sub)
            self.assertEqual(fetch.call_count, 2)
            session.return_value.stop.assert_called_once()

    def test_subscription_icons(self):
        title = 'base64:' + base64.b64encode('⚡ Подписка 🇫🇮'.encode()).decode()
        self.assertEqual(profiles.provider_icons({'profile-title': title}), '⚡🇫🇮')
        self.assertEqual(profiles.provider_icons({}), '')
        self.assertEqual(profiles.provider_icons({'profile-icon': 'https://example.org/a.png'}), '')
        self.assertEqual(profiles.display_name({'name': 'VPN'}), 'VPN')
        self.assertEqual(profiles.display_name({'name': 'VPN', 'icons': '🏂'}), '🏂 VPN')

    def test_missing_policy_never_requests_root(self):
        with patch.object(Path, 'exists', return_value=False), patch.object(Path, 'is_file', return_value=True), \
             patch.object(engine.subprocess, 'run') as check, patch.object(engine.subprocess, 'Popen') as launch:
            check.return_value.stdout = ''
            with self.assertRaisesRegex(profiles.Problem, 'разрешение TUN'):
                engine.acquire_tun()
            launch.assert_not_called()

    def test_policy_scope(self):
        from xml.etree import ElementTree
        policy = ElementTree.parse(engine.ROOT / 'packaging/local.blackmamba.vezdehod-next.policy')
        action = policy.find('action')
        self.assertEqual(action.get('id'), engine.TUN_ACTION)
        self.assertEqual(action.findtext('annotate'), str(engine.HELPER))
        self.assertEqual([x.text for x in action.find('defaults')], ['no', 'no', 'no'])


if __name__ == '__main__':
    unittest.main()
