import os, sys, json, re, subprocess as sp, time, socket, fcntl, shlex, shutil
from pathlib import Path as P
from rust_services import RustServices
from runtime_updates import RuntimePaths, DB, LABELS
from updates import Updates, backup

os.umask(0o077)
tools = (
    P(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else P(__file__).resolve().parent
) / "tools"
home = P.home()
support = home / "Library/Application Support"
legacy = support / "HerdBlack"
profile = support / "StackBlack"
# Reuse existing installations in place; never copy live database clusters.
if not profile.exists() and (legacy / "settings.json").is_file():
    profile = legacy
base = P(os.getenv("HB_HOME", profile))
tools = RuntimePaths(tools, base)
if __name__ == "__main__" and sys.argv[1:2] == ["--inspect"]:
    from tool_inventory import inspect
    print(json.dumps(inspect(sys.argv[2], "--updates" in sys.argv[3:], tools)))
    sys.exit(0)

base.mkdir(parents=True, exist_ok=True)
lock = (base / "lock").open("w")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
herd = home / "Library/Application Support/Herd"
valet = herd / "config/valet"

os.environ.update(
    PATH="/usr/bin:/bin:/usr/sbin:/sbin",
    XDG_DATA_HOME=str(base),
    XDG_CONFIG_HOME=str(base),
    HOMEBREW_NO_AUTO_UPDATE="1",
)
state = base / "settings.json"
fresh = not state.exists()
cfg = (
    json.loads(state.read_text())
    if state.exists()
    else dict(sites=[], standard=False, php="", node="")
)
rust = RustServices(cfg, base)
updates = Updates(tools, rust)
sites = cfg["sites"]
workers = {}
active = set()
log = (base / "engine.log").open("a")
services = []
php = {}
nodes = {}


def supported_php(version):
    version = version.removeprefix("Herd ")
    return "8.4" if version in ("8.2", "8.3") else version


def discover():
    rust.discover()
    php.clear()
    nodes.clear()
    for version in ("8.5", "8.4"):
        p = tools / ("php" + version.replace(".", ""))
        if (p / "php-fpm").is_file() and (p / "php").is_file():
            php[version] = (p / "php", p / "php-fpm")
    for major in ("22", "24"):
        binary = tools / ("node" + major) / "bin/node"
        if binary.is_file():
            nodes["Node " + major] = binary
    for x in [cfg] + sites:
        x["php"] = supported_php(x["php"])
        match = re.fullmatch(r"v?(22|24)\.\d+\.\d+", x["node"])
        if match:
            x["node"] = "Node " + match[1]
        if x["node"] not in nodes:
            x["node"] = ""
    if cfg["php"] not in php:
        cfg["php"] = "8.4"
    if not cfg["node"]:
        cfg["node"] = "Node 24"


def add(name, path, version="", ssl=False):
    name = name.lower().strip().removesuffix(".test")
    if not re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", name):
        raise ValueError("Use a DNS name with letters, numbers and hyphens.")
    if any(s["name"] == name for s in sites):
        return False
    sites.append(dict(name=name, path=str(path), php=supported_php(version), node="", ssl=ssl))
    return True


def migrate():
    skipped = []
    for link in sorted((valet / "Sites").glob("*")):
        if not link.is_symlink():
            continue
        nginx = valet / "Nginx" / (link.name + ".test")
        match = re.search(
            r"\$herd_sock_(\d)(\d)", nginx.read_text() if nginx.exists() else ""
        )
        try:
            add(
                link.name,
                link.resolve(),
                ".".join(match.groups()) if match else "",
                (valet / "Certificates" / (link.name + ".test.crt")).exists(),
            )
        except ValueError:
            skipped.append(link.name)
    return "Skipped invalid names: " + ", ".join(skipped) if skipped else ""


def save():
    tmp = state.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2))
    tmp.replace(state)


def run(args, **kw):
    r = sp.run(args, stdout=sp.PIPE, stderr=sp.STDOUT, text=True, timeout=90, **kw)
    if r.returncode:
        raise ValueError(r.stdout[-1000:])
    return r.stdout.strip()


dbs = {
    "PostgreSQL 18": 15432,
    "PostgreSQL 19": 15433,
    "MySQL 8.4": 13306,
    "MySQL 9.4": 13307,
    "Redis": 16379,
    "DNSMasq": 15353,
}


