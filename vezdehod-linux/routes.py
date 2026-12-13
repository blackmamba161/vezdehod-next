import ipaddress
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import profiles
from i18n import tr

KINDS = {'process': 'Приложение', 'suffix': 'Домен и поддомены', 'domain': 'Точный домен', 'ip': 'IP или сеть'}
TARGETS = {'vpn': 'Через VPN', 'direct': 'Напрямую', 'block': 'Блокировать'}
PRESETS = {
    'ChatGPT / Codex': ('codex', 'chatgpt.com openai.com oaistatic.com oaiusercontent.com oaistatsig.com'),
    'Claude': ('claude', 'claude.ai claude.com anthropic.com claudeusercontent.com'),
    'Telegram': ('Telegram telegram-desktop', 'telegram.org t.me telegram.me tdesktop.com telegra.ph telegram-cdn.org'),
    'YouTube': ('', 'youtube.com youtu.be youtube-nocookie.com googlevideo.com ytimg.com ggpht.com youtubei.googleapis.com youtube.googleapis.com'),
    'Discord': ('Discord', 'discord.com discord.gg discordapp.com discordapp.net discord.media discordcdn.com'),
    'PrivateEmail': ('', 'privateemail.com spaceship-cdn.com'),
    'Brave': ('brave brave-browser', ''), 'VS Code': ('code', ''),
    'SunBrowser': ('SunBrowser', ''), 'AdsPower': ('adspower_global', ''),
}


def domain(text):
    value = text.strip().lower().removeprefix('*.').rstrip('.')
    host = urlsplit(value if '://' in value else '//' + value).hostname or ''
    host = host.encode('idna').decode('ascii')
    if not host or len(host) > 253 or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]*[a-z0-9])?', p)
                                             for p in host.split('.')):
        raise ValueError(tr('Укажи домен, например example.org'))
    return host


def item(kind, value, target, on=True):
    value = value.strip()
    if kind not in KINDS or target not in TARGETS or not value or len(value) > 512:
        raise ValueError(tr('Заполни значение правила'))
    if kind == 'process':
        if ('/' in value and not value.startswith('/')) or value.endswith('/') or '\n' in value:
            raise ValueError(tr('Нужно имя процесса или полный путь к программе'))
    elif kind == 'ip':
        try:
            value = str(ipaddress.ip_network(value, strict=False))
        except ValueError:
            raise ValueError(tr('Укажи IP или подсеть, например 192.168.3.0/24')) from None
    else:
        value = domain(value)
    return dict(kind=kind, value=value, target=target, on=bool(on))


def running():
    names = set()
    for path in Path('/proc').glob('[0-9]*/exe'):
        try:
            if path.parent.stat().st_uid == os.getuid():
                names.add(path.readlink().name.removesuffix(' (deleted)'))
        except OSError:
            continue
    return sorted(names, key=str.casefold)


def legacy():
    kinds = {'DOMAIN': 'domain', 'DOMAIN-SUFFIX': 'suffix', 'PROCESS-NAME': 'process',
             'IP-CIDR': 'ip', 'IP-CIDR6': 'ip'}
    targets = {'PROXY': 'vpn', 'DIRECT': 'direct', 'REJECT': 'block'}
    try:
        data = json.loads((profiles.HOME.parent / 'vezdehod/settings.json').read_text())
    except (OSError, ValueError):
        return []
    result = []
    for entry in data.get('globalRules', []):
        try:
            kind, value = entry['matcher'].split(',', 1)
            result.append(item(kinds[kind], value, targets[entry['target']], entry['enabled']))
        except (KeyError, ValueError):
            continue
    return result


