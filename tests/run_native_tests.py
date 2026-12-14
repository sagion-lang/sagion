#!/usr/bin/env python3
"""Native compiler tests (Stage 3 slice 1): output parity with the seed
interpreter, compile-time rejection cases, and runtime error behaviour.
Run: .venv/bin/python tests/run_native_tests.py"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable

PARITY = {
    "hello": "",  # examples/hello_tour.sion — the first Sagion program, compiled natively
    "fwdrec": """
make first(x):
    give second(x)["v"] + 1
make second(x):
    give {"v": x * 2}
show first(21)
""",
    "branchalloc": """
make pick(flag):
    xs = []
    when flag:
        loop c in ["a", "b"]:
            xs = xs + [c]
    give xs
show pick(true)
show pick(false)
""",
    "loopstack": """
total = 0
i = 0
repeat when i < 200000:
    total += 1
    i += 1
show total
loop n in range(200):
    loop m in range(200):
        total += 1
show total
""",
    "attemptloop": """
total = 0
i = 0
repeat when i < 100000:
    attempt:
        x = 10 / (i % 2)
        total += 1
    failed e:
        total += 1
    i += 1
show total
""",
    "methodloop": """
kind Counter:
    make start():
        this.n = 0
    make bump():
        this.n += 1
        give this.n
c = Counter()
i = 0
last = 0
repeat when i < 100000:
    last = c.bump()
    i += 1
show last
""",
    "loopwiden": """
make kids(x):
    give [x]
n = 5
acc = []
loop c in kids(n):
    acc = acc + [c]
show acc
""",
    "mixedconcat": """
d = {"v": 5}
c = d.v
acc = []
acc = acc + [c]
show acc
acc2 = [c]
acc2 = acc2 + [9]
show acc2
""",
    "braceesc": """
make chk(v):
    give v == "}"
show "a{{b}}c"
show "}}"
show chk("}}")
""",
    "bignum": """
show num("9223372036854775807")
show num("3.5")
show num("42")
""",
    "loopalist": """
make nd(k, line):
    give {"k": k, "line": line}
make getbody():
    m = nd("make", 2)
    give [m]
make parse_kind():
    body = getbody()
    methods = []
    loop s in body:
        methods = methods + [s]
    n = nd("kind", 1)
    n["methods"] = methods
    give n
r = parse_kind()
show len(r.methods)
show r.methods[0].k
""",
    "deforder": """
x = 5
make getx():
    give x
show getx()
make gety():
    give y
y = 7
show gety()
count = 0
make bump():
    count += 1
    give count
show bump()
show count
make setc():
    count = 99
setc()
show count
""",
    "modstate": "FIXTURE:modstate",
    "modcall": "FIXTURE:modcall",
    "defordermod": "FIXTURE:defordermod",
    "nonecmp": """
show "a" == none
show "a" != none
show none == none
show 5 == none
show true == none
show 2.5 == none
x = none
show x == none
xs = [1, 2]
show xs == none
""",
    "powerdict": """
use file
make rd():
    give {"src": file.read("/tmp/sagion_harness_power2.txt")}
file.write("/tmp/sagion_harness_power2.txt", "abc")
show rd()["src"]
""",
    "legacyfetch_caught": """
attempt:
    x = fetch "https://example.com" as json
    show "not reached"
failed e:
    show "caught"
show "after"
""",
    "attemptgiver": """
make f():
    attempt:
        give 1 / 0
    failed e:
        give -1
show f()
""",
    # Slice-3 self-compile finds. handlerlocal: a name first assigned
    # inside a failed handler has no slot in the final env (handler
    # scope is local); sagionc codegen crashed KeyError on the store.
    # namecollide: locals named like generated IR values (t1, retval,
    # a0, exit, entry) collided with the back-end's temp/param/label
    # names until they gained dots user names cannot contain.
    # sibcall: a module function calling a sibling by plain name was
    # emitted as a main-unit call (@sagion_fn_) by the back-end.
    "handlerlocal": """
attempt:
    show "hi"
failed e:
    bad = [][0]
show "done"
attempt:
    x = [][0]
failed e:
    y = 42
    show y
""",
    "namecollide": """
make f(a0):
    t1 = a0 + 1
    retval = t1 * 2
    exit = retval + 3
    entry = exit + 1
    give entry