def project_overrides(site):
    env = {}
    key = site.get("database", "")
    if key:
        if not re.fullmatch("[a-z0-9_-]+", key):
            raise ValueError("Invalid connection")
        profile = json.loads((base / "connections" / (key + ".json")).read_text())
        service = profile["service"]
        if service not in dbs or not service.startswith(("PostgreSQL", "MySQL")):
            raise ValueError("Invalid service")
        env.update(
            DB_CONNECTION="pgsql" if service.startswith("PostgreSQL") else "mysql",
            DB_HOST="127.0.0.1",
            DB_PORT=str(dbs[service]),
            DB_DATABASE=profile["database"],
            DB_USERNAME=profile["user"],
            DB_PASSWORD=profile["password"],
        )
    if site.get("redis"):
        env.update(
            REDIS_HOST="127.0.0.1",
            REDIS_USERNAME="default",
            REDIS_PORT=str(dbs["Redis"]),
            REDIS_PASSWORD=(base / "services/Redis/password").read_text().strip(),
        )
    if any(not re.fullmatch(r"[a-zA-Z0-9_.-]+", v) for v in env.values()):
        raise ValueError("Invalid connection settings")
    if site and cfg["standard"]:
        env["APP_URL"] = url(site)
    return env


def refresh():
    discover()


def db(name, verb):
    import secrets

    if name not in dbs or verb not in ("start", "stop", "restart"):
        raise ValueError("Invalid service")
    if verb != "start":
        stop(name)
    if verb == "stop" or name in workers:
        return
    port = dbs[name]
    folder = base / "services" / name
    folder.mkdir(parents=True, exist_ok=True)
    data = folder / "data"
    pw = folder / "password"
    if not pw.exists() and not data.exists():
        pw.write_text(secrets.token_hex(24))
    if name.startswith("PostgreSQL"):
        bins = tools / ("pg19/bin" if name.endswith("19") else "pg/bin")
        os.environ["PROJ_DATA"] = str(tools / "proj")
        if not data.exists():
            run(
                [
                    bins / "initdb",
                    "-U",
                    "herdblack",
                    "-D",
                    data,
                    "--encoding=UTF8",
                    "--locale=C",
                    "--auth=scram-sha-256",
                    "--pwfile",
                    pw,
                ],
                cwd=folder,
            )
        args = [
            bins / "postgres",
            "-D",
            data,
            "-h",
            "127.0.0.1",
            "-k",
            folder,
            "-p",
            str(port),
        ]
    elif name.startswith("MySQL"):
        root = tools / ("mysql94" if name.endswith("9.4") else "mysql")
        args = [
            root / "bin/mysqld",
            "--no-defaults",
            f"--basedir={root}",
            f"--datadir={data}",
            "--mysqlx=OFF",
            "--skip-log-bin",
            f"--socket={folder}/my.sock",
            "--bind-address=127.0.0.1",
            f"--port={port}",
            "--secure-file-priv=NULL",
        ]
        if not data.exists():
            init = folder / "setup.sql"
            init.write_text(
                "ALTER USER 'root'@'localhost' IDENTIFIED BY '"
                + pw.read_text()
                + "';\n"
            )
            try:
                run(args + ["--initialize-insecure", f"--init-file={init}"], cwd=folder)
            finally:
                init.unlink(missing_ok=True)
    elif name == "Redis":
        conf = folder / "redis.conf"
        conf.write_text(
            f'bind 127.0.0.1\nport {port}\ndir "{folder}"\nrequirepass {pw.read_text()}\n'
        )
        args = [tools / "redis74/bin/redis-server", conf]
    else:
        args = [
            tools / "dnsmasq",
            "--no-daemon",
            "--conf-file=",
            "--no-resolv",
            "--no-hosts",
            "--bind-interfaces",
            "--listen-address=127.0.0.1",
            f"--port={port}",
            "--address=/test/127.0.0.1",
            "--local=/test/",
        ]
    launch(name, args, ports=(port,))


def stop(k):
    p = workers.pop(k, None)
    if p and p.poll() is None:
        if k.startswith("PostgreSQL"):
            p.send_signal(2)
        else:
            p.terminate()
        try:
            p.wait(30 if k in dbs else 4)
        except sp.TimeoutExpired:
            p.kill()
            p.wait()


def listening(port):
    with socket.socket() as probe:
        probe.settimeout(0.15)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def launch(k, args, env=None, ports=(), ready=None, cwd=None):
    for port in ports:
        if listening(port):
            raise ValueError(
                f"Port {port} already in use. No existing process was stopped."
            )
    workers[k] = sp.Popen(
        args, cwd=cwd or base, stdin=sp.DEVNULL, stdout=log, stderr=log, env=env
    )
    deadline = time.monotonic() + (60 if k in dbs else 10)
    while time.monotonic() < deadline:
        if workers[k].poll() is not None:
            stop(k)
            raise ValueError((base / "engine.log").read_text()[-700:])
        if (ready is None or ready.exists()) and all(listening(port) for port in ports):
            return
        time.sleep(0.04)
    stop(k)
    raise ValueError("Startup timeout: " + k)


