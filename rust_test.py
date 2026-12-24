"""Exercise installed rustup toolchains with disposable, offline Cargo services."""
import contextlib, json, os, socket, subprocess, sys, tempfile, time
from pathlib import Path


@contextlib.contextmanager
def session(base):
    with subprocess.Popen([sys.argv[1]], text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          env=dict(os.environ, HB_HOME=str(base), CARGO_NET_OFFLINE='true')) as proc:
        def send(*args, error=''):
            print(json.dumps(args), file=proc.stdin, flush=True)
            result = json.loads(proc.stdout.readline())
            assert (error in result['message'] if error else not result['message']), result['message']
            return result
        try:
            yield send
        finally:
            proc.stdin.close()
            assert proc.wait(timeout=20) == 0


def start(send, project, folder):
    address = folder / 'ready'
    address.unlink(missing_ok=True)
    send('rust', 'start', project['id'])
    for _ in range(300):
        if address.exists() and address.stat().st_size:
            port, tool = address.read_text().split()
            assert tool == project['tool'], tool
            with socket.create_connection(('127.0.0.1', int(port)), timeout=2) as conn:
                assert conn.recv(2) == b'OK'
            print('Serving:', folder.name, tool)
            return int(port)
        time.sleep(.1)
    raise RuntimeError(Path(project['log']).read_text())


def closed(port):
    with socket.socket() as sock:
        assert sock.connect_ex(('127.0.0.1', port)) != 0


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp) / 'profile'
    folders = [Path(tmp) / name for name in ['inventory fixture', 'second']]
    with session(base) as send:
        state = send('init')
        tools = state['rustTools']
        assert tools, 'Install a rustup toolchain before testing'
        print(tools)
        send('rust', 'add', tmp, error='Cargo.toml')
        for i, folder in enumerate(folders):
            (folder / 'src').mkdir(parents=True)
            (folder / 'Cargo.toml').write_text('[package]\nname="fixture"\nversion="0.1.0"\nedition="2021"\n')
            (folder / 'src/main.rs').write_text('''use std::io::Write;
fn main() {
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    std::fs::write("ready", format!("{} {}", listener.local_addr().unwrap().port(),
        std::env::var("RUSTUP_TOOLCHAIN").unwrap())).unwrap();
    for connection in listener.incoming() { connection.unwrap().write_all(b"OK").unwrap(); }
}''')
            project = send('rust', 'add', str(folder))['rustProjects'][-1]
            assert not project['running']
            send('rust', 'add', str(folder), error='already linked')
            send('rust', 'select', project['id'], 'missing', error='installed')
            projects = send('rust', 'select', project['id'], tools[i % len(tools)]['id'])['rustProjects']
        a, b = projects
        first = start(send, a, folders[0])
        second = start(send, b, folders[1])
        send('rust', 'remove', a['id'], error='Stop')
        send('rust', 'stop', a['id'])
        closed(first)
        assert send('poll')['rustProjects'][1]['running']
    closed(second)
    with session(base) as send:
        assert send('init')['rustProjects'] == projects
        for p in projects:
            state = send('rust', 'remove', p['id'])
            assert (Path(p['path']) / 'Cargo.toml').is_file()
        assert not state['rustProjects']
    print('Rust services passed: independent listeners, stop, quit, persistence and unlink')
