#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
app="$PWD/build/iShareScreen Plus.app"
contents="$app/Contents"
resources="$contents/Resources"
if [[ -n "${ISS_BUILD_PYTHON:-}" ]]; then
    python_bin="$ISS_BUILD_PYTHON"
else
    python_bin="$(brew --prefix python@3.14)/bin/python3.14"
fi

if [[ -e "$app" ]]; then
    printf '%s\n' "Move the existing build/iShareScreen Plus.app before rebuilding." >&2
    exit 1
fi
mkdir -p build
"$python_bin" -m venv .venv
if command -v uv >/dev/null; then
    uv pip install --python .venv/bin/python -r plus/requirements.txt .
else
    .venv/bin/python -m pip install -r plus/requirements.txt .
fi
.venv/bin/python -I plus/package_runtime.py
cp plus/Info.plist "$contents/"
cp plus/*.py plus/Peer.swift plus/MicrophonePeer.swift plus/NativeDisplay.m "$resources/Engine/"
for build_helper in package_runtime cache check_deps fix_paths; do
    unlink "$resources/Engine/$build_helper.py"
done
cp plus/使用说明.txt "$resources/"
/usr/bin/clang -O2 -fobjc-arc -dynamiclib -mmacosx-version-min=15.0 \
    -framework AppKit -framework AVFoundation -framework QuartzCore \
    -framework CoreMedia -framework CoreVideo \
    -Wl,-install_name,@rpath/libISSDisplay.dylib plus/NativeDisplay.m \
    -o "$resources/Engine/libISSDisplay.dylib"
/usr/bin/codesign --force --sign - "$resources/Engine/libISSDisplay.dylib"
# The native launcher follows the architecture of the active Homebrew installation.
arch="$(.venv/bin/python -c 'import platform; print(platform.machine())')"
/usr/bin/swiftc -swift-version 5 -target "${arch}-apple-macosx15.0" -O \
    -framework AppKit -framework SwiftUI -framework Carbon \
    plus/{main,Router,Session,Views}.swift -o "$contents/MacOS/iShareScreen Plus"
/usr/bin/swiftc plus/Icon.swift -o build/IconMaker
build/IconMaker
/usr/bin/iconutil -c icns build/AppIcon.iconset -o "$resources/AppIcon.icns"
.venv/bin/python -I plus/fix_paths.py "$app" --fix
.venv/bin/python -I plus/check_deps.py "$app"
.venv/bin/python -I plus/cache.py "$app"
/usr/bin/codesign --force --sign - "$app"
/usr/bin/codesign --verify --strict --deep "$app"
/usr/bin/env -i HOME="$HOME" TMPDIR="${TMPDIR:-/tmp}" PATH=/usr/bin:/bin:/usr/sbin:/sbin \
    "$contents/MacOS/ScreenSession" "${ISS_APP_TEST:---self-test}"
printf '%s\n' "$app"