def envdir(s):
    folder = base / "env" / s.get("name", "global-default.local")
    folder.mkdir(parents=True, exist_ok=True)
    v = s.get("php") or cfg["php"]
    n = s.get("node") or cfg["node"]
    if v not in php:
        raise ValueError("Select an installed PHP runtime")
    for key, target in [
        ("php", php[v][0]),
        ("composer", tools / "composer"),
        ("mysql", tools / "mysql/bin/mysql"),
        ("redis-cli", tools / "redis74/bin/redis-cli"),
        ("psql", tools / "pg19/bin/psql"),
    ] + [(k, nodes[n].parent / k) for k in ["node", "npm", "npx"] if n in nodes]:
        f = folder / key
        f.unlink(missing_ok=True)
        if target.exists():
            f.symlink_to(target)
    return folder


def url(s):
    secure = s["ssl"]
    host = s["name"] + (".test" if cfg["standard"] else ".localhost")
    return (
        ("https://" if secure else "http://")
        + host
        + ("" if cfg["standard"] else (":18443" if secure else ":18080"))
    )


# macOS reserves low ports on a specific address. Restrict the listener to
# the loopback interface before bind, and check both endpoints before relay.
import threading, select

frontends = {}


def relay(client, port):
    with client:
        if (
            client.getpeername()[0] != "127.0.0.1"
            or client.getsockname()[0] != "127.0.0.1"
        ):
            return
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=5) as upstream:
                client.settimeout(30)
                upstream.settimeout(30)
                while True:
                    readable, _, _ = select.select([client, upstream], [], [], 180)
                    if not readable:
                        return
                    for src in readable:
                        buf = src.recv(65536)
                        if not buf:
                            return
                        (upstream if src is client else client).sendall(buf)
        except OSError:
            pass


def accept_local(listener, backend):
    while True:
        try:
            client, peer = listener.accept()
        except socket.timeout:
            continue
        except OSError:
            return
        if peer[0] != "127.0.0.1":
            client.close()
            continue
        threading.Thread(target=relay, args=(client, backend), daemon=True).start()


def route_ports(mapping):
    for port in list(frontends):
        if port not in mapping:
            frontends.pop(port).close()
    for port, backend in mapping.items():
        if port in frontends:
            continue
        if sys.platform != "darwin":
            raise RuntimeError("Standard ports require macOS")
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            lo = socket.if_nametoindex("lo0")
            s.setsockopt(socket.IPPROTO_IP, 25, lo)
            if s.getsockopt(socket.IPPROTO_IP, 25) != lo:
                raise RuntimeError("Loopback binding failed")
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("", port))
            s.listen(64)
            s.settimeout(0.3)
        except Exception:
            s.close()
            raise
        frontends[port] = s
        threading.Thread(target=accept_local, args=(s, backend), daemon=True).start()


def web():
    if not active:
        route_ports({})
        stop("proxy")
        for k in list(workers):
            if k.startswith("php:"):
                stop(k)
        return
    ports = set()
    mapping = {}
    text = """{
    admin "unix/{$XDG_DATA_HOME}/control.sock"
    skip_install_trust
    auto_https disable_redirects
    default_bind 127.0.0.1
    persist_config off
}
"""
    for i, s in enumerate(sites):
        if s["name"] not in active:
            continue
        root = P(s["path"]).resolve()
        if (root / "public/index.php").exists():
            root = root / "public"
        elif (root / "dist/index.html").is_file():
            root = root / "dist"
        elif (root / "out/index.html").is_file():
            root = root / "out"
        elif (root / "public/index.html").is_file():
            root = root / "public"
        elif (
            (root / "artisan").exists()
            or (root / ".env").exists()
            or not any((root / f).is_file() for f in ["index.php", "index.html"])
        ):
            raise ValueError(
                "Refusing to serve a private project root. Select a public directory."
            )
        if not root.is_dir() or any(c in str(root) for c in '\n\r"{}\\`$;'):
            raise ValueError("Missing or unsupported site directory: " + str(root))
        v = s["php"] or cfg["php"]
        folder = envdir(s)
        import hashlib

        token = hashlib.sha256(s["name"].encode()).hexdigest()[:12]
        sock = base / (token + ".sock")
        conf = base / (token + ".conf")
        conf.unlink(missing_ok=True)
        conf.write_text(f"""[global]
error_log = "{base}/engine.log"
[site]
listen = "{sock}"
listen.mode = 0600
pm = ondemand
pm.max_children = 6
pm.process_idle_timeout = 15s
env[PATH] = "{folder}:{os.environ['PATH']}"
""")
        with conf.open("a") as extra:
            for field, value in project_overrides(s).items():
                extra.write(f'env[{field}] = "{value}"\n')
        key = "php:" + s["name"]
        if key not in workers or workers[key].args[0] != php[v][1]:
            stop(key)
            sock.unlink(missing_ok=True)
            launch(key, [php[v][1], "-F", "-y", conf], ready=sock)
        address = url(s)
        if cfg["standard"]:
            ports.add(28080)
            mapping[80] = 28080
            if s["ssl"]:
                mapping[443] = 28443
                ports.add(28443)
                text += (
                    "http://"
                    + s["name"]
                    + ".test:28080 {\n    redir "
                    + address
                    + "{uri} 308\n}\n"
                )
            address += ":28443" if s["ssl"] else ":28080"
        else:
            ports.add(18443 if s["ssl"] else 18080)
        text += address + " {\n"
        if s["ssl"]:
            text += "    tls internal\n"
        handler = (
            f'php_fastcgi "unix/{sock}"'
            if (root / "index.php").exists()
            else r"@phpSource path_regexp phpSource (?i)\.php(/|$)"
            + "\n    respond @phpSource 404"
        )
        text += f"""    root * "{root}"
    @private path_regexp hidden (^|/)\\.|^/(composer\\.(json|lock)|artisan|vendor/|storage/logs/)
    respond @private 404
    {handler}
    file_server
}}
"""
    if cfg["standard"]:
        text = text.replace(
            "    persist_config off",
            "    persist_config off\n    servers {\n        protocols h1 h2\n    }",
        )
    file = base / "Caddyfile"
    file.write_text(text)
    flags = ["--config", file, "--adapter", "caddyfile"]
    if "proxy" in workers:
        run([tools / "caddy", "reload", *flags])
    else:
        launch(
            "proxy",
            [tools / "caddy", "run", *flags],
            ports=ports,
            ready=base / "control.sock",
        )
    route_ports(mapping)
    for k in list(workers):
        if k.startswith("php:") and k[4:] not in active:
            stop(k)


