import subprocess as sp, hashlib, concurrent.futures, json, re, tarfile, zipfile, os, shutil
from pathlib import Path as P

os.environ["MACOSX_DEPLOYMENT_TARGET"] = "15.0"
cache = P(".downloads")
cache.mkdir(exist_ok=True)
out = P("tools")
licenses = out / "Notices"
licenses.mkdir(exist_ok=True)
manifest = {}


def fetch(url, check=None):
    target = cache / url.split("/")[-1]
    if not target.exists():
        temp = target.with_suffix(target.suffix + ".partial")
        sp.run(
            ["curl", "--retry", "2", "--max-time", "200", "-fsSL", url, "-o", temp],
            check=True,
        )
        temp.rename(target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    if check and digest != check:
        raise ValueError(url + " checksum mismatch")
    manifest[url] = digest
    return target


def php(i):
    base = "https://dl.static-php.dev/v3/php-bin/bulk/"
    data = json.loads(fetch(base + f"version_8{i}.json").read_text())["artifacts"][
        "macos-aarch64"
    ]
    for sapi, key in [("cli", "php"), ("fpm", "php-fpm")]:
        meta = data[sapi]
        arc = fetch(base + meta["file"], meta["sha256"])
        target = out / f"php8{i}" / key
        target.parent.mkdir(exist_ok=True)
        with tarfile.open(arc) as t:
            target.write_bytes(t.extractfile(key).read())
        target.chmod(0o755)
        print(target, flush=True)


def extras():
    for name, url, digest in [
        (
            "node22",
            "https://nodejs.org/dist/v22.24.0/node-v22.24.0-darwin-arm64.tar.gz",
            "3c50870c74752340f1413be9b5005f1b1d71dbbe8e1a890a9425568614a75b5b",
        ),
        (
            "mysql",
            "https://cdn.mysql.com/Downloads/MySQL-8.4/mysql-8.4.13-macos15-arm64.tar.gz",
            "f324f8950e24d4147470bbc6a6ef0b90ef93b91d3fc74154b3d2ba085b44912a",
        ),
    ]:
        arc = fetch(url, digest)
        (out / name).mkdir(exist_ok=True)
        sp.run(
            ["tar", "-xf", arc, "-C", out / name, "--strip-components", "1"], check=True
        )
    for name, url, digest in [
        (
            "caddy",
            "https://github.com/caddyserver/caddy/releases/download/v2.11.9/caddy_2.11.9_mac_arm64.tar.gz",
            "d075afc620376679a77b453399bf7ada264cab3280b2833e4ed1372abc0c1c13",
        ),
        (
            "mailpit",
            "https://github.com/axllent/mailpit/releases/download/v1.35.1/mailpit-darwin-arm64.tar.gz",
            "b4a10f859ceaef30f19aa320571a4ea0c885d127e67dcede2bb4da66dd15443a",
        ),
    ]:
        sp.run(["tar", "-xf", fetch(url, digest), "-C", out, name], check=True)


def node():
    file = "node-v24.24.0-darwin-arm64.tar.gz"
    arc = fetch(
        "https://nodejs.org/dist/v24.24.0/" + file,
        "a729e07b7a04780eaf657544ab0a6d6c25a64a06f835cbc4caf50d9fe4126e14",
    )
    (out / "node24").mkdir(exist_ok=True)
    sp.run(
        ["tar", "-xzf", arc, "-C", out / "node24", "--strip-components", "1"],
        check=True,
    )
    f = fetch(
        "https://getcomposer.org/download/2.11.4/composer.phar",
        "564e8ef1c09f08d3e3244b652e61379ee5153a8ea014debce0490ac9f81ec8de",
    )
    shutil.copy(f, out / "composer")
    (out / "composer").chmod(0o755)


def compile_tools():
    for name, url, digest in [
        (
            "dnsmasq-2.93",
            "https://thekelleys.org.uk/dnsmasq/dnsmasq-2.93.tar.gz",
            "cc967771abdafeb43d10db18932d6b59fd4bed2c69c22acf8cb96aff6920d55f",
        ),
        (
            "valkey-9.2.2",
            "https://github.com/valkey-io/valkey/archive/refs/tags/9.2.2.tar.gz",
            "3f9c5968701a17f16497f77396e2d1ea658c65533a455a0584d7d93fb6c072c8",
        ),
    ]:
        arc = fetch(url, digest)
        sp.run(["tar", "-xzf", arc, "-C", cache], check=True)
        src = cache / name
        dns = name.startswith("dns")
        with (cache / (name + ".log")).open("w") as f:
            sp.run(
                ["make", "-j4"]
                + ([] if dns else ["valkey-server", "valkey-cli", "BUILD_TLS=no"]),
                cwd=src,
                stdout=f,
                stderr=sp.STDOUT,
                check=True,
            )
        for binary in (["dnsmasq"] if dns else ["valkey-server", "valkey-cli"]):
            shutil.copy(src / "src" / binary, out / binary)
        for f in src.glob("COPYING*"):
            shutil.copy(f, licenses / (name + "-" + f.name))


def pg():
    url = "https://repo.maven.apache.org/maven2/io/zonky/test/postgres/embedded-postgres-binaries-darwin-arm64v8/18.7.0/embedded-postgres-binaries-darwin-arm64v8-18.7.0.jar"
    arc = fetch(url)
    assert (
        hashlib.sha1(arc.read_bytes()).hexdigest()
        == fetch(url + ".sha1").read_text().strip()
    )
    with zipfile.ZipFile(arc) as z:
        name = next(
            x for x in z.namelist() if x.endswith(".txz") or x.endswith(".tar.xz")
        )
        (cache / "pg.txz").write_bytes(z.read(name))
    (out / "pg").mkdir(exist_ok=True)
    sp.run(["tar", "-xf", cache / "pg.txz", "-C", out / "pg"], check=True)


def notices():
    base = "https://dl.static-php.dev/v3/php-bin/bulk/license/"
    html = sp.check_output(["curl", "-fsSL", base], text=True)

    def get(name):
        shutil.copy(fetch(base + name), licenses / name)

    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        list(pool.map(get, re.findall(r'license/([\w.\-]+\.txt)"', html)))
    for name, url in [
        ("composer", "composer/composer/2.11.4/LICENSE"),
        ("mailpit", "axllent/mailpit/v1.35.1/LICENSE"),
        ("caddy", "caddyserver/caddy/v2.11.9/LICENSE"),
        ("postgres", "postgres/postgres/REL_18_STABLE/COPYRIGHT"),
    ]:
        sp.run(
            [
                "curl",
                "-fsSL",
                "https://raw.githubusercontent.com/" + url,
                "-o",
                licenses / (name + ".txt"),
            ],
            check=True,
        )


with concurrent.futures.ThreadPoolExecutor(7) as pool:
    tasks = [pool.submit(php, i) for i in range(4, 6)] + [
        pool.submit(fn) for fn in [node, compile_tools, pg, notices, extras]
    ]
    for job in concurrent.futures.as_completed(tasks):
        job.result()
(cache / "hashes.json").write_text(json.dumps(manifest, indent=2))
