"""Version constrained runtime overlays. Never edit the signed app in place."""
import hashlib, json, os, re, shutil, subprocess as sp, tarfile, tempfile, uuid
from pathlib import Path
from tool_inventory import fetch, run

DB = {'pg': 'PostgreSQL 18', 'pg19': 'PostgreSQL 19', 'mysql': 'MySQL 8.4',
      'mysql94': 'MySQL 9.4', 'redis74': 'Redis'}
LABELS = {'caddy': 'Caddy', 'mailpit': 'Mailpit', 'composer': 'Composer',
          'php84': 'PHP 8.4', 'php85': 'PHP 8.5', 'node22': 'Node 22', 'node24': 'Node 24',
          **DB, 'dnsmasq': 'DNSMasq'}
PHP_URL = 'https://dl.static-php.dev/v3/php-bin/bulk/'
NODE_URL = 'https://nodejs.org/dist/'


def number(v):
    if not re.fullmatch(r'\d+(?:\.\d+){1,3}', v):
        raise ValueError('Unsupported version: ' + v)
    return tuple(map(int, v.split('.')))


def compatible(key, old, new):
    a, b = number(old), number(new)
    width = 2 if key.startswith(('mysql', 'php', 'redis')) else 1
    return a[:width] == b[:width] and b > a


