#!/usr/bin/env python3
"""Wasm check: build hello + the feature tour to wasm32-wasi and run
them under Node's WASI, comparing output with the seed interpreter."""
import os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RUNNER = os.path.join(tempfile.gettempdir(), "sagion_wasi_runner.mjs")
with open(RUNNER, "w") as f:
    f.write('''import { WASI } from "node:wasi";
import { readFile } from "node:fs/promises";
const wasi = new WASI({ version: "preview1", returnOnExit: true, args: ["prog.wasm"] });
const mod = await WebAssembly.compile(await readFile(process.argv[2]));
const inst = await WebAssembly.instantiate(mod, wasi.getImportObject());
process.exit(wasi.start(inst));
''')

def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)

def main():
    passed = failed = 0
    tmp = tempfile.mkdtemp(prefix="onewasm_")
    for name, src in [("hello", os.path.join(ROOT, "examples", "hello_tour.sion")),
                      ("tour", os.path.join(HERE, "native", "t1.sion"))]:
        wasm = os.path.join(tmp, name + ".wasm")
        c = run([os.path.join(ROOT, ".venv", "bin", "python"), os.path.join(ROOT, "sagionc.py"),
                 "build", src, "--target", "wasm", "-o", wasm])
        if c.returncode != 0:
            print(f"FAIL {name}: wasm build failed: {c.stderr.strip()[:200]}"); failed += 1; continue
        n = run(["node", "--experimental-wasi-unstable-preview1", RUNNER, wasm])
        i = run(["python3", os.path.join(ROOT, "sagion.py"), "run", src])
        if n.stdout == i.stdout and n.returncode == 0:
            print(f"PASS {name} (wasm == interpreter, {len(n.stdout.splitlines())} lines)"); passed += 1
        else:
            print(f"FAIL {name}:\n  wasm:        {n.stdout!r} rc={n.returncode}\n  interpreter: {i.stdout!r}")
            failed += 1
    # push compiles and runs under wasm (shared list codegen).
    psrc = os.path.join(tmp, "push.sion")
    with open(psrc, "w") as f:
        f.write("rows = []\ni = 0\nrepeat when i < 1000:\n"
                "    push(rows, i)\n    i += 1\n"
                "push(rows, \"end\")\nshow len(rows)\n"
                "show rows[999]\nshow rows[1000]\n")
    wasm = os.path.join(tmp, "push.wasm")
    c = run([os.path.join(ROOT, ".venv", "bin", "python"),
             os.path.join(ROOT, "sagionc.py"), "build", psrc,
             "--target", "wasm", "-o", wasm])
    if c.returncode != 0:
        print(f"FAIL push: wasm build failed: {c.stderr.strip()[:200]}"); failed += 1
    else:
        n = run(["node", "--experimental-wasi-unstable-preview1", RUNNER, wasm])
        i = run(["python3", os.path.join(ROOT, "sagion.py"), "run", psrc])
        if n.stdout == i.stdout and n.returncode == 0:
            print("PASS push (wasm == interpreter)"); passed += 1
        else:
            print(f"FAIL push:\n  wasm:        {n.stdout!r} rc={n.returncode}\n  interpreter: {i.stdout!r}")
            failed += 1
    # use sys is refused under the wasm profile (slice 3 F3).
    src = os.path.join(tmp, "sysuse.sion")
    with open(src, "w") as f:
        f.write("use sys\nshow sys.args()\n")
    c = run([os.path.join(ROOT, ".venv", "bin", "python"),
             os.path.join(ROOT, "sagionc.py"), "build", src,
             "--target", "wasm", "-o", os.path.join(tmp, "sysuse.wasm")])
    if c.returncode == 1 and "E901" in c.stderr and "use sys" in c.stderr:
        print("PASS sysuse (use sys refused E901 under wasm)"); passed += 1
    else:
        print(f"FAIL sysuse: rc={c.returncode} stderr={c.stderr.strip()[:160]!r}")
        failed += 1
    print(f"{passed} passed, {failed} failed, {passed + failed} total")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