def preview(items, host, process):
    host = host.strip()
    addr = None
    if host:
        try:
            addr = ipaddress.ip_address(host)
        except ValueError:
            host = domain(host)
    for i, r in enumerate(items):
        if not r['on']:
            continue
        k, v = r['kind'], r['value']
        if k == 'process':
            # Xray strips .exe from rule names only, never from absolute paths.
            if (v == process if '/' in v else v.removesuffix('.exe') == Path(process).name):
                return i
        elif ((k == 'domain' and host == v) or
                (k == 'suffix' and (host == v or host.endswith('.' + v))) or
                (k == 'ip' and addr and addr in ipaddress.ip_network(v))):
            return i


def fast_rules(items, default, targets):
    # Xray matches domains before processes in a compound rule. An exception
    # that selects the default only affects domain rules below that exception.
    actions = {r['target'] for r in items} - {default}
    if len(actions) != 1 or any(r['kind'] == 'ip' for r in items):
        return None
    action = actions.pop()
    processes, exceptions, domains, rules = [], [], [], []

    def flush():
        if not domains:
            return
        if exceptions:
            rules.append({'domain': domains.copy(), 'process': exceptions.copy(), **targets[default]})
        rules.append({'domain': domains.copy(), **targets[action]})
        domains.clear()

    for r in items:
        kind, value = r['kind'], r['value']
        if kind == 'process':
            if '/' in value or value.endswith('.exe') or value in processes or value in exceptions:
                return None
            if r['target'] == default:
                flush()
                exceptions.append(value)
            else:
                processes.append(value)
        elif r['target'] == default:
            return None
        else:
            domains.append(('full:' if kind == 'domain' else 'domain:') + value)
    flush()
    if processes:
        rules.append({'process': processes, **targets[action]})
    return [{'type': 'field', 'inboundTag': ['app-entry'], **r} for r in rules]


def ordered_rules(items, targets):
    rules = []
    for r in items:
        k, v = r['kind'], r['value']
        field, value = {'domain': ('domain', 'full:' + v), 'suffix': ('domain', 'domain:' + v),
                        'ip': ('ip', v), 'process': ('process', v)}[k]
        route = targets[r['target']]
        if rules and field in rules[-1] and route.items() <= rules[-1].items():
            rules[-1][field].append(value)
        else:
            rules.append({'type': 'field', 'inboundTag': ['app-entry'], field: [value], **route})
    return rules


def apply(c, policy):
    if not policy or not policy.get('enabled'):
        return
    routing = c.setdefault('routing', {})
    original = routing.setdefault('rules', [])
    outs = c['outbounds']
    tags = {o.get('tag'): o['protocol'] for o in outs}
    if not outs[0].get('tag'):
        outs[0]['tag'] = 'next-provider'
    vpn = {'outboundTag': outs[0]['tag']}
    # WPN's first outbound is not necessarily the actual default route.
    for r in reversed(original):
        if r.get('network') not in ('tcp,udp', 'udp,tcp') or set(r) - {'network', 'type', 'outboundTag', 'balancerTag', 'ruleTag'}:
            continue
        if r.get('balancerTag'):
            vpn = {'balancerTag': r['balancerTag']}
        elif tags.get(r.get('outboundTag')) not in ('freedom', 'dns') and r.get('outboundTag'):
            vpn = {'outboundTag': r['outboundTag']}
        break
    targets = {'vpn': vpn}
    for name, protocol in [('direct', 'freedom'), ('block', 'blackhole')]:
        tag = 'next-' + name
        while tag in tags:
            tag += '-'
        outs.append({'tag': tag, 'protocol': protocol})
        targets[name] = {'outboundTag': tag}
    items = [r for r in policy['items'] if r['on']]
    rules = fast_rules(items, policy['default'], targets)
    if rules is None:
        rules = ordered_rules(items, targets)
    rules.append({'type': 'field', 'inboundTag': ['app-entry'], 'network': 'tcp,udp', **targets[policy['default']]})
    routing['rules'] = rules + original
    for inbound in c['inbounds']:
        if inbound['tag'] == 'app-entry' and any(r['kind'] in ('domain', 'suffix') for r in items):
            inbound['sniffing'] = {'enabled': True, 'destOverride': ['http', 'tls', 'quic'], 'routeOnly': True}