class RuntimePaths:
    def __init__(self, original, base):
        self.original = original
        self.root = base / 'Updates'
        self.inbox = self.root / 'Inbox'
        self.file = self.root / 'active.json'
        self.active = json.loads(self.file.read_text()) if self.file.exists() else {}

    def __truediv__(self, value):
        key = str(value).split('/')[0]
        slot = self.active.get(key, {}).get('slot', '')
        if slot and re.fullmatch('[0-9a-f]{32}', slot):
            return self.root / 'Runtimes' / slot / value
        return self.original / value

    def switch(self, key, entry):
        updated = dict(self.active)
        if entry:
            updated[key] = entry
        else:
            updated.pop(key, None)
        tmp = self.file.with_suffix('.tmp')
        tmp.write_text(json.dumps(updated))
        tmp.replace(self.file)
        self.active = updated

    def version(self, key, parent=None):
        p = (self if parent is None else parent) / key
        if key.startswith('php'):
            v = run(p / 'php', '-n', '-r', 'echo PHP_VERSION;')
            if 'PHP ' + v + ' ' not in run(p / 'php-fpm', '-n', '-v'):
                raise ValueError('PHP-FPM version mismatch')
            return v
        if key.startswith('node'):
            if not all((p / 'bin' / n).is_file() for n in ('npm', 'npx')):
                raise ValueError('Incomplete Node distribution')
            return run(p / 'bin/node', '-v').lstrip('v')
        if key == 'composer':
            return run(self / 'php84/php', p, '--no-plugins', '--no-scripts', '--version').split()[2]
        if key == 'mailpit':
            return run(p, 'version').split(' compiled')[0].split()[-1].lstrip('v')
        if key == 'caddy':
            return run(p, 'version').split()[0].lstrip('v')
        if key.startswith('pg'):
            return run(p / 'bin/postgres', '--version').split()[-1]
        if key.startswith('mysql'):
            return run(p / 'bin/mysqld', '--no-defaults', '--version').split(' Ver ')[1].split()[0]
        if key == 'redis74':
            return run(p / 'bin/redis-server', '--version').split('v=')[1].split()[0]
        return run(p, '--version').split()[2]

    def candidate(self, key, nodes=None):
        old = self.version(key)
        if key in DB or key == 'dnsmasq':
            options = []
            for p in self.inbox.glob(key + '-*.tar.gz'):
                v = p.name[len(key)+1:-7]
                if re.fullmatch(r'\d+(?:\.\d+){1,3}', v) and compatible(key, old, v):
                    options.append(v)
            return old, max(options, key=number, default=old), []
        if key.startswith('node'):
            major = int(key[4:])
            v = max((x['version'][1:] for x in nodes if 'osx-arm64-tar' in x['files']
                     and x['version'].startswith(f'v{major}.')), key=number)
            return old, v, []
        if key.startswith('php'):
            meta = json.loads(fetch(PHP_URL + 'version_' + key[3:] + '.json'))['artifacts']['macos-aarch64']
            v = meta['cli']['file'].split('-')[1]
            assets = []
            for sapi, binary in [('cli', 'php'), ('fpm', 'php-fpm')]:
                name = f'php-{v}-{sapi}-macos-aarch64.tar.gz'
                if name != meta[sapi]['file']:
                    raise ValueError('Inconsistent PHP metadata')
                assets.append((PHP_URL + name, meta[sapi]['sha256'], binary))
            return old, v, assets
        if key == 'composer':
            return old, json.loads(fetch('https://getcomposer.org/versions'))['stable'][0]['version'], []
        repo = 'caddyserver/caddy' if key == 'caddy' else 'axllent/mailpit'
        meta = json.loads(fetch('https://api.github.com/repos/' + repo + '/releases/latest'))
        v = meta['tag_name'].lstrip('v')
        name = f'caddy_{v}_mac_arm64.tar.gz' if key == 'caddy' else 'mailpit-darwin-arm64.tar.gz'
        digest = next(x['digest'] for x in meta['assets'] if x['name'] == name)
        return old, v, [(f'https://github.com/{repo}/releases/download/v{v}/{name}', digest.removeprefix('sha256:'), key)]

    def stage(self, key, old, new, assets, digest, progress):
        if not compatible(key, old, new) or self.version(key) != old:
            raise ValueError('Version changed or incompatible; check again.')
        if key.startswith('node'):
            name = f'node-v{new}-darwin-arm64.tar.gz'
            url = NODE_URL + f'v{new}/'
            hashes = fetch(url + 'SHASUMS256.txt').splitlines()
            sha = next(line.split()[0] for line in hashes if line.split()[-1] == name)
            assets = [(url + name, sha, 'node')]
        if key == 'composer':
            url = f'https://getcomposer.org/download/{new}/composer.phar'
            assets = [(url, fetch(url + '.sha256sum').split()[0], key)]
        if key in DB or key == 'dnsmasq':
            assets = [(None, digest, 'pack')]
        slot = uuid.uuid4().hex
        dest = self.root / 'Runtimes' / slot
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            root = Path(tmp)
            for url, sha, member in assets:
                if not re.fullmatch('[a-f0-9]{64}', sha):
                    raise ValueError('A trusted SHA-256 digest is required.')
                archive = root / 'payload'
                if url:
                    progress('Downloading ' + LABELS[key])
                    sp.run(['/usr/bin/curl', '-q', '--proto', '=https', '-fsSL', '--max-time', '300',
                            '-o', archive, url], check=True, stdin=sp.DEVNULL)
                else:
                    shutil.copyfile(self.inbox / f'{key}-{new}.tar.gz', archive)
                progress('Verifying SHA-256 · ' + LABELS[key])
                with archive.open('rb') as f:
                    if hashlib.file_digest(f, 'sha256').hexdigest() != sha:
                        raise ValueError('SHA-256 mismatch; nothing activated.')
                if member == 'composer':
                    archive.rename(root / key)
                    (root / key).chmod(0o755)
                else:
                    with tarfile.open(archive) as tar:
                        if member in ('node', 'pack'):
                            staging = root / 'unpack'
                            tar.extractall(staging, filter='data')
                            src = staging / (f'node-v{new}-darwin-arm64' if member == 'node' else key)
                            if src.is_symlink():
                                raise ValueError('Invalid package root')
                            src.rename(root / key)
                            shutil.rmtree(staging)
                        else:
                            target = root / key / member if key.startswith('php') else root / key
                            target.parent.mkdir(exist_ok=True)
                            with tar.extractfile(member) as f, target.open('wb') as out:
                                shutil.copyfileobj(f, out)
                            target.chmod(0o755)
                    archive.unlink()
            if self.version(key, root) != new:
                raise ValueError('Downloaded version does not match the approved version.')
            root.rename(dest)
        return dict(slot=slot, version=new, previous=self.active.get(key))
