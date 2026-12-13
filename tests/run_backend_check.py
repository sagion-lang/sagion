#!/usr/bin/env python3
"""Stage 4 slice 2 check: the back-end written in Sagion (compiler/backend.sion).

Contract (DESIGN-stage4-slice2.md; slice 2b completed the surface):
- Corpus: the native harness's PARITY cases (+ COMPILE_ERRORS and
  RUNTIME_ERRORS) and the check-local cases below (the stage2
  capstone, module-cycle and re-execution fixtures, and the
  dynamic-escape shapes probed against both engines).
- For each parity case: the back-end runs hosted on the seed
  interpreter AND compiled natively by sagionc; the two emitted
  output.ll files must be byte-identical; the IR is assembled with
  clang, linked with runtime.c, run, and its stdout must equal the
  seed interpreter's stdout on the same source, byte for byte.
- COMPILE_ERRORS: the back-end must reject with the same error code
  (or BACKEND-UNSUPPORTED for the function-value case).
Run: python3 tests/run_backend_check.py"""
import importlib.util
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import sagion as seed  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "nat", os.path.join(HERE, "run_native_tests.py"))
nat = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nat)

BACKEND = os.path.join(ROOT, "compiler", "backend.sion")
RUNTIME = os.path.join(ROOT, "runtime.c")
BAD_KINDS = set()


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def ast_kinds(src):
    prog = seed.Parser(seed.tokenize(src)).parse()
    kinds = set()
    use_mods = set()

    def walk_uses(n):
        if n.kind == "use":
            use_mods.add(n.mod)
        for v in vars(n).values():
            if hasattr(v, "kind"):
                walk_uses(v)
            elif isinstance(v, (list, tuple)):
                for c in v:
                    if hasattr(c, "kind"):
                        walk_uses(c)
                    elif isinstance(c, (list, tuple)):
                        for cc in c:
                            if hasattr(cc, "kind"):
                                walk_uses(cc)
    walk_uses(prog)
    kinds |= {"use:" + m for m in use_mods}

    def walk(n):
        kinds.add(n.kind)
        for v in vars(n).values():
            if hasattr(v, "kind"):
                walk(v)
            elif isinstance(v, (list, tuple)):
                for c in v:
                    if hasattr(c, "kind"):
                        walk(c)
                    elif isinstance(c, (list, tuple)):
                        for cc in c:
                            if hasattr(cc, "kind"):
                                walk(cc)
            elif isinstance(v, dict):
                for c in v.values():
                    if hasattr(c, "kind"):
                        walk(c)

    walk(prog)
    return kinds


def case_source(name, src):
    if name == "hello":
        with open(os.path.join(ROOT, "examples", "hello_tour.sion")) as f:
            return f.read()
    if isinstance(src, str) and src.startswith("FIXTURE:"):
        with open(os.path.join(ROOT, "tests", "fixtures", src[8:], "main.sion")) as f:
            return f.read()
    if src is None:
        with open(os.path.join(HERE, "native", "t1.sion")) as f:
            return f.read()
    if src == "FILE:probe4":
        with open(os.path.join(HERE, "native", "probe4.sion")) as f:
            return f.read()
    if src == "FILE:own":
        with open(os.path.join(HERE, "native", "own.sion")) as f:
            return f.read()
    return src


def backend_run(host, workdir, args=()):
    """Run the back-end in workdir (input.sion already there).
    Returns (proc, ok) where ok means output.ll was produced."""
    ll = os.path.join(workdir, "output.ll")
    if os.path.exists(ll):
        os.unlink(ll)
    if host == "seed":
        r = run(["python3", os.path.join(ROOT, "sagion.py"), "run", BACKEND]
                + list(args), cwd=workdir)
    else:
        r = run([host] + list(args), cwd=workdir)
    return r, os.path.exists(ll)


