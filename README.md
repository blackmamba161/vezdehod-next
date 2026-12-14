<div align="center">
  <img src="vezdehod-linux/vezdehod-next.svg" width="84" alt="Vezdehod Next logo">
  <h1>Vezdehod Next</h1>
  <p>A native GTK 4 client for sing-box and Xray on Linux.<br>Choose a route for each app or website in TUN mode,<br>or run a local SOCKS5 proxy without changing system routes.</p>

  [![Linux CI](https://github.com/blackmamba161/vezdehod-next/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/blackmamba161/vezdehod-next/actions/workflows/ci.yml)

  **0.3.18~next8 · Source preview** · **Linux amd64** · **Xray-core 26.11.9 / sing-box 1.12.25**

  [Install](#install) · [Build from source](#build-from-source) · [Русская инструкция](vezdehod-linux/README.md)
</div>

![Servers in Vezdehod Next: Helsinki selected, VPN exit flag, traffic graph and HTTPS latency](docs/screenshots/servers.png)

[Servers](docs/screenshots/servers.png) · [Rules](docs/screenshots/rules.png) · [Settings gallery](#settings) · [Troubleshooting](#check-a-live-route)

*Journal screenshots show GTK 4 in next8; other screens show next5. Profiles, IP addresses, timings, traffic and journal entries are examples, not measurements of a public VPN service.*

## Choose how to connect

| | System VPN · TUN | Local SOCKS5 |
| --- | --- | --- |
| Best for | Desktop-wide routing with per-app exceptions | A browser, terminal or other proxy-aware app |
| Setup | Install the DEB and select **VPN · TUN** | Point the app at `127.0.0.1:20808` and enable proxy DNS |
| Network changes | Creates `vhdnext0`, configures routes and link DNS | Leaves system routes and DNS alone |
| Speed display | Interface counters, including direct routes that enter TUN | Estimate from active local TCP connections; excludes UDP and may miss short transfers |

**Vezdehod Next is a client, not a VPN service.** Bring a trusted HTTPS subscription containing Xray JSON profiles or VLESS/Trojan links, either plain text or Base64. Clash YAML is not supported.

## Install

Use **Ubuntu 26.04 amd64** with GTK 4.16 or later. System VPN mode also needs a local desktop session, NetworkManager, systemd-resolved, polkit and `/dev/net/tun`. Run the app as your regular user.

1. [Build the current source](#build-from-source), or download **vezdehod-next-linux-amd64** from a successful [Linux CI run on main](https://github.com/blackmamba161/vezdehod-next/actions/workflows/ci.yml?query=branch%3Amain). Check the revision. GitHub requires sign-in for CI artifacts.
2. If upgrading, choose **Quit** in the tray. Closing the window normally just hides it. Quitting disconnects the VPN; the installed update takes effect on the next launch.
3. Extract the CI archive and verify its checksum with `sha256sum -c 'vezdehod-next_0.3.18~next8_amd64.deb.sha256'`. Skip this step for a local build. From the directory containing the DEB, install it with:

   ```sh
   sudo apt install './vezdehod-next_0.3.18~next8_amd64.deb'
   ```

4. Open **Vezdehod Next** from the desktop menu or run `vezdehod-next`. Choose **Servers → Add subscription**, paste a trusted HTTPS link and select a server.
5. In **Settings → Connection**, select **VPN · TUN** or **SOCKS5**, then **Apply**. Disconnect any conflicting TUN client first. Press the power button to connect.

[Published releases](https://github.com/blackmamba161/vezdehod-next/releases) are separate from CI builds. The older [0.3.8 release](https://github.com/blackmamba161/vezdehod-next/releases/tag/v0.3.8) does not include mixed app rules, filter controls or the current settings UI.

## Settings

Select a screenshot to open it at full size. Use the search field in Settings to jump to a control.

| Tab | What to use it for |
| --- | --- |
| [Connection](docs/screenshots/settings.png) | Choose mode, routing, fallback, TUN stack, MTU, UDP, startup and wake behavior. **Reset** discards unsaved edits on this tab. **Apply** saves them. |
| [DNS](docs/screenshots/dns.png) | Set VPN and direct resolver pairs, choose a protocol and test each active resolver. |
| [Protection](docs/screenshots/security.png) | Configure leak protection, IPv6, health checks and recovery thresholds. |
| [Servers](docs/screenshots/server-settings.png) | Assign a backup, remember a server for Wi-Fi and schedule subscription updates. |
| [Filters](docs/screenshots/protection.png) | Search the domain library, add lists and manage exceptions. |
| [Diagnostics](docs/screenshots/diagnostics.png) | Check routes and HTTPS, measure download speed and open the Journal. |
| [View & language](docs/screenshots/appearance.png) | Change the illustration, theme, language, tray, sidebar and notifications. |

Reconnect after changing network settings or rules. Changing the theme or language does not interrupt the connection.

## Working with servers

- **Name and share subscriptions.** Next reads the provider's `Profile-Title` when available. The pencil changes the local name without changing the URL. The copy button places the full subscription URL on your clipboard. Treat it as a secret.
- **Exit IP and country flag.** When enabled in the sidebar, Next automatically queries `ipwho.is` through the VPN profile on connect and server change, falling back to `api64.ipify.org` for IP only. This identifies the exit used for that request, not the route of every website.
- **Test before switching.** Click a latency cell for one server or **Test ping** for the subscription. The number is an HTTPS request time, not an ICMP round trip. Results expire after 15 minutes; hover over a dash to see the last measurement.
- **Browse while connected.** Opening another subscription does not change the active server. You can refresh or remove an inactive subscription without disconnecting. The active subscription cannot be removed.
- **Switch with a fallback.** Selecting another server runs a preliminary check. If it fails, the current session stays up. If the new core fails to start after the switch, the client tries to restore the previous server. Existing TCP connections can still break.
- **Keep favorites handy.** Star servers, switch from the tray, or remember a server for the current Wi-Fi network. **Remember** associates the selected server with the active NetworkManager Wi-Fi profile. **Forget** removes the association. Selection happens at startup; connecting on startup is a separate setting.

## Routing

![Rules: Chrome uses a mixed route with three site conditions, while Brave and Telegram use the VPN](docs/screenshots/rules.png)

Turn on **Use rules** and choose a **Fallback route**. Rules run from top to bottom. The first enabled match wins. Drag a row by its number to change the order.

To send only selected sites through the VPN in Chrome, as in the screenshot:

1. Open **Rules → Add rule**. Choose **Application**, enter `chrome`, select **Mixed** and save.
2. Expand Chrome and select **＋ Condition**. Choose **Domain and subdomains**, enter `github.com` and select **Via VPN**.
3. Set **Other app traffic** to **Direct**. Reconnect to apply the change.

Chrome now sends `github.com` and `api.github.com` through the VPN, while unrelated sites use the direct route. A whole-app rule for Brave can send all of its traffic through the VPN instead. Use **Any app** for a domain or subnet rule that should apply across applications. If nothing matches inside an **Any app** group, the search continues below it.

**Check route** previews the saved settings for a host and process, not a live connection. Process names are case-sensitive. Private DNS, cached addresses and hidden hostnames can prevent a match. See the [Russian guide](vezdehod-linux/README.md) for DNS and IP matching details.

Use **From running and installed apps…** to select a process, or enter its executable name or absolute path. Separate aliases with semicolons. Searching for a domain in Rules expands its parent and shows matching conditions.

A **Via VPN** rule can select a dedicated server in TUN mode. Up to four separate rule servers can run in one session. If the assigned profile is missing or its transport stops, matching traffic is not silently retried through the default server or direct route. Standalone SOCKS5 does not support dedicated rule servers.

### Gemini and Google AI Studio in Chrome

Choose **Rules → Presets → Gemini / Google AI Studio · Chrome**, select a route and click **Add**. The preset adds up to 11 conditions to Chrome only: Gemini, AI Studio and the developer site include subdomains; the other eight entries are exact hosts. Existing entries keep their routes. If Chrome already has a whole-app rule, enable it and choose **Mixed** first. Reconnect after applying the preset.

## Ads and trackers

In **Settings → Filters**, switch on **Ads and trackers**, then reconnect TUN. Recognized domains are checked before user rules, including direct routes inside TUN. This does not filter standalone SOCKS5, traffic outside the tunnel, or ads embedded in the same stream as a video.

- Search the library and choose **Exclude** to disable a matching entry without forcing a direct route. To reverse it, open **Exceptions → Restore**.
- Import a local UTF-8 hosts file or domain list, or add an HTTPS source. Re-import a file with the same name or refresh the remote source to update it. Limits: eight lists, 1 MiB and 5,000 domains per list. The malicious-domain category uses sources you mark as threat lists, not a built-in threat feed.
- The optional blocked-domain log holds up to 64 entries in memory. Turning it off clears them. It is separate from the connection journal.

## Appearance and desktop integration

![View and language: light Downhill MTB theme, desktop integration, sidebar and notifications](docs/screenshots/appearance.png)

The language picker switches the window and tray between English, Russian, Spanish, German and Simplified Chinese. English is the default. Snowboard and Downhill MTB each have light and dark variants. The tray requires AppIndicator support from the desktop.

## TUN protection and diagnostics

Network options are split across **Connection**, **DNS** and **Protection**. Reconnect after changing them. **Servers** can assign a backup and periodically test the primary while on the backup.

- **Strict TUN mode** is opt-in. Within the tunnel, it replaces direct routes, including the fallback for an unidentified process, with the VPN route. Block rules stay in force. It also works when the user rule list is disabled. A profile with an ambiguous outgoing route such as a balancer is rejected instead of guessing.
- **DNS over VPN** sends queries to the configured tunnel resolvers via the VPN, even when other traffic uses split routing. Strict mode already routes this traffic through the VPN. This does not control browser DoH, other interfaces, or bootstrap DNS used to locate the VPN endpoint.
- **Connection checks** verify OS routes, link DNS, live resolver responses and a private transport HTTPS probe. The default interval is 30 seconds and the default failure threshold is three. Recovery first retries the active server, then the configured backup. Exits of either core are watched separately. Manual checks also report a system DNS lookup.

The desktop process keeps the TUN descriptor open during core recovery and retries with a delay of 5–60 seconds. Existing connections can break. Disconnect manually to release TUN.

### Split DNS

New installations use Google with Cloudflare as backup over DoH. Older DNS selections stay in manual mode. Direct and VPN resolvers use separate caches. A numeric bootstrap resolver looks up a custom resolver hostname on its own route, not the VPN provider hostname. Next does not use FakeIP. With IPv6 set to Auto and no native IPv6 route, intercepted DNS omits AAAA records and IPv6 hints in HTTPS answers.

### Check a live route

![Journal with VPN and direct traffic in the same Chrome process](docs/screenshots/journal.png)

1. Connect in TUN mode. Open **Journal → Live** to see which processes are transferring data. **Stable order** keeps existing rows in place and appends new processes. Finished transfers remain visible unless **Active** is checked. For a live ranking, sort by speed, download, upload, volume or open connections. Filter by process or PID, route and TCP/UDP. Expand a row to compare both routes for the same process. No destination logging is needed.
2. For a specific site, enable **Log destinations** (off by default), then open a **new connection**. Expand a process on **Live** to see the available domain, IP and port, time, protocol, state, route, speeds and volumes. Select an address to copy it. Use **Process connections** for the full searchable list. Old connections cannot be recovered retroactively. The route and rule number, when known, describe a routing decision, not a successful HTTP response.
3. Compare it with **Rules → Check route**. A browser can reuse an existing connection, use its own encrypted DNS or hide a hostname. Next can use a matching DNS address and advertised ECH public name as a hint for VPN or block decisions, but cannot always identify a site on a shared address. A VPN flag in the sidebar alone does not establish a specific site's route.
4. **Events** shows client status and recovery checks. **Pause** freezes the view, not traffic or logging. **Clear journal** removes events and connection history, not byte totals. **Settings → Diagnostics → Journal retention** lets you expire entries after 5, 15, 30 or 60 minutes from their creation, even when paused. The default is until exit. Turning off destination logging erases the history. Only the last 128 decisions are held in memory; destinations are excluded from **Copy report without IPs or links**.

**Block process** closes existing and denies new TCP/UDP flows attributed to that process instance inside TUN. It does not kill the program. All services sharing its PID are affected, including editor extensions. To undo, select the blocked filter on **Live**, expand the row and click **Unblock**. Clearing history does not remove a block. A new process instance or TUN router starts unblocked. Unidentified flows, traffic outside TUN and system DNS on behalf of applications are not covered. Use **Rules** for persistent policy.

**Codex and VS Code.** A process rule for `codex` does not match requests made by the editor itself. For the latter, use **Rules → Presets → ChatGPT / Codex · VS Code → VPN** and reconnect. This adds `chatgpt.com` and `openai.com` (including subdomains) to a mixed VS Code rule, preserving existing conditions. The first matching rule still wins. The Journal labels traffic handled by these rules **ChatGPT / Codex**, with VS Code and its PID underneath. This identifies the service rule, not a particular extension or conversation. The service label is available without destination logging. If the hostname is hidden and no protected rule matches, the editor's fallback applies.

[See example connections](docs/screenshots/connections.png). Speeds and totals measure TCP/UDP payload handled by the TUN router, not all device traffic. They exclude intercepted DNS, rejected data and protocol overhead, so they can differ from sidebar counters. Totals reset when the router restarts. Process discovery can fail; unidentified traffic is grouped separately. Per-process monitoring is unavailable in SOCKS5 mode.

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

The DEB is written to the repository root. Follow [Install](#install) from step 2.

The build verifies both binaries, the sing-box source archive and routing data against pinned SHA-256 values. It does not rebuild the cores. See the [Xray build script](vezdehod-linux/core/rebuild.sh) and the [sing-box build script](vezdehod-linux/core/nextbox/build.sh). The reference toolchain is Go 1.27.5.

For the [optional network integration test](vezdehod-linux/test_tun_namespace.py), run `/usr/bin/python3 -B test_tun_namespace.py` from `vezdehod-linux/` with user and network namespaces enabled, `/dev/net/tun`, iproute2, util-linux and Perl. It uses a synthetic provider to exercise mixed routing, DNS failover, recovery and journal privacy without reconfiguring the host network.

### Continuous integration

[Linux CI](.github/workflows/ci.yml) runs on pushes, pull requests and manual dispatch. It builds the package in an Ubuntu 26.04 container, exercises GTK under Xvfb and runs a real Xray integration test against loopback HTTP servers. It checks the package metadata and contents before uploading the DEB and checksum for 14 days. The job does not install the package, create a system tunnel or require VPN secrets.

### Source map

| Area | Files |
| --- | --- |
| Desktop UI, settings and translations | [app.py](vezdehod-linux/app.py) · [views.py](vezdehod-linux/views.py) · [i18n.py](vezdehod-linux/i18n.py) |
| Profiles, routing and Xray lifecycle | [profiles.py](vezdehod-linux/profiles.py) · [routes.py](vezdehod-linux/routes.py) · [engine.py](vezdehod-linux/engine.py) |
| TUN, DNS and process routing | [tunnel.py](vezdehod-linux/tunnel.py) · [sing-box sources and patches](vezdehod-linux/core/nextbox/) |
| Offline ad and tracker library | [filters.txt](vezdehod-linux/assets/filters.txt) |
| Tray, charts and visual themes | [tray.py](vezdehod-linux/tray.py) · [chart.py](vezdehod-linux/chart.py) · [style.css](vezdehod-linux/style.css) |
| Linux integration and packaging | [tun-helper](vezdehod-linux/tun-helper) · [packaging](vezdehod-linux/packaging) · [build.sh](vezdehod-linux/build.sh) |

## Licensing

[Vezdehod Next: GPLv3](vezdehod-linux/LICENSE) · [Xray-core: MPL 2.0](vezdehod-linux/Xray-core.txt) · [sing-box: GPLv3 or later](vezdehod-linux/core/nextbox/LICENSE) · [Flag artwork: MIT](vezdehod-linux/Flags-MIT.txt)
