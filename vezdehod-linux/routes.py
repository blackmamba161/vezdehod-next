import ipaddress
import json
import os
import re
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit

import profiles
from i18n import tr

KINDS = {'process': 'Приложение', 'suffix': 'Домен и поддомены', 'domain': 'Точный домен', 'ip': 'IP или сеть'}
DESTINATIONS = ('suffix', 'domain', 'ip')
ANY_APP = 'Любое приложение'
TARGETS = {'vpn': 'Через VPN', 'direct': 'Напрямую', 'block': 'Блокировать'}
MIXED = 'Смешанный'
FILTERS = {'ads': 'Рекламные сети', 'analytics': 'Метрики и трекеры',
           'video': 'Видеореклама', 'telemetry': 'Телеметрия'}
# Only stock IPv4 link resolvers used by tun-helper, not LAN or arbitrary upstreams.
LINK_RESOLVERS = ('1.1.1.1', '9.9.9.9', '1.0.0.1', '149.112.112.112',
                  '8.8.8.8', '8.8.4.4', '94.140.14.14', '94.140.15.15')
GEMINI_PRESET = 'Gemini / Google AI Studio · Chrome'
GEMINI_DOMAINS = {
    'suffix': ('gemini.google.com', 'aistudio.google.com', 'ai.google.dev'),
    'domain': ('gemini.gstatic.com', 'www.gstatic.com', 'fonts.gstatic.com', 'lh3.googleusercontent.com',
               'ogads-pa.clients6.google.com', 'waa-pa.clients6.google.com', 'play.google.com',
               'generativelanguage.googleapis.com'),
}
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
    if kind not in KINDS or (target not in TARGETS and (kind, target) != ('process', 'mixed')) or not value or len(value) > 512:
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
    rule = dict(kind=kind, value=value, target=target, on=bool(on))
    if target == 'mixed':
        rule.update(default='direct', items=[])
    return rule


def add_gemini(policy, target):
    items = policy['items']
    chrome = next((r for r in items if r['kind'] == 'process' and Path(r['value']).name == 'chrome'), None)
    if chrome is None:
        chrome = item('process', 'chrome', 'mixed')
        chrome['default'] = policy['default']
        items.append(chrome)
    elif chrome['target'] != 'mixed' or not chrome['on']:
        raise ValueError(tr('Включи правило Chrome и выбери «Смешанный».'))
    conditions = chrome['items']
    known = {(r['kind'], r['value']) for r in conditions}
    additions = [item(kind, host, target) for kind, hosts in GEMINI_DOMAINS.items() for host in hosts
                 if (kind, host) not in known]
    conditions.extend(additions)
    return chrome, len(additions)


def any_application(items=None, on=True):
    return {'kind': 'any', 'target': 'mixed', 'items': [] if items is None else items, 'on': on}


def group_destinations(items):
    """Group contiguous legacy destination rules without reordering them."""
    grouped, run = [], []
    for rule in items:
        if rule['kind'] in DESTINATIONS:
            run.append(rule)
            continue
        if run:
            grouped.append(any_application(run))
            run = []
        grouped.append(rule)
    if run:
        grouped.append(any_application(run))
    return grouped


def migrate_chrome_sites(prefs):
    if 'chrome_sites' not in prefs:
        return False
    sites = prefs.pop('chrome_sites')
    if sites:
        items = prefs['policy']['items']
        parent = next((r for r in items if r['kind'] == 'process' and Path(r['value']).name in
                       ('chrome', 'google-chrome', 'google-chrome-stable')), None)
        rule = item('process', parent['value'] if parent else 'chrome', 'mixed')
        if parent and parent['target'] == 'mixed':
            rule = parent
        elif parent:
            items[items.index(parent)] = rule
        else:
            items.insert(0, rule)
        for site in sites:
            if not any((r['kind'], r['value']) == (site['kind'], site['value']) for r in rule['items']):
                rule['items'].append(item(site['kind'], site['value'], 'vpn'))
    return True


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
        if r['kind'] == 'any':
            if preview(r['items'], host, process) is not None:
                return i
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


def matched_target(rule, host):
    if rule['target'] != 'mixed':
        return rule['target']
    i = preview(rule['items'], host, '')
    return rule['items'][i]['target'] if i is not None else rule.get('default')


def fast_rules(items, default, targets):
    # Xray matches domains before processes in a compound rule. An exception
    # that selects the default only affects domain rules below that exception.
    actions = {r['target'] for r in items} - {default}
    if len(actions) != 1 or any(r['kind'] == 'ip' or r['target'] == 'mixed' for r in items):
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
        if r['target'] == 'mixed':
            for sub in ordered_rules([s for s in r['items'] if s['on']], targets):
                rules.append({**sub, 'process': [v]})
            rules.append({'type': 'field', 'inboundTag': ['app-entry'], 'process': [v], **targets[r['default']]})
            continue
        field, value = {'domain': ('domain', 'full:' + v), 'suffix': ('domain', 'domain:' + v),
                        'ip': ('ip', v), 'process': ('process', v)}[k]
        route = targets[r['target']]
        if (rules and rules[-1].keys() == {'type', 'inboundTag', field, *route}
                and route.items() <= rules[-1].items()):
            rules[-1][field].append(value)
        else:
            rules.append({'type': 'field', 'inboundTag': ['app-entry'], field: [value], **route})
    return rules


