<div align="center">
  <img src="artwork.iconset/icon_128x128@2x.png" width="112" alt="StackBlack app icon">
  <h1>StackBlack</h1>
  <p><strong>Your local development stack. One native app. Free forever.</strong></p>
  <p>Run PHP and Laravel sites, switch runtimes, inspect mail, and manage databases from your Mac’s menu bar.</p>

  <img alt="Version 0.5.0" src="https://img.shields.io/badge/version-0.5.0-087f6b?style=flat-square">
  <img alt="macOS 15 or later" src="https://img.shields.io/badge/macOS-15%2B-18181b?style=flat-square&amp;logo=apple">
  <img alt="Apple Silicon" src="https://img.shields.io/badge/Apple_Silicon-arm64-374151?style=flat-square">
  <img alt="MIT license" src="https://img.shields.io/badge/license-MIT-087f6b?style=flat-square">

  <p><a href="#getting-started">Getting started</a> &nbsp;·&nbsp; <a href="Setup.txt">Setup guide</a> &nbsp;·&nbsp; <a href="DEVELOPMENT.md">Developer notes</a> &nbsp;·&nbsp; <a href="#contributing">Contributing</a></p>
</div>

![StackBlack Sites dashboard with a local demo site, PHP and Node selectors, PostgreSQL settings, and Laravel Reverb controls](docs/images/sites.png)

<p align="center"><sub>The Sites workspace · Project and database names replaced with examples.</sub></p>

## One setup per project

Keep an existing app on PHP 8.4 while testing another on PHP 8.5. Give each project its own Node version, database, and local URL. Open a terminal from the site to use its selected tools without changing your system `PATH`.

StackBlack is free to use, including for commercial projects. No subscription or activation key is required.

| Workspace | What you can do |
| :--- | :--- |
| **Sites** | Link a folder, create a Laravel project, or scan a directory. Star frequent projects and reopen the sites you left running. |
| **PHP & Node.js** | Choose PHP 8.4 or 8.5 and Node.js 22 or 24 per site, or inherit the workspace defaults. Composer and npm are included in the packaged app. |
| **Domains & HTTPS** | Start with `.localhost`, enable local HTTPS through Caddy, or configure `.test` with DNSMasq. |
| **Databases & cache** | Run PostgreSQL 18 or 19 with PostGIS, MySQL 8.4 or 9.4, and Redis. Choose a database for each Laravel project. |
| **Mail & realtime** | Preview outgoing mail in Mailpit. Start Laravel Reverb for a site and keep its assigned port across restarts. |
| **Developer tools** | Inspect Python and Homebrew installations, run Rust projects with an installed toolchain, and review available updates before applying them. |

## Getting started

**Requirements:** Apple Silicon Mac running macOS 15 or later. StackBlack is intended for local development, not production hosting.

> [!IMPORTANT]
> **0.5.0 is a developer preview.** This repository contains the application source, not a ready-to-install app. The current local build is ad-hoc signed and not notarized. A fresh checkout still needs separately prepared runtime packages and build tools. See [Developer notes](DEVELOPMENT.md) for what’s required.

### Link your first site

Once you have a trusted build installed:

1. Open **StackBlack → Sites**. You can skip login startup and `.test` DNS during setup.
2. Choose **＋ → Link Existing Site…** and select a trusted Laravel project. For a new project, choose **Create Laravel Site…** instead.
3. Enter a name such as `demo` and click **Link**. The site starts automatically.
4. Choose **Open in Browser**. With the default settings, your site is at `http://demo.localhost:18080`.

For local certificates, standard ports, `.test` domains, or service credentials, follow the [setup guide](Setup.txt).

### Working with project data

- **Database selection writes to `.env`.** Selecting a database name backs up the file before changing the six database fields and clears Laravel’s configuration cache. Choosing **Project .env** stops the override but does not undo earlier edits.
- **Reverb is opt-in.** Install `laravel/reverb` in your project before using **Start Reverb**. StackBlack reserves a local port on the first successful start.
- **Keep your profile private.** New installs store settings, credentials, certificates, and service data in `~/Library/Application Support/StackBlack`. Upgrades from HerdBlack reuse the existing profile in place. Back up your data before switching builds.

## Contributing

Bug reports, documentation fixes, and pull requests are welcome. For a bug report, include your macOS version, StackBlack version, steps to reproduce, and what you expected. Use a sample project and redact private information from logs and screenshots.

The SwiftUI interface lives in [`Sources/App.swift`](Sources/App.swift). The local process supervisor starts in [`Sources/engine.py`](Sources/engine.py). Read the [build and test notes](DEVELOPMENT.md) before running integration tests; they use local network ports.

## License

StackBlack’s original source code is licensed under the **MIT License**. Third-party runtimes and tools retain their own licenses.

StackBlack is an independent project and is not affiliated with or endorsed by Laravel or Laravel Herd.
