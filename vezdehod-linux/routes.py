import copy
import ipaddress
import json
import os
import re
import subprocess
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
FILTERS = {'ads': 'Рекламные сети', 'analytics': 'Метрики и трекеры', 'video': 'Видеореклама',
           'telemetry': 'Телеметрия', 'custom': 'Пользовательские списки', 'malware': 'Опасные домены'}
# Only stock IPv4 link resolvers used by tun-helper, not LAN or arbitrary upstreams.
LINK_RESOLVERS = ('1.1.1.1', '9.9.9.9', '1.0.0.1', '149.112.112.112',
                  '8.8.8.8', '8.8.4.4', '94.140.14.14', '94.140.15.15')
DNS_PAIRS = (LINK_RESOLVERS[:2], ('1.1.1.1', '1.0.0.1'), ('9.9.9.9', '149.112.112.112'),
             LINK_RESOLVERS[4:6], LINK_RESOLVERS[6:])
CODEX_SERVICE = 'ChatGPT / Codex'
CODEX_EDITOR = CODEX_SERVICE + ' · VS Code'
CODEX_DOMAINS = ('chatgpt.com', 'openai.com')
GEMINI_PRESET = 'Gemini · Минимальный'
GEMINI_EXTENDED = 'Gemini · Расширенный'
GOOGLE_PRESET = 'Google · Основные сервисы'
GEMINI_DOMAINS = {
    'suffix': ('gemini.google.com', 'aistudio.google.com', 'ai.google.dev'),
    'domain': ('gemini.gstatic.com', 'www.gstatic.com', 'fonts.gstatic.com', 'lh3.googleusercontent.com',
               'ogads-pa.clients6.google.com', 'waa-pa.clients6.google.com', 'play.google.com',
               'generativelanguage.googleapis.com'),
}
BROWSER_PRESETS = {
    GEMINI_PRESET: GEMINI_DOMAINS,
    GEMINI_EXTENDED: {
        'suffix': (*GEMINI_DOMAINS['suffix'], 'accounts.google.com', 'clients6.google.com'),
        'domain': (*(host for host in GEMINI_DOMAINS['domain'] if not host.endswith('.clients6.google.com')),
                   'www.google.com', 'myaccount.google.com', 'apis.google.com', 'accounts.gstatic.com',
                   'ssl.gstatic.com', 'fonts.googleapis.com', 'oauth2.googleapis.com',
                   'identitytoolkit.googleapis.com', 'people.googleapis.com', 'aiplatform.googleapis.com',
                   'clients1.google.com', 'clients2.google.com', 'clients3.google.com', 'clients4.google.com',
                   'clients5.google.com', 'bard.google.com', 'www.recaptcha.net'),
    },
    GOOGLE_PRESET: {
        'suffix': ('google.com', 'google.ru', 'googleapis.com', 'gstatic.com', 'googleusercontent.com',
                   'google.dev', 'google.ai', 'gmail.com', 'googlemail.com', 'google.co.uk', 'google.de',
                   'google.fr', 'deepmind.com', 'deepmind.google', 'gvt1.com',
                   'gvt2.com', 'gvt3.com', '1e100.net', 'recaptcha.net'),
    },
    'YouTube': {
        'suffix': ('youtube.com', 'youtu.be', 'youtube-nocookie.com', 'googlevideo.com', 'ytimg.com',
                   'ggpht.com', 'youtubei.googleapis.com', 'youtube.googleapis.com', 'youtubeeducation.com',
                   'youtubekids.com', 'yt.be'),
        'domain': ('yt3.googleusercontent.com', 'youtubeembeddedplayer.googleapis.com'),
    },
}
PRESETS = {
    CODEX_SERVICE: ('codex', 'chatgpt.com openai.com oaistatic.com oaiusercontent.com oaistatsig.com'),
    'Claude': ('claude', 'claude.ai claude.com anthropic.com claudeusercontent.com'),
    'Telegram': ('Telegram telegram-desktop', 'telegram.org t.me telegram.me tdesktop.com telegra.ph telegram-cdn.org'),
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
    return add_app_domains(policy, target, 'chrome', GEMINI_DOMAINS)


def add_editor_codex(policy, target):
    return add_app_domains(policy, target, 'code', {'suffix': CODEX_DOMAINS})


def add_app_domains(policy, target, process, domains):
    items = policy['items']
    group = next((r for r in items if r['kind'] == 'process' and any(
        Path(value).name == process for value in (r['value'], *r.get('aliases', [])))), None)
    if group is None:
        group = item('process', process, 'mixed')
        group['default'] = policy['default']
        items.append(group)
    elif group['target'] != 'mixed' or not group['on']:
        raise ValueError(tr('Включи правило VS Code и выбери «Смешанный».') if process == 'code' else
                         tr('Включи правило Chrome и выбери «Смешанный».'))
    conditions = group['items']
    known = {(r['kind'], r['value']) for _, r in leaves(conditions, disabled=True)}
    additions = [item(kind, host, target) for kind, hosts in domains.items() for host in hosts
                 if (kind, host) not in known]
    conditions.extend(additions)
    return group, len(additions)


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


def parent_domain(host):
    if host.count('.') < 2:
        return None
    import ctypes
    try:
        lib = ctypes.CDLL('libpsl.so.5')
    except OSError:
        return None
    lib.psl_builtin.restype = ctypes.c_void_p
    lib.psl_is_public_suffix.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    parent = host.partition('.')[2]
    if not lib.psl_is_public_suffix(lib.psl_builtin(), parent.encode()):
        return parent


def leaves(children, disabled=False):
    # Paths refer to the original ordered list, including disabled rows.
    for i, child in enumerate(children):
        if not disabled and not child['on']:
            continue
        if child['kind'] != 'group':
            yield (i,), child
            continue
        for j, sub in enumerate(child['items']):
            if disabled or sub['on']:
                yield (i, j), dict(sub, target=child['target'], server=child.get('server'))


def named_group(name, target, server=None, icon='folder-symbolic'):
    name = name.strip()
    if not name or len(name) > 60 or not name.isprintable() or target not in TARGETS:
        raise ValueError(tr('Укажи название группы'))
    group = dict(kind='group', value=name, target=target, on=True, items=[], icon=icon)
    if target == 'vpn' and server:
        group['server'] = server
    return group


def process_matches(rule, process):
    return rule['kind'] == 'process' and any(
        name == process if '/' in name else name.removesuffix('.exe') == Path(process).name
        for name in (rule['value'], *rule.get('aliases', [])))


def lookup(items, host, process, address=''):
    host = host.strip()
    addr = ipaddress.ip_address(address) if address else None
    if host:
        try:
            addr = ipaddress.ip_address(host)
            host = ''
        except ValueError:
            host = domain(host)
    for i, rule in enumerate(items):
        if not rule['on']:
            continue
        if rule['kind'] == 'process':
            if not process_matches(rule, process):
                continue
            if rule['target'] != 'mixed':
                return (i,), rule
        nested = rule['kind'] in ('any', 'process')
        for path, leaf in leaves(rule['items']) if nested else [((), rule)]:
            k, v = leaf['kind'], leaf['value']
            if ((k == 'domain' and host == v) or
                    (k == 'suffix' and (host == v or host.endswith('.' + v))) or
                    (k == 'ip' and addr and addr in ipaddress.ip_network(v))):
                return (i, *path), leaf
        if rule['kind'] == 'process':
            return (i,), dict(target=rule['default'], server=rule.get('default_server'))
    return (), None


def preview(items, host, process):
    path, _ = lookup(items, host, process)
    return path[0] if path else None


def matched_target(rule, host, address=''):
    _, match = lookup([rule], host, rule.get('value', '').removesuffix('.exe'), address)
    return match['target'] if match else None


def mixed(rule):
    if rule['target'] != 'mixed':
        rule['default'] = rule['target']
        rule.pop('default_server', None)
        if rule.get('server'):
            rule['default_server'] = rule.pop('server')
        rule.update(target='mixed')
        rule.setdefault('items', [])


def preset_parent(items, process):
    if process is None:
        return len(items) - 1 if items and items[-1]['kind'] == 'any' else len(items)
    matches = [i for i, rule in enumerate(items) if process_matches(rule, process)]
    if not matches and process and '/' not in process:
        paths = [i for i, rule in enumerate(items) if rule['kind'] == 'process' and any(
            Path(value).name == process for value in (rule['value'], *rule.get('aliases', [])))]
        if paths:
            return paths[0] if len(paths) == 1 else None
    return next((i for i in matches if items[i]['on']), matches[0] if matches else len(items))


def preset_draft(policy, preset, process, target, server=None, name=None, group=None):
    """Append only uncovered conditions. Never change an existing condition or its priority."""
    if policy.get('strict') and target == 'direct':
        raise ValueError(tr('Строгий режим не разрешает прямой маршрут.'))
    items = policy['items'].copy()
    index = preset_parent(items, process)
    if index is None:
        raise ValueError(tr('Несколько путей. Выбери конкретное приложение.'))
    if index == len(items):
        items.append(any_application() if process is None else item('process', process, policy['default']))
    else:
        items[index] = copy.deepcopy(items[index])
    parent = items[index]
    if not parent['on']:
        raise ValueError(tr('Включи правило или выбери другое.'))
    if parent['target'] != 'mixed' and parent.get('items'):
        raise ValueError(tr('Сначала верни смешанный режим: у приложения есть сохранённые условия.'))
    mixed(parent)
    children = parent['items']
    pos = len(children) if group is None else group
    if group is None:
        dest = named_group(tr(preset) if name is None else name, target, server,
                           'vz-globe-symbolic' if preset == GOOGLE_PRESET else 'vz-layers-symbolic')
    else:
        dest = children[group]
        if dest['kind'] != 'group' or not dest['on'] or (dest['target'], dest.get('server')) != (target, server):
            raise ValueError(tr('Выбери группу с таким же маршрутом или создай новую.'))

    # Earlier global rules can take precedence. A mixed process already owns
    # its fallback, so later top-level rules do not affect that process.
    existing = []
    for i, rule in enumerate(items[:index + 1]):
        if i != index and (rule['kind'] != 'any' or not rule['on']):
            continue
        for path, leaf in leaves(rule['items'], disabled=True):
            if leaf['kind'] not in ('domain', 'suffix'):
                continue
            outer = rule['items'][path[0]]
            enabled = outer['on'] and leaf['on']
            title = '№' + str(i + 1)
            if len(path) == 2:
                title += ' · ' + outer['value']
            if enabled:
                route = 'vpn' if policy.get('strict') and leaf['target'] == 'direct' else leaf['target']
                title += ' · ' + tr(TARGETS[route])
            existing.append((leaf, enabled, title, i == index and path[0] > pos))

    rows = []
    for kind, values in BROWSER_PRESETS[preset].items():
        for host in values:
            add, note, pinned = True, '', None
            for leaf, enabled, title, later in existing:
                value = leaf['value']
                equal = (kind, host) == (leaf['kind'], value)
                if not enabled:
                    if equal:
                        add, note, pinned = False, tr('Выключено · {}', title), None
                        break
                    continue
                if equal or leaf['kind'] == 'suffix' and (host == value or host.endswith('.' + value)):
                    add, note, pinned = False, title, leaf.get('server')
                    break
                if kind == 'suffix' and (host == value or value.endswith('.' + host)):
                    if later:
                        add, note, pinned = False, tr('Перекроет {}', value) + ' · ' + title, leaf.get('server')
                        break
                    if not note:
                        note = tr('Сохранится исключение: {}', value) + ' · ' + title
                        pinned = leaf.get('server')
            rows.append(dict(kind=kind, value=host, add=add, note=note, server=pinned))
            if add:
                dest['items'].append(item(kind, host, target))
    if not any(row['add'] for row in rows):
        return policy['items'], index, None, rows
    if group is None:
        if any(c['kind'] == 'group' and c['value'].casefold() == dest['value'].casefold() for c in children):
            raise ValueError(tr('Группа уже есть. Выбери её или измени название.'))
        children.append(dest)
    return items, index, pos, rows


def plan(policy, row, kind, value, target, server=None, parent=None, group=None):
    """Return a draft and explicit priority changes. Never mutate the saved list."""
    if policy.get('strict') and target == 'direct':
        raise ValueError(tr('Строгий режим не разрешает прямой маршрут.'))
    items = copy.deepcopy(policy['items'])
    process = row.get('path') or row['process']
    if parent is None:
        parent = next((i for i, r in enumerate(items) if r['on'] and process_matches(r, process)), 'app')
    if parent == 'app':
        rule = item('process', row['process'], policy['default'])
        items.append(rule)
    elif parent == 'any':
        rule = any_application()
        items.append(rule)
    else:
        rule = items[parent]
    if not rule['on']:
        raise ValueError(tr('Включи правило или выбери другое.'))
    changes = []
    reorder = False
    if kind == 'process':
        if target == 'mixed':
            if 'items' in rule:
                rule.update(target='mixed')
                rule.pop('server', None)
            else:
                mixed(rule)
        else:
            rule.update(target=target)
            rule.pop('server', None)
            if server and target == 'vpn':
                rule['server'] = server
        if rule.get('items') and target != 'mixed':
            changes.append(tr('Условия сохранятся, но не будут действовать.'))
    else:
        if rule['target'] != 'mixed' and rule.get('items'):
            changes.append(tr('Ранее сохранённые условия снова начнут действовать.'))
        mixed(rule)
        children = rule['items']
        dest = item(kind, value, target)
        if target == 'vpn' and server:
            dest['server'] = server
        container = children
        if group is not None:
            if isinstance(group, dict):
                group = copy.deepcopy(group)
                if any(c['kind'] == 'group' and c['value'].casefold() == group['value'].casefold() for c in children):
                    raise ValueError(tr('Такое условие уже есть'))
                children.append(group)
            else:
                group = children[group]
            if not group['on'] or (group['target'], group.get('server')) != (target, dest.get('server')):
                raise ValueError(tr('Выбери группу с таким же маршрутом или создай новую.'))
            container = group['items']
        roots = [r for r in items if r['kind'] == 'any'] if rule['kind'] == 'any' else [rule]
        same = [(root['items'], path) for root in roots for path, c in leaves(root['items'], disabled=True)
                if (kind, dest['value']) == (c['kind'], c['value'])]
        if len(same) > 1:
            raise ValueError(tr('Несколько одинаковых условий. Проверь приоритет в правилах.'))
        if same:
            previous, path = same[0]
            source = previous if len(path) == 1 else previous[path[0]]['items']
            if source is container:
                source[path[-1]] = dest
                changes.append(tr('Изменится существующее условие.'))
            else:
                source.pop(path[-1])
                container.append(dest)
                changes.append(tr('Условие будет перенесено в выбранную группу.'))
        else:
            container.append(dest)
        # Check both SNI and address, including a wider network ahead of a domain.
        host = row.get('domain', '') if kind == 'ip' else row.get('domain') or value
        address = row.get('address', '') if kind != 'ip' else value
        path, _ = lookup([rule], host, process, address)
        outer = dest if group is None else group
        if len(path) > 1 and children[path[1]] is not outer:
            pos = next(i for i, c in enumerate(children) if c is outer)
            children.insert(path[1], children.pop(pos))
            reorder = True
            changes.append(tr('Поднять выше условия №{}', path[1] + 1))
        elif len(path) == 3 and container[path[2]] is not dest:
            pos = next(i for i, c in enumerate(container) if c is dest)
            container.insert(path[2], container.pop(pos))
            reorder = True
            changes.append(tr('Поднять выше условия №{}', path[2] + 1))
    path, _ = lookup(items, row.get('domain', ''), process, row.get('address', ''))
    if path and items[path[0]] is not rule:
        pos = next(i for i, r in enumerate(items) if r is rule)
        items.insert(path[0], items.pop(pos))
        reorder = True
        changes.append(tr('Поднять выше правила №{}', path[0] + 1))
    if reorder:
        changes.append(tr('Перестановка может изменить маршрут других адресов.'))
    return items, changes, reorder


def fast_rules(items, default, targets):
    # Xray matches domains before processes in a compound rule. An exception
    # that selects the default only affects domain rules below that exception.
    actions = {r['target'] for r in items} - {default}
    if len(actions) != 1 or any(r['kind'] == 'ip' or r['target'] == 'mixed' or r.get('aliases') for r in items):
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
            processes = [v, *r.get('aliases', [])]
            for sub in ordered_rules([s for _, s in leaves(r['items'])], targets):
                rules.append({**sub, 'process': processes})
            rules.append({'type': 'field', 'inboundTag': ['app-entry'], 'process': processes, **targets[r['default']]})
            continue
        field, value = {'domain': ('domain', 'full:' + v), 'suffix': ('domain', 'domain:' + v),
                        'ip': ('ip', v), 'process': ('process', v)}[k]
        route = targets[r['target']]
        values = [value, *r.get('aliases', [])] if field == 'process' else [value]
        if (rules and rules[-1].keys() == {'type', 'inboundTag', field, *route}
                and route.items() <= rules[-1].items()):
            rules[-1][field].extend(values)
        else:
            rules.append({'type': 'field', 'inboundTag': ['app-entry'], field: values, **route})
    return rules


@cache
def filter_library():
    entries = {}
    for line in (Path(__file__).parent / 'assets/filters.txt').read_text().splitlines():
        if line and not line.startswith('#'):
            category, matcher = line.split()
            kind, host = matcher.split(':')
            entries[host] = (category, kind)
    return entries


def import_filter(path):
    with Path(path).open('rb') as source:
        data = source.read(1024 * 1024 + 1)
    return parse_filter(data)


def fetch_filter(url):
    parts = urlsplit(url)
    if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.fragment:
        raise ValueError(tr('Нужен HTTPS-адрес списка без логина и пароля.'))
    try:
        response = subprocess.run(['/usr/bin/curl', '-q', '-fsS', '--proto', '=https', '--max-time', '15',
                                   '--noproxy', '*', '--max-filesize', '1048576', '--write-out', '\n%{http_code}',
                                   '--', url], capture_output=True, timeout=17, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(tr('Не удалось обновить список доменов.')) from exc
    if response.returncode == 63:
        raise ValueError(tr('Список должен занимать не больше 1 МБ.'))
    data, _, status = response.stdout.rpartition(b'\n')
    if response.returncode or status != b'200':
        raise ValueError(tr('Не удалось обновить список доменов.'))
    return parse_filter(data)


def parse_filter(data):
    if len(data) > 1024 * 1024:
        raise ValueError(tr('Список должен занимать не больше 1 МБ.'))
    hosts = set()
    for line in data.decode('utf-8-sig').splitlines():
        parts = line.partition('#')[0].split()
        if parts and parts[0] in ('0.0.0.0', '127.0.0.1', '::', '::1'):
            parts.pop(0)
        for value in parts:
            try:
                ipaddress.ip_address(value)
            except ValueError:
                if '.' not in value or any(c in value for c in '/:@?='):
                    continue
                try:
                    hosts.add(domain(value))
                except ValueError:
                    continue
                if len(hosts) > 5000:
                    raise ValueError(tr('В одном списке допускается до 5000 доменов.'))
    if not hosts:
        raise ValueError(tr('В файле нет доменов для блокировки.'))
    return sorted(hosts)


def configured_filters(settings):
    entries = dict(filter_library())
    malware = set(settings.get('malware_sources', []))
    for name, hosts in settings.get('sources', {}).items():
        for host in hosts:
            entries.setdefault(host, ('malware' if name in malware else 'custom', 'domain'))
    return entries


def filter_enabled(settings, category):
    return settings.get(category, category != 'telemetry')


def active_filters(settings):
    if not settings.get('enabled'):
        return
    skip = set(settings.get('except', []))
    for host, (category, kind) in configured_filters(settings).items():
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
    if policy.get('enabled') or (tun and (policy.get('strict') or policy.get('vpn_dns'))):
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


def vpn_target(c, protected_dns=False):
    original = c.get('routing', {}).get('rules', [])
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
    if protected_dns:
        selected = next((o for o in outs if o.get('tag') == vpn.get('outboundTag')), None)
        if ('outboundTag' not in vpn or not selected or selected['protocol'] not in profiles.PROTOCOLS):
            raise profiles.Problem(tr('Защита требует профиль с однозначным VPN-выходом.'))
    return vpn


def apply_policy(c, policy, tun):
    strict = tun and policy.get('strict', False)
    protected_dns = tun and (strict or policy.get('vpn_dns', False))
    enabled = policy.get('enabled', False)
    default = policy['default'] if enabled else 'vpn'
    routing = c.setdefault('routing', {})
    original = routing.setdefault('rules', [])
    vpn = vpn_target(c, protected_dns)
    outs = c['outbounds']
    tags = {o.get('tag') for o in outs}
    targets = {'vpn': vpn}
    for name, protocol in [('direct', 'freedom'), ('block', 'blackhole')]:
        tag = 'next-' + name
        while tag in tags:
            tag += '-'
        outs.append({'tag': tag, 'protocol': protocol})
        targets[name] = {'outboundTag': tag}
    if strict:
        # Never fall back to a physical connection on a process lookup miss.
        # Keep the existing order and block rules, without editing user data.
        targets['direct'] = vpn
    items = [r for group in (policy['items'] if enabled else []) if group['on']
             for _, r in (leaves(group['items']) if group['kind'] == 'any' else [((), group)])]
    domains = any(r['kind'] in ('domain', 'suffix') or
                  (r['target'] == 'mixed' and any(sub['on'] and sub['kind'] in ('domain', 'suffix')
                                                 for _, sub in leaves(r['items']))) for r in items)
    rules = []
    if strict or enabled:
        rules = fast_rules(items, default, targets)
        if rules is None:
            rules = ordered_rules(items, targets)
    if tun:
        rules.append({'type': 'field', 'inboundTag': ['app-probe'], 'network': 'tcp,udp', **vpn})
    if strict or enabled:
        rules.append({'type': 'field', 'inboundTag': ['app-entry'], 'network': 'tcp,udp', **targets[default]})
    routing['rules'] = rules + original
    for inbound in c['inbounds']:
        if inbound['tag'] == 'app-entry' and domains:
            protocols = ['http', 'tls', 'quic']
            inbound['sniffing'] = {'enabled': True, 'destOverride': protocols, 'routeOnly': True}