def apply(previous, saved):
    try:
        web()
    except Exception:
        active.clear()
        active.update(previous)
        cfg.update(saved)
        sites[:] = saved["sites"]
        cfg["sites"] = sites
        try:
            web()
        except Exception:
            active.clear()
            web()
        raise


def restore(names):
    errors = []
    for name in names:
        try:
            action(["start", name])
        except Exception as e:
            errors.append(f"{name}: {e}")
    return "\n".join(errors)


def configure_dns():
    if "DNSMasq" not in workers:
        raise ValueError("Start DNSMasq in Services first.")
    answer = run(
        [
            "/usr/bin/dig",
            "+time=1",
            "+tries=1",
            "+short",
            "@127.0.0.1",
            "-p",
            "15353",
            "stackblack-check.test",
        ]
    )
    if answer != "127.0.0.1":
        raise ValueError("DNSMasq did not return loopback. No changes made.")
    # Fixed paths and static command only; do not interpolate project data into a privileged request.
    script = """set -eu
umask 022
/bin/mkdir -p /etc/resolver
if [ -L /etc/resolver ] || [ -L /etc/resolver/test ]; then exit 1; fi
if [ -e /etc/resolver/test ]; then
  test -f /etc/resolver/test
  /bin/cp -p /etc/resolver/test /etc/stackblack-test-backup-$(/bin/date +%Y%m%d%H%M%S)
fi
f=$(/usr/bin/mktemp /etc/resolver/.stackblack.XXXXXX)
/usr/bin/printf 'nameserver 127.0.0.1\\nport 15353\\n' > "$f"
/bin/chmod 644 "$f"
/bin/mv -f "$f" /etc/resolver/test"""
    run(
        [
            "/usr/bin/osascript",
            "-e",
            "do shell script " + json.dumps(script) + " with administrator privileges",
        ]
    )
    if P("/etc/resolver/test").read_text().splitlines() != [
        "nameserver 127.0.0.1",
        "port 15353",
    ]:
        raise ValueError("Could not verify the .test resolver.")
    return check_dns()


def check_dns():
    for i in range(4):
        try:
            if (
                socket.gethostbyname("hb" + str(time.monotonic_ns()) + ".test")
                == "127.0.0.1"
            ):
                return "macOS .test resolution verified: 127.0.0.1."
        except OSError:
            pass
        time.sleep(0.5)
    return "macOS is not resolving .test yet. Check DNSMasq and retry Check DNS."


def resolver_ok():
    try:
        return P("/etc/resolver/test").read_text().splitlines() == [
            "nameserver 127.0.0.1",
            "port 15353",
        ]
    except OSError:
        return False


def has_reverb(s):
    root = P(s.get("path", ""))
    if not (root / "artisan").is_file() or not (root / "vendor/autoload.php").is_file():
        return False
    if (root / "vendor/laravel/reverb").is_dir():
        return True
    try:
        return "laravel/reverb" in (root / "composer.json").read_text()
    except OSError:
        return False


