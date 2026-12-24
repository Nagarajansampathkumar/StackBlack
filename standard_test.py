import tempfile, sys, json, subprocess as sp, os, time
from pathlib import Path

with tempfile.TemporaryDirectory(dir=os.environ["TMPDIR"]) as tmp:
    base = Path(tmp)
    project = base / "http-project"
    project.mkdir()
    (project / "index.php").write_text('<?php echo "HB standard";')
    with sp.Popen(
        (
            [sys.executable, sys.argv[1]]
            if sys.argv[1].endswith(".py")
            else [sys.argv[1]]
        ),
        env=dict(os.environ, HB_HOME=tmp, HOME=tmp),
        stdin=sp.PIPE,
        stdout=sp.PIPE,
        text=True,
    ) as p:

        def cmd(*a):
            print(json.dumps(a), file=p.stdin, flush=True)
            d = json.loads(p.stdout.readline())
            print(a[0], d["message"])
            assert not d["message"]
            return d

        try:
            cmd("init")
            cmd("standard")
            cmd("service", "DNSMasq", "start")
            cmd("add", "hb-plain", str(project))
            cmd("add", "inventory", sys.argv[2])
            cmd("ssl", "inventory")
            time.sleep(1)
            ip = sp.check_output(
                ["dig", "+short", "@127.0.0.1", "-p", "15353", "inventory.test"],
                text=True,
            ).strip()
            assert ip == "127.0.0.1"
            args = [
                "curl",
                "--noproxy",
                "*",
                "--max-time",
                "8",
                "-sSf",
                "--resolve",
                "inventory.test:443:" + ip,
                "--resolve",
                "inventory.test:80:" + ip,
                "--resolve",
                "hb-plain.test:80:" + ip,
                "--cacert",
                str(base / "caddy/pki/authorities/local/root.crt"),
            ]
            assert (
                sp.check_output(args + ["http://hb-plain.test/"], text=True)
                == "HB standard"
            )
            status = sp.check_output(
                args
                + [
                    "-o",
                    "/dev/null",
                    "-L",
                    "-w",
                    "%{response_code} %{url_effective}",
                    "http://inventory.test/",
                ],
                text=True,
            )
            print("DNSMasq IP supplied to curl:", ip, status)
            assert status.startswith("200 https://inventory.test/")
            cmd("none")
            cmd("service", "DNSMasq", "stop")
        except:
            print((base / "engine.log").read_text()[-1200:])
            raise
        finally:
            p.stdin.close()