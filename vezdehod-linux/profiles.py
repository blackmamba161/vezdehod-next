import base64
from contextlib import contextmanager
import copy
import hashlib
import json
import os
import re
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl, unquote

import requests
from i18n import tr

HOME = Path(os.getenv('XDG_CONFIG_HOME') or Path.home() / '.config') / 'vezdehod-next'
MAX_SIZE = 20 * 1024 * 1024
PING_LIFETIME = 15 * 60
PLACEHOLDERS = {'127.0.0.1', '0.0.0.0', 'localhost', '::1', 'app.deprecated'}
PROTOCOLS = {'vless', 'vmess', 'trojan', 'shadowsocks', 'hysteria', 'wireguard', 'socks', 'http'}


class Problem(Exception):
    """Safe to display, unlike library exceptions which may contain a private URL."""


class NetworkError(Problem):
    pass


class NoServers(Problem):
    pass


def recent(node, now=None):
    checked = node.get('checked')
    return checked is not None and 0 <= (time.time() if now is None else now) - checked < PING_LIFETIME


def ping_order(node, now):
    if not recent(node, now):
        return (1, 0)
    return (0, node['ms']) if node.get('ms') else (2, 0)


def best_node(nodes):
    now = time.time()
    return min(nodes, key=lambda n: ping_order(n, now))


def unique_nodes(nodes):
    by_id = {}
    for node in nodes:
        key = node['id']
        if key not in by_id or node.get('checked', 0) > by_id[key].get('checked', 0):
            by_id[key] = node
    return list(by_id.values())


def load():
    try:
        state = json.loads((HOME / 'profiles.json').read_text())
    except FileNotFoundError:
        return {'subscriptions': [], 'selected': None, 'mode': 'tun'}
    for sub in state.get('subscriptions', []):
        sub['nodes'] = unique_nodes(sub['nodes'])
    return state


def save(state, filename='profiles.json'):
    with prepared_save(state, filename) as commit:
        commit()


@contextmanager
def prepared_save(state, filename):
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=HOME, mode='w', delete=False) as f:
        try:
            f.write(json.dumps(state, ensure_ascii=False, separators=(',', ':')))
            f.flush()
            os.fsync(f.fileno())
            yield lambda: os.replace(f.name, HOME / filename)
        finally:
            Path(f.name).unlink(missing_ok=True)


def decode(text):
    return base64.urlsafe_b64decode(''.join(text.split()) + '===').decode('utf-8-sig')


def header_text(text):
    try:
        if text.lower().startswith('base64:'):
            text = decode(text[7:])
        elif text and max(map(ord, text)) <= 255:
            text = text.encode('latin1').decode('utf-8')
    except ValueError:
        return ''
    return ' '.join(text.split())


def subscription_name(headers, previous, host):
    name = previous.get('name')
    if name and name != host:
        return name
    title = header_text(headers.get('profile-title', ''))
    return title[:64] if title and '://' not in title else host


def provider_icons(headers):
    text = header_text(headers.get('profile-icon') or headers.get('profile-title', ''))
    # Only use inline symbols, never fetch a provider-supplied image URL.
    return ''.join(re.findall(r'[\U0001F000-\U0001FAFF\u2600-\u27bf][\ufe0f\u200d]*', text))[:12]


def display_name(sub):
    icons = sub.get('icons', '')
    return (icons + ' ' if icons and icons not in sub['name'] else '') + sub['name']


def endpoint(host, port):
    if not host or host.lower().strip('[]').rstrip('.') in PLACEHOLDERS or int(port) == 1:
        raise ValueError('placeholder')
    if not 1 < int(port) < 65536 or '/' in host or '\x00' in host:
        raise ValueError('endpoint')


def from_link(line):
    u = urlsplit(line)
    if u.scheme not in ('vless', 'trojan') or not u.username:
        raise ValueError('protocol')
    endpoint(u.hostname, u.port)
    q = dict(parse_qsl(u.query))
    net = q.get('type', 'tcp')
    sec = q.get('security', 'tls' if u.scheme == 'trojan' else 'none')
    stream = {'network': net, 'security': sec}
    if sec in ('tls', 'reality'):
        tls = {'serverName': q.get('sni', q.get('serverName', u.hostname)),
               'fingerprint': q.get('fp', 'chrome')}
        if q.get('alpn'):
            tls['alpn'] = q['alpn'].split(',')
        if sec == 'reality':
            tls.update(publicKey=q['pbk'], shortId=q.get('sid', ''), spiderX=q.get('spx', ''))
        stream[sec + 'Settings'] = tls
    path, host = q.get('path', '/'), q.get('host', '')
    if net == 'xhttp':
        stream['xhttpSettings'] = {'path': path, 'host': host, 'mode': q.get('mode', 'auto'),
                                   **json.loads(q.get('extra', '{}'))}
    elif net == 'grpc':
        stream['grpcSettings'] = {'serviceName': q.get('serviceName', '')}
    elif net in ('ws', 'httpupgrade'):
        stream[net + 'Settings'] = {'path': path, 'host': host}
    elif net not in ('tcp', 'raw'):
        raise ValueError('transport')
    target = {'address': u.hostname, 'port': u.port}
    if u.scheme == 'vless':
        target['users'] = [{'id': unquote(u.username), 'encryption': q.get('encryption', 'none'),
                            'flow': q.get('flow', '')}]
        settings = {'vnext': [target]}
    else:
        target['password'] = unquote(u.username)
        settings = {'servers': [target]}
    return {'remarks': unquote(u.fragment) or u.scheme.upper(), 'outbounds': [
        {'protocol': u.scheme, 'settings': settings, 'streamSettings': stream, 'tag': 'proxy'}]}