def reverb_port(site):
    # Reserve assignments even for stopped sites and temporarily missing projects.
    reserved = {x.get("reverbPort"): x["name"] for x in sites if x is not site}
    port = site.get("reverbPort")
    if port is not None:
        if port in reserved:
            raise ValueError(f"{site['name']}: Reverb port {port} is also assigned to {reserved[port]}. Neither assignment was changed.")
        if listening(port):
            raise ValueError(f"{site['name']}: Reverb port {port} is in use. Free it and retry. The assignment is unchanged.")
        return port
    for port in range(2021, 3021):
        if port not in reserved and not listening(port):
            return port
    raise ValueError("No unassigned Reverb port available between 2021 and 3020.")


def start_reverb(name):
    s = next((x for x in sites if x["name"] == name), None)
    if s is None:
        raise ValueError("Unknown site")
    if not P(s["path"]).is_dir():
        raise ValueError("The site folder is missing.")
    if not has_reverb(s):
        raise ValueError(
            "Reverb is not installed in this project. Run composer require laravel/reverb first."
        )
    key = "reverb:" + name
    if key in workers and workers[key].poll() is None:
        return ""
    v = s["php"] or cfg["php"]
    if v not in php:
        raise ValueError("Select an installed PHP runtime")
    folder = envdir(s)
    port = reverb_port(s)
    env = dict(os.environ, PATH=str(folder) + ":" + os.environ["PATH"], HOME=str(home))
    try:
        env.update(project_overrides(s))
    except ValueError:
        pass
    launch(
        key,
        [php[v][0], "artisan", "reverb:start", "--host=127.0.0.1", "--port=" + str(port)],
        env=env,
        ports=(port,),
        cwd=P(s["path"]).resolve(),
    )
    s["reverbPort"] = port
    s["reverb"] = True
    return ""


def stop_reverb(name):
    stop("reverb:" + name)
    s = next((x for x in sites if x["name"] == name), None)
    if s:
        s["reverb"] = False
    return ""


def start_mail():
    if "mail" in workers and workers["mail"].poll() is None:
        return
    launch(
        "mail",
        [
            tools / "mailpit",
            "--disable-version-check",
            "--block-remote-css-and-fonts",
            "--smtp",
            "127.0.0.1:1025",
            "--listen",
            "127.0.0.1:18025",
            "-d",
            base / "mail.db",
        ],
        {"PATH": os.environ["PATH"], "HOME": str(home)},
        ports=(1025, 18025),
    )
    cfg["mail"] = True


def database_env(raw, values):
    # Match complete assignments, including quoted multiline values, never comments.
    text = raw.decode('utf-8-sig')
    nl = '\r\n' if '\r\n' in text else '\n'
    field = re.compile(r'(?m)^([ \t]*(?:export[ \t]+)?([\w.]+)[ \t]*=[ \t]*)')
    quoted = re.compile(r""""(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*'""")
    pos = 0
    seen = set()
    parts = []
    while match := field.search(text, pos):
        parts.append(text[pos:match.start()])
        key = match[2]
        start = match.end()
        quote = text[start:start+1]
        if quote in ('"', "'"):
            token = quoted.match(text, start)
            if not token:
                raise ValueError('Unclosed quote in .env; no changes made.')
            end = token.end()
        else:
            end = re.compile(r'[^#\r\n]*').match(text, start).end()
            end = start + len(text[start:end].rstrip(' \t'))
            quote = ''
        pos = text.find('\n', end)
        pos = len(text) if pos < 0 else pos + 1
        if key == 'DB_URL' and text[start:end] not in ('', '""', "''"):
            raise ValueError('DB_URL overrides individual database fields. Clear DB_URL first; .env was not changed.')
        if key in values:
            tail = text[end:pos]
            if tail.strip() and not tail.lstrip().startswith('#'):
                raise ValueError('Unsupported database entry in .env; no changes made.')
            parts.extend([match[1], quote + values[key] + quote, (' ' if tail.startswith('#') else '') + tail])
            seen.add(key)
        else:
            parts.append(text[match.start():pos])
    parts.append(text[pos:])
    result = ''.join(parts)
    missing = [k + '=' + v for k, v in values.items() if k not in seen]
    if missing:
        if result and not result.endswith('\n'):
            result += nl
        result += nl.join(missing) + nl
    return (b'\xef\xbb\xbf' if raw.startswith(b'\xef\xbb\xbf') else b'') + result.encode()


