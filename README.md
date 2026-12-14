<div align="center">
  <img src="vezdehod-linux/vezdehod-next.svg" width="84" alt="Vezdehod Next logo">
  <h1>Vezdehod Next</h1>
  <p>A native GTK 4 client for sing-box and Xray on Linux.<br>Choose a route for each app or website in TUN mode,<br>or run a local SOCKS5 proxy without changing system routes.</p>

  [![Linux CI](https://github.com/blackmamba161/vezdehod-next/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/blackmamba161/vezdehod-next/actions/workflows/ci.yml)

  **0.3.18~next5 · Source preview** · **Linux amd64** · **Xray-core 26.11.9 / sing-box 1.12.25**

  [Install](#install) · [Build from source](#build-from-source) · [Русская инструкция](vezdehod-linux/README.md)
</div>

**Screenshots:** [Servers](docs/screenshots/servers.png) · [Rules](docs/screenshots/rules.png) · [Settings](docs/screenshots/settings.png) · [Ads and trackers](docs/screenshots/protection.png)

![Servers: a connected Helsinki profile, favorites and HTTPS latency results in the dark Snowboard theme](docs/screenshots/servers.png)

*Screenshots show the actual GTK interface with fictional profiles, simulated traffic and sample latency values. They are not benchmarks.*

## Choose how to connect

| | System VPN · TUN | Local SOCKS5 |
| --- | --- | --- |
| Best for | Desktop-wide routing with per-app exceptions | A browser, terminal or other proxy-aware app |
| Setup | Install the DEB and select **System VPN · TUN** | Point the app at `127.0.0.1:20808` and enable proxy DNS |
| Network changes | Creates `vhdnext0`, configures routes and link DNS | Leaves system routes and DNS alone |
| Speed display | Interface counters, including direct routes that enter TUN | Estimate from active local TCP connections; excludes UDP and may miss short transfers |

**Vezdehod Next is a client, not a VPN service.** Bring a trusted HTTPS subscription containing Xray JSON profiles or VLESS/Trojan links, either plain text or Base64. Clash YAML is not supported.

## Install

The screenshots show the previous GTK interface. To try the current preview, [build from source](#build-from-source). A recent successful [Linux CI run on main](https://github.com/blackmamba161/vezdehod-next/actions/workflows/ci.yml?query=branch%3Amain) can provide an artifact for that revision; GitHub requires sign-in.

Tested on **Ubuntu 26.04 amd64**, GNOME on Wayland. The package requires GTK 4.16 or later. For system VPN mode, use a local desktop session with NetworkManager, systemd-resolved and polkit.

### Public release · 0.3.8

This older release does not include mixed app rules or the ad filter. [See all published releases](https://github.com/blackmamba161/vezdehod-next/releases).

1. Download the [DEB package](https://github.com/blackmamba161/vezdehod-next/releases/download/v0.3.8/vezdehod-next_0.3.8_amd64.deb) and its [SHA-256 checksum](https://github.com/blackmamba161/vezdehod-next/releases/download/v0.3.8/vezdehod-next_0.3.8_amd64.deb.sha256) into the same directory. No GitHub account is required.
2. If upgrading, choose **Quit** in the tray first. Closing the window normally just hides it.
3. Open a terminal in the download directory and run these commands from your regular desktop account:

   ```sh
   sha256sum -c vezdehod-next_0.3.8_amd64.deb.sha256 && \
     sudo apt install ./vezdehod-next_0.3.8_amd64.deb
   ```

4. Launch **Vezdehod Next** from the app menu or run `vezdehod-next` **without sudo**. Add your subscription URL, choose a server and press the power button. On 0.3.17, use **Servers → Add subscription**.

The app starts in English unless a language has already been saved. Use the language code next to the sun or moon to switch between English, Russian, Spanish, German and Simplified Chinese.

## Working with servers

- **Name and share subscriptions.** Next reads the provider's `Profile-Title` when available. The pencil changes the local name without changing the URL. The copy button places the full subscription URL on your clipboard. Treat it as a secret.
- **Exit IP and country flag.** When enabled in the sidebar, Next automatically queries `ipwho.is` through the VPN profile on connect and server change, falling back to `api64.ipify.org` for IP only. The optional connection journal keeps the last 128 routing decisions in memory, separate from the shareable diagnostic report.

- **Test before switching.** Click a latency cell for one server or **Test ping** for the subscription. The number is an HTTPS request time, not an ICMP round trip. Results expire after 15 minutes; hover over a dash to see the last measurement.
- **Browse while connected.** Opening another subscription does not change the active server. You can refresh or remove an inactive subscription without disconnecting. The active subscription cannot be removed.
- **Switch with a fallback.** Selecting another server runs a preliminary check. If it fails, the current session stays up. If the new core fails to start after the switch, the client tries to restore the previous server. Existing TCP connections can still break.
- **Keep favorites handy.** Star servers, switch from the tray, or remember a server for the current Wi-Fi network. The Wi-Fi preference selects a server at startup; it does not connect automatically.

## Routing

![Rules: Chrome uses a mixed route with five site conditions, while Brave and Telegram use the VPN](docs/screenshots/rules.png)

Turn on **Use rules** and choose a **Fallback route**. Rules run from top to bottom. The first enabled match wins. Drag a row by its number to change the order.

To send only selected sites through the VPN in Chrome, as in the screenshot:

1. Open **Rules → Add rule**. Choose **Application**, enter `chrome`, select **Mixed** and save.
2. Expand Chrome and select **＋ Condition**. Choose **Domain and subdomains**, enter `github.com` and select **Via VPN**.
3. Set **Other app traffic** to **Direct**. Reconnect to apply the change.

Chrome now sends `github.com` and `api.github.com` through the VPN, while unrelated sites use the direct route. A whole-app rule for Brave can send all of its traffic through the VPN instead. Use **Any app** for a domain or subnet rule that should apply across applications. If nothing matches inside an **Any app** group, the search continues below it.

**Check route** previews the saved settings for a host and process, not a live connection. Process names are case-sensitive. Private DNS, cached addresses and hidden hostnames can prevent a match. See the [Russian guide](vezdehod-linux/README.md) for DNS and IP matching details.

The **Running apps…** picker shows icons for recognized processes, including Firefox, Thunderbird, VS Code and Discord. Start the app before opening the rule editor. Choosing a process fills in its executable name; click **Save** to create the rule. Icons never change the process name used for routing.

### Gemini and Google AI Studio in Chrome

Choose **Rules → Presets → Gemini / Google AI Studio · Chrome**, select a route and click **Add**. The preset adds up to 11 conditions to Chrome only: Gemini, AI Studio and the developer site include subdomains; the other eight entries are exact hosts. Existing entries keep their routes. If Chrome already has a whole-app rule, enable it and choose **Mixed** first. Reconnect after applying the preset.

## Ads and trackers

![Settings: the expanded local filter library in the light Downhill MTB theme, with a search for DoubleClick](docs/screenshots/protection.png)

In **Settings → Ads and trackers**, turn on protection and reconnect the system VPN. The filter is off by default. Once enabled, it checks recognized destination names **before** routing rules, even for direct routes inside TUN. It does not filter standalone SOCKS5 or traffic outside TUN.

- **Configure** lets you toggle ad networks, analytics and trackers, video ads, and optional telemetry. The bundled library contains 949 entries. The counter shows enabled entries, not blocked requests.
- **Exclude** turns off a matching library entry without forcing traffic onto a direct route. Find it under **Exceptions** and choose **Restore** to undo the change. Reconnect after editing.
- Filtering works on domains, not page contents. It does not decrypt HTTPS or reliably remove ads served from the same host as a video.

## Appearance and desktop integration

![Settings: Snowboard and Downhill MTB previews, connection options, desktop controls and network settings](docs/screenshots/settings.png)

Choose **Snowboard** or **Downhill MTB** under **Settings → Appearance**. Both have light and dark variants. The snowboard carries the download readout; the bike hub doubles as a speed gauge. Changing the theme or language does not restart Xray.

The tray provides connection controls, subscriptions, favorites and an optional TUN speed readout. Tray availability depends on the desktop's AppIndicator support.

## TUN protection and diagnostics

Network options are split across **Connection**, **DNS** and **Protection**. Reconnect after changing them. **Servers** can assign a backup and periodically test the primary while on the backup.

- **Strict TUN mode** is opt-in. Within the tunnel, it replaces direct routes, including the fallback for an unidentified process, with the VPN route. Block rules stay in force. It also works when the user rule list is disabled. A profile with an ambiguous outgoing route such as a balancer is rejected instead of guessing.
- **DNS over VPN** sends queries to the configured tunnel resolvers via the VPN, even when other traffic uses split routing. Strict mode already routes this traffic through the VPN. This does not control browser DoH, other interfaces, or bootstrap DNS used to locate the VPN endpoint.
- **Connection checks** verify OS routes, link DNS, live resolver responses and a private transport HTTPS probe. The default interval is 30 seconds and the default failure threshold is three. Recovery first retries the active server, then the configured backup. Exits of either core are watched separately. Manual checks also report a system DNS lookup.

The desktop process keeps the TUN descriptor open during core recovery and retries with a delay of 5–60 seconds. Existing connections can break. Disconnect manually to release TUN.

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

The build writes the package in the repository root. Quit the previous client from the tray, then install from the repository root or the extracted CI artifact directory:

```sh
sudo apt install './vezdehod-next_0.3.18~next5_amd64.deb'
```

The build verifies both binaries, the sing-box source archive and routing data against pinned SHA-256 values. It does not rebuild the cores. See the [Xray build script](vezdehod-linux/core/rebuild.sh) and the [sing-box build script](vezdehod-linux/core/nextbox/build.sh). The reference toolchain is Go 1.27.5. [The opt-in network namespace test](vezdehod-linux/test_tun_namespace.py) uses a synthetic provider and does not change host routes or talk to the host DNS daemon.

### Continuous integration

[Linux CI](.github/workflows/ci.yml) runs on pushes, pull requests and manual dispatch. It builds the package in an Ubuntu 26.04 container, exercises GTK under Xvfb and runs a real Xray integration test against loopback HTTP servers. It checks the package metadata and contents before uploading the DEB and checksum for 14 days. The job does not install the package, create a system tunnel or require VPN secrets.

### Source map

| Area | Files |
| --- | --- |
| Desktop UI, settings and translations | [app.py](vezdehod-linux/app.py) · [views.py](vezdehod-linux/views.py) · [i18n.py](vezdehod-linux/i18n.py) |
| Profiles, routing and Xray lifecycle | [profiles.py](vezdehod-linux/profiles.py) · [routes.py](vezdehod-linux/routes.py) · [engine.py](vezdehod-linux/engine.py) |
| Offline ad and tracker library | [filters.txt](vezdehod-linux/assets/filters.txt) |
| Tray, charts and visual themes | [tray.py](vezdehod-linux/tray.py) · [chart.py](vezdehod-linux/chart.py) · [style.css](vezdehod-linux/style.css) |
| Linux integration and packaging | [tun-helper](vezdehod-linux/tun-helper) · [packaging](vezdehod-linux/packaging) · [build.sh](vezdehod-linux/build.sh) |

## Licensing

[Vezdehod Next: GPLv3](vezdehod-linux/LICENSE) · [Xray-core: MPL 2.0](vezdehod-linux/Xray-core.txt) · [Flag artwork: MIT](vezdehod-linux/Flags-MIT.txt)
