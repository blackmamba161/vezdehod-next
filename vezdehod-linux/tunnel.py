"""Linux TUN front end: sing-box routes packets, Xray owns provider transports."""
import ipaddress
import json
import os
import socket
import subprocess
import threading
from pathlib import Path

import routes
from i18n import tr
from profiles import Problem


BOX = Path(__file__).resolve().parent / 'bin/nextbox'
RESOLVERS = {
    'Cloudflare': ('1.1.1.1', 'cloudflare-dns.com'),
    'Quad9': ('9.9.9.9', 'dns.quad9.net'),
    'Google': ('8.8.8.8', 'dns.google'),
    'AdGuard': ('94.140.14.14', 'dns.adguard-dns.com'),
    'NextDNS': ('45.90.28.0', 'dns.nextdns.io'),
}
LEGACY_DNS = (('Cloudflare', 'Quad9'), ('Cloudflare', 'Quad9'), ('Quad9', 'Cloudflare'),
              ('Google', 'Cloudflare'), ('AdGuard', 'Quad9'))
FIELDS = {'domain': 'domain', 'suffix': 'domain_suffix', 'ip': 'ip_cidr'}


def uplink():
    data = subprocess.check_output(['/usr/sbin/ip', '-j', '-4', 'route', 'show', 'default'], timeout=3)
    candidates = [r for r in json.loads(data) if r.get('dev') not in (None, 'lo', 'vhdnext0')
                  and 'linkdown' not in r.get('flags', [])]
    if not candidates:
        raise Problem(tr('Нет основного сетевого подключения.'))
    return min(candidates, key=lambda r: r.get('metric', 0))['dev']


def native_ipv6():
    info = subprocess.run(['/usr/sbin/ip', '-j', '-6', 'route', 'show', 'default'], capture_output=True, timeout=3)
    if info.returncode:
        return False
    return any(route.get('dev') not in (None, 'lo', 'vhdnext0', 'tailscale0') and
               'linkdown' not in route.get('flags', []) for route in json.loads(info.stdout))


def system_dns(interface):
    output = subprocess.run(['/usr/bin/resolvectl', 'dns', interface], capture_output=True, text=True, timeout=3)
    addresses = []
    for token in output.stdout.split():
        try:
            address = ipaddress.ip_address(token.split('#')[0])
        except ValueError:
            continue
        if not address.is_loopback and not address.is_link_local:
            addresses.append(str(address))
    return addresses


def resolver(tag, name, protocol, detour, bootstrap=None):
    if name in RESOLVERS:
        address, hostname = RESOLVERS[name]
    else:
        address, separator, hostname = name.partition('#')
        if separator:
            if not hostname or any(c in hostname for c in '/#?:@'):
                raise ValueError(name)
            hostname = routes.domain(hostname)
    domain_server = False
    try:
        address = str(ipaddress.ip_address(address))
    except ValueError:
        if hostname or not bootstrap or any(c in address for c in '/#?:@'):
            raise
        address = hostname = routes.domain(address)
        domain_server = True
    entry = dict(type=protocol, tag=tag, server=address, detour=detour)
    if domain_server:
        entry['domain_resolver'] = bootstrap
    if protocol in ('https', 'tls'):
        entry['tls'] = {'enabled': True, 'server_name': hostname or address}
    return entry


