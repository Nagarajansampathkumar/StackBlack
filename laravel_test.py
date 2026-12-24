import tempfile, subprocess as sp, os, sys, json
from pathlib import Path

with tempfile.TemporaryDirectory(dir=os.environ["TMPDIR"]) as tmp:
    root = Path(tmp)
    base = root / "Support"
    with sp.Popen(
        (
            [sys.executable, sys.argv[1]]
            if sys.argv[1].endswith(".py")
            else [sys.argv[1]]
        ),
        stdin=sp.PIPE,
        stdout=sp.PIPE,
        text=True,
        env=dict(
            HB_HOME=str(base),
            HOME=tmp,
            PATH="/usr/bin:/bin",
            TMPDIR=tmp,
            LANG="en_US.UTF-8",
        ),
    ) as p:
        try:
            for cmd in [["init"], ["create", str(root / "hb-live")]]:
                print(json.dumps(cmd), file=p.stdin, flush=True)
                r = json.loads(p.stdout.readline())
                print(cmd[0], r["message"], flush=True)
            assert r["sites"][0]["running"]
            response = sp.check_output(
                [
                    "curl",
                    "-fsS",
                    "--noproxy",
                    "*",
                    "--resolve",
                    "hb-live.localhost:18080:127.0.0.1",
                    "http://hb-live.localhost:18080/",
                ],
                text=True,
            )
            assert "Laravel" in response
            print("Laravel welcome page PASS")
            project = root / 'hb-live'
            dotenv = project / '.env'
            php = Path(sys.argv[1]).resolve().parent / 'tools/php84/php'
            def send(key):
                print(json.dumps(['database','hb-live',key]), file=p.stdin, flush=True)
                return json.loads(p.stdout.readline())
            def artisan(command):
                sp.run([php, 'artisan', command], cwd=project, check=True, stdout=sp.DEVNULL)
            (base/'connections').mkdir(exist_ok=True)
            for key, service in [('one','PostgreSQL 19'),('two','MySQL 9.4')]:
                (base/'connections'/f'{key}.json').write_text(json.dumps(dict(service=service,database=key,user='testuser',password='testpass')))
            original = dotenv.read_bytes().replace(b'DB_CONNECTION=sqlite',b'DB_CONNECTION="sqlite" # note') + b'\n# DB_PORT=555\nSAMPLE="abc\nDB_PASSWORD=untouched\nxyz"\n'
            original = original.replace(b'\r\n',b'\n').replace(b'\n',b'\r\n')
            dotenv.write_bytes(original)
            artisan('config:cache')
            cache=project/'bootstrap/cache/config.php'
            assert cache.exists()
            out=send('one'); assert not out['message'],out['message']
            assert not cache.exists() and out['sites'][0]['running']
            backup=next((base/'env-backups/hb-live').glob('*.env'))
            assert backup.read_bytes()==original and backup.stat().st_mode & 0o077 == 0
            updated=dotenv.read_bytes()
            assert updated.startswith(original.replace(b'DB_CONNECTION="sqlite"',b'DB_CONNECTION="pgsql"'))
            assert all(line in updated for line in [b'DB_PASSWORD=testpass',b'DB_USERNAME=testuser',b'DB_DATABASE=one',b'DB_HOST=127.0.0.1',b'DB_PORT=15433'])
            probe=project/'public/probe.php';probe.write_text('<?php echo getenv("DB_DATABASE");')
            def webdb(): return sp.check_output(['curl','-fsS','--noproxy','*','--resolve','hb-live.localhost:18080:127.0.0.1','http://hb-live.localhost:18080/probe.php'])
            assert webdb()==b'one'
            assert not send('one')['message'] and dotenv.read_bytes()==updated
            assert len(list(backup.parent.glob('*.env')))==1
            (project/'artisan').rename(project/'artisan.real');(project/'artisan').write_text('<?php exit(1);')
            failed=send('two');assert 'cancelled' in failed['message'] and failed['sites'][0]['database']=='one' and dotenv.read_bytes()==updated and webdb()==b'one'
            (project/'artisan.real').replace(project/'artisan')
            assert not send('two')['message'] and webdb()==b'two'
            assert b'DB_PORT=13307' in dotenv.read_bytes()
            cli=sp.check_output([php,'-r',"require 'vendor/autoload.php'; $app=require 'bootstrap/app.php'; $app->make(Illuminate\\Contracts\\Console\\Kernel::class)->bootstrap();echo config('database.connections.mysql.database');"],cwd=project)
            assert cli==b'two'
            print('PASS: Laravel cache, six fields, formatting, backup, rollback, same selection, PHP-FPM and independent CLI')

        except:
            print((base / "engine.log").read_text()[-1700:])
            raise
        finally:
            p.stdin.close()
