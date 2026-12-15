#!/bin/sh
set -eu
umask 022
cd "$(dirname "$0")"
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
lib=$stage/usr/lib/vezdehod-next
doc=$stage/usr/share/doc/vezdehod-next
mkdir -p "$stage/DEBIAN" "$stage/usr/bin" "$lib/bin" "$doc"
cat > "$stage/DEBIAN/control" <<'CONTROL'
Package: vezdehod-next
Version: 0.3.18~next15
Section: net
Priority: optional
Architecture: amd64
Maintainer: Vezdehod Next <local@localhost>
Depends: python3 (>= 3.10), python3-gi, python3-cairo, gir1.2-gtk-4.0 (>= 4.16), gir1.2-gtk-3.0, gir1.2-ayatanaappindicator3-0.1, python3-requests, curl, iproute2, util-linux, pkexec, polkitd, systemd-resolved, network-manager, libpsl5t64 | libpsl5
Description: Independent Vezdehod GTK client for Linux with sing-box and Xray-core
CONTROL
sha256sum -c <<'CHECKSUMS'
e1b391804e153417648e22c511d95f09d5b2b14b8d8e2a859da43772a36edc53  bin/xray
b8d44431ea3b3fa33a01358a7e8cb137f676678a88c422b16af36a49bc89a2b4  bin/nextbox
bf5a411e3fd582f4b87c74614a087cfb8518eb9a1b0e52b02ea702cfdabfbe78  core/nextbox/sing-box-1.12.25.zip
283119b5c7679d3cc9a750e1b6da693ecfd42e5d5036b57f0c2d0505f76e36f4  bin/geoip.dat
daaae9760ab5e687845817967257a6e9883d42ac9c09f4b774a32bd5cb39b4d7  bin/geosite.dat
CHECKSUMS
install -m 755 app.py tun-helper "$lib/"
install -m 755 packaging/postinst packaging/postrm "$stage/DEBIAN/"
install -m 644 packaging/tun.rules.in "$lib/"
policy=local.blackmamba.vezdehod-next.policy
install -Dm644 "packaging/$policy" "$stage/usr/share/polkit-1/actions/$policy"
install -m 644 profiles.py engine.py tunnel.py chart.py views.py journal.py manual.py routes.py tray.py i18n.py style.css vezdehod-next.svg "$lib/"
mkdir -p "$lib/assets/flags"
install -m 644 assets/*.png assets/*.svg assets/filters.txt "$lib/assets/"
install -m 644 assets/flags/*.png "$lib/assets/flags/"
mkdir -p "$doc/core/nextbox"
install -m 644 core/Xray-core-26.11.9.tar.gz core/next-linux.patch core/rebuild.sh core/next_lookup_linux_test.go "$doc/core/"
install -m 644 core/nextbox/sing-box-1.12.25.zip core/nextbox/linux.patch core/nextbox/filter-log.patch core/nextbox/ech.patch core/nextbox/journal.patch core/nextbox/main.go \
    core/nextbox/traffic.patch core/nextbox/owner.patch core/nextbox/policy.patch core/nextbox/policy.go core/nextbox/build.sh core/nextbox/LICENSE "$doc/core/nextbox/"
install -Dm644 core/nextbox/ech/lookup.go "$doc/core/nextbox/ech/lookup.go"
install -Dm644 core/nextbox/nextlog/log.go "$doc/core/nextbox/nextlog/log.go"
install -Dm644 core/nextbox/nextlog/traffic.go "$doc/core/nextbox/nextlog/traffic.go"
install -Dm644 core/nextbox/nextlog/manual.go "$doc/core/nextbox/nextlog/manual.go"
install -Dm644 core/nextbox/nextlog/policy.go "$doc/core/nextbox/nextlog/policy.go"
install -m 644 /usr/share/common-licenses/GPL-3 "$doc/core/nextbox/GPL-3"
install -m 755 bin/xray bin/nextbox "$lib/bin/"
install -m 644 bin/geoip.dat bin/geosite.dat "$lib/bin/"
install -m 644 LICENSE Flags-MIT.txt Xray-core.txt README.md "$doc/"
ln -s ../lib/vezdehod-next/app.py "$stage/usr/bin/vezdehod-next"
install -Dm644 vezdehod-next.svg "$stage/usr/share/icons/hicolor/scalable/apps/vezdehod-next.svg"
desktop=local.blackmamba.VezdehodNext.desktop
install -Dm644 "$desktop" "$stage/usr/share/applications/$desktop"
service=local.blackmamba.VezdehodNext.service
install -Dm644 "packaging/$service" "$stage/usr/share/dbus-1/services/$service"
chmod 755 "$stage"
dpkg-deb --root-owner-group -Zzstd -z7 --build "$stage" '../vezdehod-next_0.3.18~next15_amd64.deb'