def dns_servers(prefs, local):
    primary, backup = LEGACY_DNS[prefs.get('dns', 0)]
    if prefs.get('dns_mode') == 'auto':
        primary, backup, protocol = 'Google', 'Cloudflare', 'https'
    else:
        primary = prefs.get('dns_primary', primary)
        backup = prefs.get('dns_backup', backup)
        protocol = prefs.get('dns_protocol', 'https')
        protocol = 'https' if protocol == 'auto' else protocol
    direct = prefs.get('dns_local')
    custom = prefs.get('dns_custom', '')
    local = [custom if direct == 'custom' else direct] if direct else list(local)
    local_pair = ((local or ['Cloudflare']) + ['Quad9'])[:2]
    if prefs.get('dns_local_backup'):
        local_pair[1] = prefs['dns_local_backup']
    local_protocol = prefs.get('dns_local_protocol', 'udp') if direct else 'udp'
    result = []
    for tag, pair, detour in [('vpn', (primary, backup), 'vpn'), ('local', local_pair, 'direct')]:
        names = [name if name != 'custom' else custom for name in pair[:2]]
        if names[1] == names[0]:
            names[1] = 'Cloudflare' if names[0] != 'Cloudflare' else 'Quad9'
        tags = []
        transports = []
        bootstrap = f'{tag}-bootstrap'
        for role, name in zip(('primary', 'backup'), names):
            tags.append(f'{tag}-{role}')
            try:
                transports.append(resolver(tags[-1], name, protocol if tag == 'vpn' else local_protocol, detour, bootstrap))
            except (ValueError, Problem) as exc:
                raise Problem(tr('Укажи адрес DNS: имя, IP или IP#имя для TLS.')) from exc
        if any('domain_resolver' in entry for entry in transports):
            try:
                address = str(ipaddress.ip_address(prefs.get('dns_bootstrap') or '1.1.1.1'))
            except ValueError as exc:
                raise Problem(tr('Для bootstrap нужен числовой IP-адрес.')) from exc
            result.append(resolver(bootstrap, address, 'udp', detour))
        result.extend(transports)
        result.append(dict(type='next-pair', tag=tag, servers=tags))
    return result


def conditions(items):
    for rule in items:
        for match, target, _ in compiled(rule):
            yield match, target


def compiled(rule):
    if not rule['on']:
        return
    apps = [{}]
    if rule['kind'] == 'process':
        names, paths = [], []
        for value in (rule['value'], *rule.get('aliases', [])):
            if '/' in value:
                paths.append(value)
            else:
                names.append(value.removesuffix('.exe'))
        apps = [{field: values} for field, values in [('process_name', names), ('process_path', paths)] if values]
    if rule['target'] == 'mixed':
        for path, child in routes.leaves(rule['items']):
            for app in apps:
                yield {**app, FIELDS[child['kind']]: [child['value']]}, outbound(child), path
        if rule['kind'] == 'process':
            for app in apps:
                yield app, outbound(rule, 'default', 'default_server'), ()
    elif rule['kind'] == 'process':
        for app in apps:
            yield app, outbound(rule), ()
    else:
        yield {FIELDS[rule['kind']]: [rule['value']]}, outbound(rule), ()


def outbound(rule, field='target', server='server'):
    return 'server-' + rule[server] if rule[field] == 'vpn' and rule.get(server) else rule[field]