def atomic_private(path, content):
    import tempfile
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.hb-', delete=False) as f:
        tmp = P(f.name)
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def select_database(site, key):
    if not site:
        raise ValueError('Unknown site')
    old = site.copy()
    new = dict(site, database=key)
    name = site['name']
    root = P(site['path']).resolve(strict=True)
    path = root / '.env'
    values = {k: v for k, v in project_overrides(new).items() if k.startswith('DB_')}
    backup = None
    if key:
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError('Expected a regular, unlinked project .env file. No database changes made.')
        before = path.read_bytes()
        after = database_env(before, values)
        if before != after:
            folder = base / 'env-backups' / name
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            backup = folder / f'{time.time_ns()}.env'
            atomic_private(backup, before)
            if path.is_symlink() or path.read_bytes() != before:
                raise ValueError('.env changed during selection. Retry.')
            atomic_private(path, after)
    running = name in active
    rk = 'reverb:' + name
    realtime = rk in workers and workers[rk].poll() is None
    def reload_site():
        if running:
            stop('php:' + name)
            web()
        if realtime:
            stop(rk)
            start_reverb(name)
    reloading = False
    try:
        if (root / 'artisan').is_file():
            env = dict(os.environ, PATH=str(envdir(new)) + ':' + os.environ['PATH'])
            env.update(project_overrides(new))
            sp.run([php[site['php'] or cfg['php']][0], 'artisan', 'config:clear', '--no-interaction'],
                   cwd=root, env=env, stdin=sp.DEVNULL, stdout=sp.DEVNULL,
                   stderr=sp.DEVNULL, timeout=45, check=True)
            if (root / 'bootstrap/cache/config.php').exists():
                raise ValueError('Configuration is still cached')
        site.update(new)
        reloading = True
        reload_site()
        save()
    except Exception:
        site.clear()
        site.update(old)
        if backup:
            if path.is_symlink() or path.read_bytes() != after:
                raise ValueError('Concurrent .env change; recover the original from ' + str(backup)) from None
            atomic_private(path, before)
        if reloading:
            reload_site()
        raise ValueError(('Site reload or save failed.' if reloading else 'Laravel config:clear failed.') + ' Database change cancelled.') from None
    return ''


def update_progress(text):
    try:
        print(json.dumps(dict(progress=text)), flush=True)
    except BrokenPipeError:
        pass  # Finish a pending restart even if the UI was closed.


def activate_runtime(key, entry, progress):
    old = tools.active.get(key)
    server = DB.get(key, 'DNSMasq' if key == 'dnsmasq' else None)
    was_running = server in workers
    mail = key == 'mailpit' and 'mail' in workers
    web_stack = key.startswith('php') or key == 'caddy'
    realtime = [k[7:] for k in workers if k.startswith('reverb:')] if key.startswith('php') else []
    folder = base / 'services' / server if server else None
    saved = None

    def pause():
        if web_stack:
            stop('proxy')
            if key.startswith('php'):
                for worker in list(workers):
                    if worker.startswith(('php:', 'reverb:')):
                        stop(worker)
        if mail:
            stop('mail')
        if server:
            stop(server)

    def resume():
        discover()
        envdir({})
        for site in sites:
            if (base / 'env' / site['name']).exists():
                envdir(site)
        if was_running:
            db(server, 'start')
        if mail:
            start_mail()
        if web_stack and active:
            web()
            for name in realtime:
                start_reverb(name)

    progress('Preparing ' + LABELS[key])
    if server and not was_running and listening(dbs[server]):
        raise ValueError('Service port is owned by another process.')
    if key in DB and not was_running:
        raise ValueError('Start the local database first to verify its configuration.')
    if key in DB:
        process = workers[server]
        process.send_signal(2 if server.startswith('PostgreSQL') else 15)
        if process.wait(timeout=90) != 0:
            workers.pop(server, None)
            raise ValueError('Unclean database shutdown. Upgrade cancelled.')
        workers.pop(server, None)
    pause()
    try:
        if key in DB:
            progress('Creating offline backup · ' + server)
            if listening(dbs[server]) or (folder / 'data/postmaster.pid').exists():
                raise ValueError('Could not confirm a clean database shutdown.')
            saved = backup(folder, tools.root, key)
            updates.record('Backup: ' + str(saved))
        if key == 'mailpit' and (base / 'mail.db').exists():
            dest = tools.root / ('mail-' + str(time.time_ns()) + '.db')
            shutil.copy2(base / 'mail.db', dest)
            updates.record('Mail backup: ' + str(dest))
        progress('Activating and checking ' + LABELS[key])
        tools.switch(key, entry)
        resume()
        if entry and tools.version(key) != entry['version']:
            raise ValueError('Unexpected version after activation.')
    except Exception:
        pause()
        tools.switch(key, old)
        if saved:
            failed = saved.with_name(saved.name + '-failed')
            folder.rename(failed)
            sp.run(['/bin/cp', '-cR', saved, folder], check=True)
        resume()
        raise


