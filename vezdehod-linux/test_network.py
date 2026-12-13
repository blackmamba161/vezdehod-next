import copy
import itertools
import runpy
import unittest
from unittest.mock import patch

import engine
import profiles
import routes


class Network(unittest.TestCase):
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
