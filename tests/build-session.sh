#!/bin/sh
set -eu
worker=$(cd "$1" && pwd)
output=$2
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
cp "$here/session.go" "$build/main.go"
cd "$build"
go mod init kiao/worker/lotbtest >/dev/null
go mod edit -require=kiao/worker@v0.0.0 -replace="kiao/worker=$worker" \
    -replace="kiao/credentialstore=$worker/../credentialstore" -replace="kiao/gitidentity=$worker/../gitidentity"
GOWORK=off go build -mod=mod -o "$output" .
