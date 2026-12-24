import json, os, sys, tempfile, subprocess as sp
from pathlib import Path

engine = Path(sys.argv[1]).resolve()
tools = engine.parent / "tools"
with tempfile.TemporaryDirectory(dir=os.environ["TMPDIR"]) as tmp:
    base = Path(tmp)
    env = dict(os.environ, HB_HOME=tmp, HOME=tmp, PATH="/usr/bin:/bin")
    with sp.Popen(
        ([sys.executable, engine] if engine.suffix == ".py" else [engine]),
        env=env,
        stdin=sp.PIPE,
        stdout=sp.PIPE,
        text=True,
    ) as p:

        def send(*cmd):
            print(json.dumps(cmd), file=p.stdin, flush=True)
            r = json.loads(p.stdout.readline())
            print(cmd, r["message"][:550], flush=True)
            return r

        try:
            r = send("init")
            assert not r["sites"]
            print(r["php"], r["defaultNode"])
            send("versions")
            failed = []
            for x in r["services"]:
                name = x["name"]
                pw = base / "services" / name / "password"
                try:
                    assert not send("service", name, "start")["message"]
                    if name == "DNSMasq":
                        assert (
                            sp.check_output(
                                [
                                    "dig",
                                    "+short",
                                    "@127.0.0.1",
                                    "-p",
                                    "15353",
                                    "foo.test",
                                ],
                                text=True,
                            ).strip()
                            == "127.0.0.1"
                        )
                    else:
                        script = {
                            "PostgreSQL 18": '$db=new PDO("pgsql:host=127.0.0.1;port=15432;dbname=postgres","herdblack",trim(file_get_contents($argv[1])));echo $db->query("SELECT 1")->fetchColumn();',
                            "MySQL 8.4": '$db=new PDO("mysql:host=127.0.0.1;port=13306","root",trim(file_get_contents($argv[1])));echo $db->query("SELECT 1")->fetchColumn();',
                            "Redis": '$r=new Redis();$r->connect("127.0.0.1",16379);$r->auth(trim(file_get_contents($argv[1])));echo intval($r->ping());',
                            "PostgreSQL 19": '$db=new PDO("pgsql:host=127.0.0.1;port=15433;dbname=postgres","herdblack",trim(file_get_contents($argv[1])));$db->exec("CREATE EXTENSION postgis");echo $db->query("SELECT ST_X(ST_Point(1,2))")->fetchColumn();',
                            "MySQL 9.4": '$db=new PDO("mysql:host=127.0.0.1;port=13307","root",trim(file_get_contents($argv[1])));echo $db->query("SELECT 1")->fetchColumn();',
                        }[name]
                        assert (
                            sp.check_output(
                                [tools / "php84/php", "-r", script, pw],
                                env=env,
                                text=True,
                            ).strip()
                            == "1"
                        )
                    print(name, "query passed")
                except Exception as err:
                    failed.append(name)
                    print(type(err), (base / "engine.log").read_text()[-900:])
                finally:
                    send("service", name, "stop")
            assert not failed, failed
        finally:
            p.stdin.close()
