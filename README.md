<div align="center">
  <img src="vezdehod-linux/vezdehod-next.svg" width="84" alt="Vezdehod Next logo">
  <h1>Vezdehod Next</h1>
  <p>GTK 4 VPN and SOCKS5 client for Linux, powered by sing-box and Xray.<br>See which apps use the VPN, which connect directly, and how much data they transfer.<br>Change a route from the connection journal without restarting TUN.</p>

  [![Linux CI](https://github.com/blackmamba161/vezdehod-next/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/blackmamba161/vezdehod-next/actions/workflows/ci.yml)

  **0.3.18~next16** · **Linux amd64** · **Xray-core 26.11.9 / sing-box 1.12.25**

  **[Download next16 DEB for Ubuntu 26.04 (amd64)](https://github.com/blackmamba161/vezdehod-next/releases/download/v0.3.18-next16/vezdehod-next_0.3.18-next16_amd64.deb)** · [SHA-256](https://github.com/blackmamba161/vezdehod-next/releases/download/v0.3.18-next16/vezdehod-next_0.3.18-next16_amd64.deb.sha256) · [Releases](https://github.com/blackmamba161/vezdehod-next/releases)

  [Install](#install) · [Build from source](#build-from-source) · [Русская инструкция](vezdehod-linux/README.md)
</div>

![Servers in Vezdehod Next: Helsinki selected, VPN exit flag, traffic graph and HTTPS latency](docs/screenshots/servers.png)

[Change a route](#change-a-route-from-the-journal) · [Check a site’s route](#check-a-live-route) · [Find Codex traffic](#codex-in-vs-code) · [Block a process](#temporary-process-blocks) · [Settings gallery](#settings)

*Screenshots use a demo subscription, sample addresses and simulated traffic. Bring your own VPN subscription.*

**next16:** [Four browser presets](#browser-presets) let you preview overlaps, choose a group and assign a VPN server without replacing existing rules.

**next15 fixes a DNS loop when connecting to a VPN server by hostname.** If the server probe worked but the HTTPS check timed out after starting TUN, upgrade and restart the client from the tray. No DNS cache flush, direct website rules or changes to DNS over VPN are required.

## Change a route from the journal

The journal edits the same ordered list you see in [Rules](#routing). Start with **TUN → Use rules** enabled. In **Journal**, turn on **Log destinations** and open a new connection. Find the site under **Live** or **Connections**.

| 1. Open **⋮** beside the site | 2. Choose the scope, group and server |
| --- | --- |
| [![Address menu for github.com with VPN, direct and dedicated server actions](docs/screenshots/address-menu.png)](docs/screenshots/address-menu.png) | [![Move GitHub and its subdomains into Work, routed through Paris](docs/screenshots/route-editor.png)](docs/screenshots/route-editor.png) |

**Example:** Chrome currently sends `github.com` through the main VPN. Choose **Choose VPN server… → Domain and subdomains → Work** to move the existing condition to the group pinned to Paris. Check **Before → After**, then select **Save and apply**. Use **New group…** to create a group, or **Ungrouped** for an individual condition.

- **Scope:** match one host, a domain including its subdomains, an eligible parent domain, one IP or the entire app. An IP can serve several sites. A site exception to a whole-app route keeps the old route for other traffic.
- **Priority:** the first match wins. If another entry would take precedence, review the proposed move before confirming **Change priority**. Moving a group or app can affect its other destinations too.
- **Live update:** the TUN router updates its rules and DNS together. Only connections whose route changes are closed; the app must open them again. **Undo** is available for 10 seconds. A journal row records the original decision. Click its rule number to locate the condition if the rule is still unchanged.

Changing a route does not remove a filter or override strict mode. Reconnect after enabling rule mode or changing global network settings. Standalone SOCKS5 requires a reconnect for rule edits.

<details>
<summary>Earlier updates: next9–next12</summary>

### New in next12

- Expand a process for five complete rows without a nested scrollbar. Choose **Show more** for additional rows. Connections search covers all retained entries, not just the visible rows.
- Ping jobs have their own queue. Only active probes animate. Results appear as they arrive, and the list sorts at completion or cancellation. DNS cache clearing during server changes no longer queues behind resolver diagnostics.

### New in next11

- [Manual filters](#temporary-process-blocks) for an app, a PID, a domain or an IP. Manage and undo blocks in the journal and settings, even after clearing history.

### What changed in next10 and next9

- **Compact sidebar graph.** The graph redraws at the available size instead of stretching when the window is maximized. The timer, speeds and totals stay together under the exit IP.
- **A fresh measurement without reconnecting.** Use **Journal → Clear journal** to remove inactive rows and history and start counting from zero. Open connections keep working, process blocks stay in effect and the sidebar still shows the whole session.
- **One Actions menu per process.** Open all connections for the selected PID or temporarily block it. App and service icons distinguish the program from the destination, and the route column names the matching rule.

</details>

## Choose how to connect

| | System VPN · TUN | Local SOCKS5 |
| --- | --- | --- |
| Best for | Desktop-wide routing with per-app exceptions | A browser, terminal or other proxy-aware app |
| Setup | Install the DEB and select **VPN · TUN** | Point the app at `127.0.0.1:20808` and enable proxy DNS |
| Network changes | Creates `vhdnext0`, configures routes and link DNS | Leaves system routes and DNS alone |
| Traffic journal | Per-process TCP/UDP usage, optional destinations and temporary blocks | Client events only; no per-process breakdown |
| Speed display | Interface counters, including direct routes that enter TUN | Estimate from active local TCP connections; excludes UDP and may miss short transfers |

**Vezdehod Next is a client, not a VPN service.** Bring a trusted HTTPS subscription containing Xray JSON profiles or VLESS/Trojan links, either plain text or Base64. Clash YAML is not supported.

## Install

Use **Ubuntu 26.04 amd64** with GTK 4.16 or later. System VPN mode also needs a local desktop session, NetworkManager, systemd-resolved, polkit and `/dev/net/tun`. Run the app as your regular user.

1. Download the published [next16 DEB](https://github.com/blackmamba161/vezdehod-next/releases/download/v0.3.18-next16/vezdehod-next_0.3.18-next16_amd64.deb) and [SHA-256 file](https://github.com/blackmamba161/vezdehod-next/releases/download/v0.3.18-next16/vezdehod-next_0.3.18-next16_amd64.deb.sha256) from [GitHub Releases](https://github.com/blackmamba161/vezdehod-next/releases/tag/v0.3.18-next16) into the same folder. No GitHub sign-in is needed. The source archives are not installers.
2. In that folder, run the following command. Installation starts only if the checksum matches.

   ```sh
   sha256sum -c vezdehod-next_0.3.18-next16_amd64.deb.sha256 && sudo apt install ./vezdehod-next_0.3.18-next16_amd64.deb
   ```

3. **Upgrading?** When you can briefly disconnect, choose **Quit** from the tray and relaunch the client. Closing the window normally just hides it. An already running instance keeps the old code until restarted.
4. Open **Vezdehod Next** from the desktop menu or run `vezdehod-next`. Choose **Servers → Add subscription**, paste a trusted HTTPS link and select a server.
5. In **Settings → Connection**, select **VPN · TUN** or **SOCKS5**, then **Apply**. Disconnect any conflicting TUN client first. Press the power button to connect.

For development builds, see [Build from source](#build-from-source) or [Linux CI](https://github.com/blackmamba161/vezdehod-next/actions/workflows/ci.yml). CI artifacts are temporary and require GitHub sign-in.

## Settings

Select a screenshot to open it at full size. Use the search field in Settings to jump to a control.

| Tab | What to use it for |
| --- | --- |
| [Connection](docs/screenshots/settings.png) | Choose mode, routing, fallback, TUN stack, MTU, UDP, startup and wake behavior. **Reset** discards unsaved edits on this tab. **Apply** saves them. |
| [DNS](docs/screenshots/dns.png) | Set VPN and direct resolver pairs, choose a protocol and test each active resolver. |
| [Protection](docs/screenshots/security.png) | Configure leak protection, IPv6, health checks and recovery thresholds. |
| [Servers](docs/screenshots/server-settings.png) | Assign a backup, remember a server for Wi-Fi and schedule subscription updates. |
| [Filters](docs/screenshots/protection.png) | Search the domain library, add lists and manage exceptions. |
| [Diagnostics](docs/screenshots/diagnostics.png) | Check routes and HTTPS, measure download speed and choose how long to keep journal entries. |
| [View & language](docs/screenshots/appearance.png) | Change the illustration, theme, language, tray, sidebar and notifications. |

Reconnect after changing network settings. Changing the theme or language does not interrupt the connection.

## Working with servers

- **Name and share subscriptions.** Next reads the provider's `Profile-Title` when available. The pencil changes the local name without changing the URL. The copy button places the full subscription URL on your clipboard. Treat it as a secret.
- **Exit IP and country flag.** When enabled in the sidebar, Next automatically queries `ipwho.is` through the VPN profile on connect and server change, falling back to `api64.ipify.org` for IP only. This identifies the exit used for that request, not the route of every website.
- **Test before switching.** Click a latency cell for one server or **Test ping** for the subscription. The number is an HTTPS request time, not an ICMP round trip. Results expire after 15 minutes; hover over a dash to see the last measurement.
- **Browse while connected.** Opening another subscription does not change the active server. You can refresh or remove an inactive subscription without disconnecting. The active subscription cannot be removed.
- **Switch with a fallback.** Selecting another server runs a preliminary check. If it fails, the current session stays up. If the new core fails to start after the switch, the client tries to restore the previous server. Existing TCP connections can still break.
- **Keep favorites handy.** Star servers, switch from the tray, or remember a server for the current Wi-Fi network. **Remember** associates the selected server with the active NetworkManager Wi-Fi profile. **Forget** removes the association. Selection happens at startup; connecting on startup is a separate setting.

## Routing

![Mixed Chrome rule with Development, Work and Local services groups](docs/screenshots/rules.png)

Turn on **Use rules** and choose a **Fallback route**. Rules run from top to bottom. The first enabled match wins. Drag a row by its number to change the order.

To send only selected sites through the VPN in Chrome, as in the screenshot:

1. Open **Rules → Add rule**. Choose **Application**, enter `chrome`, select **Mixed** and save.
2. Expand Chrome, choose **＋ Group**, name it **Development** and select **Via VPN**. Inside that group, add `github.com` and `gitlab.com` with **＋ Condition → Domain and subdomains**.
3. Set **Other app traffic** to **Direct**.

A group shares one route and optional server. Use its menu to rename or delete it, its switch to disable it, and its number to drag it into position. Choose **Move…** on a condition to transfer it to another group. Existing ungrouped conditions keep their order.

Chrome now sends `github.com` and `api.github.com` through the VPN, while unrelated sites use the direct route. A whole-app rule for Brave can send all of its traffic through the VPN instead. Use **Any app** for a domain or subnet rule that should apply across applications. If nothing matches inside an **Any app** group, the search continues below it.

**Check route** previews the saved settings for a host and process, not a live connection. Process names are case-sensitive. Private DNS, cached addresses and hidden hostnames can prevent a match. See the [Russian guide](vezdehod-linux/README.md) for DNS and IP matching details.

Use **From running and installed apps…** to select a process, or enter its executable name or absolute path. Separate aliases with semicolons. Searching for a domain in Rules expands its parent and shows matching conditions.

A **Via VPN** rule can select a dedicated server in TUN mode. Up to four separate rule servers can run in one session. If the assigned profile is missing or its transport stops, matching traffic is not silently retried through the default server or direct route. Standalone SOCKS5 does not support dedicated rule servers.

### Browser presets

Open **Rules → Presets**. Select a browser, a saved executable or **Other app…** for a name or absolute path. **Any app** adds global conditions after higher-priority rules. Presets are opt-in. Nothing is added on upgrade.

| Preset | Conditions | Scope |
| --- | ---: | --- |
| Gemini · Minimal | 11 | Gemini and AI Studio, without a broad Google sign-in or Search rule. |
| Gemini · Extended | 28 | Adds sign-in, client services and APIs. Shared hosts can also affect Search. |
| Google · Core services | 19 | Search, Gmail, Drive, Maps and shared APIs. Not a complete list of all Google properties. |
| YouTube | 13 | Video, music, embeds, images and YouTube APIs. |

Create a named group and select VPN, direct or block. In TUN mode you can also choose a dedicated VPN server. An existing group keeps its own route and server. A whole-app rule becomes mixed, retaining its original route for other sites. If the app has inactive conditions, restore Mixed mode explicitly first.

![Extended Gemini for Chrome: one direct rule skipped and an existing Paris sign-in exception preserved](docs/screenshots/presets.png)

**Read the preview:** `+` adds a condition, `−` skips it. A leading `*.` includes the domain itself and its subdomains. Here `www.google.com` stays direct and the exact `accounts.google.com` keeps its Paris server. Review those exceptions if you want the same exit for sign-in and Gemini. Earlier rules and filters still apply. The preset cannot guarantee service availability or account region.

## Ads and trackers

![Filter categories and session statistics](docs/screenshots/protection.png)

In **Settings → Filters**, switch on **Ads and trackers**, then reconnect TUN. Recognized domains are checked before user rules, including direct routes inside TUN. This does not filter standalone SOCKS5, traffic outside the tunnel, or ads embedded in the same stream as a video.

- Search the library and choose **Exclude** to disable a matching entry without forcing a direct route. To reverse it, open **Exceptions → Restore**.
- Import a local UTF-8 hosts file or domain list, or add an HTTPS source. Re-import a file with the same name or refresh the remote source to update it. Limits: eight lists, 1 MiB and 5,000 domains per list. The malicious-domain category uses sources you mark as threat lists, not a built-in threat feed.
- The optional blocked-domain log holds up to 64 entries in memory. Turning it off clears them. It is separate from the connection journal.

## Appearance and desktop integration

![View and language: light Downhill MTB theme, desktop integration, sidebar and notifications](docs/screenshots/appearance.png)

In TUN mode the sidebar plots up to 60 recent samples. The chart adapts from 38 to 120 logical pixels in height, with a consistent stroke width. Hide it in **Settings → View & language → Speed graph** without hiding the numeric totals.

The language picker switches the window and tray between English, Russian, Spanish, German and Simplified Chinese. English is the default. Snowboard and Downhill MTB each have light and dark variants. The tray requires AppIndicator support from the desktop.

## TUN protection and diagnostics

Network options are split across **Connection**, **DNS** and **Protection**. Reconnect after changing them. **Servers** can assign a backup and periodically test the primary while on the backup.

- **Strict TUN mode** is opt-in. Within the tunnel, it replaces direct routes, including the fallback for an unidentified process, with the VPN route. Block rules stay in force. It also works when the user rule list is disabled. A profile with an ambiguous outgoing route such as a balancer is rejected instead of guessing.
- **DNS over VPN** sends queries to the configured tunnel resolvers via the VPN, even when other traffic uses split routing. Strict mode already routes this traffic through the VPN. This does not control browser DoH, other interfaces, or bootstrap DNS used to locate the VPN endpoint.
- **VPN endpoint lookup.** TUN uses the direct DNS pair for A/AAAA queries matching the exact endpoint names of the active profile, dedicated rule servers and temporary probes, including in strict mode. The direct resolver may see these names. This does not add direct traffic routes or automatically include subdomains, TLS server names or the entire subscription. DNS filters still apply.
- **Connection checks** verify OS routes, link DNS, live resolver responses and a private transport HTTPS probe. The default interval is 30 seconds and the default failure threshold is three. Recovery first retries the active server, then the configured backup. Exits of either core are watched separately. Manual checks also report a system DNS lookup.

The desktop process keeps the TUN descriptor open during core recovery and retries with a delay of 5–60 seconds. Existing connections can break. Disconnect manually to release TUN.

### Split DNS

New installations use Google with Cloudflare as backup over DoH. Older DNS selections stay in manual mode. Direct and VPN resolvers use separate caches. A numeric bootstrap resolver looks up a custom resolver hostname on its own route, not the VPN provider hostname. Next does not use FakeIP. With IPv6 set to Auto and no native IPv6 route, intercepted DNS omits AAAA records and IPv6 hints in HTTPS answers.

## Check a live route

In **Journal → Live**, look up an app or PID. **Stable order** keeps rows in place and appends new processes. Use **Active** to hide idle processes or sort by speed, volume or number of open connections. You can compare VPN and direct traffic without recording any addresses.

![Chrome using VPN and direct routes at the same time, with group names and a separate ChatGPT / Codex row](docs/screenshots/journal.png)

**Read the example:** Chrome sends `github.com` through the VPN via **Development**, connects directly to `disk.yandex.ru` via **Local services** and uses the Paris server for `notion.so` via **Work**. The sidebar’s **Exit IP** belongs to the VPN check. It does not describe every connection on the machine.

1. Turn on **Log destinations** (off by default), then open a **new connection**. Existing connections are not added retroactively.
2. Expand a process to see the available hostname, IP and port, TCP/UDP, time, state, selected route, rule number when available, speeds and byte totals. Select an address to copy it. Use **Actions → All process connections** to search the recorded history. App and service icons come from bundled assets and local desktop icons, not remote favicon requests.
3. Compare the result with **Rules → Check route**. Rules preview saved policy; the journal reports what the router selected. Neither proves the website responded successfully.

A browser may reuse a connection, hide a hostname or use its own DNS. A matching DNS address and ECH public name can help identify a protected route, but a shared IP alone cannot identify a site. Next does not decrypt HTTPS or display URL paths.

| [Connections](docs/screenshots/connections.png) | [Events](docs/screenshots/events.png) |
| --- | --- |
| [![Destination IP, port, process and matching rule](docs/screenshots/connections.png)](docs/screenshots/connections.png) | [![Connection checks and recovery events](docs/screenshots/events.png)](docs/screenshots/events.png) |
| Search by domain, IP, PID or process. Filter by route or protocol. | Review connection changes, health checks and DNS fallback. |

### Codex in VS Code

A rule for the `codex` executable does not cover traffic opened by the editor. Add **Rules → Presets → ChatGPT / Codex · VS Code → Via VPN**. It adds `chatgpt.com` and `openai.com` with their subdomains to a mixed VS Code rule, preserving existing conditions. The first matching rule wins. Unmatched sites use the editor’s fallback route.

Look for **ChatGPT / Codex** with **VS Code** and a PID underneath. This identifies the service rule, not a particular extension or conversation. Its counters are separate from other traffic under the same PID. A standalone Codex process appears as **Codex**.

### Temporary process blocks

![Actions for the Chrome process: connection history, routing, filters and a PID block](docs/screenshots/process-menu.png)

**Actions** applies to the actual executable. Changing the whole VS Code route also affects extensions sharing the editor. To change only a service, use the destination menu instead.

In **Journal → Live**, expand a process. Choose **Actions → Block process · PID** for that instance until it exits or the VPN disconnects, or **Add app to filters…** to match every process using that executable name, including future launches.

To block a destination, enable **Log destinations** and use **⋮ → Add to filters…** beside a destination in Live or Connections. Choose an exact hostname, a domain including its subdomains, or one IP. An identified process is preselected. Use **All apps** for a global block. An IP rule affects all ports and other sites sharing the address within the chosen scope.

- Manual blocks close matching TUN connections immediately. **Undo** is available for ten seconds. Apps must reconnect closed sockets.
- Search and remove entries from **Settings → Filters → My blocks**, **Journal → My blocks** or the matching address menu. Unblocking restores normal routing without overriding other blocks.
- Filters for 15 minutes, 1 hour, 24 hours or until removed are saved in local settings, independently of destination logging. Session-only and PID filters stay in memory. Timers start on addition.
- Journal rows show why a connection was rejected. Library exceptions require reconnecting; a routing-rule decision links to the matching rule. The ad filter switch does not disable manual blocks.

> [!WARNING]
> Blocking a process affects every service sharing that PID, including editor extensions. Matching depends on available hostnames and process identification. This does not cover traffic outside TUN, DNS handled by a separate system resolver or standalone SOCKS5.

| [My blocks](docs/screenshots/blocked.png) | [Journal retention](docs/screenshots/diagnostics.png) |
| --- | --- |
| [![Manual app, domain and IP filters with removal controls](docs/screenshots/blocked.png)](docs/screenshots/blocked.png) | [![Diagnostics with a 15-minute retention period](docs/screenshots/diagnostics.png)](docs/screenshots/diagnostics.png) |

### Journal privacy and counters

- **Pause** freezes the display, not recording or traffic. **Clear journal** deletes addresses, events and idle process rows, and resets the journal byte totals. Live connections keep passing data. Blocks and sidebar interface counters are preserved. Turning off destination logging removes the connection history.
- **Settings → Diagnostics → Journal retention**: choose 5, 15, 30 or 60 minutes from entry creation, or **Until exit** (default). Expiration continues when paused or on another tab. The last 128 decisions and 128 events are held in memory only. Recorded addresses are excluded from the copied diagnostic report.
- Rates and totals measure TCP/UDP payload handled by the TUN router. They exclude intercepted DNS, rejected data and protocol overhead. They can differ from sidebar interface counters. Journal totals also reset when the router restarts. Unidentified flows appear separately.

**Check IP** refreshes the exit address. **Measure download** fetches 4 MiB from Cloudflare through the active profile only when requested.

## Network and privacy boundaries

> [!IMPORTANT]
> **Extra kernel protection is per user, not system-wide.** It does not cover every local route, socket explicitly bound to another interface, earlier OS policy rule or other UID. It does not guarantee that browser DoH and system resolver traffic elsewhere are captured. If a crash leaves rules in place after TUN disappears, use **Settings → Protection → Release leftover protection**.

- Xray, sing-box and GTK run as your desktop user. The installed polkit helper configures only the application's TUN and its routes. Do not run the GUI as root.
- Strict mode requests IPv6 capture even before an IPv6 uplink appears if the IPv6 stack is present. In ordinary mode IPv6 routing requires a suitable uplink at connection time. Reconnect after changing networks or IP families. Newly available IPv6 may otherwise bypass the tunnel.
- SOCKS5 listens on loopback without authentication. Other local processes can use it. The default port is configurable.
- Settings and subscriptions are stored in `$XDG_CONFIG_HOME/vezdehod-next/` (normally `~/.config/vezdehod-next/`). Files are user-only (`0600`), **not encrypted**. Never share subscription URLs, profiles or screenshots containing credentials.
- Import only trusted providers. Profiles can supply DNS, routing and balancing behavior. Latency checks make outbound HTTPS requests. The CI suite does not use a provider subscription.

## Build from source

From the repository root on Ubuntu 26.04 amd64:

```sh
sudo apt install python3 python3-gi python3-cairo python3-requests gir1.2-gtk-4.0 \
  curl dbus-daemon xvfb xauth zstd
cd vezdehod-linux
dbus-run-session -- xvfb-run -a /usr/bin/python3 -B -m unittest -v
sh build.sh
```

The local build writes the DEB to the repository root, using the Debian version string in the filename. From that directory, run `sudo apt install './vezdehod-next_0.3.18~next16_amd64.deb'`, then follow [Install](#install) from step 3. The release checksum applies only to the published binary.

The build verifies both binaries, the sing-box source archive and routing data against pinned SHA-256 values. It does not rebuild the cores. See the [Xray build script](vezdehod-linux/core/rebuild.sh) and the [sing-box build script](vezdehod-linux/core/nextbox/build.sh). The reference toolchain is Go 1.27.5.

For the [optional network integration test](vezdehod-linux/test_tun_namespace.py), run `/usr/bin/python3 -B test_tun_namespace.py` from `vezdehod-linux/` with user and network namespaces enabled, `/dev/net/tun`, iproute2, nftables, util-linux and Perl. It uses a synthetic provider to exercise mixed routing, PID-specific TCP/UDP blocking and unblocking, live counter resets, journal expiration, DNS failover and recovery without reconfiguring the host network.

### Continuous integration

[Linux CI](.github/workflows/ci.yml) runs on pushes, pull requests and manual dispatch. It builds the package in an Ubuntu 26.04 container, exercises GTK under Xvfb and runs a real Xray integration test against loopback HTTP servers. It checks the package metadata and contents before uploading the DEB and checksum for 14 days. The job does not install the package, create a system tunnel or require VPN secrets.

### Source map

| Area | Files |
| --- | --- |
| Desktop UI, settings and translations | [app.py](vezdehod-linux/app.py) · [views.py](vezdehod-linux/views.py) · [i18n.py](vezdehod-linux/i18n.py) |
| Journal, traffic accounting and process blocks | [manual.py](vezdehod-linux/manual.py) · [journal.py](vezdehod-linux/journal.py) · [traffic.go](vezdehod-linux/core/nextbox/nextlog/traffic.go) · [test_journal.py](vezdehod-linux/test_journal.py) |
| Profiles, routing and Xray lifecycle | [profiles.py](vezdehod-linux/profiles.py) · [routes.py](vezdehod-linux/routes.py) · [engine.py](vezdehod-linux/engine.py) |
| TUN, DNS and process routing | [tunnel.py](vezdehod-linux/tunnel.py) · [sing-box sources and patches](vezdehod-linux/core/nextbox/) |
| Offline ad and tracker library | [filters.txt](vezdehod-linux/assets/filters.txt) |
| Tray, charts and visual themes | [tray.py](vezdehod-linux/tray.py) · [chart.py](vezdehod-linux/chart.py) · [style.css](vezdehod-linux/style.css) |
| Linux integration and packaging | [tun-helper](vezdehod-linux/tun-helper) · [packaging](vezdehod-linux/packaging) · [build.sh](vezdehod-linux/build.sh) |

## Licensing

[Vezdehod Next: GPLv3](vezdehod-linux/LICENSE) · [Xray-core: MPL 2.0](vezdehod-linux/Xray-core.txt) · [sing-box: GPLv3 or later](vezdehod-linux/core/nextbox/LICENSE) · [Flag artwork: MIT](vezdehod-linux/Flags-MIT.txt) · [Simple Icons artwork: CC0](https://simpleicons.org/)