def action(a):
    op = a[0]
    if op == 'updateScan':
        return updates.scan(update_progress)
    if op == 'updateApply':
        return updates.apply(json.loads(a[1]), a[2], update_progress, activate_runtime)
    if op == "rust":
        return rust.action(*a[1:])
    s = next((x for x in sites if len(a) > 1 and x["name"] == a[1]), {})
    if op == "database":
        return select_database(s, a[2])
    if op == "configureDNS":
        return configure_dns()
    if op == "checkDNS":
        return check_dns()
    if op == "permissions":
        if len(a) > 1 and a[1] == "dns":
            if "DNSMasq" not in workers:
                db("DNSMasq", "start")
                cfg["enabledServices"] = list(dict.fromkeys(cfg.get("enabledServices", []) + ["DNSMasq"]))
            return configure_dns()
        return json.dumps(
            {"resolver": resolver_ok(), "dnsmasq": "DNSMasq" in workers}
        )
    if op == "onboarded":
        cfg["onboarded"] = True
        return ""
    if op == "reverb":
        return stop_reverb(a[1]) if len(a) > 2 and a[2] == "stop" else start_reverb(a[1])
    if op == "reverbAll":
        started, errors = [], ""
        for x in sites:
            if has_reverb(x):
                try:
                    start_reverb(x["name"])
                    started.append(x["name"])
                except Exception as e:
                    errors += str(x["name"]) + ": " + str(e) + "\n"
        return "\n".join(
            filter(None, ["Started Reverb: " + ", ".join(started) if started else "", errors])
        ) or "No site has Reverb installed."
    if op == "init":
        discover()
        msg = ""
        for key in cfg.get("enabledServices", []):
            try:
                db(key, "start")
            except Exception as e:
                msg += str(e) + "\n"
        envdir({})
        # Refresh CLI links for stopped sites too after a bundle rename.
        for link in (base / "env").glob("*/*"):
            if link.parent.is_symlink() or not link.is_symlink():
                continue
            old = os.readlink(link)
            marker = "/HerdBlack.app/Contents/Resources/tools/"
            if marker in old:
                relative = P(old.split(marker, 1)[1])
                if not relative.is_absolute() and ".." not in relative.parts:
                    target = tools / str(relative)
                    if target.is_file():
                        link.unlink()
                        link.symlink_to(target)
        wanted = [x["name"] for x in sites if x.get("autostart", False)]
        errors = ""
        if wanted:
            try:
                active.update(wanted)
                web()
            except Exception:
                active.clear()
                web()
                errors = restore(wanted)
        for x in sites:
            if x.get("reverb", False) and x["name"] in active and has_reverb(x):
                try:
                    start_reverb(x["name"])
                except Exception as e:
                    errors += str(e) + "\n"
        if cfg.get("mail", False):
            try:
                start_mail()
            except Exception as e:
                errors += str(e) + "\n"
        save()
        refresh()
        return "\n".join(filter(None, [msg, errors]))
    if op == "refresh":
        refresh()
    if op == "import":
        return migrate()
    if op == "add":
        if not add(a[1], a[2]):
            raise ValueError("Domain already linked")
        sites[-1]["autostart"] = True
        return restore([sites[-1]["name"]])
    if op == "park":
        first = len(sites)
        skipped = []
        for p in sorted(P(a[1]).iterdir()):
            if p.is_dir() and any(
                (p / f).exists()
                for f in ["public/index.php", "index.php", "index.html"]
            ):
                try:
                    add(p.name, p.resolve())
                except ValueError:
                    skipped.append(p.name)
        for x in sites[first:]:
            x["autostart"] = True
        errors = restore([x["name"] for x in sites[first:]])
        return "\n".join(
            filter(None, ["Skipped: " + ", ".join(skipped) if skipped else "", errors])
        )
    if op in [
        "start",
        "stop",
        "restart",
        "remove",
        "ssl",
        "php",
        "node",
        "standard",
        "redis",
        "all",
        "none",
    ]:
        previous = active.copy()
        saved = json.loads(json.dumps(cfg))
        if op == "redis":
            s["redis"] = not s.get("redis", False)
        if op in ("restart", "redis", "ssl"):
            stop("php:" + s["name"])
        if op == "start":
            active.add(s["name"])
        if op == "all":
            active.update(x["name"] for x in sites if P(x["path"]).is_dir())
        if op in ["stop", "remove"]:
            active.discard(s["name"])
            stop("reverb:" + s["name"])
            s["reverb"] = False
        if op == "remove":
            sites.remove(s)
        if op == "ssl":
            s["ssl"] = not s["ssl"]
        if op in ["php", "node"]:
            if a[2] not in (php if op == "php" else nodes) and not (s and not a[2]):
                raise ValueError("Choose a bundled runtime.")
            (s or cfg)[op] = a[2]
        if op == "none":
            active.clear()
        if op == "standard":
            if active:
                raise ValueError("Stop all sites before switching ports.")
            cfg["standard"] = not cfg["standard"]
        apply(previous, saved)
        envdir({})
        if op in ["start", "stop"]:
            s["autostart"] = op == "start"
        if op in ["all", "none"]:
            for x in sites:
                x["autostart"] = x["name"] in active
                if op == "none":
                    stop_reverb(x["name"])
    if op == "terminal":
        folder = envdir(s)
        path = s.get("path", str(home))
        script = folder / "Shell.command"
        script.write_text(
            "#!/bin/zsh\ncd -- "
            + shlex.quote(path)
            + " || exit 1\nexport PATH="
            + shlex.quote(str(folder))
            + ":$PATH\n"
            + "".join(
                "export " + k + "=" + shlex.quote(v) + "\n"
                for k, v in project_overrides(s).items()
            )
            + "exec /bin/zsh -f\n"
        )
        script.chmod(0o700)

        run(["open", "-a", "Terminal", script])
    if op == "versions":
        env = dict(os.environ, PATH=str(envdir(s)) + ":" + os.environ["PATH"])
        return "\n".join(
            run([k, "--version"], env=env, cwd=base).splitlines()[0]
            for k in ["php", "composer", "node", "npm"]
        )
    if op == "service":
        db(a[1], a[2])
        enabled = set(cfg.get("enabledServices", []))
        (enabled.discard if a[2] == "stop" else enabled.add)(a[1])
        cfg["enabledServices"] = [k for k in dbs if k in enabled]
    if op == "create":
        path = P(a[1])
        name = path.name.lower()
        if (
            path.exists()
            or not re.fullmatch("[a-z0-9][a-z0-9-]{0,61}[a-z0-9]", name)
            or any(x["name"] == name for x in sites)
        ):
            raise ValueError("Choose a new, unique folder with a DNS-safe name.")
        env = dict(os.environ, PATH=str(envdir({})) + ":" + os.environ["PATH"])
        r = sp.run(
            [
                tools / "composer",
                "create-project",
                "laravel/laravel",
                str(path),
                "--prefer-dist",
                "--no-interaction",
            ],
            env=env,
            stdin=sp.DEVNULL,
            stdout=log,
            stderr=log,
            timeout=600,
            cwd=base,
        )
        if r.returncode:
            raise ValueError(
                "Composer failed. See engine.log. Existing files were kept."
            )
        return action(["add", name, str(path)])
    if op == "mail":
        if "mail" in workers and workers["mail"].poll() is None:
            stop("mail")
            cfg["mail"] = False
        else:
            start_mail()
    return ""


