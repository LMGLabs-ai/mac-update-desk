#!/bin/zsh -f
set -eu
cd -- "${0:A:h}"
out=$(/usr/bin/mktemp -d)
trap '/bin/rm -rf -- "$out"' EXIT
/usr/bin/xcrun swiftc -D WINDOW_TESTS -parse-as-library -target "$(/usr/bin/uname -m)-apple-macos13.0" UpdateDesk.swift WindowTests.swift -o "$out/WindowTests"
"$out/WindowTests"