def configuration(prefs, interface, port, secret, local=(), extra=None, hit_map=None, filter_rules=None,
                  native_v6=True, details=None):
    policy = prefs.get('policy', {})
    enabled = policy.get('enabled', False)
    strict = policy.get('strict', False)
    vpn_dns = strict or policy.get('vpn_dns', False)
    default = policy['default'] if enabled else 'vpn'
    if strict and default == 'direct':
        default = 'vpn'
    rules = [{'action': 'sniff', 'timeout': '450ms'}]
    if vpn_dns or prefs.get('dns_intercept', True):
        rules.extend([{'protocol': 'dns', 'action': 'hijack-dns'}, {'port': 53, 'action': 'hijack-dns'}])
    else:
        rules.append({'port': 53, 'ip_cidr': [a + '/32' for a in routes.DNS_PAIRS[prefs.get('dns', 0)]],
                      'action': 'hijack-dns'})
    dns_rules = []
    if prefs.get('ipv6') == 'block':
        rules.append({'ip_version': 6, 'action': 'reject'})
    if not prefs.get('udp', True):
        rules.append({'network': 'udp', 'action': 'reject'})
    if not prefs.get('lan', True):
        rules.append({'ip_is_private': True, 'action': 'reject'})
    blocked = {'domain': [], 'domain_suffix': []}
    for name, _, kind in routes.active_filters(policy.get('protection', {})):
        blocked['domain' if kind == 'full' else 'domain_suffix'].append(name)
    for field, hosts in blocked.items():
        if hosts:
            reject = {field: hosts, 'action': 'reject'}
            if hit_map is not None:
                hit_map[str(len(rules))] = None  # Filter, not a row in the user rule list.
            if filter_rules is not None:
                filter_rules['route'].append(len(rules))
                filter_rules['dns'].append(len(dns_rules))
            rules.append(reject)
            dns_rules.append(reject)

    if filter_rules is not None:
        filter_rules.update(prefix=len(rules), dns_prefix=len(dns_rules))

    def add(match, target):
        if strict and target == 'direct':
            target = 'vpn'
        if target.startswith('server-') and target not in (extra or {}):
            target = 'block'
        action = {'action': 'reject'} if target == 'block' else {'action': 'route', 'outbound': target}
        rules.append({**match, **action})
        if 'ip_cidr' in match:
            return
        if target != 'block':
            action = {'action': 'route', 'server': 'local' if target == 'direct' and not vpn_dns else 'vpn'}
        dns_rules.append({**match, **action})

    if enabled:
        for index, item in enumerate(policy['items']):
            for match, target, path in compiled(item):
                if details is not None:
                    details[str(len(rules))] = (index, *path)
                if hit_map is not None:
                    hit_map[str(len(rules))] = index
                if filter_rules is not None and item['kind'] == 'process' and item['target'] == 'mixed':
                    apps = match.get('process_name', []) + match.get('process_path', [])
                    hosts = match.get('domain_suffix', []) + match.get('domain', [])
                    if (any(Path(app).name in ('code', 'code-insiders') for app in apps) and
                            any(h == d or h.endswith('.' + d) for h in hosts for d in routes.CODEX_DOMAINS)):
                        filter_rules.setdefault('services', {})[len(rules)] = routes.CODEX_SERVICE
                add(match, target)
        unknown = policy.get('unknown', 'vpn' if default == 'direct' else 'default')
        if unknown != 'default' and unknown != default:
            add({'process_path_regex': ['.+'], 'invert': True}, unknown)
    if default == 'block':
        rules.append({'action': 'reject'})
        dns_rules.append({'action': 'reject'})
    ipv6 = prefs.get('ipv6', 'auto')
    dns = {'servers': dns_servers(prefs, local), 'rules': dns_rules,
           'final': 'vpn' if vpn_dns or default != 'direct' else 'local',
           'independent_cache': True, 'reverse_mapping': True,
           'strategy': 'ipv4_only' if ipv6 == 'block' or (ipv6 == 'auto' and not native_v6) else 'prefer_ipv4'}
    outbound = [{'type': 'direct', 'tag': 'direct', 'bind_interface': interface}]
    for tag, (server_port, token) in {'vpn': (port, secret), **(extra or {})}.items():
        outbound.append({'type': 'vless', 'tag': tag, 'server': '127.0.0.1',
                         'server_port': server_port, 'uuid': token, 'packet_encoding': 'xudp'})
    return {'log': {'disabled': True}, 'dns': dns, 'outbounds': outbound,
            'inbounds': [{'type': 'tun', 'tag': 'tun-in', 'interface_name': 'vhdnext0',
                          'address': ['198.19.24.1/30', 'fd34:44:24::1/126'], 'mtu': prefs.get('mtu', 1400),
                          'stack': 'system' if prefs.get('stack') == 'system' else 'gvisor', 'auto_route': False}],
            'route': {'rules': rules, 'find_process': True, 'default_domain_resolver': 'vpn',
                      'final': 'vpn' if default == 'block' else default}}


