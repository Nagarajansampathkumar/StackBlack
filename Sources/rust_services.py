"""Manual Cargo services. Keep their lifecycle independent of PHP web workers."""
import os
import signal
import subprocess as sp
import time
import uuid
from pathlib import Path


class RustServices:
    def __init__(self, cfg, base):
        self.projects = cfg.setdefault('rustProjects', [])
        self.base = base
        self.bin = Path(os.getenv('CARGO_HOME', Path.home() / '.cargo')) / 'bin'
        self.tools = {}
        self.jobs = {}
        self.exits = {}
        self.default = ''

    def discover(self):
        self.tools.clear()
        self.default = ''
        rustup = self.bin / 'rustup'
        if not rustup.is_file():
            return

        def query(*args):
            return sp.check_output([rustup, *args], cwd=self.base, timeout=5,
                                   stderr=sp.DEVNULL, text=True).strip()

        try:
            lines = query('toolchain', 'list').splitlines()
        except (OSError, sp.SubprocessError):
            return
        for line in lines:
            if not line or line.startswith('no installed'):
                continue
            key = line.split()[0]
            try:
                rust = query('run', key, 'rustc', '-V').split()[1]
                cargo = query('run', key, 'cargo', '-V').split()[1]
            except (OSError, sp.SubprocessError, IndexError):
                continue
            self.tools[key] = dict(id=key, rust=rust, cargo=cargo)
            if 'default' in line.split('(', 1)[-1].rstrip(')').split(', '):
                self.default = key
        if not self.default:
            self.default = next(iter(self.tools), '')

    def log(self, key):
        return self.base / f'rust-{key}.log'

    def stop(self, key):
        job = self.jobs.get(key)
        if job is not None:
            # Cargo, compiler and binary share a private process group.
            try:
                os.killpg(job.pid, signal.SIGTERM)
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    job.poll()
                    os.killpg(job.pid, 0)
                    time.sleep(.05)
                os.killpg(job.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            job.wait()
            del self.jobs[key]
        self.exits.pop(key, None)

    def close(self):
        for key in list(self.jobs):
            self.stop(key)

    def action(self, verb, value, tool=''):
        if verb == 'add':
            path = Path(value).resolve(strict=True)
            if not (path / 'Cargo.toml').is_file():
                raise ValueError('Choose a Rust project folder containing Cargo.toml.')
            if any(Path(p['path']) == path or (Path(p['path']).exists() and path.samefile(p['path']))
                   for p in self.projects):
                raise ValueError('This Rust project is already linked.')
            self.projects.append(dict(id=uuid.uuid4().hex, path=str(path), tool=self.default))
            return
        project = next((p for p in self.projects if p['id'] == value), None)
        if not project:
            raise ValueError('Rust project not found.')
        if verb == 'stop':
            return self.stop(value)
        if value in self.jobs:
            raise ValueError('Stop the Rust service first.')
        if verb == 'remove':
            self.projects.remove(project)
            self.exits.pop(value, None)
        elif verb == 'select' and tool in self.tools:
            project['tool'] = tool
        elif verb == 'start' and project['tool'] in self.tools:
            path = Path(project['path'])
            if not (path / 'Cargo.toml').is_file():
                raise ValueError('Cargo.toml is missing. Check the project folder.')
            env = dict(os.environ, PATH=f'{self.bin}:/opt/homebrew/bin:/usr/local/bin:' + os.environ['PATH'],
                       RUSTUP_TOOLCHAIN=project['tool'])
            with self.log(value).open('w') as log:
                self.jobs[value] = sp.Popen(
                    [self.bin / 'rustup', 'run', project['tool'], 'cargo', 'run'],
                    cwd=path, env=env, start_new_session=True, stdin=sp.DEVNULL,
                    stdout=log, stderr=sp.STDOUT)
            self.exits.pop(value, None)
        else:
            raise ValueError('Select an installed Rust toolchain.')

    def snapshot(self):
        for key, job in list(self.jobs.items()):
            code = job.poll()
            if code is not None:
                self.stop(key)
                self.exits[key] = code
        return dict(rustTools=list(self.tools.values()), rustDefault=self.default,
                    rustProjects=[dict(p, running=p['id'] in self.jobs,
                                       exitCode=self.exits.get(p['id']),
                                       log=str(self.log(p['id'])),
                                       exists=(Path(p['path']) / 'Cargo.toml').is_file())
                                  for p in self.projects])
