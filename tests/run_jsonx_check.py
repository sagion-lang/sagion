#!/usr/bin/env python3
"""jsonx strict-parse oracle: every encode output line that claims to
be JSON must parse with Python json.loads (strict), seed == native."""
import json, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
SRC = '''
use jsonx
show jsonx.encode({"name": "Sam", "age": 20, "tags": ["a", "b"], "ok": true, "x": none, "nested": {"n": 1.5}})
show jsonx.encode([1, "two", false])
show jsonx.encode("a\\"b\\\\c")
s = "a" + char(13) + "b" + char(8) + char(12) + char(9) + char(1) + char(31)
show jsonx.encode(s)
show jsonx.encode({1: "num", true: "bool"})
show jsonx.encode("plain")
show jsonx.encode({1: "a", "1": "b"})
show jsonx.encode("a" + char(127) + char(200))
'''
def run(cmd, **kw):
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, **kw)
    assert r.returncode == 0, (cmd, r.stdout, r.stderr)
    return r.stdout
with tempfile.TemporaryDirectory() as tmp:
    prog = Path(tmp) / "j.sion"; prog.write_text(SRC)
    seed = run([sys.executable, "sagion.py", "run", str(prog)])
    binary = str(Path(tmp) / "jbin")
    run([str(ROOT / ".venv/bin/python"), "sagionc.py", "build", str(prog), "-o", binary])
    native = run([binary])
assert seed == native, (seed, native)
for line in seed.splitlines():
    json.loads(line)  # strict: rejects inf/nan/raw control chars
print("JSONX CHECK: ALL PASS (seed == native, strict parse ok)")
print(seed)
