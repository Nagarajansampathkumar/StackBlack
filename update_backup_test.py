import os, sys, tempfile, socket, subprocess as sp, pathlib, uuid
sys.path.insert(0,'Sources')
with tempfile.TemporaryDirectory() as tmp:
    os.environ['HB_HOME']=tmp
    import engine as e
    with socket.socket() as s:
        s.bind(('127.0.0.1',0))
        port=s.getsockname()[1]
    e.dbs['Redis']=port
    e.discover()
    e.tools.root.mkdir()
    e.db('Redis','start')
    try:
        folder=e.base/'services/Redis'
        def cli(*args):
            return sp.check_output([e.tools/'redis74/bin/redis-cli','-h','127.0.0.1','-p',str(port),*args],env=dict(os.environ,REDISCLI_AUTH=(folder/'password').read_text().strip()),text=True).strip()
        assert cli('SET','update-test','persisted')=='OK'
        slot=uuid.uuid4().hex
        dest=e.tools.root/'Runtimes'/slot
        dest.mkdir(parents=True)
        sp.run(['/bin/cp','-cR',e.tools/'redis74',dest/'redis74'],check=True)
        version=e.tools.version('redis74')
        e.activate_runtime('redis74',dict(slot=slot,version=version),print)
        assert cli('GET','update-test')=='persisted'
        assert list((e.tools.root/'Backups').glob('*/dump.rdb'))
        try: e.activate_runtime('redis74',dict(slot=uuid.uuid4().hex,version=version),print)
        except FileNotFoundError: pass
        else: raise AssertionError('missing runtime accepted')
        assert e.tools.active['redis74']['slot']==slot
        assert cli('GET','update-test')=='persisted'
        print('PASS: isolated Redis on',port,'cold backup, restart, failed activation recovery and retained data')
    finally:
        e.stop('Redis')
