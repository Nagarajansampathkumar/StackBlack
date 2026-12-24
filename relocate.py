import subprocess as sp, sys, os, shutil
from pathlib import Path as P

tools = P("tools").resolve()
dest = tools / "deps"
dest.mkdir(exist_ok=True)
seen = set()


def fix(p):
    p = p.resolve()
    if p in seen:
        return
    seen.add(p)
    opts = []
    libs = sp.check_output(
        ["otool", "-arch", "arm64", "-L", p], text=True
    ).splitlines()[1:]
    for line in libs:
        x = line.strip().split(" (compatibility")[0]
        if not x.startswith(("/opt/homebrew/", str(tools) + "/")):
            continue
        lib = P(x)
        t = dest / lib.name
        if lib.name == p.name and p.suffix == ".dylib":
            opts += ["-id", "@rpath/" + p.name]
            continue
        if not t.exists():
            shutil.copy2(lib, t)
        fix(t)
        opts += ["-change", x, "@loader_path/" + os.path.relpath(t, p.parent)]
    if opts:
        p.chmod(0o755)
        sp.run(["install_name_tool", *opts, p], check=True, stderr=sp.PIPE)
        sp.run(["codesign", "-fs", "-", p], check=True, stderr=sp.PIPE)


for arg in sys.argv[1:]:
    fix(P(arg))
print("Checked", len(seen), "Mach-O files")
