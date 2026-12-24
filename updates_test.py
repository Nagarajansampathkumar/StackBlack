"""Live metadata + real Composer download/install/rollback in a disposable profile only."""
import hashlib, json, os, sys, tempfile, subprocess as sp
from pathlib import Path

with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    root = base / 'Updates'
    slot = '1' * 32
    old = root / 'Runtimes' / slot / 'composer'
    old.parent.mkdir(parents=True)
    sp.run(['/usr/bin/curl', '-q', '--proto', '=https', '-fsSL', '--max-time', '60',
            'https://getcomposer.org/download/2.11.3/composer.phar', '-o', old], check=True)
    assert hashlib.sha256(old.read_bytes()).hexdigest() == '04f8b003da4e3a2459056591fbfebd02b4dc3e5adeb158616b90cf55a65113ec'
    old.chmod(0o755)
    active = root / 'active.json'
    active.write_text(json.dumps({'composer': {'slot':slot, 'version':'2.11.3'}}))
    with sp.Popen([sys.argv[1]], env=dict(os.environ, HB_HOME=tmp), stdin=sp.PIPE,
                  stdout=sp.PIPE,text=True) as proc:
        def send(*args):
            print(json.dumps(args), file=proc.stdin, flush=True)
            while True:
                state = json.loads(proc.stdout.readline())
                if 'progress' not in state:
                    print(args[0],state['message'][:160],flush=True)
                    return state
                print(state['progress'],flush=True)
        try:
            send('init')
            assert 'Invalid' in send('updateApply','["invalid"]','')['message']
            d = send('updateScan')
            print('Scan:',len(d['updates']),d['updateNotes'])
            assert all(not x['bulk'] for x in d['updates'] if x['group'] in ['Brew services','Homebrew'] or x['pack'])
            def item(group):
                return next(x for x in d['updates'] if x['group']==group and x['name']=='Composer' and x['enabled'])
            upgrade = item('StackBlack')
            assert upgrade['old']=='2.11.3'
            ids = json.dumps([upgrade['id']])
            d=send('updateApply',ids,'')
            assert d['message']=='Selected updates completed.', d['message']
            assert upgrade['new'] in send('versions')['message']
            assert 'expired' in send('updateApply',ids,'')['message']
            d=send('updateApply',json.dumps([item('Rollback')['id']]),'')
            assert d['message']=='Selected updates completed.' and '2.11.3' in send('versions')['message']
            assert json.loads(active.read_text())['composer']['slot']==slot
            assert len([s for s in d['history'] if 'Verified Composer' in s])==2
            print('PASS: real signed-app helper, isolated Composer update, ID expiry, history, rollback')
        finally:
            proc.stdin.close()
            proc.wait(timeout=30)