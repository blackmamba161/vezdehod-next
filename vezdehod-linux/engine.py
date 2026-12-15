import array
import copy
import ipaddress
import json
import os
import secrets
import socket
import struct
import subprocess
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from profiles import PROTOCOLS, NetworkError, Problem, best_node, fetch
import routes
import tunnel
from i18n import tr

ROOT = Path(__file__).resolve().parent
XRAY = ROOT / 'bin/xray'
HELPER = Path('/usr/lib/vezdehod-next/tun-helper')
TUN_ACTION = 'local.blackmamba.vezdehod-next.tun'
PROBES = ('https://www.gstatic.com/generate_204', 'https://cp.cloudflare.com/generate_204')
PORT = 20808


def runtime(node, port, password, tun=False, policy=None, mtu=1500, public_port=None):
    c = copy.deepcopy(node['config'])
    c['log'] = {'loglevel': 'none'}
    # Plain Vision rejects UDP/443 locally. Xray strips this client-only suffix
    # before passing the original Vision flow to the server.
    for out in c['outbounds']:
        if out['protocol'] != 'vless':
            continue
        settings = out.get('settings', {})
        users = [settings] if 'address' in settings else [
            user for endpoint in settings.get('vnext', []) for user in endpoint.get('users', [])]
        for user in users:
            if user.get('flow') == 'xtls-rprx-vision':
                user['flow'] = 'xtls-rprx-vision-udp443'
    auth = {'auth': 'password', 'accounts': [{'user': 'vpn', 'pass': password}]} if password else {'auth': 'noauth'}
    separate = tun or public_port is not None
    c['inbounds'] = [{'tag': 'app-probe' if separate else 'app-entry', 'protocol': 'socks',
                      'listen': '127.0.0.1', 'port': port, 'settings': {**auth, 'udp': not password}}]
    if tun:
        c['inbounds'].append({'tag': 'app-entry', 'protocol': 'tun', 'settings': {
            'name': 'vhdnext0', 'mtu': mtu, 'autoOutboundsInterface': 'auto'}})
    elif public_port is not None:
        c['inbounds'].append({'tag': 'app-entry', 'protocol': 'socks', 'listen': '127.0.0.1',
                              'port': public_port, 'settings': {'auth': 'noauth', 'udp': True}})
    if separate:
        for rule in c.get('routing', {}).get('rules', []):
            if 'app-entry' in rule.get('inboundTag', []):
                rule['inboundTag'].append('app-probe')
    routes.apply(c, policy, tun)
    return c


def proxy_options(port, password):
    opts = f'proxy = "socks5h://127.0.0.1:{port}"\n'
    if password:
        opts += f'proxy-user = "vpn:{password}"\n'
    return opts


def provider_domains(node):
    # Only actual dial targets, never TLS SNI, HTTP Host or subscription URLs.
    names = set()
    for out in node.get('config', {}).get('outbounds', []):
        if out.get('protocol') not in PROTOCOLS:
            continue
        settings = out.get('settings', {})
        if out['protocol'] == 'wireguard':
            addresses = (peer.get('endpoint', '').rpartition(':')[0] for peer in settings.get('peers', []))
        else:
            servers = settings.get('vnext') or settings.get('servers') or [settings]
            addresses = (server.get('address') or server.get('server') or '' for server in servers)
        for host in addresses:
            host = host.strip().rstrip('.')
            if not host or any(c in host for c in '/#:?@*[]'):
                continue
            try:
                ipaddress.ip_address(host)
            except ValueError:
                try:
                    names.add(routes.domain(host))
                except ValueError:
                    continue
    return names


@contextmanager
def temporary_provider(router, node):
    names = provider_domains(node) if router else set()
    owner = object()
    if names:
        router.set_provider(owner, names)
    try:
        yield
    finally:
        if names:
            router.set_provider(owner, set())


def provider_runtime(node, prefs, interface, port, password, relay, token):
    # Only the local router knows this per-session VLESS credential. Unlike an
    # open UDP SOCKS listener, both datagrams and streams are authenticated.
    c = runtime(node, port, password, public_port=relay)
    c['inbounds'][1] = dict(tag='app-entry', listen='127.0.0.1', port=relay, protocol='vless',
                            settings={'decryption': 'none', 'clients': [{'id': token}]})
    policy = prefs.get('policy', {})
    pin_provider(c, policy.get('strict', False))
    bind_outbounds(c, interface)
    return c


