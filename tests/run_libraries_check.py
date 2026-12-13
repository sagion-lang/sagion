#!/usr/bin/env python3
"""Library + 100-user synthetic field-test check.

Runs the demo, the 89-check library suite, and the field-test analysis
on both engines (seed interpreter and native compiler) and requires
byte-identical stdout. The field test uses synthetic users only; it is
a load/coverage harness, not evidence from real people.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROGRAMS = [
    "examples/libraries_demo.sion",
    "tests/libraries_test.sion",
    "tests/field_test.sion",
]


def run(cmd):
    result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        print("FAILED:", " ".join(cmd))
        print(result.stdout)
        print(result.stderr, file=sys.stderr)
        sys.exit(1)
    return result.stdout


def main():
    python = ROOT / ".venv" / "bin" / "python"
    compiler_python = str(python) if python.exists() else sys.executable
    for program in PROGRAMS:
        seed_out = run([sys.executable, "sagion.py", "run", program])
        with tempfile.TemporaryDirectory() as tmp:
            binary = str(Path(tmp) / "program_bin")
            run([compiler_python, "sagionc.py", "build", program, "-o", binary])
            native_out = run([binary])
        if seed_out != native_out:
            print(f"MISMATCH: {program}")
            print("--- seed ---")
            print(seed_out)
            print("--- native ---")
            print(native_out)
            sys.exit(1)
        print(f"OK {program} ({len(seed_out.splitlines())} lines, seed == native)")
    print("LIBRARIES CHECK: ALL PASS")


if __name__ == "__main__":
    main()
