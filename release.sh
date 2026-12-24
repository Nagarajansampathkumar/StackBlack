#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export MACOSX_DEPLOYMENT_TARGET=15.0
app=Release/Install/StackBlack.app
r="$app/Contents/Resources"
mkdir -p "$r" "$app/Contents/MacOS"
.packager/bin/pyinstaller --noconfirm --clean --log-level WARN --onedir --name supervisor Sources/engine.py
xcrun swiftc -parse-as-library -O -target arm64-apple-macos15.0 Sources/App.swift -o "$app/Contents/MacOS/StackBlack"
cp Info.plist "$app/Contents/"
cp StackBlack.icns Setup.txt "$r/"
cp Setup.txt Release/Install/
ln -sfn /Applications Release/Install/Applications
cp .interpreters/cpython-3.12.15-macos-aarch64-none/lib/python3.12/LICENSE.txt tools/Notices/python.txt
cp .packager/lib/python3.12/site-packages/pyinstaller-*.dist-info/licenses/COPYING.txt tools/Notices/pyinstaller.txt
cp .downloads/hashes.json tools/Notices/downloads.json
rsync -a dist/supervisor/ "$r/"
rsync -a --exclude='/php82/' --exclude='/php83/' --exclude='._*' --exclude='*.a' --exclude='include/' --exclude='*.dSYM' --exclude='mysql/bin/*-debug' tools/ "$r/tools/"
for f in php{84,85}/{php,php-fpm} node{22,24}/bin/node composer caddy mailpit dnsmasq mysql/bin/mysqld mysql94/bin/mysqld redis74/bin/redis-server pg/bin/postgres pg19/bin/postgres pg19/bin/psql valkey-server; do test -x "$r/tools/$f"; done
test ! -e "$r/tools/php82" && test ! -e "$r/tools/php83" || exit 1
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"