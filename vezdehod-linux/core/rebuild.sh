#!/bin/sh
set -eu
out=$(realpath -m "${1:-xray-next}")
cd "$(dirname "$0")"
echo 'd5a47bed1b85e1cdfe3cb2f88a02e2db7144f0f8bee541d20b84fafa8fdf6c8d  Xray-core-26.11.9.tar.gz' | sha256sum -c -
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
tar -xzf Xray-core-26.11.9.tar.gz -C "$work" --strip-components=1
patch -s -d "$work" -p1 < next-linux.patch
cp next_lookup_linux_test.go "$work/common/net/"
cd "$work"
export CGO_ENABLED=0 GOTOOLCHAIN=local
go test -mod=readonly -p 5 -run '^TestNext' ./common/net
go build -mod=readonly -p 6 -trimpath -buildvcs=false -ldflags '-s -w' -o "$out" ./main