def database_options():
    for path in sorted((base / "connections").glob("*.json")):
        if not re.fullmatch("[a-z0-9_-]+", path.stem):
            continue
        try:
            data = json.loads(path.read_text())
            engine, name = data["service"], data["database"]
            if (engine in dbs and engine.startswith(("PostgreSQL", "MySQL"))
                    and isinstance(name, str) and name):
                yield dict(id=path.stem, engine=engine, name=name)
        except (OSError, ValueError, KeyError, TypeError):
            continue


def snapshot(msg):
    for key in dbs:
        if key in workers and workers[key].poll() is not None:
            stop(key)
            msg = key + " stopped. Check engine.log."
    if any(
        p.poll() is not None for k, p in workers.items() if k != "mail" and k not in dbs
    ):
        active.clear()
        web()
        msg = "A web worker exited. Check engine.log."
    if "mail" in workers and workers["mail"].poll() is not None:
        stop("mail")
        msg = msg or "Mail stopped. Check port 1025."
    return dict(
        **rust.snapshot(),
        **updates.snapshot(),
        proxyRunning="proxy" in workers and workers["proxy"].poll() is None,
        sites=[
            dict(
                s,
                url=url(s),
                running=s["name"] in active,
                exists=P(s["path"]).is_dir(),
                reverbAvailable=has_reverb(s),
                reverbRunning=(
                    "reverb:" + s["name"] in workers
                    and workers["reverb:" + s["name"]].poll() is None
                ),
            )
            for s in sites
        ],
        databaseOptions=list(database_options()),
        php=list(php),
        node=list(nodes),
        defaultPHP=cfg["php"],
        defaultNode=cfg["node"],
        standard=cfg["standard"],
        mail="mail" in workers,
        resolver=resolver_ok(),
        fresh=fresh and not cfg.get("onboarded", False),
        services=[
            dict(name=k, status="started" if k in workers else "stopped", port=v)
            for k, v in dbs.items()
        ],
        message=msg or "",
        base=str(base),
    )


if __name__ == "__main__":
    try:
        for line in sys.stdin:
            try:
                a = json.loads(line)
                msg = action(a)
                if a[0] not in ("poll", "database"):
                    save()
            except Exception as e:
                msg = str(e)
            print(json.dumps(snapshot(msg)), flush=True)
    finally:
        rust.close()
        route_ports({})
        for k in reversed(list(workers)):
            stop(k)