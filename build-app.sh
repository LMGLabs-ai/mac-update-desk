#!/bin/zsh -f
set -eu
# Keep stricter caller settings while preventing shared writes to the app.
umask go-w
cd -- "${0:A:h}"
arch=$(/usr/bin/uname -m)
if [[ $arch == x86_64 ]]; then
    translated=$(/usr/sbin/sysctl -in sysctl.proc_translated)
    if [[ -n $translated && $translated != 0 ]]; then
        print -u2 'Reopen Terminal in native Apple silicon mode before building. Rosetta is unsupported.'
        exit 1
    fi
fi
parent=${1:-"$PWD/build"}
mkdir -p -- "$parent"
out=$(/usr/bin/mktemp -d "$parent/local.XXXXXXXX")
app="$out/Update Desk.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp desk.py install.py self_update.py release-signers LICENSE "$app/Contents/Resources/"
cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>local.updatedesk.mac</string>
<key>CFBundleExecutable</key><string>UpdateDesk</string>
<key>CFBundleIconFile</key><string>Desk.icns</string>
<key>CFBundleName</key><string>Update Desk</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>11</string>
<key>CFBundleShortVersionString</key><string>0.3.3</string>
<key>UpdateDeskBeta</key><true/>
<key>NSHumanReadableCopyright</key><string>Copyright © 2026 LMGLabs.ai</string>
<key>LSMinimumSystemVersion</key><string>13.0</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
/usr/bin/xcrun swiftc -parse-as-library -target "${arch}-apple-macos13.0" UpdateDesk.swift -o "$app/Contents/MacOS/UpdateDesk" >&2
mkdir "$out/Desk.iconset"
/usr/bin/xcrun swift AppIcon.swift "$out/Desk.iconset" >&2
/usr/bin/iconutil -c icns "$out/Desk.iconset" -o "$app/Contents/Resources/Desk.icns" >&2
/usr/bin/codesign --force --sign - "$app" >&2
/usr/bin/codesign --verify --strict "$app" >&2
print -r -- "$app"
