#!/bin/sh
set -eu
cd "$(dirname "$0")"
out=$(realpath -m "${1:-../../bin/nextbox}")
echo 'bf5a411e3fd582f4b87c74614a087cfb8518eb9a1b0e52b02ea702cfdabfbe78  sing-box-1.12.25.zip' | sha256sum -c -
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
unzip -q sing-box-1.12.25.zip -d "$tmp"
src="$tmp/github.com/sagernet/sing-box@v1.12.25"
patch -s -d "$src" -p1 < linux.patch
patch -s -d "$src" -p1 < filter-log.patch
patch -s -d "$src" -p1 < ech.patch
patch -s -d "$src" -p1 < journal.patch
patch -s -d "$src" -p1 < traffic.patch
patch -s -d "$src" -p1 < policy.patch
patch -s -d "$src" -p1 < owner.patch
install -Dm644 ech/lookup.go "$src/dns/next_ech.go"
install -Dm644 nextlog/log.go "$src/common/nextlog/log.go"
install -Dm644 nextlog/traffic.go "$src/common/nextlog/traffic.go"
install -Dm644 nextlog/manual.go "$src/common/nextlog/manual.go"
install -Dm644 nextlog/policy.go "$src/common/nextlog/policy.go"
mkdir -p "$src/cmd/nextbox"
cp ./*.go "$src/cmd/nextbox/"
cd "$src"
export CGO_ENABLED=0 GOTOOLCHAIN=local
go build -mod=readonly -p 6 -tags with_gvisor -trimpath -buildvcs=false -ldflags '-s -w' -o "$out" ./cmd/nextbox
