#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
case "$(uname -m)" in
  x86_64) target=macos-intel ;;
  arm64) target=macos-arm64 ;;
  *) echo "Unsupported architecture"; exit 1 ;;
esac
python3.13 -m venv .venv-build
source .venv-build/bin/activate
python -m pip install --only-binary=:all: -r requirements-build.txt
python tools/build_portable.py --target "$target" --output "release/$target"