def pin_provider(c, strict=False):
    # A decision already made by the TUN router must not be re-routed to a
    # subscription's "freedom" rule. The probe must use the same exit.
    dest = routes.vpn_target(c, strict)
    routing = c.setdefault('routing', {})
    safe = {o['tag'] for o in c['outbounds'] if o.get('tag') and o['protocol'] in PROTOCOLS}
    if 'balancerTag' in dest:
        group = next((b for b in routing.get('balancers', []) if b.get('tag') == dest['balancerTag']), {})
        selected = {o['tag'] for o in c['outbounds'] if o.get('tag') and
                    any(o['tag'].startswith(prefix) for prefix in group.get('selector', []))}
        valid = selected and selected <= safe and group.get('fallbackTag', c['outbounds'][0]['tag']) in safe
    else:
        valid = dest.get('outboundTag') in safe
    if not valid:
        first = c['outbounds'][0]['tag']
        if first not in safe:
            raise Problem(tr('Защита требует профиль с однозначным VPN-выходом.'))
        dest = {'outboundTag': first}
    routing.setdefault('rules', []).insert(0, dict(type='field', inboundTag=['app-entry', 'app-probe'],
                                                  network='tcp,udp', **dest))


def bind_outbounds(profile, interface):
    for out in profile['outbounds']:
        if out['protocol'] in ('blackhole', 'loopback', 'dns'):
            continue
        opts = out.setdefault('streamSettings', {}).setdefault('sockopt', {})
        if not opts.get('dialerProxy'):
            opts['interface'] = interface
            if out['protocol'] in PROTOCOLS:
                # Bound unacknowledged TCP data, not idle application sessions.
                opts.setdefault('tcpUserTimeout', 20_000)