class Router:
    def __init__(self, tun_fd, config, filter_rules=None, manual=None):
        self.lock = threading.Lock()
        self.channel, child = socket.socketpair()
        self.channel.settimeout(14)
        self.monitor_lock = threading.Lock()
        self.provider_names = {}
        self.monitor, monitor_child = socket.socketpair()
        self.monitor.settimeout(4)
        with child, monitor_child:
            self.proc = subprocess.Popen(['/usr/bin/setpriv', '--pdeathsig', 'TERM', str(BOX)],
                                         env={'VZ_TUN_FD': str(tun_fd), 'PATH': '/usr/bin:/bin',
                                              'VZ_MONITOR_FD': str(monitor_child.fileno()),
                                              'VZ_FILTER_LOG': json.dumps(filter_rules or {})},
                                         stdin=child, stdout=child, stderr=subprocess.DEVNULL,
                                         pass_fds=(tun_fd, monitor_child.fileno()))
        self.stream = self.channel.makefile('rb')
        self.samples = self.monitor.makefile('rb')
        try:
            if manual:
                self.channel.sendall(b'manual ' + json.dumps(manual).encode() + b'\n')
            self.channel.sendall(json.dumps(config).encode() + b'\n')
            if self.stream.readline(128) != b'ready\n':
                raise Problem(tr('Не удалось запустить маршрутизатор sing-box.'))
        except Exception:
            self.close()
            raise

    def report(self, dns=False):
        with self.lock:
            self.channel.sendall(b'dns\n' if dns else b'stats\n')
            line = self.stream.readline(128 * 1024)
            if not line.endswith(b'\n'):
                raise Problem(tr('Не удалось получить статистику маршрутизатора.'))
            return json.loads(line)

    def clear_dns(self):
        # Switching transports must not wait on a DNS diagnostic in report().
        with self.monitor_lock:
            self.monitor.sendall(b'flush-dns\n')
            if self.samples.readline(16) != b'ok\n':
                raise Problem(tr('Не удалось очистить DNS-кэш.'))

    def filter_log(self):
        with self.lock:
            self.channel.sendall(b'filter-events\n')
            return json.loads(self.stream.readline(32 * 1024))

    def journal(self):
        with self.lock:
            self.channel.sendall(b'journal\n')
            return json.loads(self.stream.readline(384 * 1024))

    def traffic(self, *, reset=False):
        with self.monitor_lock:
            self.monitor.sendall(b'clear-traffic\n' if reset else b'traffic\n')
            line = self.samples.readline(4 * 1024 * 1024)
            if not line.endswith(b'\n'):
                raise Problem(tr('Не удалось получить статистику маршрутизатора.'))
            return json.loads(line)

    def set_provider(self, owner, names):
        # Probes can overlap with a switch or share a hostname with the main relay.
        with self.monitor_lock:
            updated = self.provider_names.copy()
            if names:
                updated[owner] = frozenset(names)
            else:
                updated.pop(owner, None)
            hosts = set().union(*updated.values())
            if hosts != set().union(*self.provider_names.values()):
                data = b'providers ' + json.dumps(sorted(hosts)).encode() + b'\n'
                if len(data) >= 4 * 1024 * 1024:
                    raise Problem(tr('Слишком много правил.'))
                self.monitor.sendall(data)
                if self.samples.readline(16) != b'ok\n':
                    raise Problem(tr('Маршрутизатор отклонил изменения.'))
            self.provider_names = updated

    def set_policy(self, request):
        data = b'policy ' + json.dumps(request, ensure_ascii=False).encode() + b'\n'
        if len(data) >= 4 * 1024 * 1024:
            raise Problem(tr('Слишком много правил.'))
        with self.monitor_lock:
            self.monitor.sendall(data)
            if self.samples.readline(16) != b'ok\n':
                raise Problem(tr('Маршрутизатор отклонил изменения.'))

    def set_manual(self, filters):
        data = b'manual ' + json.dumps(filters, ensure_ascii=False).encode() + b'\n'
        if len(data) >= 4 * 1024 * 1024:
            raise Problem(tr('Слишком много фильтров.'))
        with self.monitor_lock:
            self.monitor.sendall(data)
            if self.samples.readline(16) != b'ok\n':
                raise Problem(tr('Не удалось изменить блокировку.'))

    def set_retention(self, seconds):
        with self.lock:
            self.channel.sendall(f'journal-ttl {seconds}\n'.encode())
            if self.stream.readline(16) != b'ok\n':
                raise Problem(tr('Не удалось изменить журнал соединений.'))

    def set_journal(self, enabled, seconds=0):
        if enabled:
            self.set_retention(seconds)
        with self.lock:
            self.channel.sendall(b'journal-on\n' if enabled else b'journal-off\n')
            if self.stream.readline(16) != b'ok\n':
                raise Problem(tr('Не удалось изменить журнал соединений.'))

    def set_filter_logging(self, active):
        with self.lock:
            self.channel.sendall(b'filter-log-on\n' if active else b'filter-log-off\n')
            if self.stream.readline(16) != b'ok\n':
                raise Problem(tr('Не удалось изменить журнал фильтра.'))

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.stream.close()
        self.channel.close()
        self.samples.close()
        self.monitor.close()
