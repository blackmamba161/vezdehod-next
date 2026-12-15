"""Opt-in integration test: python3 test_tun_namespace.py (never uses the host network)."""
import array
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import socket
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

import engine
import routes


HOST = '203.0.113.8'
PORT = 4242


def ip(*args):
    subprocess.run(['/usr/sbin/ip', *args], check=True, timeout=4)


def ns(name):
    return os.readlink('/proc/self/ns/' + name)


@contextmanager
def child(args, **opts):
    with subprocess.Popen(args, **opts) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(3)


@contextmanager
def serve(*servers):
    try:
        for server in servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        yield
    finally:
        for server in servers:
            server.shutdown()


def dns_reply(data, address=None):
    if address is None:
        return data[:2] + bytes.fromhex('81820001000000000000') + data[12:]
    answer = bytes.fromhex('c00c00010001000000200004') + socket.inet_aton(address)
    return data[:2] + bytes.fromhex('81800001000100000000') + data[12:] + answer


class DirectTCP(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.sendall(b'direct:' + self.request.recv(128))


class DirectDNS(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        # Go's system resolver may append an EDNS record after the question.
        end = data.index(b'\0', 12) + 5
        data = data[:end]
        if data[12:end-4] in (b'\x05relay\x04test\0', b'\x05spare\x04test\0', b'\x06pinned\x04test\0', b'\x05trial\x04test\0'):
            reply = (dns_reply(data, '127.0.0.1') if data[-4:-2] == b'\0\1' else
                     data[:2] + bytes.fromhex('81800001000000000000') + data[12:])
            sock.sendto(reply, self.client_address)
            return
        selected = data[12:].startswith(b'\x08selected\x04test\x00')
        address = HOST if selected or data[12:].startswith(b'\x08resolver\x04test\x00') else '192.0.2.10'
        if data[-4:-2] == b'\x00A':  # HTTPS RR with both IPv4 and IPv6 hints.
            hints = bytes.fromhex('00010000040004') + socket.inet_aton(address)
            if selected:
                def sized(value):
                    return len(value).to_bytes(2, 'big') + value
                config = bytes.fromhex('010020') + sized(bytes(range(32))) + sized(bytes.fromhex('00010001'))
                config += b'\x00\x0acover.test\x00\x00'
                hints += b'\x00\x05' + sized(sized(b'\xfe\x0d' + sized(config)))
            hints += bytes.fromhex('00060010') + socket.inet_pton(socket.AF_INET6, '2001:db8::8')
            header = data[:2] + bytes.fromhex('81800001000100000000') + data[12:]
            answer = bytes.fromhex('c00c0041000100000020') + len(hints).to_bytes(2, 'big') + hints
            sock.sendto(header + answer, self.client_address)
        else:
            sock.sendto(dns_reply(data, address), self.client_address)


class VPNTCP(socketserver.BaseRequestHandler):
    def handle(self):
        message = self.request.recv(128)
        self.request.sendall(b'vpn:' + message)
        if message == b'stream' or message.startswith(b'\x16\x03'):
            while data := self.request.recv(8192):
                self.request.sendall(data)


class VPNUDP(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        if data == b'ok':
            reply = b'vpn:' + data
        else:
            reply = dns_reply(data, None if self.server.fail_once else '192.0.2.9')
            self.server.fail_once = False
        sock.sendto(reply, self.client_address)


def system_isolated():
    return (os.getuid() == 0 and ns('net') != os.environ.get('HOST_NET_NS', ns('net')) and
            ns('mnt') != os.environ.get('HOST_MNT_NS', ns('mnt')) and
            socket.if_nameindex() == [(1, 'lo')])


def peer_main():
    if not system_isolated():
        raise RuntimeError('Refusing to set up a peer outside fresh namespaces')
    print('waiting', flush=True)
    if input() != 'setup':
        raise RuntimeError('Missing peer setup signal')
    ip('link', 'set', 'lo', 'up')
    ip('link', 'set', 'peer', 'up')
    ip('addr', 'add', '192.0.2.2/24', 'dev', 'peer')
    ip('addr', 'add', HOST + '/32', 'dev', 'lo')
    with socketserver.ThreadingTCPServer((HOST, PORT), DirectTCP) as tcp, \
         socketserver.ThreadingUDPServer((HOST, 53), DirectDNS) as dns, serve(tcp, dns):
        print('ready', flush=True)
        sys.stdin.read()


def acquire_tun():
    # Keep resolver IPC out of the namespaces: resolved is a host daemon, not
    # an isolated fixture. Everything else goes through the real helper.
    code = '''import os, runpy, sys
helper = runpy.run_path('tun-helper')['main']
run = helper.__globals__['run']
helper.__globals__['run'] = lambda *a: None if a[0] == '/usr/bin/resolvectl' else run(*a)
os.environ['PKEXEC_UID'] = str(os.getuid())
sys.exit(helper())'''
    link, remote = socket.socketpair()
    with remote:
        process = subprocess.Popen([sys.executable, '-c', code], stdin=remote)
    link.settimeout(4)
    try:
        message, fds, _, _ = link.recvmsg(1, socket.CMSG_SPACE(4))
        assert message == b'F' and fds
        return process, link, array.array('i', fds[0][2])[0]
    except Exception:
        link.close()
        process.wait(4)
        raise


def echo(address=HOST, kind=socket.SOCK_STREAM, expect=b'vpn:ok'):
    family = socket.AF_INET6 if ':' in address else socket.AF_INET
    with socket.socket(family, kind) as sock:
        sock.settimeout(3)
        sock.connect((address, PORT))
        sock.sendall(b'ok')
        result = sock.recv(128)
        assert result == expect, (address, kind, result)


def direct():
    result = subprocess.check_output(['perl', '-MIO::Socket::INET', '-e', '''
        $s = IO::Socket::INET->new(PeerAddr => $ARGV[0], PeerPort => $ARGV[1], Timeout => 2) or die $!;
        $s->syswrite("ok"); $s->sysread($out, 128); print $out;
    ''', HOST, str(PORT)], timeout=4)
    assert result == b'direct:ok', result


def dns_query(host, qtype=1):
    request = bytes.fromhex('aa0101000001000000000000')
    request += b''.join(bytes([len(part)]) + part.encode() for part in host.split('.'))
    request += bytes.fromhex('047465737400') + qtype.to_bytes(2, 'big') + b'\0\1'
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(8)
        sock.sendto(request, ('1.1.1.1', 53))
        return sock.recv(2048)


def dns(host, address):
    assert socket.inet_ntoa(dns_query(host)[-4:]) == address


def client_hello(name):
    out = ssl.MemoryBIO()
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).wrap_bio(ssl.MemoryBIO(), out, server_hostname=name)
    try:
        tls.do_handshake()
    except ssl.SSLWantReadError:
        pass
    return out.read()


def browser_route(name):
    with socket.create_connection((HOST, PORT), timeout=3) as sock:
        sock.sendall(client_hello(name))
        return sock.recv(128).split(b':', 1)[0]


def clear_traffic(router):
    with socket.create_connection((HOST, PORT), timeout=3) as tcp, socket.socket(type=socket.SOCK_DGRAM) as udp:
        udp.settimeout(3)
        udp.connect((HOST, PORT))
        tcp.sendall(b'stream')
        assert tcp.recv(128) == b'vpn:stream'
        udp.send(b'ok')
        assert udp.recv(128) == b'vpn:ok'
        deadline = time.monotonic() + 4
        while any(r['active'] for r in router.traffic()['usage'] if r['process'] == 'perl'):
            assert time.monotonic() < deadline, 'Direct connection still active'
            time.sleep(.02)
        assert router.journal()
        cleared = router.traffic(reset=True)
        assert not cleared['connections'] and not router.journal()
        assert all(r['active'] and not r['up'] and not r['down'] for r in cleared['usage']), cleared
        assert {r['network'] for r in cleared['usage'] if r['pid'] == os.getpid()} == {'tcp', 'udp'}
        tcp.sendall(b'after')
        assert tcp.recv(128) == b'after'
        udp.send(b'ok')
        assert udp.recv(128) == b'vpn:ok'
        snapshot = router.traffic()
        assert not any(r['process'] == 'perl' for r in snapshot['usage'])
        measured = {r['network']: (r['up'], r['down']) for r in snapshot['usage'] if r['pid'] == os.getpid()}
        assert measured == {'tcp': (5, 5), 'udp': (2, 6)}, measured
        direct()
        assert any(r['process'] == 'perl' for r in router.journal()), 'Reset disabled destination recording'
    print('Clear: removed idle owners and history, same TCP/UDP sockets measured 5/5 and 2/6 new bytes; recording continued')


def live_routes(session, prefs, node):
    router = session.router
    browser = prefs['policy']['items'][0]
    dns('selected', '192.0.2.9')
    group = routes.named_group('Test group', 'direct')
    group['items'].append(routes.item('domain', 'selected.test', 'direct'))
    changed = dict(browser, items=[group, *browser['items']])
    draft = dict(prefs, policy=dict(prefs['policy'], items=[changed]))
    with socket.create_connection((HOST, PORT), timeout=3) as first, socket.create_connection((HOST, PORT), timeout=3) as second:
        for sock, host in [(first, 'selected.test'), (second, 'app.selected.test')]:
            hello = client_hello(host)
            sock.sendall(hello)
            with sock.makefile('rb') as data:
                assert data.read(len(hello)+4) == b'vpn:' + hello
        try:
            router.set_policy(dict(revision=1, rules=[dict(domain=['test'], action='route', outbound='missing')], dns=[]))
        except engine.Problem:
            pass
        else:
            raise AssertionError('Invalid update accepted')
        first.sendall(b'ok')
        assert first.recv(128) == b'ok'
        session.apply_routes(draft)
        try:
            assert not first.recv(128)
        except ConnectionResetError:
            pass
        second.sendall(b'unchanged')
        assert second.recv(128) == b'unchanged'
        assert not router.journal()
    dns('selected', HOST)
    router.set_journal(True)
    assert browser_route('selected.test') == b'direct'
    row = router.journal()[0]
    assert row['revision'] == 1 and session.route_history[1][1][str(row['index'])] == (0, 0, 0)
    group.update(target='vpn', server='new')
    try:
        session.apply_routes(draft)
    except engine.Problem:
        pass
    else:
        raise AssertionError('Missing relay accepted')
    assert browser_route('selected.test') == b'direct'
    session.apply_routes(dict(draft, rule_nodes={'new': node}))
    assert browser_route('selected.test') == b'vpn'
    assert router.journal()[0]['route'] == 'server' and router.journal()[-1]['revision'] == 1
    with socket.create_connection((HOST, PORT), timeout=3) as pinned:
        hello = client_hello('selected.test')
        pinned.sendall(hello)
        with pinned.makefile('rb') as data:
            assert data.read(len(hello)+4) == b'vpn:' + hello
        group['server'] = 'another'
        session.apply_routes(dict(draft, rule_nodes={'another': dict(node, id='another')}))
        try:
            assert not pinned.recv(128)
        except ConnectionResetError:
            pass
        assert list(session.extra_procs) == ['server-another']
        assert browser_route('selected.test') == b'vpn'
    session.apply_routes(prefs)
    assert not session.extra_procs and not session.extra_relays
    dns('selected', '192.0.2.9')
    assert browser_route('selected.test') == b'vpn' and router.journal()[0]['route'] == 'vpn'
    # Different TLS names share one IP. Saving a preset must not route all of it.
    policy = prefs['policy']
    for preset, through in [(routes.GEMINI_PRESET, 'gemini.google.com'),
                            (routes.GEMINI_EXTENDED, 'accounts.google.com'),
                            (routes.GOOGLE_PRESET, 'mail.google.com'), ('YouTube', 'r.googlevideo.com')]:
        assert browser_route(through) == b'direct'
        items, _, _, _ = routes.preset_draft(policy, preset, browser['value'], 'vpn')
        policy = dict(policy, items=items)
        session.apply_routes(dict(prefs, policy=policy))
        assert browser_route(through) == b'vpn'
        assert browser_route('unrelated.test') == b'direct'
    session.apply_routes(prefs)
    assert browser_route('accounts.google.com') == b'direct'
    print('Browser presets: all four additions and rollback, same IP, other sites unaffected')
    with socket.socket(type=socket.SOCK_DGRAM) as udp:
        udp.settimeout(3)
        udp.connect((HOST, PORT))
        vpn = routes.any_application([routes.item('ip', '203.0.113.0/24', 'vpn')])
        draft = dict(prefs, policy=dict(prefs['policy'], items=[vpn, browser]))
        session.apply_routes(draft)
        udp.send(b'ok')
        assert udp.recv(128) == b'vpn:ok'
        record = router.journal()[0]
        assert record['network'] == 'udp' and record['active']
        session.apply_routes(draft)
        udp.send(b'ok')
        assert udp.recv(128) == b'vpn:ok' and router.journal()[0]['id'] == record['id']
        vpn['items'][0]['target'] = 'block'
        session.apply_routes(draft)
        deadline = time.monotonic() + 3
        while router.journal()[0]['active']:
            assert time.monotonic() < deadline, 'UDP connection not closed'
            time.sleep(.01)
        session.apply_routes(prefs)
    router.set_journal(False)
    print('Live relay switch and UDP: preserved unchanged flow, CIDR block closed affected flow')
    print('Live rules: rejected invalid update, preserved sibling, changed exact route, added and removed relay, restored VPN and DNS')


def live_filters(router):
    name = Path(sys.executable).resolve().name
    def blocked(host):
        try:
            reply = browser_route(host)
        except ConnectionResetError:
            reply = b''
        assert reply == b'', (host, reply)
    exact = dict(kind='domain', process=name, value='selected.test')
    suffix = dict(kind='suffix', process=name, value='selected.test')
    app = dict(kind='process', process=name)
    address = dict(kind='ip', value=HOST, process=name)
    router.set_manual([exact])
    blocked('selected.test')
    assert router.journal()[0]['reason'] == 'domain'
    assert browser_route('app.selected.test') == b'vpn'
    assert browser_route('notselected.test') == b'direct'
    router.set_manual([suffix, app])
    blocked('other.test')
    router.set_manual([suffix])
    blocked('app.selected.test')
    assert browser_route('other.test') == b'direct'
    with tempfile.TemporaryDirectory() as d:
        exe = shutil.copy(sys.executable, Path(d, 'other-browser'))
        def other():
            program = ("from test_tun_namespace import browser_route\n"
                       "try: print(browser_route('selected.test').decode())\n"
                       "except ConnectionResetError: print()")
            result = subprocess.check_output([exe, '-B', '-c', program], timeout=6)
            return result.strip()
        assert other() == b'direct'
        router.set_manual([dict(exact, process='')])
        assert other() == b''
    router.set_manual([address])
    blocked('other.test')
    direct()
    router.set_manual([])
    assert browser_route('selected.test') == b'vpn' and browser_route('other.test') == b'direct'
    router.set_journal(False)
    with socket.create_connection((HOST, PORT), timeout=3) as first, socket.create_connection((HOST, PORT), timeout=3) as second:
        for sock, host in [(first, 'selected.test'), (second, 'app.selected.test')]:
            hello = client_hello(host)
            sock.sendall(hello)
            received = bytearray()
            while len(received) < len(hello)+4:
                chunk = sock.recv(8192)
                assert chunk
                received.extend(chunk)
            assert received == b'vpn:' + hello
        router.set_manual([exact])
        try:
            assert first.recv(128) == b''
        except ConnectionResetError:
            pass
        second.sendall(b'still open')
        assert second.recv(128) == b'still open'
    print('Live filtering: target closed, same-IP sibling retained with journal off')
    router.set_manual([dict(exact, until=int(time.time())+2)])
    blocked('selected.test')
    time.sleep(2)
    assert browser_route('selected.test') == b'vpn'
    router.set_manual([])
    assert not router.journal()
    print('Manual filters: exact, suffix, per-app, other process, global, IP, expiry, overlap and original routes verified')


def process_block(router):
    pid = os.getpid()
    stamp = next(r['started'] for r in router.traffic()['usage'] if r['pid'] == pid)
    assert stamp > 0
    try:
        router.set_manual([dict(kind='pid', pid=pid, started=stamp + 1)])
    except engine.Problem:
        pass
    else:
        raise AssertionError('Accepted a stale process identity')
    with socket.create_connection((HOST, PORT), timeout=3) as tcp, socket.socket(type=socket.SOCK_DGRAM) as udp:
        udp.settimeout(2)
        udp.connect((HOST, PORT))
        tcp.sendall(b'stream')
        assert tcp.recv(128) == b'vpn:stream'
        udp.send(b'ok')
        assert udp.recv(128) == b'vpn:ok'
        router.set_manual([dict(kind='pid', pid=pid, started=stamp)])
        assert all(r['blocked'] for r in router.traffic()['usage'] if r['pid'] == pid)
        try:
            assert not tcp.recv(128), 'Old TCP still passing data'
        except ConnectionResetError:
            pass
        def no_answer(sock):
            sock.settimeout(.75)
            try:
                sock.send(b'ok')
                assert not sock.recv(128), 'Blocked socket still passing data'
            except (TimeoutError, ConnectionError):
                pass
        no_answer(udp)
        for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
            with socket.socket(type=kind) as other:
                other.settimeout(2)
                other.connect((HOST, PORT))
                no_answer(other)
        assert {r['network'] for r in router.journal() if r['pid'] == pid and r['route'] == 'block'} == {'tcp', 'udp'}
        subprocess.run([sys.executable, '-B', '-c', 'from test_tun_namespace import echo; echo()'], timeout=6, check=True)
        direct()
        router.set_journal(False)
        cleared = router.traffic(reset=True)
        assert not cleared['connections'] and all(not r['up'] and not r['down'] for r in cleared['usage'])
        assert any(r['blocked'] for r in router.traffic()['usage'] if r['pid'] == pid)
        router.set_manual([])
        assert not any(r['blocked'] for r in router.traffic()['usage'])
    echo()
    echo(kind=socket.SOCK_DGRAM)
    print('PID block: rejected stale identity, stopped live and new TCP/UDP, same-name sibling unaffected, unblock restored traffic')


def stalled_provider(session, port):
    # Only the synthetic provider in this private namespace. Keep a second
    # connection idle longer than the timeout to detect accidental idle limits.
    if os.environ.get('HOST_NET_NS', ns('net')) == ns('net'):
        raise RuntimeError('Refusing to simulate loss on the host network')
    def source_ports():
        rows = subprocess.check_output(['ss', '-Htnp', 'state', 'established', 'dport', '=', str(port)], text=True)
        return {int(line.split()[2].rsplit(':', 1)[1]) for line in rows.splitlines()
                if 'pid=%d,' % session.proc.pid in line}
    def stream(sock):
        sock.sendall(b'stream')
        assert sock.recv(128) == b'vpn:stream'
    with socket.create_connection((HOST, PORT), timeout=3) as healthy, socket.create_connection((HOST, PORT), timeout=3) as bad:
        stream(healthy)
        previous = source_ports()
        stream(bad)
        source, = source_ports() - previous
        # Drop on receipt: an output-hook drop can report a local send error
        # instead of simulating transmitted bytes that never receive an ACK.
        table = 'next_test_loss'
        rules = f'''add table ip {table}
add chain ip {table} input {{ type filter hook input priority 0; }}
add rule ip {table} input iifname "lo" tcp sport {source} tcp dport {port} drop
'''
        subprocess.run(['nft', '-f', '-'], input=rules, text=True, timeout=4, check=True)
        try:
            start = time.monotonic()
            bad.settimeout(26)
            bad.sendall(b'x' * 2000)
            try:
                assert not bad.recv(128), 'Loss simulation did not intercept the selected connection'
            except ConnectionResetError:
                pass
            except TimeoutError:
                state = 'still open' if source in source_ports() else 'closed'
                raise AssertionError(f'App still blocked after 26 s; provider socket {state}') from None
            elapsed = time.monotonic() - start
            assert 17 < elapsed < 26, elapsed
            healthy.sendall(b'intact')
            assert healthy.recv(128) == b'intact'
            assert session.proc.poll() is None and session.router.proc.poll() is None
            print(f'Provider loss: stalled stream released in {elapsed:.1f} s, idle sibling and both cores survived')
        finally:
            subprocess.run(['nft', 'delete', 'table', 'ip', table], check=True, timeout=4)


def cold_provider_dns(port):
    # No systemd-resolved or cached address. The real Xray dialer must be
    # able to resolve its own server after the TUN has captured DNS.
    def node(name):
        return {'id': name, 'config': {'outbounds': [{'tag': 'vpn', 'protocol': 'socks', 'settings': {
            'servers': [{'address': name + '.test', 'port': port}]}}]}}
    for enabled, strict, protected_dns in [(False, False, False), (True, False, False), (True, False, True), (True, True, False)]:
        default = 'direct' if protected_dns or strict else 'vpn'
        rules = [routes.item('process', Path(sys.executable).resolve().name, 'vpn')] if protected_dns else []
        policy = dict(enabled=enabled, default=default, strict=strict, vpn_dns=protected_dns, items=rules)
        prefs = dict(policy=policy, dns_protocol='udp', dns_local=HOST, ipv6='block')
        session = engine.Session()
        try:
            session.start(node('relay'), 'tun', prefs=prefs)
            router = session.router
            echo()
            dns('child.relay', '192.0.2.9')
            if protected_dns:
                direct()  # Split routing must not force a direct app through the VPN.
            dns('trial', '192.0.2.9')
            def failed_probe(*_):
                dns('trial', '127.0.0.1')
                raise engine.Problem('unavailable')
            with patch.object(engine, 'measure', side_effect=failed_probe):
                try:
                    session.switch(node('trial'), node('relay'), 'tun', prefs)
                except engine.Problem:
                    pass
                else:
                    raise AssertionError('Failed candidate was accepted')
            assert session.node_id == 'relay' and router is session.router
            dns('trial', '192.0.2.9')
            dns('unrelated', '192.0.2.9')
            router.clear_dns()
            echo()
            # The replacement profile was not known at connection time.
            session.switch(node('spare'), node('relay'), 'tun', prefs)
            assert router is session.router
            echo()
            dns('relay', '192.0.2.9')
            if enabled:
                pinned = dict(routes.item('ip', HOST, 'vpn'), server='pinned')
                session.apply_routes(dict(prefs, policy=dict(policy, items=[pinned]), rule_nodes={'pinned': node('pinned')}))
                router.clear_dns()
                echo()
                session.apply_routes(prefs)
                dns('pinned', '192.0.2.9')
            if strict:
                session.close_router()
                def recovered_probe(*_):
                    assert session.router is not None
                    dns('relay', '127.0.0.1')
                    return 50
                with patch.object(engine, 'measure', side_effect=recovered_probe):
                    session.restore(node('relay'), prefs)
                echo()
                with patch.object(engine, 'measure', side_effect=[engine.Problem('offline'), 50]):
                    active, _ = session.restore(node('relay'), prefs, node('spare'))
                assert active['id'] == 'spare'
                echo()
                dns('relay', '192.0.2.9')
            print('Cold provider DNS: VPN echo, protected site and subdomain, switch; strict:', strict, 'rules:', enabled)
        finally:
            session.stop()


def scenarios(port, udp):
    node = {'id': 'vpn', 'config': {'outbounds': [{'tag': 'vpn', 'protocol': 'socks', 'settings': {
        'servers': [{'address': '127.0.0.1', 'port': port}]}}]}}
    split = dict(enabled=True, default='direct', unknown='default', items=[
        routes.any_application([routes.item('suffix', 'selected.test', 'vpn')]),
        routes.item('process', Path(sys.executable).resolve().name, 'vpn'),
        routes.item('process', 'perl', 'direct')])
    session = engine.Session()
    bind = engine.bind_outbounds
    # The synthetic provider lives on loopback; ordinary direct sockets still
    # use the veth uplink to a separate namespace and a different responder.
    with patch.object(engine, 'measure', return_value=50), patch.object(engine, 'acquire_tun', acquire_tun), \
         patch.object(engine.tunnel, 'system_dns', return_value=[]), \
         patch.object(engine, 'bind_outbounds', side_effect=lambda cfg, _: bind(cfg, 'lo')):
        cold_provider_dns(port)
        udp.fail_once = True
        try:
            prefs = {'policy': split, 'kill': 'protected', 'dns_protocol': 'udp', 'dns_local': HOST}
            session.start(node, 'tun', prefs=prefs)
            echo()
            echo(kind=socket.SOCK_DGRAM)
            direct()
            snapshot = session.router.traffic()
            assert snapshot['connections'] == [], snapshot
            measured = {(item['process'], item['network'], item['route']): item for item in snapshot['usage']}
            for protocol in ('tcp', 'udp'):
                row = measured[Path(sys.executable).resolve().name, protocol, 'vpn']
                assert (row['pid'], row['up'], row['down']) == (os.getpid(), 2, 6), row
                assert 'domain' not in row and 'address' not in row, row
            row = measured['perl', 'tcp', 'direct']
            assert row['pid'] != os.getpid() and (row['up'], row['down']) == (2, 9), row
            print('Traffic: verified PID, TCP/UDP 2 B up / 6 B down and direct 2 B up / 9 B down')
            session.router.set_journal(True)
            with socket.create_connection((HOST, PORT), timeout=4) as connection:
                connection.sendall(b'stream')
                with connection.makefile('rb') as response:
                    assert response.read(10) == b'vpn:stream'
                    first = session.router.traffic()
                    flow = first['connections'][0]
                    assert (flow['active'], flow['up'], flow['down']) == (1, 6, 10), flow
                    payload = bytes(range(256)) * 256
                    connection.sendall(payload)
                    assert response.read(len(payload)) == payload
                    second = session.router.traffic()
                    current = second['connections'][0]
                    assert current['id'] == flow['id'] and second['time'] > first['time']
                    assert current['up'] - flow['up'] == current['down'] - flow['down'] == len(payload)
            deadline = time.monotonic() + 4
            while session.router.traffic()['connections'][0]['active']:
                assert time.monotonic() < deadline, 'Closed TCP flow still active'
                time.sleep(.02)
            session.router.set_retention(1)
            deadline = time.monotonic() + 3
            while session.router.journal():
                assert time.monotonic() < deadline, 'Connection history did not expire'
                time.sleep(.05)
            session.router.set_retention(0)
            assert not session.router.traffic()['connections']
            assert any(r['up'] >= 65536 for r in session.router.traffic()['usage'])
            echo()
            assert session.router.journal(), 'Recording must continue after expiration'
            clear_traffic(session.router)
            process_block(session.router)
            print('Journal retention: expired addresses cannot return, traffic totals and recording preserved')
            print('Live connection: open/closed state and 64 KiB in each direction verified')
            dns('selected', '192.0.2.9')
            assert session.router.report()['fallbacks'] == 1
            fd, router = session.tun_fd, session.router
            session.proc.kill()
            session.proc.wait(3)
            direct()
            active, delay = session.restore(node, prefs)
            assert active is node and delay == 50 and session.tun_fd == fd and session.router is router
            echo()
            backup = dict(node, id='backup')
            with patch.object(engine, 'measure', side_effect=[engine.Problem('Synthetic probe failure'), 50]):
                active, _ = session.restore(node, prefs, backup)
            assert active is backup and session.router is router
            udp.fail_once = True
            dns('selected', '192.0.2.9')
            assert router.report()['fallbacks'] == 2  # A fresh lookup followed the server switch.
            echo()
            # Simulate the control socket being busy with a long resolver check.
            # Switching must clear the cache through the separate monitor socket.
            with router.lock:
                switched = session.switch(node, backup, 'tun', prefs)
            assert switched == 50 and session.router is router and session.tun_fd == fd
            echo()
            direct()
            print('Switch: kept TUN and cleared DNS while diagnostic channel was occupied')
            stalled_provider(session, port)
        finally:
            session.stop()
        print('Protected-only: live direct route, VPN transport recovery and VPN DNS failover')

        policy = dict(enabled=True, default='direct', unknown='default', items=[
            routes.item('process', 'codex', 'vpn')])
        routes.add_editor_codex(policy, 'vpn')
        session = engine.Session()
        try:
            session.start(node, 'tun', prefs={'policy': policy, 'dns_protocol': 'udp', 'dns_local': HOST})
            with tempfile.TemporaryDirectory() as folder:
                for name, hosts in [('codex', [('other.test', 'vpn')]),
                                    ('code', [('chatgpt.com', 'vpn'), ('api.openai.com', 'vpn'),
                                              ('notchatgpt.com', 'direct'), ('other.test', 'direct')])]:
                    exe = shutil.copy(sys.executable, Path(folder, name))
                    program = ('from test_tun_namespace import browser_route; '
                               f'print([browser_route(host).decode() for host, _ in {hosts!r}])')
                    actual = subprocess.check_output([exe, '-B', '-c', program], timeout=15, text=True)
                    assert actual.strip() == repr([route for _, route in hosts]), (name, actual)
                    stats = session.router.traffic()
                    assert not stats['connections']
                    groups = {(r['process'], r['route'], r.get('service')) for r in stats['usage']}
                    assert (name, 'vpn', 'ChatGPT / Codex' if name == 'code' else None) in groups, groups
            assert ('code', 'direct', None) in groups, groups
            assert 'chatgpt.com' not in str(stats['usage'])
            print('Codex VPN; VS Code ChatGPT and OpenAI VPN, unrelated TLS direct on same IP; separate usage without addresses')
        finally:
            session.stop()

        browser = routes.item('process', Path(sys.executable).resolve().name, 'mixed')
        browser['items'] = [routes.item('suffix', 'selected.test', 'vpn')]
        prefs = {'policy': dict(enabled=True, default='direct', unknown='default', items=[browser]),
                 'dns_protocol': 'udp', 'dns_local': HOST}
        session = engine.Session()
        try:
            prefs['manual_filters'] = [dict(kind='domain', value='selected.test', process=browser['value'])]
            session.start(node, 'tun', prefs=prefs)
            try:
                assert not browser_route('selected.test')
            except ConnectionResetError:
                pass
            session.router.set_manual([])
            prefs.pop('manual_filters')
            print('Startup filter applied before first TLS connection')
            assert browser_route('selected.test') == b'vpn'
            assert session.router.journal() == []
            session.router.set_journal(True)
            assert browser_route('app.selected.test') == b'vpn'
            assert browser_route('notselected.test') == b'direct'
            assert browser_route('other.test') == b'direct'
            entries = session.router.journal()
            assert [(r['domain'], r['route']) for r in entries] == [
                ('other.test', 'direct'), ('notselected.test', 'direct'), ('app.selected.test', 'vpn')], entries
            assert all(r['network'] == 'tcp' and r['process'] == Path(sys.executable).resolve().name for r in entries)
            assert all(r['pid'] == os.getpid() and r['port'] == PORT and r['address'] == HOST for r in entries), entries
            assert all(r['up'] > 0 and r['down'] > 0 for r in entries), entries
            assert len({r['id'] for r in entries}) == 3
            assert 'app.selected.test' not in str(session.router.report())
            session.router.set_journal(False)
            assert session.router.journal() == []
            summary = session.router.traffic()
            assert not summary['connections'] and 'other.test' not in str(summary)
            assert {r['route'] for r in summary['usage']} == {'vpn', 'direct'}
            print('Route journal: app, domain, TCP, VPN/direct decisions and clear verified')
            session.router.set_journal(True)
            live_filters(session.router)
            live_routes(session, prefs, node)
            direct()
            assert browser_route('cover.test') == b'direct'
            for kind in (1, 65):
                payload = bytes.fromhex('ab01010000010000000000000873656c6563746564047465737400')
                payload += kind.to_bytes(2, 'big') + b'\0\1'
                result = subprocess.check_output(['perl', '-MIO::Socket::INET', '-e',
                    '$s = IO::Socket::INET->new(PeerAddr => "1.1.1.1", PeerPort => 53, Proto => "udp") or die $!;'
                    '$s->send(pack("H*", $ARGV[0])); $s->recv($out, 2048); print $out;', payload.hex()], timeout=5)
                assert socket.inet_aton(HOST) in result, result
            assert browser_route('other.test') == b'direct'
            assert browser_route('cover.test') == b'vpn', 'Shared outer SNI lost the domain rule'
            session.router.clear_dns()
            assert browser_route('cover.test') == b'direct'
        finally:
            session.stop()
        print('Mixed TLS: same app, same IP, different rules')

        session = engine.Session()
        try:
            split['items'][0]['items'].append(routes.item('suffix', 'direct.test', 'direct'))
            split['protection'] = {'enabled': True, 'sources': {'fixture': ['blocked.test']}}
            prefs = {'policy': split, 'kill': 'full', 'dns_protocol': 'udp', 'dns_local': 'custom',
                     'dns_custom': 'resolver.test', 'dns_bootstrap': HOST}
            session.start(node, 'tun', prefs=prefs)
            dns('direct', '192.0.2.10')
            assert dns_query('direct', 28)[6:8] == b'\x00\x00'
            answer = dns_query('direct', 65)
            assert socket.inet_aton('192.0.2.10') in answer
            assert socket.inet_pton(socket.AF_INET6, '2001:db8::8') not in answer
            session.router.set_provider('fixture', {'blocked.test'})
            assert dns_query('blocked')[3] & 15 == 5
            session.router.set_provider('fixture', set())
            assert session.router.filter_log() == []
            session.router.set_filter_logging(True)
            assert dns_query('blocked')[3] & 15 == 5
            entries = session.router.filter_log()
            assert len(entries) == 1 and entries[0]['domain'] == 'blocked.test' and entries[0]['kind'] == 'dns'
            assert 'blocked.test' not in str(session.router.report())
            session.router.set_filter_logging(False)
            assert session.router.filter_log() == []
            for address in (HOST, '2001:db8::8'):
                for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
                    echo(address, kind)
            session.router.proc.kill()
            session.router.proc.wait(3)
            engine.check_tun_routes(True)
            session.restore(node, prefs)
            echo()
        finally:
            session.stop()
        for family in ('-4', '-6'):
            assert b'1642:' not in subprocess.check_output(['/usr/sbin/ip', family, 'rule'])
        assert 'vhdnext0' not in dict(socket.if_nameindex()).values()
        print('Kernel guard: direct DNS bootstrap, filter journal privacy, IPv4/IPv6 TCP/UDP and router recovery')

        session = engine.Session()
        pinned = dict(routes.item('ip', '203.0.113.9', 'vpn'), server='pinned')
        prefs = {'policy': dict(enabled=True, default='vpn', items=[pinned]), 'rule_nodes': {'pinned': node}}
        try:
            session.start(node, 'tun', prefs=prefs)
            for _ in range(60):
                try:
                    with socket.create_connection(('127.0.0.1', session.extra_relays['server-pinned'][0]), timeout=.1):
                        break
                except OSError:
                    time.sleep(.05)
            else:
                raise RuntimeError('Dedicated local VLESS relay is not listening')
            echo('203.0.113.9')
            session.extra_procs['server-pinned'].kill()
            session.extra_procs['server-pinned'].wait(3)
            try:
                echo('203.0.113.9')
            except (OSError, EOFError):
                pass
            except AssertionError as error:
                assert error.args[0][-1] == b'', error
            else:
                raise AssertionError('The pinned route silently used the healthy default VPN')
            echo()
        finally:
            session.stop()
        print('Pinned rule: independent relay and no default-route fallback on relay failure')


def isolated_main():
    if not system_isolated():
        raise RuntimeError('Refusing to configure anything outside fresh namespaces')
    # Mount only in the verified private mount namespace, never on the desktop.
    with tempfile.NamedTemporaryFile(mode='w') as resolver:
        resolver.write('nameserver 1.1.1.1\noptions attempts:1 timeout:2\n')
        resolver.flush()
        subprocess.run(['mount', '--bind', resolver.name, str(Path('/etc/resolv.conf').resolve())], check=True)
    ip('link', 'set', 'lo', 'up')
    with child(['unshare', '--net', sys.executable, __file__, 'peer'], stdin=subprocess.PIPE,
               stdout=subprocess.PIPE, text=True) as peer:
        assert peer.stdout.readline().strip() == 'waiting'
        ip('link', 'add', 'uplink', 'type', 'veth', 'peer', 'name', 'peer', 'netns', str(peer.pid))
        ip('addr', 'add', '192.0.2.1/24', 'dev', 'uplink')
        ip('link', 'set', 'uplink', 'up')
        ip('route', 'add', 'default', 'via', '192.0.2.2')
        peer.stdin.write('setup\n')
        peer.stdin.flush()
        assert peer.stdout.readline().strip() == 'ready'
        with socketserver.ThreadingTCPServer(('127.0.0.1', 0), VPNTCP) as tcp, \
             socketserver.ThreadingUDPServer(tcp.server_address, VPNUDP) as udp, serve(tcp, udp):
            udp.fail_once = True
            with socket.socket() as reserve:
                reserve.bind(('127.0.0.1', 0))
                port = reserve.getsockname()[1]
            relay = {'inbounds': [{'protocol': 'socks', 'listen': '127.0.0.1', 'port': port,
                                   'settings': {'udp': True, 'ip': '127.0.0.1'}}],
                     'outbounds': [{'protocol': 'freedom', 'settings': {'redirect': '127.0.0.1:%s' % tcp.server_address[1]}}]}
            with child([str(engine.XRAY), 'run', '-format', 'json', '-c', 'stdin:'], stdin=subprocess.PIPE,
                       stdout=subprocess.DEVNULL) as provider:
                provider.stdin.write(json.dumps(relay).encode())
                provider.stdin.close()
                for _ in range(60):
                    try:
                        with socket.create_connection(('127.0.0.1', port), timeout=.1):
                            break
                    except OSError:
                        time.sleep(.05)
                else:
                    raise RuntimeError('Synthetic SOCKS provider is not ready')
                scenarios(port, udp)


if __name__ == '__main__':
    if sys.argv[1:] == ['isolated']:
        isolated_main()
    elif sys.argv[1:] == ['peer']:
        peer_main()
    elif len(sys.argv) == 1:
        os.chdir(Path(__file__).resolve().parent)
        env = dict(os.environ, HOST_NET_NS=ns('net'), HOST_MNT_NS=ns('mnt'))
        subprocess.run(['unshare', '-Urnmpf', '--mount-proc', 'sh', '-ec', 'mount --make-rprivate /; mount -t sysfs sysfs /sys; exec "$@"', 'sh',
                        sys.executable, __file__, 'isolated'], check=True, timeout=125, env=env)