def exit_ip(port, password):
    # Never retry directly and never expose proxy credentials on the command line.
    result = subprocess.run(['/usr/bin/curl', '-q', '-fsS', '--max-time', '6', '--max-filesize', '128',
                             '--config', '-', 'https://api64.ipify.org'], input=proxy_options(port, password),
                            capture_output=True, text=True, timeout=8, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    if result.returncode == 0:
        try:
            return str(ipaddress.ip_address(result.stdout.strip()))
        except ValueError:
            pass
    raise Problem(tr('Не удалось определить IP выхода.'))


def exit_ip_info(port, password):
    # Keep IP and country from the same observation. Never guess from the server name.
    try:
        result = subprocess.run(['/usr/bin/curl', '-q', '-fsS', '--max-time', '6', '--max-filesize', '4096',
                                 '--config', '-', 'https://ipwho.is/?fields=success,ip,country_code,country,connection'],
                                input=proxy_options(port, password), capture_output=True, text=True, timeout=8,
                                env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
        data = json.loads(result.stdout) if result.returncode == 0 else None
        if isinstance(data, dict) and data.get('success') is True and isinstance(data.get('ip'), str):
            address = str(ipaddress.ip_address(data['ip']))
            code = data.get('country_code')
            if not (isinstance(code, str) and len(code) == 2 and code.isascii() and code.isalpha()):
                code = ''
            connection = data.get('connection')
            connection = connection if isinstance(connection, dict) else {}
            def sanitize(value):
                return ' '.join(''.join(c for c in value if c.isprintable()).split())[:100] if isinstance(value, str) else ''
            provider = sanitize(connection.get('isp')) or sanitize(connection.get('org'))
            return address, code.lower(), ' · '.join(filter(None, (sanitize(data.get('country')), provider)))
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        pass
    return exit_ip(port, password), '', ''


def download_speed(port, password):
    size = 4 * 1024 * 1024
    result = subprocess.run(['/usr/bin/curl', '-q', '-fsS', '--max-time', '20', '--max-filesize', str(size),
                             '--config', '-', '--output', '/dev/null', '--write-out', '%{http_code} %{size_download} %{speed_download}',
                             f'https://speed.cloudflare.com/__down?bytes={size}'], input=proxy_options(port, password),
                            capture_output=True, text=True, timeout=22, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    if result.returncode == 0:
        try:
            code, received, speed = result.stdout.split()
            if code == '200' and int(received) == size and 0 < float(speed) < 10 ** 12:
                return float(speed)
        except ValueError:
            pass
    raise Problem(tr('Не удалось измерить скорость скачивания.'))


def kernel_routes():
    status = {}
    for family, destinations in ((4, ('1.1.1.1', '149.112.112.112')),
                                 (6, ('2606:4700:4700::1111', '8000::1'))):
        if family == 6 and not Path('/proc/sys/net/ipv6').is_dir():
            status[family] = None
            continue
        outcomes = []
        for destination in destinations:
            result = subprocess.run(['/usr/sbin/ip', '-j', 'route', 'get', destination],
                                    capture_output=True, timeout=2)
            outcomes.append(None if result.returncode else
                            any(r.get('dev') == 'vhdnext0' for r in json.loads(result.stdout)))
        status[family] = (None if all(x is None for x in outcomes) else all(outcomes))
    return status


def routes_ok(status, capture_ipv6):
    return status[4] is True and (status[6] is True or (status[6] is None and
                                  (not capture_ipv6 or not Path('/proc/sys/net/ipv6').is_dir())))


def check_tun_routes(strict):
    if not routes_ok(kernel_routes(), strict):
        raise Problem(tr('Проверь системные маршруты TUN.'))


def check_system_dns(dns, query=False):
    status = subprocess.run(['/usr/bin/resolvectl', 'dns', 'vhdnext0'], capture_output=True,
                            text=True, timeout=3, env={'LC_ALL': 'C', 'PATH': '/usr/bin:/bin'})
    if status.returncode or not set(routes.DNS_PAIRS[dns]).issubset(status.stdout.split()):
        raise Problem(tr('Настройки DNS туннеля изменились.'))
    if query:
        result = subprocess.run(['/usr/bin/resolvectl', 'query', '-4', '-i', 'vhdnext0', '--cache=no',
                                 'cp.cloudflare.com'], capture_output=True, timeout=6)
        if result.returncode:
            raise Problem(tr('DNS туннеля не отвечает.'))


def tunnel_health(endpoint, capture_ipv6, dns, router, query=False):
    stats, errors = {}, []
    failed = tr('Проверка не прошла')
    try:
        status = kernel_routes()
        stats.update(ipv4=status[4], ipv6=status[6])
        if not routes_ok(status, capture_ipv6):
            errors.append(tr('Проверь системные маршруты TUN.'))
    except (OSError, ValueError, subprocess.SubprocessError):
        errors.append(tr('Проверь системные маршруты TUN.'))
    try:
        check_system_dns(dns)
    except Problem as exc:
        stats['system_dns'] = False
        errors.append(str(exc))
    except (OSError, subprocess.SubprocessError):
        stats['system_dns'] = False
        errors.append(failed)
    else:
        stats['system_dns'] = True
        if query:
            try:
                check_system_dns(dns, query=True)
            except (Problem, OSError, subprocess.SubprocessError):
                stats['system_query'] = False
            else:
                stats['system_query'] = True
    try:
        stats.update(router.report(dns=True))
        if max(stats['vpn-primary'], stats['vpn-backup']) < 0:
            errors.append(tr('DNS туннеля не отвечает.'))
    except (Problem, OSError, ValueError, KeyError):
        errors.append(tr('Не удалось получить статистику маршрутизатора.'))
    try:
        delay = measure(*endpoint)
    except (Problem, OSError, ValueError, subprocess.SubprocessError):
        delay = None
        errors.append(tr('Нет ответа по HTTPS.'))
    return delay, stats, errors[0] if errors else ''


def measure(port=None, password='', cancel=None):
    # Race both endpoints as in Android's MobileDelayFor. Do not follow captive portals.
    opts = proxy_options(port, password) if port else ''
    jobs = []
    try:
        for url in PROBES:
            p = subprocess.Popen(['/usr/bin/curl', '-q', '-s', '--max-time', '6', '--config', '-',
                                  '-o', '/dev/null', '-w', '%{http_code} %{time_total}', url],
                                 env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'},
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            jobs.append(p)
            p.stdin.write(opts)
            p.stdin.close()
        while jobs:
            if cancel and cancel.is_set():
                raise Problem(tr('Проверка остановлена'))
            for p in jobs[:]:
                if p.poll() is None:
                    continue
                answer = p.stdout.read().split()
                p.stdout.close()
                jobs.remove(p)
                if p.returncode == 0 and len(answer) == 2 and answer[0] == '204':
                    return max(1, round(float(answer[1]) * 1000))
            if jobs:
                time.sleep(.025)
        raise Problem(tr('Нет ответа HTTPS'))
    finally:
        for p in jobs:
            if p.poll() is None:
                p.kill()
            p.wait()
            p.stdout.close()


def acquire_tun():
    if Path('/sys/class/net/Vezdehod').exists():
        raise Problem(tr('Сначала отключи туннель старого Вездехода. Он не был изменён.'))
    if not HELPER.is_file():
        raise Problem(tr('Для системного VPN установи пакет Вездеход Next. SOCKS5 работает без установки.'))
    policy = subprocess.run(['/usr/bin/pkaction', '--action-id', TUN_ACTION],
                            capture_output=True, text=True, timeout=4)
    if policy.stdout.strip() != TUN_ACTION:
        raise Problem(tr('Не установлено разрешение TUN. Обнови пакет Next через sudo apt install.'))
    channel, child = socket.socketpair()
    with child:
        helper = subprocess.Popen(['/usr/bin/pkexec', '--disable-internal-agent', str(HELPER)], stdin=child,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        channel.settimeout(8)
        data, fds, _, _ = channel.recvmsg(1, socket.CMSG_SPACE(4))
        if data != b'F' or not fds or fds[0][:2] != (socket.SOL_SOCKET, socket.SCM_RIGHTS):
            if not data and helper.wait(timeout=2) in (126, 127):
                raise Problem(tr('TUN доступен только пользователю, установившему Next, в активной локальной сессии.'))
            raise Problem(tr('Не удалось создать TUN. Проверь, не занят ли интерфейс другим подключением.'))
        return helper, channel, array.array('i', fds[0][2])[0]
    except Exception:
        channel.close()
        raise


def release_guard():
    result = subprocess.run(['/usr/bin/pkexec', '--disable-internal-agent', str(HELPER), '--release'],
                            capture_output=True, timeout=15)
    if result.returncode:
        raise Problem(tr('Не удалось снять защиту. Сначала отключи VPN.'))


def open_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def start_xray(profile):
    env = {'PATH': '/usr/bin:/bin', 'XRAY_LOCATION_ASSET': str(XRAY.parent)}
    proc = subprocess.Popen(['/usr/bin/setpriv', '--pdeathsig', 'TERM', str(XRAY),
                             'run', '-format', 'json', '-c', 'stdin:'], env=env,
                            stdin=subprocess.PIPE, cwd=XRAY.parent,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        with proc.stdin as pipe:
            pipe.write(json.dumps(profile).encode())
    except Exception:
        stop_xray(proc)
        raise
    return proc


def stop_xray(proc):
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


class Session:
    def __init__(self):
        self.proc = self.channel = self.helper = None
        self.tun_fd = None
        self.endpoint = None
        self.router = None
        self.guard = False
        self.relay = None
        self.restarts = 0
        self.interval = 30
        self.mtu = None
        self.node_id = None
        self.extra_relays = {}
        self.extra_procs = {}
        self.stats = {}
        self.hit_map = {}
        self.interface = None
        self.next_check = 0
        self.failures = 0
        self.retries = 0
        self.last_error = ''
        self.last_delay = None
        self.last_speed = None

    def start(self, node, mode='check', cancel=None, prefs=None, interface=None):
        prefs = prefs or {}
        policy = prefs.get('policy', {})
        mtu = prefs.get('mtu', 1400)
        self.interval = prefs.get('interval', 30)
        public_port = prefs.get('port', PORT) if mode == 'socks' and policy.get('enabled') else None
        if mode == 'socks' and public_port is None:
            port, password = prefs.get('port', PORT), ''
        else:
            port = open_port()
            password = secrets.token_hex(16)
        tun = mode == 'tun'
        targets = {target for _, target in tunnel.conditions(policy.get('items', []))
                   if target.startswith('server-')} if policy.get('enabled') else set()
        if mode == 'socks' and targets:
            raise Problem(tr('Правила с отдельным сервером работают только в TUN.'))
        previous_router = self.router
        if tun:
            interface = tunnel.uplink()
            if self.tun_fd is None:
                if prefs.get('mtu_auto', False):
                    try:
                        mtu = max(1280, min(1400, int((Path('/sys/class/net') / interface / 'mtu').read_text())))
                    except (OSError, ValueError):
                        mtu = 1400
                self.mtu = mtu
            mtu = self.mtu or mtu
            if self.router and (self.interface != interface or self.router.proc.poll() is not None):
                self.close_router()
            self.interface = interface
            if self.router is None:
                self.relay = open_port(), str(uuid.uuid4())
            relay, token = self.relay
            profile = provider_runtime(node, prefs, self.interface, port, password, relay, token)
        else:
            profile = runtime(node, port, password, policy=policy, public_port=public_port)
        if interface and mode == 'check':
            pin_provider(profile)
            bind_outbounds(profile, interface)
        if mode == 'refresh':
            inbound = profile['inbounds'][0]
            inbound['protocol'] = 'http'
            inbound['settings'] = {'accounts': inbound['settings']['accounts']}
        configure = tun and self.tun_fd is None
        if tun and self.router:
            self.router.set_provider('vpn', provider_domains(node))
        self.proc = start_xray(profile)
        deadline = time.monotonic() + 6
        while True:
            if cancel and cancel.is_set():
                raise Problem(tr('Проверка остановлена'))
            if self.proc.poll() is not None:
                raise Problem(tr('Xray не запустился. Проверь профиль и занятость порта.'))
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=.2):
                    break
            except OSError:
                if time.monotonic() >= deadline:
                    raise Problem(tr('Xray не открыл локальный порт.'))
                time.sleep(.03)
        if mode == 'refresh':
            return f'http://vpn:{password}@127.0.0.1:{port}'
        # A retained TUN already owns system DNS. Rebuild its router and
        # publish the provider names before the first post-recovery probe.
        if not tun or configure:
            delay = measure(port, password, cancel)
        if tun:
            self.start_rule_servers(targets, prefs)
        if configure:
            self.helper, self.channel, self.tun_fd = acquire_tun()
        if tun and not self.router:
            self.hit_map = {}
            filter_rules = {'route': [], 'dns': [], 'enabled': prefs.get('filter_details', False)}
            details = {}
            config_box = tunnel.configuration({**prefs, 'mtu': mtu}, self.interface, relay, token,
                                              tunnel.system_dns(self.interface), extra=self.extra_relays,
                                              hit_map=self.hit_map, filter_rules=filter_rules, details=details,
                                              native_v6=prefs.get('ipv6', 'auto') != 'auto' or tunnel.native_ipv6())
            self.revision = 0
            self.route_history = {0: (self.hit_map, details, copy.deepcopy(policy.get('items', [])))}
            self.router = tunnel.Router(self.tun_fd, config_box, filter_rules, prefs.get('manual_filters'))
            self.router.set_provider('vpn', provider_domains(node))
            for tag in self.extra_procs:
                self.router.set_provider(tag, provider_domains(prefs['rule_nodes'][tag.removeprefix('server-')]))
            self.stats = self.router.report()
        if tun and not configure:
            delay = measure(port, password, cancel)
        if configure:
            capture6 = policy.get('strict') or prefs.get('ipv6') in ('vpn', 'block')
            full = prefs.get('kill') == 'full'
            action = b'K' if full else b'S' if capture6 else b'A'
            self.channel.sendall(struct.pack('!cHB', action, mtu, prefs.get('dns', 0)))
            self.channel.settimeout(15)
            if self.channel.recv(1) != b'R':
                raise Problem(tr('Не удалось настроить маршруты или DNS.'))
            self.guard = full
            if not full:
                self.channel.close()
                self.channel = None
                self.helper.wait(timeout=5)
                self.helper = None
            if policy.get('strict') or full:
                check_tun_routes(True)
            delay = measure(port, password, cancel) if policy.get('enabled') or policy.get('strict') else measure(cancel=cancel)
        if self.proc.poll() is not None or (tun and self.router.proc.poll() is not None):
            raise Problem(tr('Xray остановился.'))
        if tun:
            if (self.router is previous_router and self.node_id != node.get('id') and
                    prefs.get('dns_clear_on_switch', True)):
                self.router.clear_dns()
            if self.node_id != node.get('id'):
                self.last_speed = None
            self.node_id = node.get('id')
            self.endpoint = (port, password)
            self.last_delay = delay
            self.last_error = ''
            self.failures = 0
            self.next_check = time.monotonic() + self.interval
        return delay

    def start_rule_servers(self, targets, prefs, verify=False):
        nodes = prefs.get('rule_nodes', {})
        if len(targets) > 4:
            raise Problem(tr('Одновременно в правилах можно использовать до четырёх отдельных серверов.'))
        for tag in sorted(targets):
            node = nodes.get(tag.removeprefix('server-'))
            if not node:
                if verify:
                    raise Problem(tr('Сервер недоступен'))
                continue  # The router rejects this rule; it must not try the default route.
            proc = self.extra_procs.get(tag)
            if proc is not None and proc.poll() is None:
                continue
            probe_port = open_port()
            if tag not in self.extra_relays:
                relay = open_port()
                while relay == probe_port or relay in {value[0] for value in self.extra_relays.values()}:
                    relay = open_port()
                self.extra_relays[tag] = relay, str(uuid.uuid4())
            relay, token = self.extra_relays[tag]
            while probe_port == relay:
                probe_port = open_port()
            try:
                password = secrets.token_hex(16)
                profile = provider_runtime(node, prefs, self.interface, probe_port, password, relay, token)
                if self.router:
                    self.router.set_provider(tag, provider_domains(node))
                proc = self.extra_procs[tag] = start_xray(profile)
                if verify:
                    deadline = time.monotonic() + 6
                    while proc.poll() is None and time.monotonic() < deadline:
                        try:
                            with socket.create_connection(('127.0.0.1', relay), timeout=.2):
                                break
                        except OSError:
                            time.sleep(.03)
                    else:
                        raise Problem(tr('Сервер недоступен'))
                    measure(probe_port, password)
            except (Problem, OSError, subprocess.SubprocessError):
                stop_xray(self.extra_procs.pop(tag, None))
                if self.router:
                    self.router.set_provider(tag, set())
                if verify:
                    raise

    def apply_routes(self, prefs):
        # Called on the lifecycle worker, with the connected settings, not pending DNS/guard edits.
        policy = prefs['policy']
        targets = {tag for _, tag in tunnel.conditions(policy['items']) if tag.startswith('server-')}
        previous = set(self.extra_relays)
        revision = self.revision + 1
        try:
            self.start_rule_servers(targets, prefs, verify=True)
            extra = {t: self.extra_relays[t] for t in targets}
            filters = {'route': [], 'dns': []}
            hits, details = {}, {}
            config = tunnel.configuration(prefs, self.interface, *self.relay, extra=extra,
                                          hit_map=hits, filter_rules=filters, details=details)
            self.route_history[revision] = (hits, details, copy.deepcopy(policy['items']))
            self.router.set_policy(dict(revision=revision, services=filters.get('services', {}),
                                        rules=config['route']['rules'][filters['prefix']:],
                                        dns=config['dns']['rules'][filters['dns_prefix']:],
                                        outbounds=config['outbounds'][2:]))
        except Exception:
            self.route_history.pop(revision, None)
            self.discard_relays(set(self.extra_relays) - previous)
            raise
        self.hit_map = hits
        self.revision = revision
        # Never reinterpret old indices with a newer policy; bound archived revisions.
        self.route_history.pop(revision - 129, None)
        self.discard_relays(previous - targets)

    def discard_relays(self, tags):
        for tag in tags:
            stop_xray(self.extra_procs.pop(tag, None))
            self.extra_relays.pop(tag, None)
            self.router.set_provider(tag, set())

    def checked(self, delay, error):
        self.last_error = error
        self.last_delay = delay
        if error:
            self.failures += 1
        else:
            self.failures = self.retries = 0
        self.next_check = time.monotonic() + self.interval

    @property
    def filter_blocks(self):
        return sum(n for k, n in self.stats.get('hits', {}).items() if k in self.hit_map and self.hit_map[k] is None)

    def recover(self, node, prefs):
        # The GUI owns a second copy of the TUN fd. Never release it between
        # attempts: otherwise Linux will immediately remove the capture routes.
        if self.tun_fd is None:
            raise Problem(tr('Проверь системные маршруты TUN.'))
        self.retries += 1
        keep = (prefs.get('kill', 'protected') == 'protected' and self.router is not None
                and self.router.proc.poll() is None)
        self.stop_core(keep)
        try:
            delay = self.start(node, 'tun', prefs=prefs)
            check_tun_routes(bool(self.guard or prefs.get('policy', {}).get('strict') or
                                  prefs.get('ipv6') in ('vpn', 'block')))
            self.restarts += 1
            return delay
        except Exception:
            self.stop_core(keep)
            self.next_check = time.monotonic() + min(60, 5 * 2 ** min(self.retries - 1, 4))
            self.last_error = tr('Восстановление не удалось. Повтор автоматически.')
            raise

    def restore(self, current, prefs, backup=None):
        try:
            return current, self.recover(current, prefs)
        except (Problem, OSError, subprocess.SubprocessError):
            if not backup or backup['id'] == current['id']:
                raise
            return backup, self.recover(backup, prefs)

    def switch(self, node, previous, mode, prefs, verified=False):
        if not verified:
            try:
                probe(node, direct=mode == 'tun', router=self.router)
            except (Problem, OSError, subprocess.SubprocessError) as error:
                raise Problem(tr('Новый сервер не ответил. Текущее подключение сохранено.')) from error
        keep = mode == 'tun' and self.router is not None and self.router.proc.poll() is None
        self.stop_core(keep)
        try:
            return self.start(node, mode, prefs=prefs)
        except Exception as error:
            self.stop_core(keep)
            try:
                self.start(previous, mode, prefs=prefs)
            except Exception as recovery:
                if mode == 'tun' and self.tun_fd is not None:
                    self.stop_core()
                    self.next_check = 0
                    self.last_error = tr('Восстановление не удалось. Повтор автоматически.')
                    raise Problem(self.last_error) from recovery
                self.stop()
                raise Problem(tr('Не удалось подключиться ни к новому, ни к предыдущему серверу. VPN отключён.')) from recovery
            raise Problem(tr('Не удалось переключиться. Предыдущий сервер восстановлен.')) from error

    def close_router(self):
        if self.router is not None:
            self.router.close()
            self.router = None
        for proc in self.extra_procs.values():
            stop_xray(proc)
        self.extra_procs.clear()
        self.extra_relays.clear()

    def stop_core(self, keep_router=False):
        if not keep_router:
            self.close_router()
        stop_xray(self.proc)
        self.proc = None
        self.endpoint = None

    def stop(self):
        self.stop_core()
        if self.tun_fd is not None:
            os.close(self.tun_fd)
            self.tun_fd = None
        if self.channel:
            if self.guard:
                try:
                    self.channel.sendall(b'Q')
                    self.channel.recv(1)
                except OSError:
                    pass
                self.guard = False
            self.channel.close()
            self.channel = None
        if self.helper:
            self.helper.wait(timeout=5)
            self.helper = None


def probe(node, cancel=None, direct=False, interface=None, router=None):
    session = Session()
    try:
        if cancel and cancel.is_set():
            raise Problem(tr('Проверка остановлена'))
        if direct and not interface:
            interface = tunnel.uplink()
        with temporary_provider(router, node):
            return session.start(node, cancel=cancel, interface=interface)
    finally:
        session.stop()


def download(url, previous, router=None):
    try:
        sub = fetch(url, previous)
    except NetworkError:
        if not previous:
            raise
        working = [n for n in previous['nodes'] if n.get('ms')]
        if not working:
            raise
        session = Session()
        try:
            node = best_node(working)
            with temporary_provider(router, node):
                proxy = session.start(node, 'refresh')
                sub = fetch(url, previous, proxy)
        finally:
            session.stop()
    if previous:
        old = {n['id']: n for n in previous['nodes']}
        for node in sub['nodes']:
            cached = old.get(node['id'], {})
            for k in ('ms', 'checked', 'error'):
                if k in cached:
                    node[k] = cached[k]
    return sub
