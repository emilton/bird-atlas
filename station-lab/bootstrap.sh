#!/bin/sh
# Fetch a local Go SDK and the upstream-pinned ONNX Runtime.
set -eu
lab=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
repo=${BIRDNET_REPO:-"$lab/../birdnet-go"}
go_version=1.27.4
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64) target=darwin-arm64; hash=91a44a2b8a716600ad94a4f143e156116620db8828086a6e3602291be9bd0bb4 ;;
  Linux-aarch64|Linux-arm64) target=linux-arm64; hash=3392582988a273a87ab5043ee1b2c9c17a2c3c00580bf9326c47a2e0aaaeac92 ;;
  Linux-x86_64) target=linux-amd64; hash=7226736c2339719cda28fbf3a54d71aa63bcefe376e98cef00034268dab24840 ;;
  *) echo "Supported hosts: Apple silicon macOS and 64-bit Arm or x86 Linux" >&2; exit 1 ;;
esac
cache="$lab/.cache/$target"
mkdir -p "$cache"
stage=$(mktemp -d "$cache/setup.XXXXXX")
trap 'rm -rf "$stage"' EXIT
if [ ! -x "$cache/go-$go_version/bin/go" ]; then
  curl -fsSL --retry 3 "https://go.dev/dl/go$go_version.$target.tar.gz" -o "$stage/sdk.tgz"
  if command -v sha256sum >/dev/null; then actual=$(sha256sum < "$stage/sdk.tgz"); else actual=$(shasum -a 256 < "$stage/sdk.tgz"); fi
  [ "${actual%% *}" = "$hash" ] || { echo "Go SDK checksum mismatch" >&2; exit 1; }
  tar -xzf "$stage/sdk.tgz" -C "$stage"
  mv "$stage/go" "$cache/go-$go_version"
fi
ort_version=$(sed -n "s/^  ONNXRUNTIME_VERSION: '\([^']*\)'/\1/p" "$repo/Taskfile.yml")
[ -n "$ort_version" ] || { echo "Cannot determine upstream ONNX Runtime version" >&2; exit 1; }
sh "$repo/scripts/fetch-onnxruntime.sh" install "$ort_version" "$target" "$cache/ort-$ort_version"
rm -f "$cache/ort-$ort_version.download/microsoft.ml.onnxruntime.$ort_version.nupkg"
