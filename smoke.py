import tempfile, os, sys, subprocess, json, time, smtplib, urllib.request
from pathlib import Path

with tempfile.TemporaryDirectory(prefix="HB test ", dir=os.environ["TMPDIR"]) as tmp:
    base = Path(tmp)
    project = base / "My Project/public"
    project.mkdir(parents=True)
    (project / "index.php").write_text(
        '<?php echo PHP_MAJOR_VERSION,".",PHP_MINOR_VERSION,":",$_SERVER["REQUEST_URI"];'
    )
    (project / ".env").write_text("blocked")
    with subprocess.Popen(
        (
            [sys.executable, sys.argv[1]]
            if sys.argv[1].endswith(".py")
            else [sys.argv[1]]
        ),
        env=dict(os.environ, HB_HOME=tmp, HOME=tmp),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as p:

        def cmd(*a):
            p.stdin.write(json.dumps(a) + "\n")
            p.stdin.flush()
            r = json.loads(p.stdout.readline())
            assert r['proxyRunning'] == any(site['running'] for site in r['sites']), a[0]
            print(a[0], r["message"], flush=True)
            return r

        try:
            (base / ".nvm/versions/node/v20.0.0/bin").mkdir(parents=True)
            (base / ".nvm/versions/node/v20.0.0/bin/node").touch()
            d = cmd("init")
            assert d["php"] == ["8.5", "8.4"]
            assert d["node"] == ["Node 22", "Node 24"]
            assert "v24.24.0" in cmd("versions")["message"]
            print(len(d["sites"]), sum(s["ssl"] for s in d["sites"]), d["services"])
            assert "Composer version" in cmd("versions")["message"]
            cmd("add", "other-site", str(project.parent))
            cmd("node", "other-site", "Node 22")
            assert "v22.24.0" in cmd("versions", "other-site")["message"]
            cmd("add", "hb-smoke", str(project.parent))
            cmd("php", "hb-smoke", "8.5")
            r = cmd("start", "hb-smoke")
            assert r["sites"][-1]["running"]

            def get(port, path):
                https = port == 18443
                args = [
                    "curl",
                    "--noproxy",
                    "*",
                    "-fsS",
                    "--max-time",
                    "4",
                    "--resolve",
                    f"hb-smoke.localhost:{port}:127.0.0.1",
                ]
                if https:
                    args += [
                        "--cacert",
                        str(base / "caddy/pki/authorities/local/root.crt"),
                    ]
                return subprocess.check_output(
                    args
                    + [
                        ("https" if https else "http")
                        + f"://hb-smoke.localhost:{port}"
                        + path
                    ],
                    text=True,
                )

            assert get(18080, "/hello") == "8.5:/hello"
            try:
                get(18080, "/.env")
                raise AssertionError()
            except subprocess.CalledProcessError:
                pass
            assert cmd("start", "other-site")["sites"][-2]["running"]
            assert cmd("restart", "other-site")["sites"][-1]["running"]
            cmd("add", "missing", str(base / "not-there"))
            assert cmd("start", "missing")["message"]
            assert get(18080, "/still-live") == "8.5:/still-live"
            cmd("stop", "other-site")
            cmd("php", "hb-smoke", "8.4")
            cmd("ssl", "hb-smoke")
            time.sleep(1)
            print(get(18443, "/secure"))
            assert get(18443, "/secure") == "8.4:/secure"
            cmd("stop", "hb-smoke")
            assert cmd("mail")["mail"]
            with smtplib.SMTP("127.0.0.1", 1025, timeout=4) as m:
                m.sendmail(
                    "test@local.test",
                    "inbox@local.test",
                    "Subject: StackBlack smoke\r\n\r\nHello",
                )
            assert (
                b"StackBlack smoke"
                in urllib.request.urlopen(
                    "http://127.0.0.1:18025/api/v1/messages"
                ).read()
            )
            assert not cmd("mail")["mail"]
            print("PASS")
        except:
            print((base / "engine.log").read_text()[-1800:])
            raise
        finally:
            p.stdin.close()