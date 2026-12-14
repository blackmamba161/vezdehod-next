import array
import copy
import json
import os
import secrets
import socket
import struct
import subprocess
import time
from pathlib import Path

from profiles import NetworkError, Problem, best_node, fetch
import routes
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


def measure(port=None, password='', cancel=None):
    # Race both endpoints as in Android's MobileDelayFor. Do not follow captive portals.
    opts = ''
    if port:
        opts = f'proxy = "socks5h://127.0.0.1:{port}"\n'
        if password:
            opts += f'proxy-user = "vpn:{password}"\n'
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


class Session:
    def __init__(self):
        self.proc = self.channel = self.helper = None
        self.tun_fd = None

    def start(self, node, mode='check', cancel=None, prefs=None, interface=None):
        prefs = prefs or {}
        policy = prefs.get('policy', {})
        mtu = prefs.get('mtu', 1500)
        public_port = prefs.get('port', PORT) if mode == 'socks' and policy.get('enabled') else None
        if mode == 'socks' and public_port is None:
            port, password = prefs.get('port', PORT), ''
        else:
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            password = secrets.token_hex(16)
        tun = mode == 'tun'
        profile = runtime(node, port, password, tun, policy, mtu, public_port)
        if interface and mode == 'check':
            # A probe must dial the provider, not go via the already selected server.
            for out in profile['outbounds']:
                if out['protocol'] in ('blackhole', 'loopback', 'dns'):
                    continue
                opts = out.setdefault('streamSettings', {}).setdefault('sockopt', {})
                if not opts.get('dialerProxy'):
                    opts['interface'] = interface
        if mode == 'refresh':
            inbound = profile['inbounds'][0]
            inbound['protocol'] = 'http'
            inbound['settings'] = {'accounts': inbound['settings']['accounts']}
        config = json.dumps(profile).encode()
        env = {'PATH': '/usr/bin:/bin', 'XRAY_LOCATION_ASSET': str(XRAY.parent)}
        fds = ()
        configure = tun and self.tun_fd is None
        if configure:
            self.helper, self.channel, self.tun_fd = acquire_tun()
        if tun:
            env['XRAY_TUN_FD'] = str(self.tun_fd)
            fds = (self.tun_fd,)
        self.proc = subprocess.Popen(['/usr/bin/setpriv', '--pdeathsig', 'TERM', str(XRAY),
                                      'run', '-format', 'json', '-c', 'stdin:'], env=env,
                                     pass_fds=fds, stdin=subprocess.PIPE, cwd=XRAY.parent,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with self.proc.stdin as pipe:
            pipe.write(config)
        deadline = time.monotonic() + 6
        while True:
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
        delay = measure(port, password, cancel)
        if configure:
            self.channel.sendall(struct.pack('!cHB', b'A', mtu, prefs.get('dns', 0)))
            self.channel.settimeout(15)
            if self.channel.recv(1) != b'R':
                raise Problem(tr('Не удалось настроить маршруты или DNS.'))
            self.channel.close()
            self.channel = None
            self.helper.wait(timeout=5)
            self.helper = None
            delay = measure(port, password, cancel) if policy.get('enabled') else measure(cancel=cancel)
        if self.proc.poll() is not None:
            raise Problem(tr('Xray остановился.'))
        return delay

    def switch(self, node, previous, mode, prefs):
        try:
            probe(node, direct=mode == 'tun')
        except (Problem, OSError, subprocess.SubprocessError) as error:
            raise Problem(tr('Новый сервер не ответил. Текущее подключение сохранено.')) from error
        self.stop_core()
        try:
            return self.start(node, mode, prefs=prefs)
        except Exception as error:
            self.stop_core()
            try:
                self.start(previous, mode, prefs=prefs)
            except Exception as recovery:
                self.stop()
                raise Problem(tr('Не удалось подключиться ни к новому, ни к предыдущему серверу. VPN отключён.')) from recovery
            raise Problem(tr('Не удалось переключиться. Предыдущий сервер восстановлен.')) from error

    def stop_core(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None

    def stop(self):
        self.stop_core()
        if self.tun_fd is not None:
            os.close(self.tun_fd)
            self.tun_fd = None
        if self.channel:
            self.channel.close()
            self.channel = None
        if self.helper:
            self.helper.wait(timeout=5)
            self.helper = None


def probe(node, cancel=None, direct=False):
    session = Session()
    try:
        if cancel and cancel.is_set():
            raise Problem(tr('Проверка остановлена'))
        interface = None
        if direct:
            routes4 = json.loads(subprocess.check_output(['/usr/sbin/ip', '-j', '-4', 'route', 'show', 'default'], timeout=2))
            links = [r for r in routes4 if r.get('dev') and r['dev'] != 'vhdnext0']
            if not links:
                raise Problem(tr('Нет основного сетевого подключения.'))
            interface = min(links, key=lambda r: r.get('metric', 0))['dev']
        return session.start(node, cancel=cancel, interface=interface)
    finally:
        session.stop()


def download(url, previous):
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
            proxy = session.start(best_node(working), 'refresh')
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
