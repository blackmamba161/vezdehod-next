import ipaddress
import json
import socket
import struct
import subprocess
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

import engine
import routes


class Reply(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(self.server.code)
        self.end_headers()

    def log_message(self, *_):
        pass


class Routes(unittest.TestCase):
    def test_gemini_preset_is_chrome_only(self):
        policy = dict(default='direct', items=[])
        group, count = routes.add_gemini(policy, 'vpn')
        self.assertEqual(count, 11)
        self.assertEqual(policy['items'], [group])
        self.assertEqual((group['kind'], group['value'], group['target']), ('process', 'chrome', 'mixed'))
        self.assertEqual({r['value'] for r in group['items'] if r['kind'] == 'suffix'},
                         {'gemini.google.com', 'aistudio.google.com', 'ai.google.dev'})
        for host in ('gemini.google.com', 'api.aistudio.google.com', 'docs.ai.google.dev',
                     'generativelanguage.googleapis.com', 'www.gstatic.com'):
            self.assertEqual(routes.matched_target(group, host), 'vpn')
            self.assertIsNone(routes.preview(policy['items'], host, 'firefox'))
        for host in ('sub.www.gstatic.com', 'google.com', 'accounts.google.com', 'mail.google.com'):
            self.assertEqual(routes.matched_target(group, host), 'direct')

    def test_gemini_preset_keeps_existing_conditions(self):
        group = routes.item('process', 'chrome', 'mixed')
        group['default'] = 'block'
        group['items'] = [routes.item('suffix', 'gemini.google.com', 'direct'),
                          routes.item('domain', 'play.google.com', 'block', False)]
        policy = dict(default='vpn', items=[group])
        self.assertEqual(routes.add_gemini(policy, 'vpn')[1], 9)
        original = json.dumps(policy)
        self.assertEqual(routes.add_gemini(policy, 'direct')[1], 0)
        self.assertEqual(json.dumps(policy), original)
        self.assertEqual(group['default'], 'block')
        self.assertEqual(routes.matched_target(group, 'gemini.google.com'), 'direct')
        self.assertFalse(group['items'][1]['on'])
        whole = routes.item('process', 'chrome', 'vpn')
        with self.assertRaises(ValueError):
            routes.add_gemini(dict(default='direct', items=[whole]), 'direct')
        self.assertEqual(whole, routes.item('process', 'chrome', 'vpn'))

    def test_any_app_group_preserves_first_match(self):
        legacy = [routes.item('domain', 'first.test', 'block'),
                  routes.item('ip', '192.0.2.0/24', 'vpn', on=False),
                  routes.item('process', 'firefox', 'direct'),
                  routes.item('suffix', 'after.test', 'vpn')]
        grouped = routes.group_destinations(legacy)
        self.assertEqual([r['kind'] for r in grouped], ['any', 'process', 'any'])
        self.assertEqual(grouped[0]['items'], legacy[:2])
        self.assertEqual(routes.group_destinations(grouped), grouped)
        for host, proc, expected in (('first.test', 'firefox', 'block'), ('sub.after.test', 'firefox', 'direct'),
                                     ('sub.after.test', 'curl', 'vpn'), ('unmatched.test', 'curl', None)):
            i = routes.preview(grouped, host, proc)
            self.assertEqual(routes.matched_target(grouped[i], host) if i is not None else None, expected)
        node = {'config': {'outbounds': [{'tag': 'vpn', 'protocol': 'vless'}]}}
        old = engine.runtime(node, 20558, 'test', tun=True, policy=dict(enabled=True, default='direct', items=legacy))
        new = engine.runtime(node, 20558, 'test', tun=True, policy=dict(enabled=True, default='direct', items=grouped))
        self.assertEqual(old, new)
        grouped[0]['on'] = False
        self.assertEqual(routes.preview(grouped, 'first.test', 'firefox'), 1)

    def test_mixed_preview_and_group_order(self):
        group = routes.item('process', 'firefox', 'mixed')
        group['items'] = [routes.item('domain', 'deny.example.org', 'block'),
                          routes.item('suffix', 'example.org', 'vpn'),
                          routes.item('ip', '192.0.2.0/24', 'vpn', on=False),
                          routes.item('ip', '198.51.100.0/24', 'vpn')]
        items = [routes.item('domain', 'always.example.org', 'direct'), group,
                 routes.item('suffix', 'example.org', 'vpn')]
        for host, proc, expected in (
                ('always.example.org', 'firefox', 'direct'), ('deny.example.org', 'firefox', 'block'),
                ('sub.example.org', '/usr/bin/firefox', 'vpn'), ('example.org', 'another', 'vpn'),
                ('other.test', 'firefox', 'direct'), ('192.0.2.12', 'firefox', 'direct'),
                ('198.51.100.4', 'firefox', 'vpn')):
            i = routes.preview(items, host, proc)
            self.assertEqual(routes.matched_target(items[i], host), expected, (host, proc))
        group['on'] = False
        self.assertEqual(routes.preview(items, 'deny.example.org', 'firefox'), 2)

    def test_mixed_runtime_keeps_priority(self):
        node = {'config': {'outbounds': [{'tag': 'vpn', 'protocol': 'vless'}]}}
        group = routes.item('process', 'firefox', 'mixed')
        group['items'] = [routes.item('suffix', 'example.org', 'vpn'), routes.item('ip', '192.0.2.0/24', 'block')]
        policy = dict(enabled=True, default='vpn', items=[routes.item('domain', 'first.test', 'direct'), group,
                                                         routes.item('domain', 'after.test', 'vpn')])
        c = engine.runtime(node, 20558, 'test', tun=True, policy=policy)
        self.assertNotIn('fakedns', c)
        self.assertEqual(len(c['inbounds']), 2)
        rules = c['routing']['rules']
        self.assertEqual(rules[0]['domain'], ['full:first.test'])
        self.assertEqual(rules[1]['domain'], ['domain:example.org'])
        self.assertEqual(rules[1]['process'], ['firefox'])
        self.assertEqual(rules[2]['ip'], ['192.0.2.0/24'])
        self.assertEqual(rules[2]['outboundTag'], 'next-block')
        self.assertEqual(rules[3]['outboundTag'], 'next-direct')
        self.assertEqual(rules[4]['domain'], ['full:after.test'])
        self.assertNotIn('process', rules[4])

    def test_migrate_chrome_into_existing_process(self):
        keep = routes.item('process', 'firefox', 'vpn')
        prefs = {'chrome_sites': [{'kind': 'suffix', 'value': 'example.org'}],
                 'policy': {'enabled': True, 'default': 'direct',
                            'items': [keep, routes.item('process', 'chrome', 'vpn')]}}
        self.assertTrue(routes.migrate_chrome_sites(prefs))
        self.assertFalse(routes.migrate_chrome_sites(prefs))
        self.assertIs(prefs['policy']['items'][0], keep)
        parent = prefs['policy']['items'][1]
        self.assertEqual((parent['value'], parent['target'], parent['default']), ('chrome', 'mixed', 'direct'))
        self.assertEqual(parent['items'], [routes.item('suffix', 'example.org', 'vpn')])

    def test_process_suffix_matches_xray(self):
        items = [routes.item('process', 'curl.exe', 'vpn')]
        self.assertEqual(routes.preview(items, '', '/usr/bin/curl'), 0)
        self.assertIsNone(routes.preview(items, '', 'curl.exe'))
        items = [routes.item('process', '/opt/tool.exe', 'direct')]
        self.assertIsNone(routes.preview(items, '', '/opt/tool'))
        self.assertEqual(routes.preview(items, '', '/opt/tool.exe'), 0)

    def test_domain_and_subnet(self):
        items = [routes.item('domain', 'www.example.org', 'block'),
                 routes.item('suffix', 'https://Example.org/path', 'vpn'),
                 routes.item('ip', '192.0.2.4/24', 'block')]
        self.assertEqual(routes.preview(items, 'www.example.org', ''), 0)
        self.assertEqual(routes.preview(items, 'a.example.org', ''), 1)
        self.assertIsNone(routes.preview(items, 'badexample.org', ''))
        self.assertEqual(routes.preview(items, '192.0.2.200', ''), 2)
        items[0]['on'] = False
        self.assertEqual(routes.preview(items, 'www.example.org', ''), 1)

    def test_validation(self):
        for kind, value in [('ip', '192.0.2.0/44'), ('suffix', '*'), ('domain', 'bad name'),
                            ('process', 'relative/file'), ('process', '')]:
            with self.assertRaises(ValueError):
                routes.item(kind, value, 'vpn')

    def test_graph(self):
        original = {'network': 'tcp,udp', 'balancerTag': 'pool'}
        node = {'config': {'outbounds': [{'tag': 'a', 'protocol': 'vless'}],
                           'routing': {'rules': [original]}}}
        settings = {'enabled': True, 'default': 'direct',
                    'items': [routes.item('process', 'code', 'vpn')]}
        config = engine.runtime(node, 20558, 'secret', True, settings)
        rules = config['routing']['rules']
        self.assertEqual(rules[0]['balancerTag'], 'pool')
        self.assertEqual(rules[0]['inboundTag'], ['app-entry'])
        self.assertEqual(rules[-1], original)
        self.assertEqual(node['config']['routing']['rules'], [original])
        self.assertEqual(len(engine.runtime(node, 20558, 'secret')['routing']['rules']), 1)

    def server(self, code):
        s = HTTPServer(('127.0.0.1', 0), Reply)
        s.code = code
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        return s.server_port

    def run_xray(self, make_config):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        config = make_config(port)
        p = subprocess.Popen([engine.XRAY, 'run', '-format', 'json', '-c', 'stdin:'],
                             stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        self.addCleanup(p.wait, 4)
        self.addCleanup(p.terminate)
        with p.stdin:
            p.stdin.write(json.dumps(config).encode())
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            try:
                socket.create_connection(('127.0.0.1', port), .1).close()
                return port
            except OSError:
                time.sleep(.025)
        self.fail('Test Xray did not open its loopback port')

    def test_real_xray(self):
        direct, vpn = self.server(200), self.server(204)
        node = {'config': {'outbounds':[{'protocol': 'freedom', 'tag': 'proxy',
                                         'settings': {'redirect': f'127.0.0.1:{vpn}'}}]}}
        settings = {'enabled': True, 'default': 'block', 'items': [
            routes.item('domain', 'localhost', 'direct'),
            routes.item('suffix', 'blocked.test', 'block'),
            routes.item('process', 'curl', 'vpn')]}
        port = self.run_xray(lambda p: engine.runtime(node, p, '', False, settings))
        for host, result in [('localhost', '200'), ('sub.blocked.test', '000'), ('127.0.0.1', '204')]:
            answer = subprocess.run(['/usr/bin/curl', '-q', '--noproxy', '', '-s', '-m', '2',
                                     '-x', f'socks5h://127.0.0.1:{port}', '-o', '/dev/null',
                                     '-w', '%{http_code}', f'http://{host}:{direct}/'], capture_output=True)
            self.assertEqual(answer.stdout.decode(), result, host)

    def test_protection_categories_and_exceptions(self):
        protection = {'enabled': True}
        for host, category in [('ad.doubleclick.net', 'ads'), ('mc.yandex.ru', 'analytics'),
                               ('region1.analytics.google.com', 'analytics'), ('ads.youtube.com', 'video')]:
            self.assertEqual(routes.blocked_by(protection, host), category)
            self.assertIsNone(routes.blocked_by({**protection, category: False}, host))
        for host in ('notdoubleclick.net', 'doubleclick.net.example', 'bill.alexhost.com',
                     'youtube.com', 'cdn.googlevideo.com', 'yandex.ru', 'telemetry.microsoft.com'):
            self.assertIsNone(routes.blocked_by(protection, host))
        self.assertEqual(routes.blocked_by({**protection, 'telemetry': True}, 'telemetry.microsoft.com'), 'telemetry')
        self.assertIsNone(routes.blocked_by({'enabled': False}, 'ad.doubleclick.net'))
        self.assertIsNone(routes.blocked_by({**protection, 'except': ['doubleclick.net']}, 'ad.doubleclick.net'))

    def test_protection_keeps_provider_and_probe(self):
        original = {'network': 'tcp,udp', 'outboundTag': 'proxy'}
        node = {'config': {'outbounds': [{'tag': 'proxy', 'protocol': 'freedom'}],
                           'routing': {'rules': [original]}}}
        policy = {'enabled': False, 'protection': {'enabled': True}}
        c = engine.runtime(node, 20558, 'secret', True, policy)
        block, provider = c['routing']['rules']
        self.assertEqual(provider, original)
        self.assertEqual(block['inboundTag'], ['app-entry'])
        self.assertIn('domain:doubleclick.net', block['domain'])
        self.assertNotIn('sniffing', c['inbounds'][0])
        self.assertTrue(c['inbounds'][1]['sniffing']['routeOnly'])
        for tun, enabled in ((False, True), (True, False)):
            policy['protection']['enabled'] = enabled
            self.assertEqual(engine.runtime(node, 20558, 'secret', tun, policy)['routing']['rules'], [original])

    def test_protection_mixed_direct_fallback(self):
        chrome = routes.item('process', 'chrome', 'mixed')
        chrome['items'].append(routes.item('suffix', 'alexhost.com', 'vpn'))
        policy = dict(enabled=True, default='direct', items=[chrome], protection={'enabled': True})
        node = {'config': {'outbounds': [{'tag': 'proxy', 'protocol': 'vless'}]}}
        c = engine.runtime(node, 20558, 'secret', True, policy)
        block, *rest = c['routing']['rules']
        self.assertIn('domain:mc.yandex.ru', block['domain'])
        self.assertIn('domain:doubleclick.net', block['domain'])
        self.assertNotIn('domain:alexhost.com', block['domain'])
        self.assertEqual(rest[-1]['outboundTag'], 'next-direct')
        self.assertIn('fakedns', c['inbounds'][1]['sniffing']['destOverride'])
        self.assertTrue(any(r.get('domain') == ['domain:alexhost.com'] and r['outboundTag'] == 'proxy' for r in rest))

    def test_real_xray_protection_before_application_rules(self):
        vpn = self.server(204)

        def config(port):
            c = {'inbounds': [{'tag': 'app-entry', 'protocol': 'socks', 'listen': '127.0.0.1',
                               'port': port, 'settings': {'udp': False}}],
                 'outbounds': [{'protocol': 'freedom', 'tag': 'proxy',
                                'settings': {'redirect': f'127.0.0.1:{vpn}'}}]}
            policy = dict(enabled=True, default='direct', items=[routes.item('process', 'curl', 'vpn')],
                          protection={'enabled': True, 'except': ['mc.yandex.ru']})
            routes.apply(c, policy, tun=True)
            return c

        port = self.run_xray(config)
        for host, status in [('ad.doubleclick.net', b'000'), ('mc.yandex.ru', b'204'), ('youtube.com', b'204')]:
            result = subprocess.run(['/usr/bin/curl', '-q', '--noproxy', '', '-s', '-m', '2',
                                     '-x', f'socks5h://127.0.0.1:{port}', '-o', '/dev/null',
                                     '-w', '%{http_code}', f'http://{host}/'], capture_output=True)
            self.assertEqual(result.stdout, status, host)

    def test_mixed_fake_address_routes_without_visible_hostname(self):
        direct, vpn = self.server(200), self.server(204)
        def config(port):
            c = {'inbounds': [{'tag': 'app-entry', 'protocol': 'socks', 'listen': '127.0.0.1',
                               'port': port, 'settings': {'udp': False}}],
                 'outbounds': [{'protocol': 'freedom', 'tag': 'vpn',
                                'settings': {'redirect': f'127.0.0.1:{vpn}'}}]}
            group = routes.item('process', 'curl', 'mixed')
            group['items'] = [routes.item('suffix', 'selected.test', 'vpn')]
            routes.apply(c, dict(enabled=True, default='direct', items=[group]), tun=True)
            return c
        port = self.run_xray(config)

        def resolve(qtype):
            query = struct.pack('!6H', 31, 0x0100, 1, 0, 0, 0) + b'\x08selected\x04test\0' + struct.pack('!HH', qtype, 1)
            with socket.create_connection(('127.0.0.1', port), 2) as conn, conn.makefile('rb') as reply:
                conn.sendall(b'\x05\x01\x00')
                self.assertEqual(reply.read(2), b'\x05\x00')
                conn.sendall(b'\x05\x01\x00\x01\x01\x01\x01\x01\x00\x35')
                self.assertEqual(reply.read(10)[:2], b'\x05\x00')
                conn.sendall(struct.pack('!H', len(query)) + query)
                return reply.read(struct.unpack('!H', reply.read(2))[0])

        ip = ipaddress.ip_address(resolve(1)[-4:])
        self.assertIn(ip, ipaddress.ip_network('198.18.0.0/16'))
        for qtype in (28, 64, 65):
            self.assertEqual(struct.unpack_from('!H', resolve(qtype), 6)[0], 0)
        for host, result in ((str(ip), '204'), ('127.0.0.1', '200')):
            response = subprocess.run(['/usr/bin/curl', '-q', '--noproxy', '', '-s', '-m', '2',
                                       '-x', f'socks5h://127.0.0.1:{port}', '-o', '/dev/null',
                                       '-w', '%{http_code}', f'http://{host}:{direct}/'], capture_output=True)
            self.assertEqual(response.stdout.decode(), result, host)
