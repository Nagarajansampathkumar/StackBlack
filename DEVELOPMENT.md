# StackBlack · Developer notes

These notes describe a **prepared build machine**, not a fresh checkout. The private build environments, runtime payloads and download cache are excluded from Git. `fetch.py` alone does not provision the full runtime matrix required by `release.sh`.

0.5.0 renames HerdBlack to StackBlack. Existing profiles and PostgreSQL roles are reused in place. New profiles use `~/Library/Application Support/StackBlack`. StackBlack is independent of Laravel and Herd.

0.4.3 writes database selections to .env with private backups and Laravel config clearing. 0.4.2 reserves Reverb ports per site across stops and reboots. 0.4.1 adds Laravel Reverb control (per-site manual start/stop plus "Start Reverb on all sites"), a first-run permissions screen (login launch and optional .test resolver), full settings persistence across restarts (services, Mailpit, Reverb ports included), a refreshed brand icon and [BRANDING.md](BRANDING.md).

## Updates (source build)

Open Updates → Check All Updates. Choose an individual row, check multiple rows, or review Update All Compatible. Nothing is installed until confirmation. Compatible excludes Homebrew, databases, local packs, pyenv side-by-side installs and Mailpit. Package managers may install dependencies. A failed batch stops without undoing earlier successes. Apple Python and pinned Rust versions are excluded. Homebrew's available versions depend on its local metadata. Check after updating Homebrew itself. Do not quit during installation.

Runtime overlays live in the profile’s Updates/Runtimes, not inside the signed app. Upstream checksums gate PHP 8.4/8.5, Node 22/24, Composer, Caddy and Mailpit downloads. After scanning, eligible prior overlays can be restored through Roll Back. Homebrew, Rust, Python, databases and Mailpit have no one-click downgrade. Open History → Show Logs & Backups for private operation logs and offline backups. Keep an independent backup before maintenance. Only standard supported Homebrew PostgreSQL and Redis layouts are eligible for managed database updates.

Bundled database servers and DNSMasq use trusted local packs only. Use Updates → … → Open Runtime Inbox. A pack is a tar.gz named KEY-VERSION.tar.gz with one top-level KEY containing the complete relocatable arm64 runtime and extensions, built for this StackBlack distribution. Keys: pg (18), pg19 (19), mysql (8.4), mysql94 (9.4), redis74 (7.4), dnsmasq. For example, a future Redis 7.4 patch needs the redis74/bin/redis-server and redis-cli layout. Do not use generic upstream database archives. Obtain the SHA-256 separately from the trusted builder. Check again, review individually and enter the digest. Start the bundled database before updating. No major migration is performed. Cold backups require a clone-capable filesystem and an unlinked data tree.

Test with `python3 updates_test.py Release/Install/StackBlack.app/Contents/Resources/supervisor` (network, isolated Composer) and `.packager/bin/python update_backup_test.py` (disposable Redis).

## Tool inventory (source build)

Python, Homebrew, Rust and Caddy have separate sidebar pages. Refresh reads local state. Check for Updates compares Python release series via endoflife.date, Homebrew and Caddy via their GitHub releases, and stable Rust via the official Rust channel manifest. Homebrew package checks use `brew outdated --json=v2` with auto-update disabled; results depend on local metadata. These checks alone never install upgrades. Python service discovery shows the current user's recognizable Python TCP listeners, not every Python job. Caddy is controlled by Sites. The packaged helper accepts `--inspect Python`, `--inspect Homebrew`, `--inspect Caddy` or `--inspect Rust` with optional `--updates`, outside the profile lock.

## Rust project services (source build)

Open Services → Manage Rust Projects or Development → Rust. Install toolchains with rustup separately (default `~/.cargo/bin`, or `CARGO_HOME/bin`) and refresh with ⌘R. Add a trusted folder containing `Cargo.toml`. Choose a toolchain for each project; the stable channel follows rustup updates, while a numbered toolchain pins that version. Start launches `cargo run` in the folder using its default binary, environment and port settings, not a PHP site or `.test` proxy. Build scripts can execute and Cargo may download dependencies. Cargo active includes compilation; check View Log for readiness or errors. Logs are replaced on each start. Links and selections persist, but starts are manual. Stop before changing the version or removing a link. Removing a link keeps the source files.

Run `python3 rust_test.py "$s"` with the rebuilt supervisor and at least one rustup toolchain to exercise two offline projects.

## Build and verify

This workspace has the pinned tools and a local CPython 3.12.15 PyInstaller 6.22.3 environment in .packager. Apple Silicon, Xcode, command line tools and a recent macOS are required to rebuild. Keep the icon, .interpreters, .packager, .downloads and tools directories. `fetch.py` is the dependency acquisition helper, using StaticPHP metadata, Node distributions, Composer, MySQL Community, Zonky's embedded PostgreSQL, DNSMasq and Valkey sources, and upstream Caddy/Mailpit releases. See that script for exact fetch URLs; use only for a deliberate tools refresh and audit versions and checksums before packaging. Build dependencies are not installed by the end user.

```sh
bash build.sh
s=Release/Install/StackBlack.app/Contents/Resources/supervisor
for check in startup_test smoke services_test laravel_test; do python3 "$check.py" "$s" || exit 1; done
swift MenuTest.swift "$PWD/Release/Install/StackBlack.app/Contents/MacOS/StackBlack"
bash package.sh
```

Tests use temporary projects and private clusters. Free ports 18080,18443,1025,18025,15432,15433,13306,13307,16379,15353 before running. Laravel testing downloads and runs Laravel scaffold scripts; the menu check reads the test process's own accessibility tree. No live projects are needed. Installer contains the SwiftUI executable, frozen supervisor, runtime binaries and notices. Settings and data live outside the bundle. A new profile starts blank. Importing legacy pinned sites maps PHP 8.2/8.3 to 8.4 and retains 8.4/8.5 pins, never to Herd executables. Keep older stacks and DB backups until independently verified.

Local build dependencies in tools: [Caddy 2.11.9](https://github.com/caddyserver/caddy/releases/tag/v2.11.9) mac_arm64.tar.gz SHA256 d075afc620376679a77b453399bf7ada264cab3280b2833e4ed1372abc0c1c13 (Apache 2.0); [Mailpit 1.35.1](https://github.com/axllent/mailpit/releases/tag/v1.35.1) darwin-arm64.tar.gz SHA256 b4a10f859ceaef30f19aa320571a4ea0c885d127e67dcede2bb4da66dd15443a (MIT). Local ad-hoc signing only; not a distribution bundle.

The brand icon is `icon.svg`; regenerate the iconset and .icns after editing it:

```sh
xcrun swiftc -O svgrender.swift -o "$TMPDIR/svgrender"
"$TMPDIR/svgrender" icon.svg artwork.iconset
iconutil -c icns artwork.iconset -o StackBlack.icns
```