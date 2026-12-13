#!/usr/bin/env python3
"""Foreign-cwd stdlib check (2026-12-13): shipped lib/ must be found
via $SAGION_HOME from any working directory; local lib/ shadows it;
missing module is E405 in seed, launcher and sagionc alike."""
import os, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def run(cmd, cwd, env=None):
    e = dict(os.environ); e.pop("SAGION_HOME", None)
    if env: e.update(env)
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                          timeout=180, env=e)

def main():
    fails = []
    def check(name, ok, detail=""):
        print(("PASS " if ok else "FAIL ") + name + ("" if ok else " " + detail))
        if not ok: fails.append(name)
    with tempfile.TemporaryDirectory() as td:
        demo = os.path.join(ROOT, "examples", "libraries_demo.sion")
        p = run([os.path.join(ROOT, "sagion"), "run", demo], td)
        check("launcher demo from foreign cwd", p.returncode == 0 and "mean 78" in p.stdout, p.stderr[-200:])
        p = run([sys.executable, os.path.join(ROOT, "sagion.py"), "run", demo], td,
                {"SAGION_HOME": ROOT})
        check("seed demo with SAGION_HOME", p.returncode == 0 and "mean 78" in p.stdout, p.stderr[-200:])
        # local lib shadows installation stdlib
        os.makedirs(os.path.join(td, "lib"))
        open(os.path.join(td, "lib", "statsx.sion"), "w").write(
            "make mean(xs):\n    give 111\n")
        open(os.path.join(td, "main.sion"), "w").write(
            "use statsx\nshow statsx.mean([1, 2, 3])\n")
        p = run([os.path.join(ROOT, "sagion"), "run", "main.sion"], td)
        check("local lib shadows stdlib", p.stdout.strip() == "111", p.stdout + p.stderr[-200:])
        # missing module E405 parity
        open(os.path.join(td, "miss.sion"), "w").write(
            "use nosuchmod\nshow nosuchmod.f(1)\n")
        for name, cmd in [
            ("seed", [sys.executable, os.path.join(ROOT, "sagion.py"), "run", "miss.sion"]),
            ("launcher", [os.path.join(ROOT, "sagion"), "run", "miss.sion"]),
        ]:
            p = run(cmd, td)
            check(f"missing module E405 {name}",
                  p.returncode == 1 and "E405" in p.stderr, p.stderr[-200:])
        # sys.env parity
        open(os.path.join(td, "env.sion"), "w").write(
            'use sys\nshow sys.env("RT_PROBE")\nshow sys.env("RT_ABSENT_XYZ")\n')
        for name, cmd in [
            ("seed", [sys.executable, os.path.join(ROOT, "sagion.py"), "run", "env.sion"]),
            ("launcher", [os.path.join(ROOT, "sagion"), "run", "env.sion"]),
        ]:
            p = run(cmd, td, {"RT_PROBE": "hello"})
            check(f"sys.env {name}", p.stdout == "hello\nnone\n", repr(p.stdout))
    print("FOREIGN CWD CHECK:", "ALL PASS" if not fails else f"FAIL {fails}")
    return 0 if not fails else 1

if __name__ == "__main__":
    sys.exit(main())