show f(10)
""",
    "sibcall": "FIXTURE:sibcall",
    "moddefects": "FIXTURE:moddefects",
    # push builtin (2026-12-13): in-place append, alias-visible,
    # hetero widening of the whole alias group, returns none.
    # num(any) double-decref regression (2026-12-13, found by scaling probe)
    "numany": """
d = {"x": "42"}
n = num(d.x)
rows = []
push(rows, {"v": 1})
show n
show len(rows)
""",
    "pushbasic": """
xs = []
i = 0
repeat when i < 20000:
    push(xs, i)
    i += 1
show len(xs)
show sum(xs)
a = [1, 2]
b = a
push(b, 3)
show a
push(a, "x")
show b
push(b, none)
push(b, true)
show a
rows = []
loop j in range(3):
    push(rows, {"n": j})
show rows
x = push(rows, {"n": 3})
show x
show len(rows)
""",
    "pushmake": """
make build(n):
    xs = []
    loop i in range(n):
        push(xs, i * i)
    give xs
show build(5)
make add(xs, v):
    push(xs, v)
a = [1, 2]
add(a, 3)
show a
c = [1, "y"]
add(c, "z")
show c
kind Bag:
    make start():
        this.items = []
    make put(v):
        push(this.items, v)
    make show_items():
        show this.items
bag = Bag()
bag.put(1)
bag.put("x")
bag.show_items()
d = {"xs": [1, 2]}
push(d.xs, 3)
push(d.xs, "x")
show d.xs
""",
    # kind_of/code/char/fail + jsonx (2026-12-14 team verdict fix slice)
    "kindofall": """
show kind_of(2.5)
show kind_of(2)
show kind_of("x")
show kind_of(true)
show kind_of(none)
show kind_of([1, "a"])
show kind_of({"a": 1})
kind Dog:
    make start(n):
        this.n = n
show kind_of(Dog("R"))
show code("A")
show char(66)
attempt:
    fail("boom")
failed e:
    show e
big = 10.0
loop 400 times:
    big = big * 10
show big
show big - big
show 0 - big
""",
    "jsonxenc": """
