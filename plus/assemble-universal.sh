#!/bin/bash
set -euo pipefail
intel="$1"
arm="$2"
output="$3"
mkdir -p "$output"
app="$output/iShareScreen Plus.app"
test ! -e "$app"
ic="$intel/iShareScreen Plus.app/Contents"
ac="$arm/iShareScreen Plus.app/Contents"
target="$app/Contents"
mkdir -p "$target/MacOS" "$target/Resources" "$target/Frameworks"
cmp "$ic/Info.plist" "$ac/Info.plist"
cp "$ic/Info.plist" "$target/"
cp "$ic/Resources/AppIcon.icns" "$ic/Resources/使用说明.txt" "$target/Resources/"
for arch in x86_64 arm64; do
    incoming="$intel"
    if [[ "$arch" == arm64 ]]; then incoming="$arm"; fi
    contents="$incoming/iShareScreen Plus.app/Contents"
    slice="$incoming/ScreenSession-universal-slice"
    /usr/bin/lipo -verify_arch "$arch" "$slice"
    /usr/bin/install_name_tool -change \
        "$(/usr/bin/otool -L "$slice" | /usr/bin/awk '/Python.framework.*compatibility/{print $1; exit}')" \
        '@rpath/libpython3.14.dylib' "$slice"
    /usr/bin/ditto "$contents/Resources" "$target/Resources/$arch"
    /usr/bin/ditto "$contents/Frameworks" "$target/Frameworks/$arch"
    test ! -e "$target/Resources/$arch/packages/av"
done
/usr/bin/lipo -create "$ic/MacOS/iShareScreen Plus" "$ac/MacOS/iShareScreen Plus" \
    -output "$target/MacOS/iShareScreen Plus"
/usr/bin/lipo -create "$intel/ScreenSession-universal-slice" "$arm/ScreenSession-universal-slice" \
    -output "$target/MacOS/ScreenSession"
for name in 'iShareScreen Plus' ScreenSession; do
    /usr/bin/lipo -verify_arch x86_64 arm64 "$target/MacOS/$name"
    /usr/bin/codesign --force --sign - "$target/MacOS/$name"
done
/usr/bin/codesign --force --sign - "$app"
/usr/bin/codesign --verify --strict --deep "$app"
/usr/bin/ditto -c -k --sequesterRsrc --keepParent "$app" "$output/iShareScreen-Plus-1.0.1-macOS-Universal.zip"
(cd "$output" && shasum -a 256 iShareScreen-Plus-1.0.1-macOS-Universal.zip > SHA256SUMS.txt)
