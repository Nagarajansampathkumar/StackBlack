"""A scan owns its installation recipes. The UI can only return opaque IDs."""
import json, os, re, shutil, subprocess as sp, time, uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from runtime_updates import DB, LABELS, NODE_URL, compatible, number
from tool_inventory import inspect, fetch, run

BREW = next((p for p in ['/opt/homebrew/bin/brew', '/usr/local/bin/brew'] if Path(p).is_file()), None)
SERVER = re.compile(r'^(postgresql|redis|mysql|mariadb|valkey|mongodb|cassandra|influxdb|cockroach|neo4j|elasticsearch|percona)(?:$|[@-])')


def backup(source, root, name):
    if not source.is_dir() or source.is_symlink() or any(x.is_symlink() for x in source.rglob('*')):
        raise ValueError('Missing or linked database directory. Manual backup required.')
    target = root / 'Backups' / (time.strftime('%Y%m%d-%H%M%S-') + name + '-' + uuid.uuid4().hex[:6])
    target.parent.mkdir(parents=True, exist_ok=True)
    sp.run(['/bin/cp', '-cR', source, target], check=True, stdin=sp.DEVNULL)
    if not any(target.iterdir()):
        raise ValueError('Empty backup; refused to update.')
    return target


class Updates:
    def __init__(self, tools, rust):
        self.tools, self.rust = tools, rust
        self.root = tools.root
        self.history = self.root / 'history.log'
        self.rows, self.commands, self.notes = [], {}, []
        self.checked = ''

    def snapshot(self):
        history = self.history.read_text(errors='replace').splitlines()[-25:] if self.history.exists() else []
        return dict(updates=self.rows, updateNotes=self.notes, checked=self.checked, history=history[::-1])

    def record(self, text):
        with self.history.open('a') as f:
            print(time.strftime('%Y-%m-%d %H:%M:%S') + '  ' + text.replace('\n', ' ')[:450], file=f)

    def add(self, group, name, old, new, recipe=None, bulk=False, note='', pack=False, undo=False):
        uid = uuid.uuid4().hex
        row = dict(id=uid, group=group, name=name, old=old, new=new, enabled=bool(recipe),
                   bulk=bulk and bool(recipe), note=note, pack=pack, undo=undo)
        self.rows.append(row)
        if recipe:
            self.commands[uid] = (row, recipe)

    def scan(self, progress):
        self.root.mkdir(parents=True, exist_ok=True)
        self.tools.inbox.mkdir(exist_ok=True)
        self.rows, self.commands, self.notes = [], {}, []
        self.checked = ''
        progress('Checking installed tools and release channels…')
        self.rust.discover()
        with ThreadPoolExecutor(8) as pool:
            reports = {p: pool.submit(inspect, p, True, self.tools) for p in ('Rust', 'Python', 'Homebrew')}
            nodes = pool.submit(lambda: json.loads(fetch(NODE_URL + 'index.json')))
            candidates = {k: pool.submit(self.tools.candidate, k) for k in LABELS if not k.startswith('node')}
            for key, label in LABELS.items():
                try:
                    old, new, assets = (self.tools.candidate(key, nodes.result()) if key.startswith('node')
                                        else candidates[key].result())
                    pack = key in DB or key == 'dnsmasq'
                    ok = compatible(key, old, new)
                    note = ('Local pack only · ' + key + '-VERSION.tar.gz' if pack else 'Verified download · runtime rollback')
                    if new != old and not ok:
                        note = 'Outside supported range or older than installed'
                    self.add('StackBlack', label, old, new, ('runtime', key, assets) if ok else None,
                             not pack and key != 'mailpit', note, pack)
                    if key in self.tools.active and key not in DB and key != 'mailpit':
                        prev = self.tools.active[key].get('previous')
                        prior = prev['version'] if prev else self.tools.version(key, self.tools.original)
                        self.add('Rollback', label, old, prior, ('rollback', key), undo=True,
                                 note='Restore previous runtime; dependent services restart.')
                except Exception as e:
                    self.notes.append(label + ': ' + str(e)[:150])
            for page, future in reports.items():
                try:
                    report = future.result()
                    self.notes.extend(report['notes'])
                    self.external(page, report)
                except Exception as e:
                    self.notes.append(page + ': ' + str(e)[:150])
        self.checked = time.strftime('%H:%M:%S')

    def external(self, page, report):
        latest = report['latest']
        if page == 'Rust':
            for key, t in self.rust.tools.items():
                old = t['rust']
                stable = key == 'stable-aarch64-apple-darwin'
                ok = stable and latest and compatible('rust', old, latest)
                self.add(page, key.split('-aarch64')[0], old, latest if stable else old,
                         ('rust', key) if ok else None, True, 'Stable + Cargo' if stable else 'Pinned · unchanged')
        elif page == 'Python':
            for title, path, status in report['versions']:
                source, old = title.split(' · ')
                if not status.startswith('Update available:') or source not in ('pyenv', 'uv'):
                    continue
                new = status.split()[-1]
                if not compatible('php', old, new):
                    continue
                exe = shutil.which(source, path='/opt/homebrew/bin:/usr/local/bin:' + str(Path.home()/'.local/bin'))
                if source == 'pyenv' and any(x[0] == 'pyenv · ' + new for x in report['versions']):
                    continue
                self.add(page, source + ' Python', old, new, (source, exe) if exe else None, source == 'uv',
                         'Install alongside; selection unchanged' if source == 'pyenv' else 'Upgrade this minor series')
        elif page == 'Homebrew' and BREW:
            old = report['versions'][0][0].split()[-1]
            if latest and compatible('brew', old, latest):
                self.add(page, 'Homebrew', old, latest, ('brew',), note='Refresh Brew and its package index')
            services = {x[0] for x in report['services']}
            for name, current, new in report['updates']:
                kind = report['kinds'].get(name)
                if not kind or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9@+._-]*', name):
                    continue
                db = bool(SERVER.match(name))
                service = name in services
                group = 'Brew services' if service else page
                note = 'Review individually · dependencies may change'
                recipe = ('package', name, kind, service, db)
                if db:
                    note = 'Cold backup required · restart if running'
                    if not (service and (name == 'redis' or re.fullmatch(r'postgresql@\d+', name))
                            and current.split('.')[0] == new.split('.')[0]):
                        note, recipe = 'Protected database · manual migration required', None
                elif service:
                    note = 'Restart if running'
                self.add(group, name, current, new, recipe, note=note)

    def command(self, *args, capture=False):
        env = dict(os.environ, PATH='/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin',
                   HOMEBREW_NO_ANALYTICS='1', HOMEBREW_NO_AUTO_UPDATE='1',
                   HOMEBREW_NO_INSTALL_CLEANUP='1', HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK='1',
                   GIT_TERMINAL_PROMPT='0')
        with (self.root / 'operations.log').open('a') as log:
            result = sp.run(args, cwd=self.root, env=env, stdin=sp.DEVNULL, text=True,
                            stdout=sp.PIPE if capture else log, stderr=log)
            if result.returncode:
                raise RuntimeError(f'{Path(args[0]).name} {args[1]} failed ({result.returncode}); see operations.log')
            return result.stdout

    def package(self, row, name, kind, service, db, progress):
        # Recheck the package identity and constraints before any stop.
        candidates = json.loads(run(BREW, 'outdated', '--json=v2', timeout=60))[kind]
        if not any(x['name'] == name and not x.get('pinned') and str(x['current_version']) == row['new']
                   and ', '.join(x['installed_versions']) == row['old'] for x in candidates):
            raise ValueError('Homebrew metadata changed. Check again.')
        flags = ['--formula'] if kind == 'formulae' else ['--cask', '--require-sha', '--no-quit']
        plan = self.command(BREW, 'upgrade', '--dry-run', *flags, name, capture=True)
        if any(SERVER.match(line.split()[0]) and line.split()[0] != name for line in plan.splitlines() if line.strip()):
            raise ValueError('Plan includes another database. Review manually.')
        running = False
        if service:
            def info():
                return json.loads(run(BREW, 'services', 'info', name, '--json'))[0]
            status = info()
            running = status['running']
            if status.get('loaded') and not running:
                raise ValueError('Service state is ambiguous. Inspect it in Homebrew.')
        if db:
            prefix = Path(BREW).parent.parent
            data = prefix / 'var' / ('db/redis' if name == 'redis' else name)
            if name == 'redis':
                if not running or run(prefix/'bin/redis-cli', '-h', '127.0.0.1', '-p', '6379', 'CONFIG', 'GET', 'dir').splitlines()[-1] != str(data):
                    raise ValueError('Cannot verify Redis data directory. Manual update required.')
            elif (data / 'PG_VERSION').read_text().strip() != name.split('@')[1] or (running and str(data) not in status['command']):
                raise ValueError('Custom PostgreSQL cluster; update manually.')
        if running:
            progress('Stopping Homebrew ' + name)
            self.command(BREW, 'services', 'stop', name)
        try:
            if db:
                progress('Backing up ' + name)
                if info()['running'] or (data/'postmaster.pid').exists() or (name == 'redis' and sp.run(['/usr/sbin/lsof', '-nP', '-iTCP:6379', '-sTCP:LISTEN'], stdout=sp.DEVNULL).returncode == 0):
                    raise ValueError('Database is still running.')
                self.record('Backup: ' + str(backup(data, self.root, name)))
            progress('Downloading and installing ' + name)
            self.command(BREW, 'upgrade', *flags, name)
            installed = run(BREW, 'list', flags[0], '--versions', name).split()[1:]
            if row['new'] not in installed:
                raise ValueError('Installed version could not be confirmed. Check again.')
        finally:
            if running:
                progress('Restarting Homebrew ' + name)
                self.command(BREW, 'services', 'start', name)
                for _ in range(8):
                    time.sleep(1)
                    if info()['running']:
                        break
                else:
                    raise RuntimeError('Check Homebrew service startup: ' + name)

    def apply(self, ids, digest, progress, activate):
        if not ids or len(set(ids)) != len(ids) or any(uid not in self.commands for uid in ids):
            raise ValueError('Invalid or expired selection. Check again.')
        selected = [self.commands[uid] for uid in ids]
        if len(ids) > 1 and any(r['pack'] or r['undo'] or recipe[0] == 'brew' or
                                (recipe[0] == 'package' and recipe[-1]) for r, recipe in selected):
            raise ValueError('Install databases, local packs, rollbacks and Homebrew itself individually.')
        self.commands.clear()
        try:
            for i, (row, recipe) in enumerate(selected, 1):
                label = row['name'] + ' ' + row['old'] + ' → ' + row['new']
                def emit(text):
                    progress(f'{i}/{len(ids)} · {text}')
                emit(label)
                self.record('Started ' + label)
                op, *args = recipe
                new = row['new']
                if op == 'runtime':
                    key, assets = args
                    entry = self.tools.stage(key, row['old'], new, assets, digest, emit)
                    activate(key, entry, emit)
                elif op == 'rollback':
                    key = args[0]
                    activate(key, self.tools.active[key].get('previous'), emit)
                elif op == 'package':
                    self.package(row, *args, emit)
                elif op == 'brew':
                    self.command(BREW, 'update')
                    if number(run(BREW, '--version').splitlines()[0].split()[-1]) < number(new):
                        raise ValueError('Homebrew has not reached the advertised version.')
                elif op == 'rust':
                    if self.rust.jobs:
                        raise ValueError('Stop Rust projects first.')
                    self.command(self.rust.bin / 'rustup', 'update', 'stable', '--no-self-update')
                    self.rust.discover()
                    if number(self.rust.tools[args[0]]['rust']) < number(new):
                        raise ValueError('Stable Rust version was not confirmed.')
                elif op in ('pyenv', 'uv'):
                    if op == 'uv':
                        self.command(args[0], 'python', 'upgrade', new.rsplit('.', 1)[0])
                    else:
                        self.command(args[0], 'install', '-s', new)
                    from tool_inventory import python_versions
                    if not any(provider == op and version == new for provider, version, _ in python_versions()):
                        raise ValueError('Python release not available from this manager yet.')
                self.record('Verified ' + label)
            return 'Selected updates completed.'
        except Exception as exc:
            self.record('Stopped · ' + label + ': ' + str(exc))
            return 'Stopped at ' + label + ': ' + str(exc)
        finally:
            self.scan(progress)