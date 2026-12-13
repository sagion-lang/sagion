#!/usr/bin/env python3
"""Stage 4 slice 3 check: the fixpoint (DESIGN-stage4-slice3.md).

Contract:
- Stage A: sagionc.py compiles compiler/backend.sion -> backendA.
- Stage B: backendA compiles backend.sion (as input.sion, frontlib.sion
  beside it) -> IR_B; IR_B assembled with runtime.c -> backendB, the
  self-compiled compiler. Its stdout must be exactly one line
  ("backend: wrote output.ll") -- speculative inference errors are
  recorded, never printed (the slice-3 noise-leak pin).
- Stage C: backendB compiles backend.sion -> IR_C. Fixpoint:
  IR_B == IR_C byte for byte, stdout again exactly one line.
- Corpus spot cases compiled by backendB (the self-compiled
  compiler), assembled, run, stdout equal to the seed's; plus one
  compile-error case rejected by backendB with a single diagnostic
  line, non-zero exit, and no output.ll.

This is slow by nature (the compiler compiling itself twice):
several minutes. Run: python3 tests/run_fixpoint_check.py"""
import os
import shutil
import subprocess
import sys
import hashlib
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BACKEND = os.path.join(ROOT, "compiler", "backend.sion")
FRONTLIB = os.path.join(ROOT, "compiler", "frontlib.sion")
RUNTIME = os.path.join(ROOT, "runtime.c")
VENV_PY = os.path.join(ROOT, ".venv", "bin", "python")

FAILURES = []


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f": {detail}"))
    if not ok:
        FAILURES.append(name)


def cc_cmd():
    if shutil.which("clang"):
        return ["clang"]
    if os.path.exists(VENV_PY):
        return [VENV_PY, "-m", "ziglang", "cc"]
    return None


def assemble(ir_path, out_path):
    cc = cc_cmd()
    if cc is None:
        return None
    return run(cc + [ir_path, RUNTIME, "-o", out_path, "-lm"])


def self_compile(compiler_bin, workdir):
    """Run a backend binary on backend.sion itself; return (proc, ir)."""
    os.makedirs(workdir, exist_ok=True)
    shutil.copy(BACKEND, os.path.join(workdir, "input.sion"))
    shutil.copy(FRONTLIB, os.path.join(workdir, "frontlib.sion"))
    t0 = time.time()
    p = run([compiler_bin], cwd=workdir)
    dt = time.time() - t0
    ir = None
    ir_path = os.path.join(workdir, "output.ll")
    if os.path.exists(ir_path):
        with open(ir_path, "rb") as f:
            ir = f.read()
    return p, ir, dt


SPOT = {
    "hello": (os.path.join(ROOT, "examples", "hello_tour.sion"), {}),
    "stage2cap": (os.path.join(ROOT, "tests", "stage2.sion"),
                  {"lib/mathx.sion": os.path.join(ROOT, "lib", "mathx.sion"),
                   "lib/textx.sion": os.path.join(ROOT, "lib", "textx.sion")}),
    "sibcall": (os.path.join(ROOT, "tests", "fixtures", "sibcall", "main.sion"),
                {"helper.sion": os.path.join(
                    ROOT, "tests", "fixtures", "sibcall", "helper.sion")}),
}


