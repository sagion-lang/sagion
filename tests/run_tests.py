#!/usr/bin/env python3
"""Sagion conformance tests — one command:  python3 tests/run_tests.py
Each case pins a program (or an existing file), optional stdin, and the exact
expected stdout / stderr substring / exit code. Any drift fails loudly."""
import subprocess, sys, os, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEED = os.path.join(ROOT, "sagion.py")

CASES = [
    # name, file-or-source, stdin, expected_stdout, expected_stderr_part, exit
    ("hello", "FILE:examples/hello_tour.sion", "",
     "Hello, Sam\nScore: 100\n10 + 50 = 60\nTop level\nSagion\nSagion\nSagion\nTotal: 60\nItem: 10\nItem: 20\nItem: 30\n", None, 0),
    ("features", "FILE:tests/test.sion", "",
     "42\n81\nSagion is new\n3\nSagion\nfast\nlogic ok\n10\n", None, 0),
    ("stage2", "FILE:tests/stage2.sion", "",
     "Sam: 42\n42\ncaught it safely\n49\n50\n20\nONE!\nHello, World\n", None, 0),
    ("source_check", "FILE:tools/source_check.sion", "",
     "Checking: examples/hello_tour.sion\nLines: 25\nshow: 8\nmake: 1\nwhen: 1\nloop: 2\nSagion is already helping its own engine.\n", None, 0),
    ("builtins", 'show sqrt(16)\nshow floor(3.7)\nshow ceil(3.2)\nshow round(2.6)\nshow abs(0 - 5)\nshow range_list(4)\nshow text(42)\nshow num("7") + 1\nshow min(3, 1, 2)\nshow max(3, 1, 2)\n', "",
     "4\n3\n4\n3\n5\n[0, 1, 2, 3]\n42\n8\n1\n3\n", None, 0),
    ("semantics_div_truthy", 'show 7 / 2\nshow 7 % 3\nshow 1 and 2\nshow 0 or "x"\nwhen "":\n    show "empty true"\nelse:\n    show "empty false"\n', "",
     "3.5\n1\ntrue\ntrue\nempty false\n", None, 0),
    ("semantics_scoping", 'g = 1\nmake f():\n    g = 99\nf()\nshow g\nloop i in [10, 20]:\n    show i\nattempt:\n    show i\nfailed e:\n    show "i is gone"\n', "",
     "99\n10\n20\ni is gone\n", None, 0),
    ("ask_stdin", 'name = ask "Your name?"\nshow "Hi {name}"\n', "Sam\n",
     "Your name? Hi Sam\n", None, 0),
    ("fetch_error", 'use web\ndata = web.fetch("http://127.0.0.1:9/none")\nshow data\n', "",
     "", "fetch failed", 1),
    ("fetch_moved", 'data = fetch "http://x" as json\n', "",
     "", "lives behind a door", 1),
    ("repeat_stop_skip", 'n = 0\nrepeat when n < 10:\n    n += 1\n    when n == 3:\n        skip\n    when n == 5:\n        stop\n    show n\n', "",
     "1\n2\n4\n", None, 0),
    ("else_when_chain", 'score = 75\nwhen score > 90:\n    show "A"\nelse when score > 60:\n    show "B"\nelse:\n    show "C"\n', "",
     "B\n", None, 0),
    ("annotations_ok", 'score: num = 100\nmake add(a: num, b: num):\n    give a + b\nshow add(score, 5)\n', "",
     "105\n", None, 0),
    ("annotation_bad", 'score: num = "text"\n', "",
     "", "needs to be a num", 1),
    ("annotation_arg_bad", 'make add(a: num):\n    give a\nshow add("x")\n', "",
     "", "needs to be a num", 1),
    ("file_module", 'use file\nfile.write("/tmp/sagion_t15.txt", "via Sagion")\nshow file.read("/tmp/sagion_t15.txt")\n', "",
     "via Sagion\n", None, 0),
    ("err_stop_outside", "stop\n", "",
     "", "can only be used inside a loop", 1),
    ("err_div_zero_code", "show 1 / 0\n", "",
     "", "[E301]", 1),
    ("loop_break_list", 'loop x in [1, 2, 3, 4]:\n    when x == 3:\n        stop\n    show x\n', "",
     "1\n2\n", None, 0),
    ("err_div_zero", "show 1 / 0\n", "", "", "division by zero", 1),
    ("err_unterminated_string", 'show "abc\n', "", "", "a string is missing its closing", 1),
    ("err_give_outside_make", "give 5\n", "", "", "'give' can only be used inside a make", 1),
    ("err_missing_dict_key", 'd = {"a": 1}\nshow d.missing\n', "", "", "this data has no 'missing'", 1),
    ("err_unknown_name", "show missing_name\n", "", "", "'missing_name' isn't made yet", 1),
    ("share_semantics", 'a = [1, 2]\nb = a\nb[0] = 99\nshow a[0]\na += [3]\nshow len(b)\nshow len(a)\n', "",
     "99\n2\n3\n", None, 0),
    ("closure_counter", 'make counter():\n    n = 0\n    make inc():\n        n += 1\n        give n\n    give inc\nc = counter()\nshow c()\nshow c()\n', "",
     "1\n2\n", None, 0),
    ("label_remembered", 'score: num = 100\nscore = "text"\n', "",
     "", "needs to be a num", 1),
    ("err_index_range", "xs = [1]\nshow xs[5]\n", "",
     "", "[E203]", 1),
    ("err_dict_bracket", 'd = {"a": 1}\nshow d["zz"]\n', "",
     "", "this data has no 'zz'", 1),
    ("err_chain_cmp", "show 1 < 2 < 3\n", "",
     "", "don't chain", 1),
    ("err_loop_num", "loop x in 5:\n    show x\n", "",
     "", "[E204]", 1),
    ("err_loop_count_text", 'loop "3" times:\n    show 1\n', "",
     "", "[E204]", 1),
    ("err_read_moved", 'x = read("f.txt")\n', "",
     "", "file.read", 1),
    ("err_stop_cross_make", 'make f():\n    stop\nloop 3 times:\n    f()\n', "",
     "", "can't cross", 1),
    ("err_num_convert", 'show num("abc")\n', "",
     "", "[E303]", 1),
    ("err_sqrt_neg", "show sqrt(-1)\n", "",
     "", "[E303]", 1),
    ("err_kind_args", 'kind Empty:\n    make noop():\n        give 1\ne = Empty(3)\n', "",
     "", "[E205]", 1),
    ("err_call_arity", "make f(a):\n    give a\nshow f(1, 2)\n", "",
     "", "[E206]", 1),
    ("interp_escapes", 'name = "Sam"\nshow "{{name}} is {name}"\n', "",
     "{name} is Sam\n", None, 0),
    ("text_repeat_listcat", 'show "ab" * 2\nshow [1] + [2]\n', "",
     "abab\n[1, 2]\n", None, 0),
    ("builtin_aliases", 'show range(3)\nshow contains([1, 2], 2)\nshow starts_with("Sagion", "Sa")\nf = len\nshow f([1, 2])\n', "",
     "[0, 1, 2]\ntrue\ntrue\n2\n", None, 0),
    ("not_not_double_neg", "show not not true\nshow - -5\n", "",
     "true\n5\n", None, 0),
    ("dict_dup_keys", 'd = {"a": 1, "a": 2}\nshow d.a\n', "",
     "2\n", None, 0),
    ("demo_golden", "FILE:examples/demo.sion", "",
     "=== 1. Share semantics ===\na[0] after changing b: 99\nlen(a): 3  len(b): 2\n=== 2. repeat when, skip, stop ===\nround: 1\nround: 2\nround: 4\n=== 3. else when chain ===\ngrade: B\n=== 4. Type label holds ===\nlabel caught it: Line 34 [E302] — 'score' needs to be a num, but it is a text\n=== 5. Gated power: use file ===\nwritten by Sagion\n=== Demo done ===\n", None, 0),
    ("module_relative", "FILE:tests/fixtures/relmod/main.sion", "",
     "Hello from helper, Sam\n", None, 0),
    ("loop_count_once", 'make f():\n    show "called"\n    give 3\nloop f() times:\n    show "x"\n', "",
     "called\nx\nx\nx\n", None, 0),
    ("repeat_zero_trip", 'repeat when false:\n    show "never"\nshow "done"\n', "",
     "done\n", None, 0),
    ("cyclic_print", "a = [0]\na[0] = a\nshow a\n", "",
     "[...]\n", None, 0),
    ("err_dict_key_type", "d = {}\nd[[1]] = 2\n", "",
     "", "[E209]", 1),
    ("err_type_op", 'show "a" - 1\n', "",
     "", "[E305]", 1),
    ("err_builtin_arity", "show len(1, 2)\n", "",
     "", "[E304]", 1),
    ("method_extraction", 'kind Player:\n    make start(n):\n        this.name = n\n    make label():\n        give "P:" + this.name\np = Player("Sam")\nf = p.label\nshow f()\n', "",
     "P:Sam\n", None, 0),
    ("err_kind_field_code", 'kind Player:\n    make start(n):\n        this.name = n\np = Player("Sam")\nshow p.speed\n', "",
     "", "[E202] — this Player has no 'speed'", 1),
    ("attempt_e_kind_code", 'kind Player:\n    make start(n):\n        this.name = n\np = Player("Sam")\nattempt:\n    show p.speed\nfailed e:\n    show e\n', "",
     "Line 6 [E202] — this Player has no 'speed'\n", None, 0),
    ("module_cycle", "FILE:tests/fixtures/cyc/main.sion", "",
     "", "[E404]", 1),
    ("module_reexec", "FILE:tests/fixtures/usetime/main.sion", "",
     "side loaded\nside loaded\nside loaded\nside loaded\npong\n", None, 0),
    ("push_basic", 'xs = []\ni = 0\nrepeat when i < 20000:\n    push(xs, i)\n    i += 1\nshow len(xs)\nshow sum(xs)\nrows = []\npush(rows, {"n": 1})\npush(rows, {"n": 2})\nshow rows\nx = push(xs, 20000)\nshow x\nshow len(xs)\n', "",
     "20000\n199990000\n[{n: 1}, {n: 2}]\nnone\n20001\n", None, 0),
    ("push_alias_widen", 'a = [1, 2]\nb = a\npush(b, 3)\nshow a\npush(a, "x")\nshow b\npush(b, none)\npush(b, true)\nshow a\n', "",
     "[1, 2, 3]\n[1, 2, 3, x]\n[1, 2, 3, x, none, true]\n", None, 0),
    ("push_err_arity", "a = []\npush(a)\n", "",
     "", "[E304]", 1),
    ("push_err_nonlist", "push(5, 1)\n", "",
     "", "push() needs a list first", 1),
    ("external_field", 'kind Player:\n    make start(n):\n        this.name = n\np = Player("Sam")\np.speed = 5\nshow p.speed\n', "",
     "5\n", None, 0),
]

def main():
    passed = failed = 0
    for name, src, stdin, exp_out, exp_err, exp_code in CASES:
        if src.startswith("FILE:"):
            path = os.path.join(ROOT, src[5:])
            cmd = [sys.executable, SEED, "run", path]
            tmp = None
        else:
            tmp = tempfile.NamedTemporaryFile("w", suffix=".sion", delete=False)
            tmp.write(src); tmp.close()
            cmd = [sys.executable, SEED, "run", tmp.name]
        r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, cwd=ROOT)
        ok = (r.stdout == exp_out and r.returncode == exp_code
              and (exp_err is None or exp_err in r.stderr))
        if ok:
            passed += 1; print(f"PASS {name}")
        else:
            failed += 1
            print(f"FAIL {name}\n  exit: got {r.returncode}, want {exp_code}\n  stdout: got {r.stdout!r}, want {exp_out!r}\n  stderr: got {r.stderr!r}, want containing {exp_err!r}")
        if tmp: os.unlink(tmp.name)
    print(f"\n{passed} passed, {failed} failed, {passed + failed} total")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
