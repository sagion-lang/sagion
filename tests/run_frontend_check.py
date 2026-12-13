#!/usr/bin/env python3
"""Stage 4 slice 1 check: for every .sion file in the corpus, three dumps
must be byte-identical:
  (a) tools/ast_dump.py   — the seed parser's reference dump
  (b) frontend.sion on the seed interpreter
  (c) frontend.sion compiled natively (build/frontend.bin), if built
Run from the project root. Native leg is skipped when the binary is absent.
"""
import glob
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Pinned divergences (SPEC SS12.2): the native profile's integers are
# signed 64-bit, the seed's are arbitrary precision. probe1.sion's
# 100000000000000000000 literal is exact in the seed; through the
# front-end's num() it arrives as a float natively. Each entry maps a
# corpus path to the exact (dump line, reference text, native text)
# mismatches tolerated -- anything else still fails.
KNOWN_DIVERGENCES = {
    "tests/native/probe1.sion": [
        (55, "    num@11 val=100000000000000000000", "    num@11 val=1e+20"),
    ],
}


def corpus():
    files = []
    for pat in ("examples/*.sion", "tests/*.sion", "tests/native/*.sion",
                "tests/fixtures/**/*.sion", "lib/*.sion", "tools/*.sion",
                "compiler/*.sion"):
        files += glob.glob(os.path.join(ROOT, pat), recursive=True)
    return sorted(set(files))


def run(cmd, cwd):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=300)
    return r.returncode, r.stdout, r.stderr


def main():
    frontend = os.path.join(ROOT, "compiler", "frontend.sion")
    dumper = os.path.join(ROOT, "tools", "ast_dump.py")
    native_bin = os.path.join(ROOT, "build", "frontend.bin")
    have_native = os.path.exists(native_bin)
    passed = failed = 0
    failures = []
    for path in corpus():
        rel = os.path.relpath(path, ROOT)
        rc, ref, err = run(["python3", dumper, path], ROOT)
        if rc != 0:
            failures.append((rel, "reference dumper failed: " + err.strip()[:200]))
            failed += 1
            continue
        with tempfile.TemporaryDirectory() as td:
            shutil.copy(path, os.path.join(td, "input.sion"))
            rc, seed_out, err = run(["python3", os.path.join(ROOT, "sagion.py"), "run", frontend], td)
            legs = [("seed-run", rc, seed_out, err)]
            if have_native:
                rc2, nat_out, err2 = run([native_bin], td)
                legs.append(("native-run", rc2, nat_out, err2))
        ok = True
        for name, rcx, out, errx in legs:
            if rcx != 0:
                failures.append((rel, f"{name} exited {rcx}: {errx.strip()[:200]}"))
                ok = False
            elif out != ref:
                ref_lines, out_lines = ref.splitlines(), out.splitlines()
                diffs = [(i + 1, a, b) for i, (a, b) in enumerate(zip(ref_lines, out_lines)) if a != b]
                if len(ref_lines) != len(out_lines):
                    diffs.append((0, f"{len(ref_lines)} lines", f"{len(out_lines)} lines"))
                pinned = KNOWN_DIVERGENCES.get(rel, []) if name == "native-run" else []
                if diffs and all(d in pinned for d in diffs):
                    print(f"NOTE {rel}: {len(diffs)} pinned divergence(s) (SPEC SS12.2)")
                else:
                    d = diffs[0] if diffs else (0, "", "")
                    failures.append((rel, f"{name} dump mismatch at line {d[0]}: ref {d[1]!r} vs {name} {d[2]!r}"))
                    ok = False
        if ok:
            passed += 1
        else:
            failed += 1
    for rel, why in failures:
        print(f"FAIL {rel}: {why}")
    print(f"{passed} passed, {failed} failed, {passed + failed} total"
          + ("" if have_native else " (native leg skipped: build/frontend.bin absent)"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
