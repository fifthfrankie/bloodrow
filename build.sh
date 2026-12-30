#!/bin/sh
# Builds ./bloodrow, first downloading the pinned Blood compiler into .toolchain/ if it is not there.
set -eu
cd "$(dirname "$0")"
ver=0.0.26
blood=.toolchain/blood-$ver
if [ ! -x "$blood/blood" ]; then
  case "$(uname -s) $(uname -m)" in
    "Darwin arm64")  host=macos-arm64  sum=d057a989731a975d68da322a5cee546b72dff5a0553ae9a7df0bf3cdbe2bf028 ;;
    "Linux x86_64")  host=linux-x86_64 sum=48d8559540831112ae35d5699db990eec5176566eee8e3ac29505fd34e62c1e6 ;;
    "Linux aarch64") host=linux-arm64  sum=5dfb7513c951b806aa32caf6c2bfedefd07e509571634624f5f27062ad219870 ;;
    *) echo "Blood has no compiler for $(uname -s) $(uname -m)" >&2; exit 1 ;;
  esac
  rm -rf .toolchain/new
  mkdir -p .toolchain/new
  echo "downloading Blood $ver for $host"
  curl -fsSL "https://github.com/anomalyco/blood/releases/download/v$ver/blood-$ver-$host.tar.gz" -o .toolchain/blood.tar.gz
  if command -v sha256sum >/dev/null; then got=$(sha256sum .toolchain/blood.tar.gz); else got=$(shasum -a 256 .toolchain/blood.tar.gz); fi
  [ "${got%% *}" = "$sum" ] || { echo "the download does not match its checksum" >&2; exit 1; }
  tar -xzf .toolchain/blood.tar.gz -C .toolchain/new
  rm .toolchain/blood.tar.gz
  mv .toolchain/new "$blood"
fi
# Without --lto thin, adding up a table is about 15% slower.
cd engine
exec "../$blood/blood" build bloodrow.main -o ../bloodrow --lto thin "$@"
