<div align="center">
  <img src="vezdehod-linux/vezdehod-next.svg" width="84" alt="Vezdehod Next logo">
  <h1>Vezdehod Next</h1>
  <p>A native Linux desktop client for Xray. Route the whole system through a tunnel<br>or give individual apps a local SOCKS5 proxy.</p>

  [![Linux CI](https://github.com/blackmamba161/vezdehod-next/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/blackmamba161/vezdehod-next/actions/workflows/ci.yml)

  **GTK 4** · **Linux amd64** · **Xray-core 26.11.9** · **GPLv3**

  **[Download v0.3.8 · Linux amd64 (.deb)](https://github.com/blackmamba161/vezdehod-next/releases/download/v0.3.8/vezdehod-next_0.3.8_amd64.deb)** · [All releases](https://github.com/blackmamba161/vezdehod-next/releases)

  [Install](#install) · [Routing](#routing) · [Build from source](#build-from-source) · [Русская инструкция](vezdehod-linux/README.md)
</div>

![Servers in the dark Snowboard theme, with download speed on the board, favorites and latency measurements](docs/screenshots/servers.png)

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

Tested on **Ubuntu 26.04 amd64**, GNOME on Wayland. The package requires GTK 4.16 or later. For system VPN mode, use a local desktop session with NetworkManager, systemd-resolved and polkit.

1. Download the [DEB package](https://github.com/blackmamba161/vezdehod-next/releases/download/v0.3.8/vezdehod-next_0.3.8_amd64.deb) and its [SHA-256 checksum](https://github.com/blackmamba161/vezdehod-next/releases/download/v0.3.8/vezdehod-next_0.3.8_amd64.deb.sha256) into the same directory. No GitHub account is required.
2. If upgrading, choose **Quit** in the tray first. Closing the window normally just hides it.
3. Open a terminal in the download directory and run these commands from your regular desktop account:

   ```sh
   sha256sum -c vezdehod-next_0.3.8_amd64.deb.sha256 && \
     sudo apt install ./vezdehod-next_0.3.8_amd64.deb
   ```

4. Launch **Vezdehod Next** from the app menu or run `vezdehod-next` **without sudo**. Click **＋**, paste your subscription URL, choose a server and press the power button.

The app starts in English unless a language has already been saved. Use the language code next to the sun or moon to switch between English, Russian, Spanish, German and Simplified Chinese.

## Working with servers

- **Test before switching.** Click a latency cell for one server or **Test ping** for the subscription. The number is an HTTPS request time, not an ICMP round trip. Results expire after 15 minutes; hover over a dash to see the last measurement.
- **Browse while connected.** Opening another subscription does not change the active server. You can refresh or remove an inactive subscription without disconnecting. The active subscription cannot be removed.
- **Switch with a fallback.** Selecting another server runs a preliminary check. If it fails, the current session stays up. If the new core fails to start after the switch, the client tries to restore the previous server. Existing TCP connections can still break.
- **Keep favorites handy.** Star servers, switch from the tray, or remember a server for the current Wi-Fi network. The Wi-Fi preference selects a server at startup; it does not connect automatically.

## Routing

![Rules in the light Snowboard theme, showing application, domain and subnet conditions](docs/screenshots/rules.png)

Enable **Use rules**, choose the default route, then arrange rules in priority order. **The first enabled match wins.** For example:

| Priority | Condition | Route |
| --- | --- | --- |
| 1 | Process `firefox` | Via VPN |
| 2 | Domain `example.org` and its subdomains | Direct |
| 3 | Everything else | Block |

With these rules, Firefox traffic to `example.org` goes through the VPN when the process is identified. Other apps reach that domain directly. If neither condition matches, the connection is blocked.

Use **Check route** to preview a rule against a host or process. This evaluates the list, not a live connection. Process names are case-sensitive. If the client cannot determine the process or hostname, the corresponding rule may not match. Network changes apply on the next full connection. With rules off, the subscription controls routing.

### Unified rule list (0.3.12)

In **Rules → ＋ Rule**, choose **Application** or **Any app**. Choose **Mixed** to give an application different routes for different destinations. Expand a row to add exact domains, domains with subdomains, or IP networks. The count stays visible when the row is collapsed. Each group is evaluated at its position in the main list. If no condition matches, use the application's fallback route or, for **Any app**, continue down the list. Existing global destination rules keep their priority. No browser extension is needed.

With a direct default route in TUN and compatible DNS, Next can derive selected names from standard DNS queries. IP/network rules keep original addresses, so their presence disables synthetic DNS mapping. Private DNS, cached addresses and hidden hostnames can still prevent a name match. See the [Russian guide](vezdehod-linux/README.md) for limitations.

## Appearance and desktop integration

![Settings in the dark Snowboard theme, with appearance, connection and desktop controls](docs/screenshots/settings.png)

Choose **Snowboard** or **Downhill MTB** under **Settings → Appearance**. Both have light and dark variants. The snowboard carries the download readout; the bike hub doubles as a speed gauge. Changing the theme or language does not restart Xray.

The tray provides connection controls, subscriptions, favorites and an optional TUN speed readout. Tray availability depends on the desktop's AppIndicator support.

## Network and privacy boundaries

> [!IMPORTANT]
> **There is no kill switch.** If the tunnel stops, traffic may use the regular network. A direct rule is not a guarantee of VPN coverage, and interface counters are not a measure of encrypted bytes.

- Xray and the GTK app run as your desktop user. The installed polkit helper creates the TUN interface and configures routes and DNS. Do not run the GUI as root.
- IPv6 routing is configured only when a suitable IPv6 uplink is detected at connection time. Reconnect after changing networks or IP families. Newly available IPv6 may otherwise bypass the tunnel.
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

The package is written one directory above `vezdehod-linux`. The build verifies the bundled Xray binary and both routing databases against pinned SHA-256 values. It **does not** rebuild the core. For a separate core build, see [the rebuild script](vezdehod-linux/core/rebuild.sh), [Linux patch](vezdehod-linux/core/next-linux.patch) and [socket lookup tests](vezdehod-linux/core/next_lookup_linux_test.go). The reference toolchain is Go 1.27.5.

### Continuous integration

[Linux CI](.github/workflows/ci.yml) runs on pushes, pull requests and manual dispatch. It builds the package in an Ubuntu 26.04 container, exercises GTK under Xvfb and runs a real Xray integration test against loopback HTTP servers. It checks the package metadata and contents before uploading the DEB and checksum for 14 days. The job does not install the package, create a system tunnel or require VPN secrets.

### Source map

| Area | Files |
| --- | --- |
| Desktop UI, settings and translations | [app.py](vezdehod-linux/app.py) · [views.py](vezdehod-linux/views.py) · [i18n.py](vezdehod-linux/i18n.py) |
| Profiles, routing and Xray lifecycle | [profiles.py](vezdehod-linux/profiles.py) · [routes.py](vezdehod-linux/routes.py) · [engine.py](vezdehod-linux/engine.py) |
| Tray, charts and visual themes | [tray.py](vezdehod-linux/tray.py) · [chart.py](vezdehod-linux/chart.py) · [style.css](vezdehod-linux/style.css) |
| Linux integration and packaging | [tun-helper](vezdehod-linux/tun-helper) · [packaging](vezdehod-linux/packaging) · [build.sh](vezdehod-linux/build.sh) |

## Licensing

[Vezdehod Next: GPLv3](vezdehod-linux/LICENSE) · [Xray-core: MPL 2.0](vezdehod-linux/Xray-core.txt) · [Flag artwork: MIT](vezdehod-linux/Flags-MIT.txt)