def graph(source):
    # Port of XrayProfile.preserve: preserve virtual loopback tags, never import listeners.
    config = {k: copy.deepcopy(source[k]) for k in ('outbounds', 'dns', 'routing', 'observatory',
              'burstObservatory', 'policy') if k in source}
    outs = config['outbounds']
    if not 1 <= len(outs) <= 128 or outs[0]['protocol'] not in PROTOCOLS:
        raise ValueError('outbounds')
    tags = set()
    has_server = False
    for o in outs:
        kind = o['protocol']
        if kind not in PROTOCOLS | {'freedom', 'blackhole', 'loopback', 'dns'}:
            raise ValueError('protocol')
        if o.get('tag'):
            if o['tag'] in tags:
                raise ValueError('duplicate tag')
            tags.add(o['tag'])
        settings = o.get('settings', {})
        if kind in PROTOCOLS - {'wireguard'}:
            servers = settings.get('vnext', settings.get('servers', [settings]))
            if (len(servers) == 1 and servers[0].get('address') == '0.0.0.0'
                    and config.get('routing', {}).get('balancers') and o.get('tag')):
                # WPN uses a sentinel in a live graph. Keep references fail-closed.
                tag = o['tag']
                o.clear()
                o.update(protocol='blackhole', tag=tag)
                continue
            for server in servers:
                endpoint(server['address'], server['port'])
                has_server = True
        if kind == 'wireguard':
            settings['kernelMode'] = False
            has_server = True
    if not has_server:
        raise ValueError('no endpoint')
    entries = {i.get('tag') for i in source.get('inbounds', [])
               if i.get('protocol') in ('http', 'socks', 'tun', 'mixed')} or {'socks', 'http'}
    for rule in config.get('routing', {}).get('rules', []):
        if 'inboundTag' in rule:
            rule['inboundTag'] = list(dict.fromkeys('app-entry' if t in entries else t
                                                    for t in rule['inboundTag']))
    return config


def parse(text):
    text = text.lstrip('\ufeff').strip()
    if '://' not in text and not text.startswith(('[', '{')):
        text = decode(text).strip()
    if text.startswith(('[', '{')):
        items = json.loads(text)
        if isinstance(items, dict):
            items = [items]
    else:
        items = [s.strip() for s in text.splitlines() if s.strip()]
    nodes = []
    for item in items:
        try:
            source = from_link(item) if isinstance(item, str) else item
            config = graph(source)
            name = source.get('remarks') or f'Сервер {len(nodes) + 1}'
            if isinstance(name, dict):
                name = name.get('profileTitle') or 'Сервер'
            name = ' '.join(str(name).split())[:120]
            ident = hashlib.sha256(json.dumps([name, config], sort_keys=True).encode()).hexdigest()
            nodes.append({'name': name, 'id': ident, 'config': config})
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            continue
    if not nodes:
        raise NoServers(tr('Нет поддерживаемых серверов. Нужен профиль Xray либо ссылки VLESS/Trojan.'))
    nodes = unique_nodes(nodes)
    return nodes, len(items) - len(nodes)


def fetch(url, previous=None, proxy=None):
    u = urlsplit(url)
    if u.scheme != 'https' or not u.hostname or u.username or u.password:
        raise Problem(tr('Нужна HTTPS-ссылка на подписку.'))
    previous = previous or {}
    device = previous.get('device')
    agents = dict.fromkeys([previous.get('agent', 'Happ/1.0'), 'Happ/1.0', 'v2rayNG/1.10', 'v2rayNG/1.8.23'])
    error = tr('Провайдер недоступен.')
    for agent in agents:
        headers = {'User-Agent': agent}
        try:
            for _ in range(2):
                if device:
                    headers['X-HWID'] = device
                with requests.get(url, headers=headers, allow_redirects=False, stream=True,
                                  proxies={'https': proxy} if proxy else None,
                                  timeout=(8, 15)) as r:
                    if r.headers.get('x-hwid-not-supported') == 'true' and not device:
                        device = str(uuid.uuid4())
                        continue
                    if r.headers.get('x-hwid-limit') == 'true':
                        raise Problem(tr('Лимит устройств у провайдера. Освободи слот в личном кабинете.'))
                    if r.status_code != 200:
                        error = tr('Провайдер ответил HTTP {}.', r.status_code)
                        break
                    body = bytearray()
                    for chunk in r.iter_content(65536):
                        body.extend(chunk)
                        if len(body) > MAX_SIZE:
                            raise Problem(tr('Подписка больше 20 МБ.'))
                    nodes, skipped = parse(body.decode('utf-8-sig'))
                    meta = dict(v.strip().split('=', 1) for v in r.headers.get('subscription-userinfo', '').split(';') if '=' in v)
                    expiry = meta.get('expire', '').strip()
                    return {'name': subscription_name(r.headers, previous, u.hostname), 'url': url, 'agent': agent,
                            'icons': provider_icons(r.headers),
                            'expires': int(expiry) if expiry.isdecimal() and len(expiry) <= 10 else None,
                            'device': device, 'nodes': nodes, 'skipped': skipped, 'updated': time.time()}
        except requests.RequestException:
            raise NetworkError(tr('Не удалось скачать подписку. Проверь сеть и доступность провайдера.')) from None
        except (ValueError, TypeError):
            error = tr('Провайдер вернул неизвестный формат.')
        except NoServers as exc:
            error = str(exc)
    raise Problem(error)
