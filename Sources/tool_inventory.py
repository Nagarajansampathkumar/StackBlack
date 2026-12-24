"""Read-only probes, run outside the supervisor loop and profile lock."""
import json
import os
import re
import subprocess as sp
from pathlib import Path


def run(*args, timeout=12):
    env = dict(os.environ, PATH='/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin',
               HOMEBREW_NO_AUTO_UPDATE='1', HOMEBREW_NO_ANALYTICS='1')
    result = sp.run(args, capture_output=True, text=True, timeout=timeout, errors='replace', env=env)
    if result.returncode:
        raise RuntimeError(f'{Path(args[0]).name} exited with status {result.returncode}')
    return result.stdout.strip()


def fetch(url):
    return run('/usr/bin/curl', '-q', '-fsSL', '--proto', '=https', '--max-time', '10', url)


def release(repo):
    return json.loads(fetch(f'https://api.github.com/repos/{repo}/releases/latest'))['tag_name'].lstrip('v')


def compare(installed, latest):
    if not latest:
        return ''
    def numeric(version):
        return tuple(map(int, version.split('.')))
    if not all(re.fullmatch(r'\d+(\.\d+)+', v) for v in (installed, latest)):
        return f'Latest: {latest}'
    if numeric(installed) < numeric(latest):
        return f'Update available: {latest}'
    return 'Up to date' if installed == latest else f'Latest: {latest}'


def python_versions():
    home = Path.home()
    sources = [('Apple', '/usr/bin/python3'),
               ('Homebrew', '/opt/homebrew/opt/python@*/bin/python3.*'),
               ('Homebrew', '/usr/local/opt/python@*/bin/python3.*'),
               ('Python.org', '/Library/Frameworks/Python.framework/Versions/*/bin/python3'),
               ('Local', '/usr/local/bin/python3*'),
               ('pyenv', str(home / '.pyenv/versions/*/bin/python3')),
               ('uv', str(home / '.local/share/uv/python/*/bin/python3'))]
    seen = set()
    for source, pattern in sources:
        for path in sorted(Path('/').glob(pattern[1:])):
            if not re.fullmatch(r'python3(\.\d+)?', path.name) or not path.is_file():
                continue
            real = path.resolve()
            if real in seen:
                continue
            seen.add(real)
            try:
                version = run(path, '-IS', '--version', timeout=3).split()[1]
            except (OSError, RuntimeError, sp.SubprocessError, IndexError):
                version = 'Unavailable'
            yield source, version, str(path)


def listeners():
    # Never collect command-line arguments, credentials or environment variables.
    data = sp.run(['/usr/sbin/lsof', '-nP', '-a', '-u', str(os.getuid()), '-iTCP',
                   '-sTCP:LISTEN', '-Fpcn'], text=True, capture_output=True, timeout=6)
    if data.returncode and data.stderr:
        raise RuntimeError('Cannot read local listeners')
    pid = name = ''
    for line in data.stdout.splitlines():
        if line.startswith('p'):
            pid, name = line[1:], ''
        elif line.startswith('c'):
            name = line[1:]
        elif line.startswith('n') and name.lower().startswith(('python', 'uvicorn', 'gunicorn')):
            yield [name, line[1:], f'PID {pid}']


def inspect(page, check, tools):
    # The engine also calls these probes; don't change its PATH or children.
    result = dict(versions=[], services=[], updates=[], notes=[], latest='', kinds={})

    def probe(label, fn, fallback):
        try:
            return fn()
        except (OSError, sp.SubprocessError, RuntimeError, ValueError, KeyError, IndexError, TypeError):
            result['notes'].append(f'{label} unavailable. Try again later.')
            return fallback

    if page == 'Python':
        patches = {}
        if check:
            releases = probe('Python release check', lambda: json.loads(fetch('https://endoflife.date/api/python.json')), [])
            patches = {str(r['cycle']): r['latest'] for r in releases if r.get('latest')}
            if patches:
                result['latest'] = max(patches.values(), key=lambda v: tuple(map(int, v.split('.'))))
        for source, version, path in python_versions():
            latest = patches.get(version.rsplit('.', 1)[0])
            status = compare(version, latest) or ('No release data' if check else '')
            if source == 'Apple':
                status = 'Apple-managed'
            result['versions'].append([f'{source} · {version}', path, status])
        result['services'] = probe('Python listeners', lambda: list(listeners()), [])
    elif page == 'Homebrew':
        brew = next((p for p in ['/opt/homebrew/bin/brew', '/usr/local/bin/brew'] if Path(p).is_file()), None)
        if not brew:
            result['notes'].append('Homebrew not found in /opt/homebrew or /usr/local.')
            return result
        version = run(brew, '--version').splitlines()[0].split()[-1]
        if check:
            result['latest'] = probe('Homebrew release check', lambda: release('Homebrew/brew'), '')
        result['versions'].append([f'Homebrew {version}', brew, compare(version, result['latest'])])
        formulae = probe('Formula versions', lambda: run(brew, 'list', '--formula', '--versions'), '')
        versions = dict(line.split(' ', 1) for line in formulae.splitlines() if ' ' in line)
        services = probe('Homebrew services', lambda: json.loads(run(brew, 'services', 'list', '--json')), [])
        for item in services:
            name = item['name']
            status = item.get('status') or 'unknown'
            result['services'].append([name, versions.get(name, '—'), 'Stopped' if status == 'none' else status.capitalize()])
        if check:
            data = probe('Package update check', lambda: json.loads(run(brew, 'outdated', '--json=v2', timeout=45)), None)
            if data is not None:
                for group in ['formulae', 'casks']:
                    for item in data.get(group, []):
                        label = item['name'] + (' · pinned' if item.get('pinned') else '')
                        result['kinds'][label] = group
                        result['updates'].append([label, ', '.join(item['installed_versions']), str(item['current_version'])])
                if not result['updates']:
                    result['notes'].append('No package updates in the local Homebrew index.')
    elif page == 'Caddy':
        version = run(tools / 'caddy', 'version').split()[0].lstrip('v')
        if check:
            result['latest'] = probe('Caddy release check', lambda: release('caddyserver/caddy'), '')
        result['versions'].append([f'Caddy {version}', 'Bundled with StackBlack', compare(version, result['latest'])])
    elif page == 'Rust' and check:
        import tomllib
        def stable():
            manifest = tomllib.loads(fetch('https://static.rust-lang.org/dist/channel-rust-stable.toml'))
            return manifest['pkg']['rust']['version'].split()[0]
        result['latest'] = probe('Rust stable check', stable, '')
    return result