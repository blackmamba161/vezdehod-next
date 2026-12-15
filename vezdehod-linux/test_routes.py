import json
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

import engine
import routes


class FilterImport(unittest.TestCase):
    def test_custom_lists_share_domain_filters_and_exceptions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'custom.txt'
            path.write_text('0.0.0.0 a.example # comment\nb.example\n10.0.0.1\nhttps://ignore.example\nB.EXAMPLE\n')
            values = routes.import_filter(path)
        self.assertEqual(values, ['a.example', 'b.example'])
        prefs = {'enabled': True, 'sources': {'custom.txt': values}, 'except': ['a.example']}
        self.assertIsNone(routes.blocked_by(prefs, 'x.a.example'))
        self.assertEqual(routes.blocked_by(prefs, 'www.b.example'), 'custom')

    def test_https_filter_does_not_follow_redirects_and_can_be_classified(self):
        with patch.object(routes.subprocess, 'run', return_value=Mock(returncode=0, stdout=b'a.test\n200')) as run:
            hosts = routes.fetch_filter('https://lists.example/hosts')
            self.assertNotIn('--location', run.call_args.args[0])
        settings = {'enabled': True, 'sources': {'feed': hosts}, 'malware_sources': ['feed']}
        self.assertEqual(routes.blocked_by(settings, 'www.a.test'), 'malware')
        for invalid in ('http://lists.example/hosts', 'https://user:pass@lists.example/hosts'):
            with self.assertRaises(ValueError):
                routes.fetch_filter(invalid)
        with patch.object(routes.subprocess, 'run', return_value=Mock(returncode=0, stdout=b'a.test\n302')):
            with self.assertRaises(ValueError):
                routes.fetch_filter('https://lists.example/hosts')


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
        self.assertNotIn('fakedns', c['inbounds'][1]['sniffing']['destOverride'])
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


class JournalRouting(unittest.TestCase):
    row = dict(process='chrome', path='/opt/chrome', domain='chat.example.org', address='192.0.2.3')

    def test_pinned_fallback_and_group(self):
        import tunnel
        app = dict(routes.item('process', 'browser', 'vpn'), aliases=['/opt/chrome'], server='old')
        policy = dict(default='direct', items=[app])
        group = routes.named_group('Chat', 'vpn', 'new')
        items, _, _ = routes.plan(policy, self.row, 'domain', self.row['domain'], 'vpn', 'new', group=group)
        self.assertNotIn('items', app)
        self.assertEqual(routes.lookup(items, self.row['domain'], self.row['path'])[0], (0, 0, 0))
        self.assertEqual([t for m, t in tunnel.conditions(items)], ['server-new']*2 + ['server-old']*2)
        policy['items'] = items
        items, changes, reorder = routes.plan(policy, self.row, 'domain', self.row['domain'], 'direct')
        self.assertTrue(changes)
        self.assertFalse(items[0]['items'][0]['items'])
        self.assertEqual(routes.lookup(items, self.row['domain'], self.row['path'])[1]['target'], 'direct')
        items, _, _ = routes.plan(policy, self.row, 'process', 'chrome', 'block')
        self.assertEqual(items[0]['items'], policy['items'][0]['items'])

    def test_priority_and_disabled_groups(self):
        import tunnel
        net = routes.item('ip', '192.0.2.0/24', 'vpn')
        app = dict(routes.item('process', 'chrome', 'mixed'), items=[routes.item('suffix', 'example.org', 'block')])
        policy = dict(default='vpn', items=[routes.any_application([net]), app])
        group = routes.named_group('Chat', 'direct')
        items, changes, reorder = routes.plan(policy, self.row, 'domain', self.row['domain'], 'direct', group=group)
        self.assertTrue(reorder)
        self.assertEqual(len(changes), 3)
        self.assertEqual(routes.lookup(items, self.row['domain'], 'chrome', self.row['address'])[0], (0, 0, 0))
        self.assertEqual(routes.matched_target(items[0], 'other.example.org'), 'block')
        items[0]['items'][0]['on'] = False
        self.assertEqual(routes.matched_target(items[0], self.row['domain']), 'block')
        self.assertEqual(next(tunnel.conditions(items))[1], 'block')
        policy['strict'] = True
        with self.assertRaises(ValueError):
            routes.plan(policy, self.row, 'domain', self.row['domain'], 'direct')

    def test_move_between_global_groups_and_restore_mixed(self):
        leaf = routes.item('domain', self.row['domain'], 'direct')
        policy = dict(default='direct', items=[routes.any_application([leaf]), routes.any_application()])
        items, _, _ = routes.plan(policy, self.row, 'domain', self.row['domain'], 'vpn', parent=1)
        self.assertEqual(items[0]['items'], [])
        self.assertEqual(routes.lookup(items, self.row['domain'], 'other')[0], (1, 0))
        policy['items'] = [dict(routes.item('process', 'chrome', 'direct'), default='vpn', default_server='old', items=[leaf])]
        items, _, _ = routes.plan(policy, self.row, 'process', 'chrome', 'mixed')
        self.assertEqual(routes.lookup(items, 'other.test', 'chrome')[1], dict(target='vpn', server='old'))