use jsonx
show jsonx.encode({"name": "Sam", "tags": ["a", "b"], "ok": true, "x": none, "n": 1.5})
show jsonx.encode("a\\"b\\\\c")
s = "a" + char(13) + "b" + char(8) + char(12) + char(1) + char(31)
show jsonx.encode(s)
show jsonx.encode({1: "num", "1": "text"})
big = 10.0
loop 400 times:
    big = big * 10
attempt:
    show jsonx.encode(big)
failed e:
    show e
kind Dog:
    make start(n):
        this.n = n
attempt:
    show jsonx.encode(Dog("R"))
failed e:
    show e
attempt:
    show jsonx.encode({none: 1})
failed e:
    show e
deep = []
cur = deep
loop 300 times:
    nxt = []
    push(cur, nxt)
    cur = nxt
attempt:
    show jsonx.encode(deep)
failed e:
    show e
""",
    "jsonxdepth": 'use jsonx\nmake nest_dict(n):\n    d = {"a": 1}\n    loop n - 1 times:\n        d = {"a": d}\n    give d\nmake nest_list(n):\n    d = [1]\n    loop n - 1 times:\n        d = [d]\n    give d\nshow len(jsonx.encode(nest_dict(64)))\nattempt:\n    show jsonx.encode(nest_dict(65))\nfailed e:\n    show e\nshow len(jsonx.encode(nest_list(64)))\nattempt:\n    show jsonx.encode(nest_list(65))\nfailed e:\n    show e\nc = {"a": 1}\nc["self"] = c\nattempt:\n    show jsonx.encode(c)\nfailed e:\n    show e\nm = []\nd2 = {"x": m}\npush(m, d2)\nattempt:\n    show jsonx.encode(m)\nfailed e:\n    show e\nshow jsonx.encode({1: "a", "1": "b"})\nshow text(10000000000000000000.0)\n',
    "fmtbandexit": 'show text(9250000000000000000.0)\nshow text(9000000000000000000.0)\nuse sys\nbig = 10.0\nloop 400 times:\n    big = big * 10\nattempt:\n    sys.exit(big)\nfailed e:\n    show e\nattempt:\n    sys.exit(9250000000000000000.0)\nfailed e:\n    show e\nd = {"c": big}\nattempt:\n    sys.exit(d.c)\nfailed e:\n    show e\nshow "alive"\n',
    "pushmod": "FIXTURE:pushmod",
    # Global-symbol underscore-join: kinds m (method x_y) and m_x
    # (method y) both yielded @sagion_m_m_x_y; symbols are dot-joined
    # now (sagion_m.m.x_y), which user names cannot imitate.
    "kindunits": "FIXTURE:kindunits",
    # Kind redefinition in one unit (slice 3 review follow-up):
    # identity is (unit, name, occurrence), so the earlier instance
    # keeps the first kind's methods, as in the seed.
    "kindredef": """
kind Player:
    make label():
        give "first"
a = Player()
kind Player:
    make label():
        give "second"
b = Player()
show a.label()
show b.label()
""",
    # use sys (slice 3 F3): no arguments under the harness; error goes
    # to stderr (not compared here); exit(0) ends the program.
    "sysargs": """
use sys
show len(sys.args())
show sys.args()
sys.error("to stderr")
sys.exit(0)
show "unreached"
""",
    "kindcollide": """
kind m:
    make x_y():
        give 1
kind m_x:
    make y():
        give 2
a = m()
b = m_x()
show a.x_y()
show b.y()
""",
    # Slice 2b full-suite find: list concat in a loop leaked every
    # intermediate list (the concat paths never released the left
    # operand / the convert() boxes), so memory grew quadratically —
    # the natively compiled front-end ran out of memory parsing
    # compiler/backend.sion. These pin the shapes against both
    # under-release (leak) and over-release (UAF) regressions.
    "concatbuild": """
xs = []
i = 0
repeat when i < 3000:
    xs = xs + [{"t": "NAME", "v": "abcdef", "line": i}]
    i = i + 1
show len(xs)
show xs[2999]["v"]
show xs[0]["line"]
""",
    "concatnum": """
xs = []
i = 0
repeat when i < 3000:
    xs = xs + [1.5]
    i = i + 1
show len(xs)
show sum(xs)
""",
    "askline": """
name = ask "Your name?"
show "Hello, {name}"
n = num(ask "A number?")
show n * 2
""",
    "filepower": """
use file
file.write("/tmp/sagion_harness_power.txt", "written by Sagion")
show file.read("/tmp/sagion_harness_power.txt")
""",
    "unwind": """
make boom():
    s = ""
    loop 50 times:
        s += "0123456789"
    give 1 / 0
n = 0
loop 200 times:
    attempt:
        boom()
    failed e:
        n += 1
show n
""",  # module state, reset, re-execution (tests/fixtures/modstate)
    "t1": None,  # tests/native/t1.sion, compared against the interpreter
    "control": """
total = 0
loop i in [5, 10, 15]:
    when i == 10:
        skip
    total += i
show total
n = 0
repeat when true:
    n += 1
    when n == 4:
        stop
show n
loop 10 times:
    show "x"
""",
    "textops": """
a = "Sagion"
b = a + " " + "language"
show b
show b == "Sagion language", b != "Rust", "abc" < "abd"
show lower("LOUD"), text(42), text(3.5), num("2.5") + 1
s = "abc"
show s[0], s[-1], len(s)
loop ch in "hi":
    show ch
""",
    "funcs": """
make add(a, b):
    give a + b
make greet(name: text):
    give "Hello, {name}"
show add(20, 22)
show add(1.5, 2.5)
show greet("World")
make countdown(n):
    when n <= 0:
        give "done"
    give countdown(n - 1)
show countdown(5)
""",
    "lists": """
xs = [3, 1, 4]
xs[1] = 9
show xs
show xs[0] + xs[2], len(xs), sum(xs)
total = 0.0
loop v in xs:
    total += v
show total / len(xs)
""",
    "retunify": "FILE:probe4",
    "dicts": """
d = {"name": "Sam", "score": 100}
show d["name"], d.score
d["level"] = 3
d.score += 5
show d
show len(d)
loop k in d:
    show k, d[k]
show {"a": 1} == {"a": 1}, {"a": 1} == {"a": 2}
""",
    "anyflow": """
when true:
    x = 5
else:
    x = "hi"
show x
make pick(flag):
    when flag:
        give 7
    give "seven"
show pick(true), pick(false)
make id(v):
    give v
show id(42), id("text"), id(true), id([1, 2])
""",
    "hetero": """
xs = [1, "two", 3.5, true, none]
show xs
show xs[1], len(xs)
xs[0] = 99
show xs
total = [10, 20]
show total + [30]
words = split(" ", "one two three")
show words, len(words)
show join("-", words)
show split(",", "a,b,,c")
show range(4), contains([1, 2, 3], 2), contains([1, 2], 9)
show -7 % 3, 7.5 % 2, "ab" * 3, [1, 2] * 2
show lines("first")
""",
    "builtins2": """
show abs(-7), abs(2.5)
show sqrt(16), floor(3.7), ceil(3.2), round(2.5), round(3.5)
show min(4, 2, 8), max(4, 2, 8)
show contains("language", "gua"), starts_with("language", "lan")
show trim("  padded  "), replace("aaa", "a", "b")
show upper("Mixed"), lower("MiXeD")
""",
    "keyalias": """
d = {true: "b"}
show d[1]
d2 = {1: "i"}
show d2[true]
d3 = {none: 1}
show d3[none]
""",
    "heterowiden": """
xs = [1, 2]
xs[0] = "hi"
show xs
a = [1, 2]
b = [1, "x"]
b[1] = 2
show a == b
""",
    "cyclic": """
d = {}
d["s"] = d
show d
show text(d)
""",
    "ownmatrix": "FILE:own",
    "nestedlists": """
xs = [0]
loop 5 times:
    xs = [xs]
show xs
show xs == xs
""",
    "anyerrors": """
d = {}
d["n"] = 5
show d.n + 1
show d["n"] * 2
s = "x"
show s + 1
""",
    "promotion": """
x = 5
x = 2.5
show x
show 0.1 + 0.2
y = 2.5
y = 5
show y
""",
    "kinds": """
kind Player:
    make start(name):
        this.name = name
        this.score = 0
    make add(n):
        this.score += n
    make label():
        give this.name + ": " + text(this.score)
p = Player("Sam")
p.add(30)
p.add(12)
show p.label()
show p
show p.score
p.speed = 5
show p
q = Player("Bo")
show q == p
show q == q
""",
    "catmatrix": """
d = {"n": 10, "s": "x"}
show d.n + 5
show (d.n + 5) * 2
show d.s + "y"
show (d.s + "y") + "z"
show d.n > 5
show d["n"] == 10
show "{d.s}-{d.n}"
v = d.n
show v + 1
xs = [d.n, 20]
show xs[0] + xs[1]
r: num = d.n
show r + 1
""",
    "condkind": """
when true:
    kind Shown:
        make hi():
            give "hi"
s = Shown()
show s.hi()
""",
    "methodunion": """
kind A:
    make val():
        give 42
kind B:
    make val():
        give "text"
a = A()
b = B()
show a.val()
show b.val()
show a.val() + 1
""",
    "attempts": """
attempt:
    show 10 / 0
failed e:
    show "caught"
    show e
make risky():
    give 1 / 0
attempt:
    show risky()
failed:
    show "fn caught"
loop 3 times:
    attempt:
        show 5 / 0
    failed:
        show "loop caught"
    skip
show "done"
""",
    "logic": """
x = 10
show x > 5 and x < 20
show x < 5 or x == 10
show not false
show 1 == 1 and "a" == "a"
""",
}

COMPILE_ERRORS = {
    "noneord": ("show 1 < none", "E305"),
    "lock_violation": ('x = 5\nx = "hi"\n', "E302"),
    "label_violation": ('score: num = "text"\n', "E302"),
    "closure_value": ('make square(v):\n    give v * v\nmake apply(f, v):\n    give f(v)\nshow apply(square, 3)\n', "E901"),
    "loop_over_num": ('loop x in 5:\n    show x\n', "E204"),
    "call_a_value": ('v = 5\nshow v(1)\n', "E207"),
    "len_of_num": ('show len(5)\n', "E304"),
    "wrong_arity": ('make add(a, b):\n    give a + b\nshow add(1)\n', "E206"),
    "deforder_loopuse": ('make bump():\n    give counter.next()\nloop i in [1, 2]:\n    use counter\n    show bump()\n', "E201"),
    "deforder_loopvar": ('make gety():\n    give y\nloop i in [1]:\n    y = 9\nshow gety()\n', "E201"),
    # sys.exit code must be num (SPEC SS5c): statically wrong kind is
    # compile-time E304, matching the seed's runtime E304 code.
    "sysexitbad": ('use sys\nsys.exit("x")\n', "E304"),
    # push arity / non-list first argument: builtin failures are
    # E304 (SPEC SS5b), compile-time when statically known.
    "push_arity": ('a = []\npush(a)\n', "E304"),
    "push_nonlist": ('push(5, 1)\n', "E304"),
}

NATIVE_PINNED = {
    # documented native-profile divergences (SPEC v0.4.1 §12): exact native output pinned
    "overflow_wraps": ("show 9223372036854775807 + 1\n", "-9223372036854775808\n"),
    # §12.5 family: calling the make before the assignment executes
    # reads the global's zero value where the seed raises E201.
    "deforder_early_call": ('make getx():\n    give x\nshow getx()\nx = 5\n', "0\n"),
    # §12.5 family: a provisional-none name read before adoption yields
    # the locked type's zero value, so comparing it to none compares
    # the zero value ("" here) and is false where the seed says true.
    "provnone_cmp": ('found = none\nwhen found == none:\n    found = "text"\nshow found\n', "\n"),
    # Return-category inference discards none gives (SPEC SS7 design):
    # a make giving text on one path and none on another locks to
    # text, and the none path yields the zero value ("") where the
    # seed returns none itself.
    "provnone_ret": ('use file\nmake try_read(path):\n    attempt:\n        give file.read(path)\n    failed e:\n        give none\nx = try_read("nosuchfile.sion")\nshow x == none\n', "false\n"),
    # Kind redefinition residual (SPEC SS12.14): a construct inside a
    # make binds lexically to the definition above the make; the seed
    # binds the name at call time, so after redefinition it builds
    # the second kind where native builds the first.
    "kindredef_make": ('kind Player:\n    make label():\n        give "first"\nmake make_player():\n    give Player()\nkind Player:\n    make label():\n        give "second"\nshow make_player().label()\n', "first\n"),
}

STDIN_CASES = {"askline": "Sam\n21\n"}

# sys.exit is not catchable by attempt/failed (slice 3 F3): exit code
# and stdout must match the seed exactly.
EXIT_CASES = {
    "sysexit": ('use sys\nattempt:\n    sys.exit(3)\nfailed e:\n    show "caught"\nshow "after"\n', "", 3),
    # sys.error formats any value like text(v), returns none (SS5c);
    # stderr compared byte-for-byte with the seed.
    "syserror": ('use sys\nsys.error(none)\nsys.error(true)\nsys.error(42)\nsys.error([1, 2])\nshow sys.error("x")\n', "none\n", 0),
}

RUNTIME_ERRORS = {
    "sqrt_negative": ('show sqrt(-1)\n', "", "E303", 1),
    "float_key": ('d = {1.5: "x"}\nshow d\n', "", "E209", 1),
    "num_parse": ('show num("hi")\n', "", "E303", 1),
    "missing_module": ('use nosuchmod\nshow 1\n', "", "E405", 1),
    # Legacy fetch form (SPEC SS3): recognised only to raise E403 when
    # evaluated; it never fetches (v0.9.1 correction pass).
    "legacyfetch": ('x = fetch "https://example.com" as json\nshow x\n', "", "E403", 1),
    "kind_before_def": ('s = Shown()\nshow s.hi()\nwhen true:\n    kind Shown:\n        make hi():\n            give "hi"\n', "", "E201", 1),
    "div_zero": ('show "before"\nshow 10 / 0\n', "before\n", "E301", 1),
    "index_range": ('xs = [1]\nshow xs[5]\n', "", "E203", 1),
    # Hetero push into a shared numeric list through a param: the
    # typed caller alias could never see a widened form, so the
    # native profile raises E305 (seed widens; SPEC SS12).
    "push_shared_widen": ('make add(xs):\n    push(xs, "x")\na = [1, 2]\nadd(a)\nshow a\n', "", "E305", 1),
    "push_any_nonlist": ('d = {"x": 5}\npush(d.x, 1)\n', "", "E304", 1),
}


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def main():
    passed = failed = 0
    tmp = tempfile.mkdtemp(prefix="onenat_")
    for name, src in PARITY.items():
        if name == "hello":
            path = os.path.join(ROOT, "examples", "hello_tour.sion")   # read-only: never written
        elif isinstance(src, str) and src.startswith("FIXTURE:"):
            path = os.path.join(ROOT, "tests", "fixtures", src[8:], "main.sion")
        elif src is None:
            path = os.path.join(HERE, "native", "t1.sion")
        elif src == "FILE:probe4":
            path = os.path.join(HERE, "native", "probe4.sion")
        elif src == "FILE:own":
            path = os.path.join(HERE, "native", "own.sion")
        else:
            path = os.path.join(tmp, name + ".sion")
            with open(path, "w") as f:
                f.write(src)
        out = os.path.join(tmp, name + ".bin")
        c = run([PY, os.path.join(ROOT, "sagionc.py"), "build", path, "-o", out])
        if c.returncode != 0:
            print(f"FAIL {name}: compile failed: {c.stderr.strip()[:200]}")
            failed += 1
            continue
        feed = STDIN_CASES.get(name)
        n = run([out], input=feed) if feed is not None else run([out])
        i = run(["python3", os.path.join(ROOT, "sagion.py"), "run", path], input=feed) if feed is not None else run(["python3", os.path.join(ROOT, "sagion.py"), "run", path])
        if n.stdout == i.stdout and n.returncode == i.returncode == 0:
            print(f"PASS {name} (native == interpreter, {len(n.stdout.splitlines())} lines)")
            passed += 1
        else:
            print(f"FAIL {name}:\n  native:      {n.stdout!r} rc={n.returncode}\n  interpreter: {i.stdout!r} rc={i.returncode}")
            failed += 1
    for name, (src, code) in COMPILE_ERRORS.items():
        path = os.path.join(tmp, name + ".sion")
        with open(path, "w") as f:
            f.write(src)
        out = os.path.join(tmp, name + ".bin")
        c = run([PY, os.path.join(ROOT, "sagionc.py"), "build", path, "-o", out])
        if c.returncode == 1 and code in c.stderr and "Traceback" not in c.stderr and not os.path.exists(out):
            print(f"PASS {name} (rejected at compile time, {code})")
            passed += 1
        else:
            print(f"FAIL {name}: rc={c.returncode} stderr={c.stderr.strip()[:160]} binary_exists={os.path.exists(out)}")
            failed += 1
    for name, (src, want_out, code, want_rc) in RUNTIME_ERRORS.items():
        path = os.path.join(tmp, name + ".sion")
        with open(path, "w") as f:
            f.write(src)
        out = os.path.join(tmp, name + ".bin")
        c = run([PY, os.path.join(ROOT, "sagionc.py"), "build", path, "-o", out])
        n = run([out]) if c.returncode == 0 else None
        if n and n.stdout == want_out and code in n.stderr and n.returncode == want_rc:
            print(f"PASS {name} (runtime {code}, exit {want_rc}, prior output intact)")
            passed += 1
        else:
            print(f"FAIL {name}: {n.stdout!r} {n.stderr!r} rc={n.returncode if n else 'compile-fail'}")
            failed += 1
    for name, (src, want) in NATIVE_PINNED.items():
        path = os.path.join(tmp, name + ".sion")
        with open(path, "w") as f:
            f.write(src)
        out = os.path.join(tmp, name + ".bin")
        c = run([PY, os.path.join(ROOT, "sagionc.py"), "build", path, "-o", out])
        n = run([out]) if c.returncode == 0 else None
        if n and n.stdout == want:
            print(f"PASS {name} (native divergence pinned as documented)")
            passed += 1
        else:
            print(f"FAIL {name}: {n.stdout!r} if n else {c.stderr[:160]!r}")
            failed += 1
    for name, (src, want_out, want_rc) in EXIT_CASES.items():
        path = os.path.join(tmp, name + ".sion")
        with open(path, "w") as f:
            f.write(src)
        out = os.path.join(tmp, name + ".bin")
        c = run([PY, os.path.join(ROOT, "sagionc.py"), "build", path, "-o", out])
        n = run([out]) if c.returncode == 0 else None
        i = run(["python3", os.path.join(ROOT, "sagion.py"), "run", path])
        if n and n.stdout == want_out == i.stdout and n.stderr == i.stderr and n.returncode == want_rc == i.returncode:
            print(f"PASS {name} (sys.exit uncatchable, exit {want_rc})")
            passed += 1
        else:
            print(f"FAIL {name}: native {n.stdout if n else None!r} rc={n.returncode if n else 'compile-fail'} seed {i.stdout!r} rc={i.returncode}")
            failed += 1
    print(f"\n{passed} passed, {failed} failed, {passed + failed} total")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
