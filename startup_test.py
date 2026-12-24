import json, os, sys, subprocess as sp, tempfile, contextlib
from pathlib import Path


@contextlib.contextmanager
def session():
    with sp.Popen(
        (
            [sys.executable, sys.argv[1]]
            if sys.argv[1].endswith(".py")
            else [sys.argv[1]]
        ),
        env=dict(os.environ, HB_HOME=str(base)),
        stdin=sp.PIPE,
        stdout=sp.PIPE,
        text=True,
    ) as p:

        def send(*cmd):
            print(json.dumps(cmd), file=p.stdin, flush=True)
            data = json.loads(p.stdout.readline())
            running = sorted(s["name"] for s in data["sites"] if s["running"])
            print(cmd[0], running, data["message"][:80])
            return running

        try:
            yield send
        finally:
            p.stdin.close()


def check():
    assert (
        sp.check_output(
            [
                "curl",
                "--noproxy",
                "*",
                "--resolve",
                "new-project.localhost:18080:127.0.0.1",
                "-fsS",
                "http://new-project.localhost:18080/",
            ],
            text=True,
        )
        == "automatic"
    )


with tempfile.TemporaryDirectory(dir=os.environ["TMPDIR"]) as tmp:
    base = Path(tmp)
    folder = base / "Projects"
    root = folder / "Second"
    root.mkdir(parents=True)
    (root / "index.php").write_text('<?php echo "automatic";')
    with session() as send:
        assert not send("init")
        assert send("add", "new-project", str(root)) == ["new-project"]
        check()
        assert send("park", str(folder)) == ["new-project", "second"]
        send("stop", "second")
        send("add", "offline", str(base / "missing"))
    with session() as send:
        assert send("init") == ["new-project"]
        check()
        send("none")
    with session() as send:
        assert not send("init")
    print(
        "PASS: auto-link, scan, relaunch, unavailable folder isolation, persistent stop"
    )