class BrowserPresets(unittest.TestCase):
    def setUp(self):
        self.policy = dict(enabled=True, default='direct', items=[])

    def draft(self, name, process='chrome', target='vpn', **options):
        return routes.preset_draft(self.policy, name, process, target, **options)

    def test_scopes_and_idempotence(self):
        for name, match, miss in [
                (routes.GEMINI_PRESET, 'aistudio.google.com', 'accounts.google.com'),
                (routes.GEMINI_EXTENDED, 'accounts.google.com', 'mail.google.com'),
                (routes.GOOGLE_PRESET, 'drive.google.com', 'unrelated.appspot.com'),
                ('YouTube', 'rr1.googlevideo.com', 'drive.google.com')]:
            with self.subTest(name=name):
                self.policy['items'] = []
                items, app, group, rows = self.draft(name, 'firefox', server='west')
                self.assertEqual(self.policy['items'], [])
                self.assertEqual((app, group), (0, 0))
                self.assertEqual(items[0]['items'][0]['kind'], 'group')
                self.assertEqual(routes.lookup(items, match, 'firefox')[1]['server'], 'west')
                self.assertEqual(routes.lookup(items, miss, 'firefox')[1]['target'], 'direct')
                self.assertIsNone(routes.preview(items, match, 'chrome'))
                self.assertTrue(all(r['add'] for r in rows))
                for host in ('doubleclick.net', 'googlesyndication.com', 'google-analytics.com', 'tracker.firebaseio.com'):
                    self.assertEqual(routes.lookup(items, host, 'firefox')[1]['target'], 'direct')
                self.policy['items'] = items
                unchanged, _, _, again = self.draft(name, 'firefox', 'block')
                self.assertEqual(unchanged, items)
                self.assertFalse(any(row['add'] for row in again))

    def test_extend_minimal_and_preserve_aliases_and_fallback(self):
        import tunnel
        whole = dict(routes.item('process', 'browser', 'vpn'), aliases=['chrome'], server='original')
        self.policy['items'] = [whole]
        items, _, _, rows = self.draft(routes.GEMINI_PRESET, server='ai')
        self.assertEqual(len(rows), 11)
        self.assertEqual(items[0]['aliases'], ['chrome'])
        self.assertNotIn('items', whole)
        self.assertEqual(routes.lookup(items, 'other.test', 'chrome')[1]['server'], 'original')
        self.policy['items'] = items
        draft, _, _, rows = self.draft(routes.GEMINI_EXTENDED, group=0, server='ai')
        previous = items[0]['items'][0]['items']
        updated = draft[0]['items'][0]['items']
        self.assertEqual(updated[:11], previous)
        self.assertEqual(len(updated), 11 + sum(row['add'] for row in rows))
        self.assertEqual(len(updated), len({(r['kind'], r['value']) for r in updated}))
        for entry in previous:
            self.assertEqual(routes.lookup(draft, entry['value'], 'chrome')[1]['server'], 'ai')
        for host in ('signaler-pa.clients6.google.com', 'www.google.com', 'oauth2.googleapis.com'):
            self.assertEqual(routes.lookup(draft, host, 'chrome')[1]['server'], 'ai')
        self.assertEqual(len(draft[0]['items']), 1)
        self.assertEqual(routes.lookup(draft, 'clients2.google.com', 'browser')[1]['server'], 'ai')
        self.assertEqual(routes.lookup(draft, 'mail.google.com', 'chrome')[1]['server'], 'original')
        tags = [t for _, t in tunnel.conditions(draft)]
        self.assertEqual(tags[-1], 'server-original')
        self.assertTrue(all(t == 'server-ai' for t in tags[:-1]))

    def test_intersections_preserve_priorities_and_disabled_entries(self):
        early = routes.any_application([routes.item('suffix', 'gstatic.com', 'block')])
        app = routes.item('process', 'chrome', 'mixed')
        saved = routes.named_group('Private', 'direct')
        saved['items'] = [routes.item('domain', 'accounts.google.com', 'direct')]
        app['items'] = [saved, routes.item('suffix', 'google.ru', 'direct', False)]
        self.policy['items'] = [early, app]
        items, _, _, rows = self.draft(routes.GOOGLE_PRESET)
        entries = {row['value']: row for row in rows}
        self.assertFalse(entries['gstatic.com']['add'])
        self.assertFalse(entries['google.ru']['add'])
        self.assertTrue(entries['google.com']['note'])
        self.assertEqual(routes.lookup(items, 'accounts.google.com', 'chrome')[1]['target'], 'direct')
        self.assertEqual(routes.lookup(items, 'www.google.com', 'chrome')[1]['target'], 'vpn')
        self.assertEqual(routes.lookup(items, 'ssl.gstatic.com', 'chrome')[1]['target'], 'block')
        self.assertEqual(items[1]['items'][:2], app['items'])
        self.assertEqual(len(app['items']), 2)

    def test_group_before_exception_and_whole_app_safeguards(self):
        app = routes.item('process', 'brave', 'mixed')
        app['items'] = [routes.named_group('Earlier', 'vpn'), routes.item('domain', 'mail.google.com', 'direct')]
        self.policy['items'] = [app]
        items, _, _, rows = self.draft(routes.GOOGLE_PRESET, 'brave', group=0)
        self.assertFalse(next(r for r in rows if r['value'] == 'google.com')['add'])
        self.assertEqual(routes.lookup(items, 'mail.google.com', 'brave')[1]['target'], 'direct')
        app['target'] = 'vpn'
        with self.assertRaises(ValueError):
            self.draft('YouTube', 'brave')
        self.policy['strict'] = True
        with self.assertRaises(ValueError):
            self.draft('YouTube', 'chrome', 'direct')

    def test_global_youtube_and_existing_google_service(self):
        items, _, _, _ = self.draft('YouTube', None)
        self.assertEqual(items[0]['kind'], 'any')
        for host in ('youtube.com', 'youtu.be', 'i.ytimg.com', 'youtubei.googleapis.com', 'music.youtube.com'):
            self.assertEqual(routes.lookup(items, host, 'other')[1]['target'], 'vpn')
        self.assertIsNone(routes.preview(items, 'notyoutube.com', 'other'))
        self.policy['items'] = self.draft(routes.GOOGLE_PRESET)[0]
        draft, _, _, rows = self.draft('YouTube', target='direct')
        self.assertFalse(next(r for r in rows if r['value'] == 'youtubei.googleapis.com')['add'])
        self.assertEqual(routes.lookup(draft, 'youtubei.googleapis.com', 'chrome')[1]['target'], 'vpn')

    def test_browser_path_prevents_shadowed_duplicate(self):
        app = routes.item('process', '/opt/chrome', 'mixed')
        self.policy['items'] = [app]
        draft, _, _, _ = self.draft(routes.GEMINI_PRESET, server='west')
        self.assertEqual(len(draft), 1)
        self.assertEqual(routes.lookup(draft, 'gemini.google.com', '/opt/chrome')[1]['server'], 'west')
        self.policy['items'] = draft
        _, _, _, rows = self.draft(routes.GEMINI_EXTENDED)
        self.assertEqual(next(row['server'] for row in rows if row['value'] == 'gemini.google.com'), 'west')
        draft.append(routes.item('process', '/snap/chrome', 'mixed'))
        with self.assertRaises(ValueError):
            self.draft(routes.GEMINI_PRESET)
        self.assertEqual(self.draft(routes.GEMINI_PRESET, '/snap/chrome')[1], 1)