def mixed_dns(c, domains, direct, block, items):
    dns = c.get('dns', {})
    # Script-based and strict provider DNS cannot accept an injected name server safely.
    if dns.get('script') or dns.get('disableFallback') or dns.get('disableFallbackIfMatch') or c.get('fakedns'):
        return []
    resolvers = [ip for ip in LINK_RESOLVERS
                 if (match := preview(items, ip, '/usr/lib/systemd/systemd-resolved')) is None
                 or matched_target(items[match], ip) == 'direct']
    if not resolvers:
        return []
    c['dns'] = dns
    dns['servers'] = [{'address': 'fakedns', 'domains': domains, 'skipFallback': True},
                      *(dns.get('servers') or [resolvers[0]])]
    c['fakedns'] = [{'ipPool': '198.18.0.0/16', 'poolSize': 512}]
    outs = c['outbounds']
    tag = 'next-domain-dns'
    while any(o.get('tag') == tag for o in outs):
        tag += '-'
    outs.append({'protocol': 'dns', 'tag': tag, 'settings': {'rules': [
        {'domain': domains, 'qType': '1', 'action': 'hijack'},
        # Don't return real addresses or HTTPS/SVCB address hints for mapped names.
        {'domain': domains, 'qType': '28,64,65', 'action': 'return'},
        {'action': 'direct'},
    ]}})
    # For recovered domains that should go direct, resolve with Xray instead of
    # asking the system resolver for the same synthetic address again.
    next(o for o in outs if o.get('tag') == direct['outboundTag'])['streamSettings'] = {
        'sockopt': {'domainStrategy': 'ForceIP'},
    }
    return [
        {'type': 'field', 'inboundTag': ['app-entry'], 'ip': resolvers, 'port': '53', 'outboundTag': tag},
        {'type': 'field', 'inboundTag': ['app-entry'], 'ip': ['198.18.0.0/16'], **block},
    ]


@cache
def filter_library():
    entries = {}
    for line in (Path(__file__).parent / 'assets/filters.txt').read_text().splitlines():
        if line and not line.startswith('#'):
            category, matcher = line.split()
            kind, host = matcher.split(':')
            entries[host] = (category, kind)
    return entries


def filter_enabled(settings, category):
    return settings.get(category, category != 'telemetry')


def active_filters(settings):
    if not settings.get('enabled'):
        return
    skip = set(settings.get('except', []))
    for host, (category, kind) in filter_library().items():
        if host not in skip and filter_enabled(settings, category):
            yield host, category, kind


def blocked_by(settings, host):
    if not settings.get('enabled') or not host.strip():
        return None
    try:
        ipaddress.ip_address(host.strip())
        return None
    except ValueError:
        host = domain(host)
    for value, category, kind in active_filters(settings):
        if host == value or (kind == 'domain' and host.endswith('.' + value)):
            return category


def apply(c, policy, tun=False):
    if not policy:
        return
    if policy.get('enabled'):
        apply_policy(c, policy, tun)
    if not tun:
        return
    blocked = [kind + ':' + host for host, _, kind in active_filters(policy.get('protection', {}))]
    if not blocked:
        return
    # Exempt entries stay on their normal path, never on a forced direct route.
    tag = 'next-filter'
    while any(o.get('tag') == tag for o in c['outbounds']):
        tag += '-'
    c['outbounds'].append({'protocol': 'blackhole', 'tag': tag})
    rules = c.setdefault('routing', {}).setdefault('rules', [])
    rules.insert(0, {'type': 'field', 'inboundTag': ['app-entry'], 'domain': blocked, 'outboundTag': tag})
    for inbound in c['inbounds']:
        if inbound['tag'] == 'app-entry':
            inbound.setdefault('sniffing', {'enabled': True, 'destOverride': ['http', 'tls', 'quic'],
                                             'routeOnly': True})


def apply_policy(c, policy, tun):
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
    items = [r for group in policy['items'] if group['on']
             for r in (group['items'] if group['kind'] == 'any' else (group,)) if r['on']]
    nested = [s for r in items if r['target'] == 'mixed' for s in r['items'] if s['on']]
    domains = list(dict.fromkeys(('full:' if r['kind'] == 'domain' else 'domain:') + r['value']
                                for r in nested if r['kind'] in ('domain', 'suffix')))
    dns_rules = []
    # A synthetic destination would obscure the real address from IP conditions.
    if tun and domains and policy['default'] == 'direct' and not any(r['kind'] == 'ip' for r in items + nested):
        dns_rules = mixed_dns(c, domains, targets['direct'], targets['block'], items)
    rules = fast_rules(items, policy['default'], targets)
    if rules is None:
        rules = ordered_rules(items, targets)
    rules.append({'type': 'field', 'inboundTag': ['app-entry'], 'network': 'tcp,udp', **targets[policy['default']]})
    routing['rules'] = dns_rules + rules + original
    for inbound in c['inbounds']:
        if inbound['tag'] == 'app-entry' and (domains or any(r['kind'] in ('domain', 'suffix') for r in items)):
            protocols = ['http', 'tls', 'quic']
            if dns_rules:
                protocols.append('fakedns')
            inbound['sniffing'] = {'enabled': True, 'destOverride': protocols, 'routeOnly': True}