def main():
    passed = failed = 0
    notes = []
    tmp = tempfile.mkdtemp(prefix="oneback_")
    # build the natively-hosted back-end once
    backbin = os.path.join(tmp, "backend.bin")
    c = run([os.path.join(ROOT, ".venv", "bin", "python"),
             os.path.join(ROOT, "sagionc.py"), "build", BACKEND, "-o", backbin])
    if c.returncode != 0:
        print("FAIL: sagionc cannot build backend.sion:\n" + c.stderr[:600])
        return 1

    cases = []
    for name, src in nat.PARITY.items():
        cases.append((name, case_source(name, src), "parity"))
    for name, (src, want_out, code, want_rc) in nat.RUNTIME_ERRORS.items():
        cases.append((name, src, ("runtime", want_out, code, want_rc)))

    # ---- check-local cases (slice 2b extension) ----
    def read(rel):
        with open(os.path.join(ROOT, rel)) as f:
            return f.read()

    counter = read("tests/fixtures/modstate/counter.sion")
    LOCAL_EXTRAS = {
        "stage2cap": {"lib/mathx.sion": read("lib/mathx.sion"),
                      "lib/textx.sion": read("lib/textx.sion")},
        "usetime": {"side.sion": read("tests/fixtures/usetime/side.sion")},
        "modcycle": {"amod.sion": read("tests/fixtures/cyc/amod.sion"),
                     "bmod.sion": read("tests/fixtures/cyc/bmod.sion")},
        "esc_modvar": {"counter.sion": counter},
        "esc_modlist": {"counter.sion": counter},
        "esc_nscall": {"counter.sion": counter},
        "esc_funcread": {"counter.sion": counter},
    }
    cases.append(("stage2cap", read("tests/stage2.sion"), "parity"))
    cases.append(("usetime", read("tests/fixtures/usetime/main.sion"),
                  "parity"))
    cases.append(("modcycle", read("tests/fixtures/cyc/main.sion"),
                  ("runtime", "", "E404", 1)))
    cases.append(("esc_obj", """
kind Player:
    make start(name):
        this.name = name
    make label():
        give "P:" + this.name
ps = [Player("A")]
show ps[0].label()
d = {"p": Player("B")}
show d["p"].label()
""", "parity"))
    cases.append(("esc_modvar", """
use counter
ns = counter
show ns.count
""", "parity"))
    cases.append(("esc_modlist", """
use counter
box = [counter]
show box[0].next()
""", ("runtime", "", "E207", 1)))
    LOCAL_COMPILE = {
        # the seed runs these (it has function values); the native
        # profile refuses both at compile time with E901 (SS12.9
        # extraction boundary) — the back-end must refuse loudly
        # with the same code or BACKEND-UNSUPPORTED, on both hostings.
        "esc_nscall": ("""
use counter
ns = counter
show ns.next()
""", "E901"),
        "esc_funcread": ("""
use counter
f = counter.next
show f
""", "E901"),
    }

    for name, src, kind in cases:
        kinds = ast_kinds(src)
        fixture = None
        raw = nat.PARITY.get(name)
        if isinstance(raw, str) and raw.startswith("FIXTURE:"):
            fixture = raw[8:]
            fdir = os.path.join(ROOT, "tests", "fixtures", fixture)
            for fn in sorted(os.listdir(fdir)):
                if fn.endswith(".sion") and fn != "main.sion":
                    with open(os.path.join(fdir, fn)) as f:
                        kinds |= ast_kinds(f.read())
        eligible = not (kinds & BAD_KINDS)
        d = os.path.join(tmp, "case_" + name)
        os.makedirs(d)
        with open(os.path.join(d, "input.sion"), "w") as f:
            f.write(src)
        if fixture:
            import shutil
            fdir = os.path.join(ROOT, "tests", "fixtures", fixture)
            for fn in sorted(os.listdir(fdir)):
                if fn.endswith(".sion") and fn != "main.sion":
                    shutil.copy(os.path.join(fdir, fn),
                                os.path.join(d, fn))
        for rel, content in LOCAL_EXTRAS.get(name, {}).items():
            p = os.path.join(d, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write(content)
        r_seed, ok_seed = backend_run("seed", d)
        if not eligible:
            if not ok_seed and "BACKEND-UNSUPPORTED" in r_seed.stdout:
                print(f"PASS {name} (2b surface, refused loudly)")
                passed += 1
            else:
                print(f"FAIL {name}: 2b case not refused "
                      f"(ll={ok_seed}, out={r_seed.stdout[:120]!r})")
                failed += 1
            continue
        if not ok_seed:
            print(f"FAIL {name}: seed-hosted back-end produced no IR: "
                  f"{r_seed.stdout[:200]!r} {r_seed.stderr[:200]!r}")
            failed += 1
            continue
        with open(os.path.join(d, "output.ll"), "rb") as f:
            ll_seed = f.read()
        r_nat, ok_nat = backend_run(backbin, d)
        if not ok_nat:
            print(f"FAIL {name}: native-hosted back-end produced no IR: "
                  f"{r_nat.stdout[:200]!r} {r_nat.stderr[:200]!r}")
            failed += 1
            continue
        with open(os.path.join(d, "output.ll"), "rb") as f:
            ll_nat = f.read()
        if ll_seed != ll_nat:
            print(f"FAIL {name}: IR differs between hostings")
            failed += 1
            continue
        prog = os.path.join(d, "prog")
        cc = run(["clang", os.path.join(d, "output.ll"), RUNTIME,
                  "-O2", "-lm", "-o", prog])
        if cc.returncode != 0:
            print(f"FAIL {name}: clang rejected the IR: {cc.stderr[:300]}")
            failed += 1
            continue
        feed = nat.STDIN_CASES.get(name)
        got = run([prog], input=feed) if feed is not None else run([prog])
        if kind == "parity":
            want = run(["python3", os.path.join(ROOT, "sagion.py"), "run",
                        os.path.join(d, "input.sion")],
                       input=feed) if feed is not None else run(
                        ["python3", os.path.join(ROOT, "sagion.py"), "run",
                         os.path.join(d, "input.sion")])
            if got.stdout == want.stdout and got.returncode == 0:
                print(f"PASS {name} (dual-hosted IR identical, output "
                      f"matches seed, {len(got.stdout.splitlines())} lines)")
                passed += 1
            else:
                print(f"FAIL {name}:\n  compiled: {got.stdout!r} rc={got.returncode}"
                      f"\n  seed:     {want.stdout!r} rc={want.returncode}")
                failed += 1
        else:
            _, want_out, code, want_rc = kind
            if (got.stdout == want_out and code in got.stderr
                    and got.returncode == want_rc):
                print(f"PASS {name} (runtime {code}, exit {want_rc})")
                passed += 1
            else:
                print(f"FAIL {name}: {got.stdout!r} {got.stderr[:120]!r} "
                      f"rc={got.returncode}, want {want_out!r} {code} rc={want_rc}")
                failed += 1

    for name, (src, code) in nat.COMPILE_ERRORS.items():
        d = os.path.join(tmp, "cerr_" + name)
        os.makedirs(d)
        with open(os.path.join(d, "input.sion"), "w") as f:
            f.write(src)
        ok_all = True
        for host in ("seed", backbin):
            r, has_ll = backend_run(host, d)
            if (has_ll or r.returncode != 1 or r.stdout != ""
                    or (code not in r.stderr
                        and "BACKEND-UNSUPPORTED" not in r.stderr)):
                ok_all = False
        if ok_all:
            print(f"PASS {name} (rejected at compile time, {code}, "
                  f"stderr, exit 1, no IR, both hostings)")
            passed += 1
        else:
            print(f"FAIL {name}: compile-error contract broken")
            failed += 1

    for name, (src, code) in LOCAL_COMPILE.items():
        d = os.path.join(tmp, "lerr_" + name)
        os.makedirs(d)
        with open(os.path.join(d, "input.sion"), "w") as f:
            f.write(src)
        for rel, content in LOCAL_EXTRAS.get(name, {}).items():
            with open(os.path.join(d, rel), "w") as f:
                f.write(content)
        ok_all = True
        for host in ("seed", backbin):
            r, has_ll = backend_run(host, d)
            if (has_ll or r.returncode != 1 or r.stdout != ""
                    or (code not in r.stderr
                        and "BACKEND-UNSUPPORTED" not in r.stderr)):
                ok_all = False
        if ok_all:
            print(f"PASS {name} (escape shape refused, {code})")
            passed += 1
        else:
            print(f"FAIL {name}: escape shape not refused as {code}")
            failed += 1

    # ---- F4 golden diagnostics (slice 3): exact stderr line, exit
    # code, empty stdout, no output.ll -- on both hostings. These
    # lines are user-visible interface once the Sagion-written compiler
    # is the driver; changing one is a contract change.
    GOLDEN = {
        "golden_e302": ('x = 5\nx = "hi"\n', (),
                        "BACKEND-ERROR Line 2 [E302] - 'x' is a num - it "
                        "can't become a text (type locked at compile "
                        "time, SPEC SS7)\n"),
        "golden_e201": ("show nosuchname\n", (),
                        "BACKEND-ERROR Line 1 [E201] - 'nosuchname' isn't "
                        "made yet. Make it before you use it.\n"),
        "golden_e901": ("make square(v):\n    give v * v\n"
                        "make apply(f, v):\n    give f(v)\n"
                        "show apply(square, 3)\n", (),
                        "BACKEND-UNSUPPORTED Line 5: function values\n"),
        "golden_syntax": ("x = = 5\n", (),
                          "BACKEND-ERROR - syntax error: unexpected "
                          "token in atom\n"),
        "golden_usage": ("show 1\n", ("a", "b", "c"),
                         "BACKEND-ERROR Line 0 [E206] - usage: backend "
                         "[input.sion [output.ll]]\n"),
    }
    for name, (src, args, want_err) in GOLDEN.items():
        d = os.path.join(tmp, name)
        os.makedirs(d)
        with open(os.path.join(d, "input.sion"), "w") as f:
            f.write(src)
        ok_all = True
        detail = ""
        for host in ("seed", backbin):
            r, has_ll = backend_run(host, d, args)
            if (has_ll or r.returncode != 1 or r.stdout != ""
                    or r.stderr != want_err):
                ok_all = False
                detail = (f"host={host} rc={r.returncode} ll={has_ll} "
                          f"stdout={r.stdout[:80]!r} "
                          f"stderr={r.stderr[:160]!r}")
        if ok_all:
            print(f"PASS {name} (golden diagnostic, both hostings)")
            passed += 1
        else:
            print(f"FAIL {name}: {detail}")
            failed += 1

    for n in notes:
        print("NOTE", n)
    print(f"{passed} passed, {failed} failed, {passed + failed} total")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
