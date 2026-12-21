#!/bin/zsh -f
set -eu
cd -- "${0:A:h}"
parent=${1:-"$PWD/build"}
mkdir -p -- "$parent"
out=$(/usr/bin/mktemp -d "$parent/local.XXXXXXXX")
app="$out/Update Desk.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp desk.py LICENSE "$app/Contents/Resources/"
cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>local.updatedesk.mac</string>
<key>CFBundleExecutable</key><string>UpdateDesk</string>
<key>CFBundleIconFile</key><string>Desk.icns</string>
<key>CFBundleName</key><string>Update Desk</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>2</string>
<key>CFBundleShortVersionString</key><string>0.2.0</string>
<key>LSMinimumSystemVersion</key><string>13.0</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
/usr/bin/xcrun swiftc -parse-as-library -target "$(/usr/bin/uname -m)-apple-macos13.0" UpdateDesk.swift -o "$app/Contents/MacOS/UpdateDesk"
mkdir "$out/Desk.iconset"
/usr/bin/xcrun swift AppIcon.swift "$out/Desk.iconset"
/usr/bin/iconutil -c icns "$out/Desk.iconset" -o "$app/Contents/Resources/Desk.icns"
/usr/bin/codesign --force --sign - "$app"
/usr/bin/codesign --verify --strict "$app"
print -r -- "$app"
