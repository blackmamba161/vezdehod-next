import json
import socket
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

    def test_real_xray(self):
        def server(code):
            s = HTTPServer(('127.0.0.1', 0), Reply)
            s.code = code
            threading.Thread(target=s.serve_forever, daemon=True).start()
            self.addCleanup(s.server_close)
            self.addCleanup(s.shutdown)
            return s.server_port

        direct, vpn = server(200), server(204)
        node = {'config': {'outbounds': [{'protocol': 'freedom', 'tag': 'proxy',
                                           'settings': {'redirect': f'127.0.0.1:{vpn}'}}]}}
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        settings = {'enabled': True, 'default': 'block', 'items': [
            routes.item('domain', 'localhost', 'direct'),
            routes.item('suffix', 'blocked.test', 'block'),
            routes.item('process', 'curl', 'vpn')]}
        config = engine.runtime(node, port, '', False, settings)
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
                break
            except OSError:
                time.sleep(.025)
        for host, result in [('localhost', '200'), ('sub.blocked.test', '000'), ('127.0.0.1', '204')]:
            answer = subprocess.run(['/usr/bin/curl', '-q', '--noproxy', '', '-s', '-m', '2',
                                     '-x', f'socks5h://127.0.0.1:{port}', '-o', '/dev/null',
                                     '-w', '%{http_code}', f'http://{host}:{direct}/'], capture_output=True)
            self.assertEqual(answer.stdout.decode(), result, host)
