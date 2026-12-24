import json, os, socket, subprocess as sp, tempfile
from pathlib import Path

STUB_ARTISAN = """<?php
$port = 0; $host = "127.0.0.1";
for ($i = 1; $i < $argc; $i++) {
  if (str_starts_with($argv[$i], "--port=")) $port = (int)substr($argv[$i], 7);
  if ($argv[$i] === "--port" && isset($argv[$i+1])) $port = (int)$argv[$i+1];
  if ($argv[$i] === "--host" && isset($argv[$i+1])) $host = $argv[$i+1];
}
$sock = stream_socket_server("tcp://$host:$port", $errno, $errstr);
if (!$sock) { fwrite(STDERR, "bind failed: $errstr\\n"); exit(1); }
echo "stub listening on $host:$port\\n";
while (true) {
  $c = @stream_socket_accept($sock, 30);
  if ($c) { fwrite($c, "stub\\n"); fclose($c); }
}
"""


def project(folder, reverb):
    folder.mkdir(parents=True)
    (folder / "artisan").write_text(STUB_ARTISAN)
    (folder / "composer.json").write_text(
        json.dumps({"require": {"laravel/reverb": "^1.0"}} if reverb else {})
    )
    (folder / "vendor").mkdir()
    (folder / "vendor/autoload.php").write_text("<?php\n")
    if reverb:
        (folder / "vendor/laravel/reverb").mkdir(parents=True)
    pub = folder / "public"
    pub.mkdir()
    (pub / "index.php").write_text('<?php echo "stub-site";')
    return folder


def session(engine, base):
    p = sp.Popen(
        ([sp.sys.executable, engine] if engine.endswith(".py") else [engine]),
        env=dict(os.environ, HB_HOME=str(base), HOME=str(base), TMPDIR=str(base)),
        stdin=sp.PIPE, stdout=sp.PIPE, text=True,
    )

    def cmd(*a):
        p.stdin.write(json.dumps(a) + "\n")
        p.stdin.flush()
        r = json.loads(p.stdout.readline())
        print(a, "→", r["message"][:120], flush=True)
        return r

    def close():
        p.stdin.close()
        try:
            p.wait(timeout=60)
        except sp.TimeoutExpired:
            p.kill()
            p.wait()

    return p, cmd, close


def listening(port):
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def site(d, name):
    return next(x for x in d["sites"] if x["name"] == name)


with tempfile.TemporaryDirectory(prefix="HB reverb ", dir=os.environ["TMPDIR"]) as tmp:
    base = Path(tmp)
    real = project(base / "hb-realtime", True)
    plain = project(base / "hb-plain", False)
    engine = sp.sys.argv[1]

    try:
        # ---- session 1: fresh profile, permissions flow, reverb + mail ----
        p, cmd, close = session(engine, base)
        try:
            d = cmd("init")
            assert d["fresh"] is True, "first run must be flagged fresh"
            assert "resolver" in d
            cmd("add", "hb-realtime", str(real))
            cmd("add", "hb-plain", str(plain))
            d = cmd("start", "hb-realtime")
            assert site(d, "hb-realtime")["running"]
            assert site(d, "hb-realtime")["reverbAvailable"] is True
            assert site(d, "hb-plain")["reverbAvailable"] is False
            d = cmd("reverb", "hb-realtime")
            assert site(d, "hb-realtime")["reverbRunning"] is True
            port = site(d, "hb-realtime")["reverbPort"]
            assert listening(port)
            d = cmd("reverbAll")
            assert "hb-realtime" in d["message"] and "hb-plain" not in d["message"]
            assert site(d, "hb-realtime")["reverbRunning"] is True
            # reverb on a project without the package must fail cleanly
            d = cmd("reverb", "hb-plain")
            assert "Reverb is not installed" in d["message"]
            assert not site(cmd("reverb", "hb-realtime", "stop"), "hb-realtime")["reverbRunning"]
            assert not listening(port)
            cmd("reverb", "hb-realtime")
            # mail persistence
            assert cmd("mail")["mail"] is True
            # settings on disk
            cfg = json.loads((base / "settings.json").read_text())
            assert site({"sites": cfg["sites"]}, "hb-realtime")["reverb"] is True
            assert cfg["mail"] is True
            assert cfg["sites"][0]["reverbPort"] == port
            # permissions status op
            perm = json.loads(cmd("permissions")["message"])
            assert set(perm) == {"resolver", "dnsmasq"}
            cmd("onboarded")
            assert cmd("poll")["fresh"] is False
        finally:
            close()

        # ---- session 2: restart — everything must resume ----
        p, cmd, close = session(engine, base)
        try:
            d = cmd("init")
            assert site(d, "hb-realtime")["running"], "site must autostart"
            assert site(d, "hb-realtime")["reverbRunning"], "reverb must resume"
            assert listening(port), "reverb port must be reused from settings"
            assert d["mail"] is True, "mailpit must resume"
            # stopping the site stops its reverb
            d = cmd("stop", "hb-realtime")
            assert site(d, "hb-realtime")["reverbRunning"] is False
            assert not listening(port)
        finally:
            close()

        # ---- session 3: stopped site stays stopped ----
        p, cmd, close = session(engine, base)
        try:
            d = cmd("init")
            assert site(d, "hb-realtime")["running"] is False
            assert site(d, "hb-realtime")["reverbRunning"] is False
            assert d["mail"] is True
            # A second site must skip the dormant reservation.
            second = project(base / "second", True)
            cmd("add", "second", str(second))
            other = site(cmd("reverb", "second"), "second")["reverbPort"]
            assert other != port and listening(other)
            print("Distinct reservations:", port, other)
            with socket.socket() as blocker:
                blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                blocker.bind(("127.0.0.1", port))
                blocker.listen()
                blocked = cmd("reverb", "hb-realtime")
                assert "in use" in blocked["message"]
                assert not site(blocked, "hb-realtime")["reverbRunning"]
                assert site(blocked, "hb-realtime")["reverbPort"] == port
            # manual restart still works after stop
            cmd("start", "hb-realtime")
            cmd("reverb", "hb-realtime")
            assert listening(port)
            assert not site(cmd("none"), "hb-realtime")["reverbRunning"]
            assert not listening(port)
        finally:
            close()
        p, cmd, close = session(engine, base)
        try:
            d = cmd("init")
            assert not listening(port) and not listening(other)
            for name, expected in [("second", other), ("hb-realtime", port)]:
                assert site(d, name)["reverbPort"] == expected
                cmd("start", name)
                current = site(cmd("reverb", name), name)
                assert current["reverbRunning"] and current["reverbPort"] == expected and listening(expected)
        finally:
            close()
        print("PASS: distinct fixed ports, conflict, reverse restart order, persistence, permissions")
    except:
        print((base / "engine.log").read_text()[-1800:])
        raise