def main():
    if cc_cmd() is None:
        print("FAIL: no clang and no venv ziglang to assemble IR")
        return 1
    tmp = tempfile.mkdtemp(prefix="onefix_")
    print(f"workdir {tmp}; assembler: {' '.join(cc_cmd())}")

    # Stage A: sagionc builds the back-end.
    a_bin = os.path.join(tmp, "backendA.bin")
    t0 = time.time()
    p = run([VENV_PY, os.path.join(ROOT, "sagionc.py"), "build", BACKEND,
             "-o", a_bin])
    check("stageA sagionc builds backend.sion", p.returncode == 0,
          p.stderr[-300:])
    print(f"  stage A build {time.time() - t0:.1f}s")
    if FAILURES:
        return 1

    # Stage B: A compiles the compiler.
    p, ir_b, dt = self_compile(a_bin, os.path.join(tmp, "b"))
    check("stageB self-compile succeeds", p.returncode == 0 and ir_b,
          f"exit {p.returncode}, stdout tail {p.stdout[-200:]!r}")
    check("stageB stdout is one line",
          p.stdout == "backend: wrote output.ll\n",
          f"{len(p.stdout.splitlines())} lines")
    print(f"  stage B compile {dt:.1f}s, IR {len(ir_b or b'')} bytes")
    if FAILURES:
        return 1
    b_bin = os.path.join(tmp, "backendB.bin")
    cc = assemble(os.path.join(tmp, "b", "output.ll"), b_bin)
    check("stageB IR assembles", cc.returncode == 0, cc.stderr[-300:])
    if FAILURES:
        return 1

    # Stage C: B compiles the compiler; fixpoint byte-identity.
    p, ir_c, dt = self_compile(b_bin, os.path.join(tmp, "c"))
    check("stageC self-compile succeeds", p.returncode == 0 and ir_c,
          f"exit {p.returncode}, stdout tail {p.stdout[-200:]!r}")
    check("stageC stdout is one line",
          p.stdout == "backend: wrote output.ll\n",
          f"{len(p.stdout.splitlines())} lines")
    check("fixpoint IR_B == IR_C byte-identical", ir_b == ir_c,
          f"{len(ir_b or b'')} vs {len(ir_c or b'')} bytes")
    print(f"  stage C compile {dt:.1f}s")
    print(f"  IR_B sha256 {hashlib.sha256(ir_b or b'').hexdigest()}")
    print(f"  IR_C sha256 {hashlib.sha256(ir_c or b'').hexdigest()}")
    if FAILURES:
        return 1

    # Corpus spot cases through the self-compiled compiler.
    for name, (src_path, extras) in SPOT.items():
        d = os.path.join(tmp, "spot_" + name)
        os.makedirs(d, exist_ok=True)
        shutil.copy(src_path, os.path.join(d, "input.sion"))
        for rel, src in extras.items():
            dst = os.path.join(d, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy(src, dst)
        seed = run([sys.executable, os.path.join(ROOT, "sagion.py"),
                    "run", "input.sion"], cwd=d)
        comp = run([b_bin], cwd=d)
        ok = comp.returncode == 0 and \
            comp.stdout == "backend: wrote output.ll\n"
        if ok:
            cc = assemble(os.path.join(d, "output.ll"),
                          os.path.join(d, "prog.bin"))
            ok = cc.returncode == 0
            if ok:
                got = run([os.path.join(d, "prog.bin")], cwd=d)
                ok = got.stdout == seed.stdout and \
                    got.returncode == seed.returncode
                check(f"spot {name} via self-compiled compiler", ok,
                      f"seed {seed.stdout!r} got {got.stdout!r}")
                continue
        check(f"spot {name} via self-compiled compiler", False,
              f"compile exit {comp.returncode} {comp.stdout[-200:]!r}")

    # Compile-error case through B: single diagnostic, no IR.
    d = os.path.join(tmp, "spot_closure")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "input.sion"), "w") as f:
        f.write("make square(v):\n    give v * v\n"
                "make apply(f, v):\n    give f(v)\n"
                "show apply(square, 3)\n")
    comp = run([b_bin], cwd=d)
    check("spot closure_value rejected by self-compiled compiler",
          comp.returncode == 1
          and comp.stdout == ""
          and comp.stderr == "BACKEND-UNSUPPORTED Line 5: function values\n"
          and not os.path.exists(os.path.join(d, "output.ll")),
          f"exit {comp.returncode} stdout {comp.stdout!r} "
          f"stderr {comp.stderr!r}")
    # F4 golden through the self-compiled compiler (E302).
    d = os.path.join(tmp, "spot_golden_e302")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "input.sion"), "w") as f:
        f.write('x = 5\nx = "hi"\n')
    comp = run([b_bin], cwd=d)
    check("spot golden E302 via self-compiled compiler",
          comp.returncode == 1
          and comp.stdout == ""
          and comp.stderr == ("BACKEND-ERROR Line 2 [E302] - 'x' is a num"
                              " - it can't become a text (type locked at "
                              "compile time, SPEC SS7)\n")
          and not os.path.exists(os.path.join(d, "output.ll")),
          f"exit {comp.returncode} stderr {comp.stderr!r}")

    print(f"{'ALL PASS' if not FAILURES else 'FAILURES: ' + ', '.join(FAILURES)}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
