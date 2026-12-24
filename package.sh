#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/Release"
dmg=StackBlack-0.5.0-arm64.dmg
codesign --verify --strict --deep Install/StackBlack.app
hdiutil create -ov -volname 'StackBlack 0.5' -fs HFS+ -srcfolder Install -format UDZO -imagekey zlib-level=5 "$dmg"
hdiutil verify "$dmg"
shasum -a 256 "$dmg" > "$dmg.sha256"
shasum -a 256 -c "$dmg.sha256"