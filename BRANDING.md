# StackBlack — Brand Kit

Everything the team needs to recognise, name and ship StackBlack consistently.

## Name

- **Product name:** StackBlack (one word, capital H and B). Use the same spelling throughout the app.
- **Tagline:** *Your local development stack, in one place.*
- **One-liner for introductions:** "StackBlack is a self-contained Mac app that runs Laravel projects locally — bundled PHP, Node, PostgreSQL, MySQL, Redis, Mailpit and Caddy — with sites, services and realtime Reverb servers that persist across restarts."
- **Bundle identifier:** `local.herdblack.desktop` (unchanged; keeps login items and settings stable across updates).
- **Executable / app name:** `StackBlack` / `StackBlack.app`.
- **Disk image naming:** `StackBlack-<version>-arm64.dmg`, volume name `StackBlack <major.minor>` (e.g. `StackBlack 0.5`).

## The mark

The icon is a three-layer stack in a teal gradient on a near-black
rounded square, with two broadcast arcs in the upper right representing Reverb
and realtime events. Since 0.4.0 a soft radial glow sits behind the stack.

- Source of truth: `icon.svg` (1024×1024, flat vector, no text).
- Regenerate all artwork after any change:
  `xcrun swiftc -O svgrender.swift -o "$TMPDIR/svgrender" && "$TMPDIR/svgrender" icon.svg artwork.iconset && iconutil -c icns artwork.iconset -o StackBlack.icns`
- `artwork.iconset/` holds the ten macOS sizes; `StackBlack.icns` is what ships.
- The 0.3.1 mark is preserved at `artwork/icon-0.3.1-legacy.svg` for reference.
- Do not add letters, badges or effects outside the source SVG; do not export
  from screenshots. The mark must stay legible at 32×32.

## Palette

| Role | Hex | Usage |
| --- | --- | --- |
| Stack teal (accent) | `#29ddb2` | Stack gradient end, arcs, primary actions |
| Stack teal light | `#d9fff1` | Stack gradient start |
| Night | `#080c10` | Icon background end, dark surfaces |
| Slate | `#273438` | Icon background start |
| Edge | `#445256` | Icon border, subtle strokes |

UI inside the app follows macOS system styling (SF Symbols, system typography,
automatic light/dark); the palette above is for the mark and external material
only.

## Voice

Plain, confident, technical. Short sentences. Name the action, then the effect
("Start Reverb runs `php artisan reverb:start` for this project on a private
port."). No exclamation marks, no marketing adjectives in the product itself.
Setup.txt and in-app help are the tone reference.

## What ships where

| Asset | Location |
| --- | --- |
| App bundle | `Release/Install/StackBlack.app` |
| Installer | `Release/StackBlack-<version>-arm64.dmg` (+ `.sha256`) |
| Icon source | `icon.svg`, `artwork.iconset/`, `StackBlack.icns` |
| Brand sheet | this file |
| Install guide | `Setup.txt` (also bundled inside the app) |

## Team checklist for a new release

1. Bump `CFBundleShortVersionString` / `CFBundleVersion` in `Info.plist`.
2. Bump the version in `Setup.txt`, `README.md` and the in-app Settings header.
3. Update the dmg name and volume name in `package.sh`.
4. `bash build.sh`, run the test suite, then `bash package.sh`.
5. Share the `.dmg` plus its `.sha256`; the build is ad-hoc signed and not
   notarized, so recipients must right-click → Open the first time.