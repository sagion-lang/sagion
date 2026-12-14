# Sagion — Language Specification (Stage 1.5 Spec Freeze)

**Version:** Sagion 0.10.0 · **Status:** v0.3.x **semantically frozen for the seed-engine surface** (errata through v0.3.5 applied; v0.3.5 adds only the `use sys` power, §12.14); **§12 Native profile (v0.10.0) is the operative contract for the native compiler**, and prevails over earlier sections where they differ on native behaviour. The native compiler's category-locking rules in §7 are **frozen intent**, labelled as such — the seed suite cannot test native rejection.
**Creator:** Samiul Haque Samir · **Tagline:** Small syntax. Native strike. Build anything.
**Reference implementation:** `sagion.py` (seed engine, CPython 3.12.3, Linux)
**Conformance:** `tests/run_tests.py` — 68 cases, all passing. Native profile (§12): `tests/run_native_tests.py` — 93 cases, all passing. Wasm profile (§12.10): `tests/run_wasm_check.py` — 4 cases, all passing. Stage 4 front-end check (§12.11): `tests/run_frontend_check.py` — 65 files, all passing (1 pinned divergence, §12.2). Stage 4 back-end check (§12.12–§12.14): `tests/run_backend_check.py` — 94 cases, all passing. Stage 4 fixpoint check (§12.14): `tests/run_fixpoint_check.py` — all passing. (Counts after the 2026-12-13 `push` amendment below; version numbers unchanged pending Sam's licence/release decision.)

This document is the contract. Where the seed engine and this spec disagree,
the spec wins and the engine is wrong. Changes after this freeze require a
dated amendment at the end of this file.

---

## 1. The four Stage 1.5 decisions (Sam, 2026-12-07)

1. **Control flow completed:** `repeat when` loops, `stop`, `skip`, `else when` chains.
2. **Memory model:** deterministic **reference counting** (Swift-style). No
   tracing garbage collector, no borrow checker. A value is freed the moment
   its last reference disappears. **Cycle consequence, stated plainly:** a
   self-referential value (a list/dict/kind/closure graph that points back to
   itself) whose outside references are all dropped is **never freed** — it
   leaks for the remaining life of the process. Sagion has no `weak` reference
   and no cycle collector at this freeze, so the programmer cannot observe or
   remedy an unreachable cycle from inside the language. If Stage 3 adds cycle
   detection, that arrives as a dated semantic amendment, not an optimisation.
3. **Types:** **inferred**, never required in source. The full rules are §7;
   in short: a name's category locks at its first non-provisional assignment
   (`none`/`[]`/`{}` lock nothing), disagreeing branches widen the name to
   `any`, unlabelled parameters are `any`, and optional labels
   (`score: num = 100`, `make add(a: num)`) are remembered contracts that are
   checked on every later assignment and **win over branch widening**. The
   seed engine enforces labels at run time; category locking is the native
   compiler's frozen intent (§7).
4. **Power is gated:** the core holds only harmless basics (`show`, `ask`,
   text/number/list helpers). Web, file and process power lives behind
   imports: `use web` → `web.fetch(url)`; `use file` → `file.read(path)`,
   `file.write(path, text)`; `use sys` → `sys.args()`, `sys.error(v)`,
   `sys.exit(code)`, `sys.env(name)` (added v0.10.0, §5c; env 2026-12-13). The old global `read`/`write` and the
   `fetch "..." as json` form are **removed**; using the old fetch form is an
   error (E403) that names the new form.

## 2. Lexical rules

- Source files are UTF-8 text, extension `.sion`.
- Indentation is structure (spaces; a block is a run of lines indented deeper
  than its header line). Tabs are not used.
- `#` starts a comment that runs to end of line.
- Strings use double quotes; escapes: `\n \t \" \\`. A string may contain
  `{path}` interpolation (chosen over `{expr}` in v0.3.2): a name with
  `.field` / `[index]` steps, evaluated and formatted in place (§5).
- Numbers: integers (`42`) and decimals (`3.5`). One numeric type in source:
  `num`. Whole numbers print without a trailing `.0`.
- Names: letters, digits and `_`, not starting with a digit.

## 3. Reserved words vs builtins

**Reserved words** (cannot be used as names): `show make give when else loop
times in and or not true false none ask kind attempt failed use repeat stop
skip as json fetch`. `fetch`, `as`, `json` remain reserved solely so the old
fetch form produces the E403 migration error instead of confusion.

**Core builtins** (ordinary functions, not reserved): `len text num sum min
max round abs sqrt floor ceil upper lower join range_list split lines has
trim replace starts`. Builtins may be shadowed by user names; doing so is the
programmer's choice and is not an error.

**Built-in gated modules:** `web` (fetch), `file` (read, write), `sys`
(args, error, exit, env — v0.10.0). Imported with `use web` / `use file` /
`use sys`; they take precedence over same-named `.sion` files.

**Module resolution:** `use name` searches, in order: (1) built-in gated
modules (`web`, `file`, `sys`), (2) the folder of the **importing file**,
(3) that folder's `lib/`, (4) the working folder, (5) its `lib/`,
(6) `$SAGION_HOME/lib/` when the `SAGION_HOME` environment variable is
set (the launcher sets it to the installation directory, resolving
symlinks). Local candidates always win over the installation stdlib,
so a program can shadow a stdlib module beside itself; a spoofed
`SAGION_HOME` can only supply modules not found locally — treat it
like `PATH`: whoever controls the environment controls the fallback. A module
file **executes top to bottom at the point of the `use` statement — every
time that statement executes** (v0.3.3 wording, settled by probe): there is
no caching, so using a module twice, or inside a loop, re-executes it with
fresh top-level state each time. Its top-level names become its fields
(`mathx.square`). A module
that directly or indirectly uses itself is error E404. An unknown module is
error E405.

**E403 triggers, exactly:** the error fires when (a) the legacy form
`fetch "..." as json` is evaluated, or (b) the bare names `read` or `write`
are *referenced* (called or read as a value) while no user definition of that
name exists. If the programmer defines their own `read`/`write`, it is theirs
and no error fires.

**Aliases (v0.3.1):** `range` is the primary name for `range_list`,
`contains` for `has`, `starts_with` for `starts`. The old spellings remain as
deprecated aliases and will be reconsidered at v1.0.

**Sunset:** `fetch`, `as`, `json` are reserved only to produce the E403
migration error. At v1.0 they are released as ordinary names.

**`this`:** inside a kind method, `this` is automatically bound to the
instance. It is not a reserved word elsewhere (where it is simply unmade,
E201), and assigning to bare `this` is error E208.

## 4. Grammar (EBNF, the frozen surface)

```
program     := { statement }
statement   := show_stmt | make_stmt | kind_stmt | when_stmt | loop_stmt
             | repeat_stmt | attempt_stmt | use_stmt | give_stmt
             | "stop" | "skip" | assign_stmt | expr_stmt
show_stmt   := "show" expr { "," expr }
make_stmt   := "make" name "(" [ param { "," param } ] ")" ":" block
param       := name [ ":" type ]
kind_stmt   := "kind" name ":" kind_block
kind_block  := one or more make_stmt, indented — nothing else. Methods
               ordinarily create fields via this.<name> assignments —
               fields are dynamic, see §5. A kind with no "start" make
               creates empty instances; calling it with values is E205.
when_stmt   := "when" expr ":" block
               [ "else" ( when_stmt | ":" block ) ]
loop_stmt   := "loop" expr "times" ":" block
             | "loop" name "in" expr ":" block
repeat_stmt := "repeat" "when" expr ":" block
attempt_stmt:= "attempt" ":" block "failed" [ name ] ":" block
use_stmt    := "use" name
give_stmt   := "give" [ expr ]
assign_stmt := target ("="|"+="|"-="|"*="|"/=") expr
target      := name [ ":" type ] | name { "." name | "[" expr "]" }
               — assignment targets must be rooted at a name; calls and
               literals are not targets (E107).
legacy_fetch:= "fetch" string "as" "json"   — recognised only to raise E403
expr        := or_expr
or_expr     := and_expr { "or" and_expr }
and_expr    := not_expr { "and" not_expr }
not_expr    := { "not" } comparison   — repeated "not" is allowed
comparison  := additive [ ("=="|"!="|"<"|"<="|">"|">=") additive ]
               — at most ONE comparison per expression; chaining is E105
additive    := term { ("+"|"-") term }
term        := unary { ("*"|"/"|"%") unary }
unary       := { "-" } postfix        — repeated unary minus is allowed
postfix     := atom { "." name | "[" expr "]" | "(" [ args ] ")" }
atom        := number | string | "true" | "false" | "none" | name
             | "(" expr ")" | list | dict | ask_expr
ask_expr    := "ask" string
list        := "[" [ expr { "," expr } ] "]"
dict        := "{" [ string ":" expr { "," string ":" expr } ] "}"
type        := "num" | "text" | "bool" | "list" | "dict" | "any" | kind_name
```

## 5. Semantics (measured from the engine, then frozen)

| Topic | Rule |
|---|---|
| Division | True division: `7 / 2` = 3.5. `7 % 3` = 1. Division or modulo by zero is error E301. |
| `and` / `or` | Return **booleans** (not operands), short-circuit. `not` returns a boolean. |
| Truthiness | `false`, `none`, `0`, `""`, `[]`, `{}` are falsy; everything else is truthy. |
| Assignment | A name assignment rebinds the **nearest enclosing scope where the name already exists**, otherwise creates it in the current scope. Consequence: a function can update a global it did not create locally; a name first assigned inside a function is local to it. |
| Loop variable | `loop x in ...` binds `x` in a fresh child scope per iteration; it does not exist after the loop. Loop bodies can update outer names (per the assignment rule). |
| Functions | `make` defines; falling off the end returns `none`; `give` with no value returns `none`; `give` outside `make` is an error. Arguments are checked against optional labels (E302 on mismatch). |
| Data access | `d.key` on missing key is error E202 — never a silent `none`. |
| Errors | `attempt:` runs its block; on any Sagion error, the `failed e:` block runs with `e` bound to the message text. `stop`/`skip`/`give` pass through `attempt` untouched. Module load failures (E404/E405) raised by a `use` inside the block are caught like any other error. |
| Sharing | Assignment **shares** list/dict/kind values (Python-like): `b = a` then `b[0] = 99` changes what `a[0]` shows. Index/field assignment mutates the shared value. Compound `+=` on a list **rebinds** the name to a new list — other names do not see the addition. |
| Equality | `==` on lists/dicts is **structural** (element by element); different categories are unequal (except int/float, both `num`). Kind instances compare by **identity** (same instance only). Comparing cyclic structures in the seed can hit the recursion limit (E900); the native compiler must not change equality results for acyclic values. |
| Iteration | `loop x in` works on lists (items), text (characters), and dicts (keys, in insertion order). Anything else is E204. Mutating a container while looping over it is **not allowed** — behaviour is unspecified. |
| Indexing | Negative indices count from the end. Out of range is E203; a missing dict key via `d["k"]` is E202, same as `d.k`. Text can be indexed (one character). |
| `show` | Values are joined with a single space and followed by a newline. Whole floats print as integers (`4.0` → `4`). Lists/dicts print in source-like form; a value that contains itself prints the repeated part as `...`. |
| `ask` | The prompt is a string literal. Returns one line of input as text, without the newline. End of input is E407. |
| Text & list ops | If either side of `+` is text, both sides are formatted and joined. `text * num` repeats text; `list + list` concatenates; `list * num` repeats a list. Other arithmetic on text is error E305. Modulo follows Python's rule (result takes the divisor's sign): `7.5 % 2` = 1.5, `-7 % 3` = 2. Wrong-type operations generally are E305. |
| Numbers | One type `num`, two representations: arbitrary-precision integers and binary floats. `num("3.0")` is the float 3.0 and prints as `3`. No exponent or leading-dot literals at this freeze. |
| Closures | Functions are values: they can be stored, passed, and given back. A `make` captures the environment where it was **defined** (lexical scoping); nested `make` is allowed — the counter pattern works. |
| Kinds | `kind` defines a type; kind names are values. `make start(...)` inside it is the maker; methods read/write fields via `this`; calling the kind name creates an instance. An instance prints as `KindName(field=value, ...)`. Reading `obj.name`: a **field wins** over a method of the same name; reading a method gives a **bound method** value that keeps its instance when stored and called later. A missing method or field is **E202** (message names the kind). Fields are dynamic: assigning `obj.newfield = v` from outside a method creates the field. |
| Loop counts | `loop <expr> times`: the count expression is evaluated **exactly once**, before the first round. The value must be a `num` (E204 otherwise); decimals truncate toward zero; negatives run zero rounds. The iterable in `loop x in <expr>` is likewise evaluated once. |
| `repeat when` | The condition is checked **before** each round, including the first: if it starts false, the body runs zero times. |
| Dict keys | Keys in literals are text. Under index assignment (`d[k] = v`) and index reads, keys must be text, num, bool, or none — anything else is E209. (Corrected at v0.5.1: the seed accepts `none` keys, probed; this row previously omitted them.) |
| Signals | `stop`/`skip` act on the innermost loop **in the same make**. Crossing a `make` boundary with them is E501. |
| Builtin shadowing | Builtins live in a fallback consulted **after** all user scopes. `len = 5` follows the ordinary assignment rule against user scopes; it never edits the builtin itself. |
| Interpolation | `{path}` inside a string evaluates a name with `.field` / `[index]` steps and formats it like `show` does. `{{` and `}}` write literal braces. Braces nest and quotes inside hide braces when finding the end. |
| Dict literals | Duplicate keys: the last value wins. No trailing commas in lists, dicts, or calls at this freeze. |

## 5b. Builtin contracts (frozen)

All builtins are first-class values (`f = len` works). Wrong argument counts
and unusable arguments are E304 unless a more specific code is listed.

| Builtin | Call | Returns | Errors / notes |
|---|---|---|---|
| len | `len(x)` | num — length of text/list/dict | E304 on a num |
| text | `text(v)` | text — the `show` formatting of v | — |
| num | `num(v)` | num — parses text/num | E303 if unreadable (`num("abc")`) |
| sum | `sum(list)` | num — `sum([])` is 0 | E304 on non-numbers |
| min / max | `min(a, b, ...)` or `min(list)` | the smallest / largest | E304 on empty |
| round | `round(x)` | num — **round-half-to-even** (banker's): `round(2.5)` = 2, `round(3.5)` = 4 | — |
| abs | `abs(x)` | num | — |
| sqrt | `sqrt(x)` | num | E303 when x < 0 |
| floor / ceil | `floor(x)` / `ceil(x)` | num | — |
| upper / lower | `upper(text)` / `lower(text)` | text | — |
| join | `join(sep, list)` | text — separator first | — |
| range / range_list | `range(n)` | list `[0 .. n-1]`; n ≤ 0 gives `[]` | alias pair, §3 |
| split | `split(sep, text)` | list of text — separator first | — |
| lines | `lines(text)` | list of text, split on line breaks | — |
| contains / has | `contains(container, part)` | bool — substring in text, item in list, key in dict | alias pair |
| trim | `trim(text)` | text without edge spaces | — |
| replace | `replace(text, from, to)` | text | — |
| starts_with / starts | `starts_with(text, prefix)` | bool | alias pair |
| kind_of | `kind_of(v)` | text — the value's kind name (table below) | — |
| code | `code(ch)` | num — code of first character (seed: Unicode code point; native: first byte, ASCII profile §12) | E304 on empty/non-text |
| char | `char(n)` | text — one character with code n (0–255) | E304 outside 0–255 |
| fail | `fail(msg)` | never returns — raises a Sagion error carrying msg | **E406**, catchable by `attempt`/`failed` |

**kind_of mapping (9 runtime tags → 7 names):** T_NONE→`none`,
T_INT/T_FLOAT→`num`, T_TEXT→`text`, T_BOOL→`bool`,
T_LIST/T_ALIST→`list`, T_DICT→`dict`, T_OBJ (and any unknown tag)→`kind`.
`any` is a label, never a kind_of answer. Non-finite numbers print
defined as `inf`/`-inf`/`nan` in both engines (finite guard before
any integer cast; no UB).

**jsonx library (`lib/jsonx.sion`, `jsonx.encode(v)`):** strict JSON
or E406 via `fail`. Escaping is single-pass over all 34 required
code points: `"`→`\"`, `\`→`\\`, U+0008→`\b`, U+000C→`\f`,
U+000A→`\n`, U+000D→`\r`, U+0009→`\t`, other U+0000–U+001F→`\u00XX`.
Non-finite num (value or key) fails — never emitted. Kind instance
fails. Dict keys: text keys escaped; num/bool keys coerced to quoted
text explicitly (`1`→`"1"`, `true`→`"true"`; note `1` and `"1"` then
collide as duplicate JSON names, last wins in strict parsers); none
key fails. Nesting deeper than 64 fails E406 (64 is the language
nesting boundary; measured dict-encoder seed wall ~107, so 64 keeps
list/dict/cycle E406 in both engines). Bytes >=127 escape as
\u00XX; a character with code >255 fails E406. Exponent
spelling (`1e+20`) is legal JSON and passes through.

| push | `push(list, value)` | none — appends `value` to `list` **in place** (amortised O(1)); aliases see the new element, exactly like index assignment (§5 Sharing). This is the normal way to grow a list; `xs = xs + [v]` still works but copies the whole list every time. | E304 on wrong argument count or a non-list first argument. Native profile: a non-number pushed into a shared numeric list through a parameter/global/any value raises E305 instead of widening (§12.8) |

## 5c. Gated module contracts (frozen)

| Member | Call | Returns | Errors |
|---|---|---|---|
| web.fetch | `web.fetch(url)` | the JSON body parsed into Sagion values (dict/list/text/num/bool/none) | E401 on any failure — unreachable host, bad status handling by the seed's fetcher, or a body that is not JSON. Non-JSON endpoints are out of scope at this freeze. |
| file.read | `file.read(path)` | text — the whole file, UTF-8 | E402 if the file cannot be read |
| file.write | `file.write(path, text)` | none — writes the text (formatted like `text(...)`) as UTF-8, replacing the file | E402 if the file cannot be written |
| sys.args | `sys.args()` | fresh list of text — the arguments after the program name; REPL: `[]` | — (snapshot per call; mutating it affects nothing) |
| sys.error | `sys.error(v)` | none — writes `v` formatted exactly like `text(v)` (any value), plus a newline, to stderr | — |
| sys.exit | `sys.exit(code)` | never returns — leaves the program; **uncatchable** by `attempt`/`failed` | E304 if `code` is not a num (bool counts as 1/0) or is non-finite / outside [-2^63, 2^63) |
| sys.env | `sys.env(name)` | text value of environment variable `name`, or `none` when unset or not allowlisted (default allowlist: SAGION_HOME, SAGION_TRUSTED_STDLIB; user widens via SAGION_ENV_ALLOW / launcher --allow-env NAME) | E202 wrong member / E206 wrong arity, as above |

**`sys` contract (v0.10.0).** Seed invocation: `sagion.py run prog.sion a b`
gives `sys.args() == ["a", "b"]` — everything after the program file;
the no-subcommand form `sagion.py prog.sion a b` is the same; the REPL
gives `[]`. Native: arguments after the program name, as byte-text
(non-UTF-8 OS arguments follow the native byte-text profile, §12).
Wrong member is E202 and wrong arity is E206, following the web/file
pattern — compile-time in the native profile, runtime in the seed
(same codes). `sys.exit` code: num only; a float truncates toward
zero; bool counts as 1/0; any other kind is E304 (compile-time when
statically known natively, runtime otherwise, both engines). The
host exit status is the truncated code modulo 256 (POSIX), so
`sys.exit(-1)` exits 255 and `sys.exit(300)` exits 44; natively the
code must lie in [-2^63, 2^63) and be finite, else E304 in both
engines (catchable, since the program has not left yet). `sys.exit` flushes stdout and stderr and
performs no Sagion-level cleanup (no scope-exit releases run).
`sys.error` returns none. The wasm profile refuses `use sys`
entirely (E901, §12.10/§12.14) — host-supplied argv does not make
`sys.args` available to wasm programs.

Paths are relative to the working folder the program was started from
(module *resolution* is relative to the importing file, §3; file *I/O* paths
are not — this asymmetry is deliberate and recorded).

## 6. Control flow (complete set at freeze)

`when / else when / else`, `loop N times`, `loop x in iterable`,
`repeat when cond`, `stop` (leave the innermost loop), `skip` (next round of
the innermost loop). `stop`/`skip` outside a loop is error E501 (reported as
"'stop' and 'skip' can only be used inside a loop"). There is deliberately
**no** separate while keyword: `repeat when` is Sagion's spelling.

## 7. Type & memory rules — seed-enforced labels now, native locking as frozen intent

- **Implementable type rules (v0.3.1, replacing the earlier paragraph):**
  every name has a *category* — `num`, `text`, `bool`, `list`, `dict`, a kind
  name, a function, or `any`. (1) A category is locked by the first
  **non-provisional** assignment in a scope. (2) `none`, `[]` and `{}` are
  **provisional**: they lock nothing, and the name adopts the category of its
  next real assignment — so `x = none` then `x = 5` is fine. (3) If two
  branches of a `when` assign different categories to the same outer name,
  the name becomes `any` after the join (no error). (4) Unlabelled function
  parameters are `any`: `add(1, 2)` and `add("a", "b")` are both legal.
  (5) A label (`score: num`) is a checked contract: it is **remembered** and
  enforced on every later assignment to that name in that scope chain,
  including `+=`. Labels may name a kind; function values can only be
  labelled `any`. (6) `any` means: no checks, dynamic dispatch.
  (7) **Labels beat widening:** a labelled name never widens at a branch
  join — every branch assignment to it is checked against the label (E302),
  in the seed and in the native compiler alike.
- **Seed→native migration, stated as breaking:** the seed interpreter enforces
  labels only (rules 5–6); the native compiler additionally enforces locking
  (rules 1–4) **before the program runs**. A dynamic program that runs on the
  seed can therefore be rejected by the native compiler. This is a known,
  accepted breaking migration at Stage 3, not silent divergence.
- Memory: reference counting with immediate release; no GC pauses; mutable
  by default (Sagion stays Python-easy here); no ownership annotations in source.
- Targets: native (LLVM) and WebAssembly. Speed claim, frozen wording:
  "In Rust's speed class — matching it, beating it on specific benchmarks."
  No stronger claim may be published in Sagion's name.

## 8. Error catalogue (stable codes)

| Code | Meaning |
|---|---|
| E101 | Unterminated string |
| E102 | `give` outside a `make` |
| E103 | `repeat` without `when` |
| E104 | Expected a name after `.` |
| E105 | Chained comparison |
| E106 | Expected token (general parse error) |
| E107 | Invalid assignment target |
| E201 | Name used before it is made |
| E202 | Data has no such key/field (via `.key` or `["key"]`) |
| E203 | Index out of range / value can't be indexed |
| E204 | Not loopable / loop count is not a number |
| E205 | Kind called with values but has no `start` |
| E206 | Wrong number of values in a call |
| E207 | Calling a value that can't be called |
| E208 | Assigning to `this` |
| E209 | Data key of an unusable type (not text/num/bool) |
| E301 | Division by zero |
| E302 | Type label mismatch |
| E303 | Conversion failure (`num(...)`, negative `sqrt`) |
| E304 | A builtin couldn't do what was asked |
| E305 | Wrong type for an operation (e.g. `"a" - 1`) |
| E401 | `web.fetch` failed |
| E402 | `file.read` / `file.write` failed |
| E403 | Removed form used (`fetch ... as json`, bare `read`/`write`) — migration error |
| E404 | Module cycle |
| E405 | Unknown module |
| E406 | `fail(msg)` raised by the program/library |
| E407 | `ask` reached end of input |
| E501 | `stop` / `skip` outside a loop, or crossing a `make` boundary |
| E900 | Seed-engine internal problem (incl. recursion-depth limit) |

**E206 vs E304, settled:** E206 is only for wrong argument counts in calls
to Sagion-defined functions and methods. Builtin calls never raise E206 — their
count/type failures are E304, and conversions are E303.

Errors print as: `Sagion error in <file>: Line N [CODE] — <plain-English message>`
and exit with code 1. Messages stay plain English; codes exist for tooling.
The line reported is the line of the innermost statement that raised the
error. A **parse** error (E1xx) is reported before anything runs, so no
program output appears; a **runtime** error leaves earlier `show` output
intact. Inside `attempt`, the `failed e:` variable holds the error's full
formatted text — `Line N [CODE] — message` — exactly as it would print.
(E501 previously printed without its code; v0.3.1 fixes that inconsistency.
Error text gained codes at v0.3.0 — a deliberate format change from Stage 1.)

## 9. REPL

`python3 sagion.py` (Stage 3: `sagion`) starts the REPL. It keeps names between
lines and runs a buffered entry when a line is blank or returns to the left
margin. **Multi-line blocks are supported** (this corrects the v0.3.0 text,
which wrongly said they were not): type a header line ending in `:`, then
indented lines, then a blank line to run the block. A line that is exactly
`exit` ends the REPL — `exit` is not a reserved word, so in a *file* it is an
ordinary name; only the REPL treats the bare line specially, which means a
REPL variable named `exit` cannot be inspected by typing its name alone.
Ctrl-D ends input on Linux; on Windows, Ctrl-Z then Enter is the equivalent
EOF. Expression results are not auto-printed; use `show`.

## 10. Name — "Sagion" (renamed 2026-12-12)

The language was renamed from its working name to **Sagion** on
2026-12-12 (Sag from *Sagittarius serpentarius*, the Secretary Bird,
plus ion). Files are `.sion`, the command is `sagion`. Trademark and
domain clearance remain required before any public release or
commercial use.

## 11. Environment pin

Seed engine: CPython 3.12.3 on Linux. Conformance boundary: any internal
Python failure the seed has not mapped to a code surfaces as **E900 with a
plain message — never a raw traceback**; deep recursion is E900. Those are
seed limitations, not Sagion semantics. Anything this spec does not mention is
**unspecified** — programs must not rely on it, and Stage 3 must raise it as
an amendment, not a guess. The conformance suite's 57 cases map to this spec
roughly as: files/examples (§4–§6), builtins (§5b), semantics probes (§5, §7),
stdin/EOF (§5), web/file gating (§1.4, §5c), module-relative resolution
(§3, incl. cycle and re-execution fixtures), cyclic printing (§5), kind
error codes (§5/§8), and 29 negative cases (§8 codes). `sys` (§5c) is
pinned outside the seed suite: native harness `sysargs`/`syserror`/
`sysexit`/`sysexitbad` (stderr and exit status compared with the
seed), back-end check parity, and the wasm refusal case.

---

*Frozen 2026-12-07 on Sam's acceptance of the four decisions in §1.
Amendments below this line only, each dated.*

---

## Amendment log

**v0.3.1 — 2026-12-07** (after independent review of v0.3.0; verdict was
"syntax frozen, semantics freeze candidate"). This amendment: adds the
sharing/equality/iteration/indexing/`show`/`ask`/closure/kind/signal rules
to §5; replaces the §7 type paragraph with implementable rules (provisional
`none`/`[]`/`{}`, branch joins to `any`, unlabelled parameters are `any`,
labels remembered, seed→native breaking migration stated); repairs the
grammar (kind blocks defined, legacy-fetch production, targets rooted at
names, comparison chaining forbidden as E105, repeated `not`/unary `-`
confirmed legal); adds the §5b builtin contract table with `range` /
`contains` / `starts_with` as primary names (old names kept as deprecated
aliases); completes the error catalogue (E102–E900) and fixes E501's missing
code; states `attempt`'s `e` contents and the parse-vs-runtime output rule;
records the pure-RC cycle-leak consequence in §1; corrects §9 (REPL blocks
were always supported; `exit` disambiguation stated); names the E900
conformance boundary in §11. Engine changes shipped with this amendment:
index errors no longer leak tracebacks, module cycles are E404, labels
persist, `stop`/`skip` cannot cross a `make`, loop operands are validated,
`num`/`sqrt` failures are E303. Conformance: 43/43 passing. One correction
to Stage One history: text repetition (`"a" * 3`) and list concatenation
were implemented in the seed all along — §5 of v0.3.0 misstated them; the
v0.3.0 line "arithmetic other than + on text is an error" survives only for
`-`, `/`, `%` on text.

**v0.3.2 — 2026-12-07** (errata, on the reviewer's recommendation — no
redesign). §5 consolidated: stale duplicate rows removed (two Equality rows,
two Kinds rows, a Printing row superseded by `show`, the Text `+` row merged
into Text & list ops). §1.3 rewritten to match §7 exactly. Type grammar now
admits kind names; §7 gains rule (7): labels beat branch widening.
Interpolation is `{path}` everywhere (§2 corrected). §5c added: `web.fetch`
and `file.*` contracts. §3: module resolution is now relative to the
**importing file** (engine changed to match; fixture-tested), module
execution semantics stated, and E403's exact triggers defined (legacy fetch
form, or referencing an undefined bare `read`/`write`). Error catalogue gains
E209 (unusable dict key) and E305 (wrong-type operation, now actually raised
by the engine); E206-vs-E304 settled in §8 (builtins never raise E206).
Stated and, where the seed was short, implemented: loop count/iterable
evaluated exactly once; `repeat when` is zero-trip when the condition starts
false; kind field-beats-method precedence and bound-method extraction;
dict-key constraints under index assignment (E209); cyclic values print with
`...` for the repeated part (engine `fmt` is now cycle-safe). §7 retitled:
category locking is **frozen intent** for the native compiler; only labels
are seed-enforced, and the status line at the top now scopes the freeze
accordingly. Conformance: 51/51 passing.

**v0.3.3 — 2026-12-07** (errata after the Stage Two brief review). The
review's main point is accepted in full: uncoded kind-attribute errors were
a frozen-format violation, not a cosmetic gap — §8's format is
program-observable through `attempt`'s `e`. Engine fix: missing field/method
on an instance now raises **E202**, pinned by two new cases (the raw error
and its `attempt`-caught contents). §3's "executes once" corrected by probe:
a module executes **every time** its `use` statement executes (fixture:
`tests/fixtures/usetime/` — two uses plus two loop rounds print the module's
top-level line four times); the cycle probe pair is now a suite fixture too
(`tests/fixtures/cyc/`). §5 kinds row: external field creation
(`p.speed = 5`) is stated as allowed — fields are dynamic. §5 errors row:
`attempt` catching E404/E405 from an inner `use` is stated. Accepted
limitation, recorded not fixed: no v0.2.0 engine snapshot exists, so the
historical Stage 2 moment rests on the project record plus §7's amendment
list; what is verifiable is Stage 2 as amended into the current contract.
Conformance: 57/57 passing.

**v0.3.4 — 2026-12-07** (editorial erratum only, after the combined
v0.3.3 + Stage Two brief review confirmed all substantive points closed).
§4's `kind_block` text still said fields exist *only* as `this` assignments
inside makes, contradicting §5's dynamic-fields rule added in v0.3.3; §4 now
points to §5. No behaviour change; conformance unchanged at 57/57.

---

## 12. Native profile (Stage 3) — v0.10.0, 2026-12-12

The native compiler (`sagionc.py`, LLVM) implements a **profile** of this spec.
Where this section and earlier sections differ, this section describes the
native engine and the earlier sections describe the seed; both are dated and
deliberate.

**12.1 Compile-time diagnostics.** Compilation failures print
`Sagion compile error in <file>: Line N [CODE] — message` to stderr and exit 1;
**no binary is produced** (a failed build removes any previous binary at the
output path). New code **E901** = "not in the native compiler yet", always
naming the interpreter fallback. Compile-time codes: E302 (label and
category-lock violations — genuine contract breaches), E405 at compile
time (one module name resolving to two different files in one program —
a build-time module-resolution failure), E901 (legal Sagion the native
compiler cannot yet generate: function values and closures, bound-method
extraction, module-function extraction, `ask`, `use web` / `use file`,
kind definitions inside a `make`, module state reached from inside a
kind method, unlisted builtins). Runtime codes stay as §8. Slice 4
(v0.7.0) removed `ask` and `use web` / `use file` from this list; §12.10
records what landed and the wasm profile's own E901 set.
In this profile some seed-runtime codes are raised at **compile time** when
the violation is statically known: E204 (loop over a statically
non-iterable value), E206 (wrong argument count at a direct call), E207
(calling a name that holds a value), E304 (statically wrong builtin
argument kind, e.g. `len(5)`). Static misuse of a listed builtin that has
no seed code of its own is E901 in this profile.

**12.2 Numbers.** Return types unify the same way: a `make` whose `give`
expressions mix int and float has return representation float (probed and
parity-pinned at v0.4.1). The spec's one category `num` has two native
representations, **int** (signed 64-bit) and **float** (IEEE double), with
promotion both ways on assignment (`x = 5` then `x = 2.5` is legal and
promotes; the reverse stores 5 as 5.0-valued float semantics per §5's
whole-float printing). Native **int is fixed-width: overflow wraps**
(two's complement). This diverges from §5's arbitrary-precision integers,
which remain the seed's semantics; benchmarks in the slice-1 brief were
measured with this fixed-width arithmetic. Division is true division (§5).

**12.3 Text.** In this profile the runtime is **byte-based**: `len`, indexing
and loop-in count bytes, and `upper`/`lower` map ASCII only. Non-ASCII text
therefore diverges from the seed's character semantics (measured:
`len("ঢাকা")` = 12 natively, 4 in the seed). A UTF-8-aware runtime is
scheduled for a later slice; ASCII behaviour is identical and parity-tested.

**12.4 `any` (implemented, v0.5.0).** The boxed representation designed in
`DESIGN-any.md` (`SagionVal`: tag + payload, reference-counted) landed in
slice 2. Programs §7 widens to `any` (branch disagreement, mixed call-site
parameter categories, parameters with no call-site evidence) compile and
run with runtime dispatch mirroring §5's tables. Checked unboxing into a
locked concrete slot fails at runtime with E302. Runtime codes reachable
through `any` code: E202, E203, E204, E209, E301, E302, E303, E304, E305
(enumerated in the slice-2 brief addendum). At v0.4.x these programs
rejected with E901.

**12.5 Names and provisional values.** Native names are allocated per
function: a name assigned anywhere in a function exists (zero-initialised)
throughout it, so reading a name whose only assignment sits in a never-taken
branch yields the zero value where the seed raises E201; reading a
provisional-`none` name before adoption likewise yields the locked type's
zero value. Recorded as native-profile divergences. **Definition order
(v0.8.1):** a name made by a direct top-level statement of a unit
(assignment, `use`, or `make`) is visible inside that unit's `make` bodies in any
definition order, matching the seed's pre-registration; a main-level name
so referenced lives in a typed LLVM global — one storage — and assigning
it inside a `make` writes the global (the seed's captured environment),
never a shadow local. A name made only inside a nested statement (a loop
or branch body) is NOT visible inside a `make`: both engines reject it
E201, and a module bound only by a nested `use` is likewise invisible
inside makes. One residue of the per-function allocation rule above:
calling a `make` before the referenced assignment has executed reads the
global's zero value where the seed raises E201 at the call (pinned as
the harness case `deforder_early_call`).

**12.6 Memory (v0.5.0).** Reference counting applies on assignment, at
parameter entry, and at **scope exit**: every function's exit block
releases its named locals, and expression temporaries are released at
their use points under an owned-temp convention (every expression result
owns one reference; consumers release it). Measured: a 3,000-call
string-building loop peaks at ~7 MB where the v0.4.x profile peaked at
~622 MB, output identical. The only remaining leak class is §1's accepted
one — reference cycles are never collected. Ownership was probed beyond
the original leak program in v0.5.0's post-review pass: dict/alist/field
compound targets, insertion and replacement churn, and argument/return
transfer over 50,000 iterations run clean (no allocator faults, output at
parity).

**12.7 Function values.** Makes are first-order in this profile: storing,
passing or returning a make, and nested makes capturing their surroundings,
are E901. Direct and mutually recursive named calls work.

**12.8 Dictionaries, representation selection, cycles (v0.5.0).**
*Keys.* Native dict keys may be int / text / bool / none — `none` keys work
at parity with the seed (probed). Bool keys **alias** int keys exactly as
in the seed (`{true: "b"}` is found by `d[1]`): bool keys canonicalise to
int on entry. A whole-number float key likewise canonicalises to int. A
**non-whole float key is a runtime E209** in this profile; the seed
accepts it — a stated divergence. Missing-key reads are runtime E202;
`d["k"]` and `d.k` are equivalent; iteration and printing follow insertion
order.
*Representation selection.* A list literal is an unboxed numeric list iff
every element is statically a number; otherwise it is a boxed element
list. The choice is per-variable and visible in one place only: assigning
a non-number into a numeric list's index **widens that variable** to the
boxed representation for the whole function (probed: `xs = [1, 2];
xs[0] = "hi"` gives `[hi, 2]`, at parity). The same widening applies when
a numeric-list variable is reassigned a boxed-list value — including a
list that contains a list (`xs = [0]`, then `xs = [xs]` in a loop builds
nested lists at parity; found and fixed in the v0.5.1 pass after the
first attempt rejected it with E302). Widening also applies when the
boxed value is built **inside a loop body** (`acc = acc + [c]` in a
loop over boxed elements): the widened type holds for the whole
function, loop back-edges included, and concatenating a numeric list
with a boxed list (in either order) yields the boxed list — both
found and fixed in the v0.7.1 pass (Stage 4 slice 1), where the slot
was previously read back as a numeric list on later iterations and
mixed concatenation raised E305. Equality is
representation-blind: a numeric list and a boxed list with equal elements
compare equal, at parity with the seed.
*push (2026-12-13).* `push(xs, v)` appends in place with geometric
growth; the numeric-list header's items live in a separate allocation
so growth never moves the header aliases hold. A hetero push
(non-number, including `none`/`bool`/`any`) on a local numeric list
widens the target's **whole alias group** (`b = a` assignments) to the
boxed representation for the whole function, so `a = [1, 2]; b = a;
push(b, "x")` shows `[1, 2, x]` through both names, at parity. A
parameter that may widen is boxed (`any`) at signature level: numeric
pushes through it still mutate the caller's list in place, a hetero
push raises **E305** at runtime (the seed widens — stated divergence),
because a typed caller alias could never see the widened form. The
same E305 applies to hetero push through a global or any-typed value
whose numeric list is shared; a sole-owner boxed numeric list (a kind
field, a dict-held list) widens in place and stays visible through
its box, at parity. Wrong arity and a statically known non-list first
argument are compile-time E304 (seed: runtime E304, same code).
*Cycles.* A value that contains itself prints the repeated part as `...`,
detected by identity, at parity with the seed (probed: a self-referential
dict prints `{s: ...}` in both engines, including through `text()`).
Releasing a cycle never fires — §1's accepted leak — and neither
printing, rendering, nor release can crash on a **cyclic** value.
*Depth limits (native divergences, labelled at v0.5.1).* The crash-safety
above is scoped to cycles. For very deep **acyclic** values the native
profile diverges from the seed, which computes them: equality beyond 64
levels of nesting fails with E900 (probed at depth 100, where the seed
answers `true`), and printing/rendering prints `...` beyond 200 levels
instead of the full structure (depth 100 prints fully, at parity —
203 characters in both engines). Release recursion follows structure
depth, so extremely deep acyclic values are a known native limit, not a
parity case.

### 12.9 Stage 3 slice 3: attempt, kind, use (v0.6.0)

**attempt/failed.** Runtime errors route through `sagion_raise`; when a
handler frame is active it fills a global error slot with the formatted
text (`Line N [CODE] — message`, byte-identical to the seed's error
variable) and `longjmp`s to the innermost `attempt` landing pad, which
`setjmp` established. `give`/`stop`/`skip` restore the handler depth of
their owning construct before branching, so control signals are never
caught and no stale frame can be landed in (verified: attempts inside
loops with `skip`, errors crossing function boundaries). Cost, stated:
frames abandoned by a caught error do not run their scope-exit
releases — a caught error leaks the abandoned frames' locals. The
bound is per catch, so a loop that catches an error every round leaks
every round: **unbounded over repeated catches**, a different practical
class from the §1.3 cycle leak. Unwind releases are therefore first in
slice 4's queue, before `attempt` is encouraged in long-running
programs.

**kind.** Instances are `SagionObj { rc, kind_id, fields }` with
dict-backed fields: dynamic external creation, insertion order, E202
with the seed's message (`this Player has no 'speed'`) all follow.
Kinds and methods register in a runtime registry at program start;
methods compile to a uniform boxed signature and dispatch by
(kind_id, method name) at runtime; construction calls `start` through
the same dispatch (E205/E206 as in the seed). Instances box into `any`
(tag T_OBJ): printing is the seed's `Kind(f=v, ...)` form with cycle
safety, equality is identity, truthiness is true. Method parameter and
return categories are inferred like makes', unioned across kinds by
method name — two kinds giving one method name incompatible signatures
is a stated limitation of this profile (probed: the same method name
returning int on one kind and text on another dispatches and computes
correctly on both engines, both callers going through boxed returns). Boundaries kept: bound-method
extraction (`f = p.m`) stays E901 (a function value, §12.7); a `kind`
statement inside a `make` body is E901 in this profile (top level and
module top level work); using a kind name without calling it is E901.
Kind *definitions* take effect at their statement's execution point,
as in the seed: kinds are registered (names and method tables) at
program start, but a kind becomes constructible only when its `kind`
statement executes, and constructing it earlier is a runtime E201 —
probed at parity (a kind defined inside a taken `when` block works;
construction before the definition point fails E201 on both engines).
Module-level names and module functions are not reachable from inside
kind methods in this profile (E901; see the `use` paragraph below).

**use.** The compiler resolves the module graph at build time (§3
search order, per importing file) and compiles each module's top level
into an init function returning a **fresh namespace dict per
execution** — a `use` statement calls it every time it executes, so
the seed's re-execution semantics hold exactly (probed: a module with
a top-level `show` used twice plus twice in a loop prints four times;
re-`use` rebinds a fresh namespace). Module-level names live in the
namespace dict; module functions take it as a hidden first parameter
(the seed's captured env) and read/write module state through it, so
state, `reset()`-style mutation, and sibling calls behave as in the
seed (probed). Cycles are detected on a runtime stack by module name
→ E404 at run time, so an unexecuted cyclic `use` never errors; a
module that cannot be found compiles to a stub that raises E405 when
the `use` executes (not a compile error). `use web` / `use file` stay
E901 (gated power, slice 4). Boundaries and divergences, stated:
extracting a module function as a value (`f = mathx.square`) is E901
(calling through the namespace is the supported form); module-level
names are `any`-typed at function boundaries; module-level names and
module functions are not reachable from inside kind methods in this
profile (E901); calling a missing module member is a compile-time
E202/E207 (the seed raises them at run time); one module name
resolving to two different files in one program is rejected at
compile time; if a module's init raises and the error is caught, the
cycle-stack entry is not unwound, so re-executing that same `use`
inside the handler's scope can raise a spurious E404 (the seed
discards its loading mark in a `finally`). A seed bug found while
probing: interpolation paths through an instance (`"{this.name}"`)
crash the seed with E900 (its path walker uses raw attribute access
on instances); the native compiler follows the spec and evaluates
them as paths — divergence in the spec's favour, recorded here.

**12.10 Slice 4 (v0.7.0): unwind releases, ask, gated web/file, the
wasm target, and measured speed.** **Unwind releases:** every compiled
function (make, method, module function, module init, main) registers
its reference-counted locals' slot addresses with a runtime frame
registry at entry; `sagion_raise`, before longjmp, releases the slots of
every frame pushed after the handler's try-depth and pops those
frames, and restores the module-stack depth each abandoned frame
recorded — so slice 3's stale cycle-stack entry after a caught
module-init error is closed by the same mechanism. The handler's own
frame is never unwound (its locals stay live, matching the seed's
shared attempt env). Frames with no reference-counted locals skip
registration entirely (measured: recursive fib32 0.0825 s → 0.050 s);
functions whose body contains no `attempt` also skip the try-base
snapshot (→ 0.0211 s). Stated limits: in-flight expression temporaries
inside the raising function (SSA values, not slots) still leak per
catch — small and bounded; registry caps are 256 frames × 96 slots,
beyond which tracking silently stops. Probe: a called function
building a ~5,000-char text then raising, caught 3,000 times, holds
peak RSS at ~11–12 MB (the pre-fix shape leaks ~15 MB over the run).
**`ask`** is a native expression: prints the prompt plus one space,
reads a line (trailing newline stripped), returns text; EOF raises
runtime E407 with the seed's message. **`use file`:** `file.read`
returns the whole file as text, `file.write` replaces the file and
returns none; failures raise runtime E402 through `sagion_raise` (so
`attempt` catches them). **`use web`:** `web.fetch(url)` fetches and
parses JSON into Sagion data (dicts, lists, text, num, bool, none) via a
runtime JSON parser; transport is libcurl (dlopen'd at first use);
failures raise runtime E401. TLS certificate and hostname verification
are ON by default (no insecure fallback); only http/https URLs and
redirects are accepted; redirects are followed (up to 10; an https-to-http downgrade redirect is refused with E401) with
verification at each hop; HTTP status >= 400 raises E401 even when the
error body is JSON, and a non-JSON success body raises E401 — seed
parity throughout. Connect timeout 5s, total timeout 10s, response
cap 16 MiB (both engines). Pinned by tests/run_web_check.py (local
fixture: 200 JSON, 404 JSON, 200 HTML, redirect, self-signed cert, CA-signed https, https-to-http downgrade refused). JSON integers beyond the signed
64-bit range arrive as floats natively (the §12.2 int profile
applied to JSON); the seed keeps them exact — a stated divergence.
The same profile applies through `num()`: integer-shaped text
parses exactly within the signed 64-bit range (v0.7.1 — before, it
passed through a double and lost precision near the top of the
range); beyond the range it arrives as a float.
JSON nested 5,000 deep parses on both engines (printing/releasing
such a value still follows §12.8's depth behaviour). A machine
without libcurl.so.4 fails the first `web.fetch` with E401 "web
support is unavailable in this build". Stated divergences for E401/E402: the
native error carries the call-site line and a C-style reason string;
the seed's carries no line (its builtins raise line-less errors) and
Python's errno text. Code, catchability and control flow match.
Unknown members of web/file are compile-time E202; wrong arity
compile-time E206. The runtime now uses explicit-width integers
(int64_t) throughout, so the wasm32 build shares the native ABI.
**Wasm target:** `sagionc build <file> --target wasm` emits a
wasm32-wasi module linked against the wasm build of the same runtime
(zig cc supplies the WASI libc; the generated entry is named
`sagion_main` behind a C `main` shim because LLVM's wasm backend rewrites
a function literally named `main`). Verified: hello and the feature
tour run under Node's WASI with output identical to the seed; a
self-contained browser page (`tests/wasm/sagion-in-browser.html`) runs
hello from an embedded module through a small JS WASI shim. First
delivery of the page was broken — the shim cached a DataView over the
wasm memory buffer, which detaches when memory grows during startup,
so the first WASI call threw and the page died silently; the shim now
takes a fresh view on every call and surfaces errors in the page.
Verified by executing the page's own script end-to-end (DOM stubbed)
with the full expected output; not click-tested in a live browser
here. The wasm profile's E901 set: `attempt`/`failed`
(setjmp/longjmp needs the wasm exception proposal), `use web`,
`use file` (and `use sys` from v0.10.0, §12.14 — refused as a
whole; host argv does not enable `sys.args` on wasm). `ask` works where
the host provides stdin. **Measured
speed** (medians, same machine, process start included, 2026-12-08;
Rust = rustc -O, C = gcc -O2, Python = CPython 3.12): fib(25) — Sagion
0.0018 s, Rust 0.0017 s, C 0.0015 s, Python 0.0385 s; fib(32),
work-dominated — Sagion 0.0211 s, Rust 0.0117 s, C 0.0067 s, CPython
0.407 s (Sagion ≈ 1.8× Rust, ≈ 3.1× C, ≈ 19× CPython); a 5M loop is closed-form-optimised by all native
compilers and measures startup more than work (Sagion 0.0077 s, Rust
0.0013 s, Python 0.72 s); a text+dict workload — Sagion 0.0089 s vs
Python 0.0359 s. The honest position: Sagion native is in the native
speed class — effectively tied with Rust at fib(25) scale, ~2–3×
behind on call-heavy work, ~4–94× ahead of CPython (measured rows: text+dict ≈4×, fib ≈19–21×, loop ≈94×). No
faster-than-Rust claim is made.

### 12.11 Stage 4 slice 1 — the front-end, written in Sagion (v0.7.1)

Stage 4 (self-hosting) began on Sam's word, 2026-12-08. Slice 1 is
the compiler's front-end written in Sagion itself:
`compiler/frontend.sion` — lexer, parser, and a canonical AST dump
(one line per node, fixed attribute and child order; design in
`DESIGN-stage4.md`). The contract is triple-verified by
`tests/run_frontend_check.py` over every `.sion` file in the project
(31 files, including `frontend.sion` parsing itself): the seed
parser's reference dump (`tools/ast_dump.py`), the front-end running
on the seed interpreter, and the front-end compiled natively must
agree byte for byte except the one pinned §12.2 token below. The
one pinned divergence: a
source literal beyond the signed 64-bit range (`probe1.sion`'s
100000000000000000000) is exact in the seed and arrives as a float
through the front-end's `num()` natively — the §12.2 profile,
recorded in the check itself. Building the front-end exposed seven
defects in the native compiler/runtime, all fixed in v0.7.1 and
pinned by new native-harness cases (50 total; `fwdrec`, `branchalloc`, `loopwiden`, `loopalist`, `mixedconcat`, `braceesc`, `bignum`): (1) a call to a
not-yet-return-inferred function (forward/mutual recursion) typed
its result as a placeholder instead of `any`, rejecting valid
programs with E201/E305; (2) interpolation's `{{`/`}}` escapes were
mis-scanned (and `}}`-only strings skipped scanning entirely),
crashing the compiler with a traceback — §12.1's no-traceback rule
is restored for these; (3) allocas created inside branches did not
dominate the exit block (LLVM verify failure) — they are hoisted to
the function entry; (4) `loop x in ...` bodies did not merge their
assignments back into the enclosing inference env (see §12.8's new
widening paragraph); (5) looping over a boxed list released the
iterable twice (use-after-free, ASan-verified); (6) mixed
numeric/boxed list concatenation raised E305 (see §12.8);
(7) `num()` lost integer precision near the top of the 64-bit
range (see §12.10). No seed behaviour changed; the seed suite is
unchanged at 57. Two stated front-end limitations, carried from the
design spike (D4/D5): **error parity is not yet part of the
contract** — the check covers the valid corpus only; on a lex/parse
error the front-end fails loudly (a marker line plus a runtime
error, non-zero exit) rather than reproducing the E101–E107 texts,
whose parity is slice-2 work alongside the back-end's diagnostics;
and **the front-end's lexer is ASCII-exact** — it classifies names
and digits by explicit ASCII sets, while the seed lexer accepts
Unicode names (Python `isalpha`), so a future corpus file with a
non-ASCII identifier would diverge by design, not by regression.

### 12.12 Stage 4 slice 2a — the back-end, written in Sagion (v0.8.0)

*(Historical 2a record. 2b has landed — §12.13 supersedes this
section on the surface question, including its refusal rules.)*

Slice 2 of Stage 4 puts the compiler's back-end in Sagion, in two
passes stated in advance (design in `DESIGN-stage4-slice2.md`):
**2a (this section) is the core back-end; 2b — `kind`, `use`,
`attempt`/`failed`, `ask`, `use file`/`use web` in *target*
programs — completes the slice, and the slice is not complete
until 2b lands.** `compiler/backend.sion` (~2,250 lines) performs
type inference and LLVM IR text emission mirroring `sagionc.py`'s
rules (§12.1–§12.10) rule for rule; where the two disagree, the
back-end is wrong — with one qualifier: `sagionc.py` is the port's
implementation reference, not the authority. Where `sagionc.py`
itself diverges from §12.1–§12.10 and the seed's behaviour,
`sagionc.py` is wrong and is fixed (twice in this slice, below);
slice 3's fixpoint inherits the same precedence — SPEC and seed
behaviour first, `sagionc.py` second. The slice-1 front-end became a shared module,
`compiler/frontlib.sion`, used by both drivers (the front-end check
still passes; its corpus grew from 31 to 35 files with the split,
the back-end itself, and the `modcall` fixture). Frontlib number
tokens now also carry their raw source text, so the back-end can
tell an integer literal from a float literal exactly (Sagion's `text()`
renders whole floats as integers on both engines, by design). A
beyond-i64 integer literal is emitted as its raw digits by both
the back-end and `sagionc.py`; clang wraps the constant mod 2^64 —
the §12.2 fixed-width profile — identically on both hostings
(measured: 100000000000000000000 compiles to 7766279631452241920
from both compilers).

**Driver contract (the slice-1 spike's D3, decided):** no new
language surface. The back-end reads `input.sion` and writes
`output.ll` via `use file` (which already has `read` and `write`
in both engines). `use sys` (argument access) is formally proposed
for slice 3's spike, where the self-compile driver needs it. The
emitted IR text is assembled by clang and linked against the
existing `runtime.c` object — the runtime is the language's
library, not part of the compiler being ported, and stays C (as it
does for `sagionc.py`).

**Verification** (`tests/run_backend_check.py`, 50 cases): every
native-harness parity case whose AST uses only 2a surface, plus
the eligible runtime-error cases, is compiled by the back-end
hosted on the seed interpreter AND by the back-end compiled
natively; the two emitted IR files must be byte-identical, and the
assembled program's stdout must equal the seed interpreter's,
byte for byte. Cases using 2b surface must be refused loudly
(`BACKEND-UNSUPPORTED`, no IR written) — a silent success fails
the check. The compile-error cases must be rejected with the same
error codes (message texts mirror `sagionc.py`'s for the covered
codes but are not themselves pinned).

Building the back-end exposed **two defects in `sagionc.py`**, both
fixed in v0.8.0 and pinned by the new `modcall` fixture case
(native harness 51/51): (1) signature collection inferred each
unit's returns before later units were registered, so a `make` in
one unit calling another unit's functions raised a spurious E202
inside return inference (swallowed), then a misleading E201 for
any `give` naming a loop-assigned local — collection is now two
passes (register all units, then infer); (2) a module call inside
a `make` crashed code generation (`KeyError`) because the module
namespace lived only in `main`'s locals — a top-level `use` now
also publishes the namespace in a module global, matching the
seed's lexical capture. Stated back-end limitation, same family
as §12.11's D5: **string-literal emission is exact for ASCII**;
a non-ASCII literal's byte length differs between hostings (the
seed counts characters, the native runtime counts bytes), so
dual-host byte-identity is claimed for ASCII corpora only.

### 12.13 Stage 4 slice 2b, part 2 — the back-end's full surface (v0.9.0)

Slice 2 is complete: `compiler/backend.sion` (~3,130 lines) now
covers the whole target-program surface — every case in the
pre-existing native-harness corpus compiles; nothing there is
refused. (Two check-local escape shapes below pin deliberate
compile-time refusals at the profile boundary; they are new
cases, not corpus cases.) `ask` and the `use file` / `use web`
powers (file.read, file.write, web.fetch) compile through the
same runtime entry points as `sagionc.py`. The legacy
`fetch "..." as json` form is **not** a power: it compiles to a
stub that raises **E403 when evaluated** and never fetches —
the §3 migration error, exactly as the seed behaves (corrected
in v0.9.1; see the log). `use` modules compile as a
graph: units are loaded recursively with the §3 resolution order,
inferred per unit, and emitted as per-execution init functions
returning namespace dicts; module state lives in the namespace,
module cycles raise E404 at run time via the runtime cycle stack,
one module name resolving to two files is compile-time E405, and
a module that cannot be found compiles to a stub that raises
**E405 when the `use` executes** (§12.9 — not a compile error).
`attempt`/`failed` compiles with the §12.9 try-depth discipline
(loop entry depths recorded so `stop`/`skip`/`give` restore the
right depth). `kind` compiles with registration at unit start,
definition at the kind statement (§12.9 timing: constructing
before it executes is runtime E201), construction through `start`,
boxed method dispatch, and field read/write; method parameter and
return inference is by method name unioned across kinds, as in
`sagionc.py`.

The check (`tests/run_backend_check.py`, 70 cases) keeps the
§12.12 contract — dual-hosted byte-identical IR, assembled output
byte-identical to the seed — and adds check-local cases: the
`tests/stage2.sion` capstone (kinds, attempt and modules together),
the `usetime` re-execution and `modcycle` E404 fixtures, and the
dynamic-escape shapes the slice-2 spike queued, each probed
against both engines first: methods on objects held in lists and
dicts, and module variables read through an alias, are at parity;
a module namespace held in a list and called through it compiles
and raises runtime E207, matching `sagionc.py` — the **seed succeeds**
here (its namespaces hold real function values), so this is the
§12.7 function-values limitation expressed dynamically, a stated
native-profile divergence; calling a module through an aliased
name is refused at compile time (E901, the same boundary); and
reading a module function directly as a value (`f = mod.fn`) is
**module-function extraction, compile-time E901** under §12.1 and
§12.9 — also a divergence from the seed, which succeeds and
prints a function-object repr (a seed wart; the repr embeds an
address and is not stable output). Indirect reads through data
(an alias, a list, a dict) are not statically extraction and fail
dynamically instead, as the E207 shape above shows. (The E901
classification was aligned across both compilers in v0.9.1;
before that, `sagionc.py` deferred the direct read to a runtime E202
and the back-end rejected it with E202.)

Building part 2 found **three defects in `sagionc.py`**, each fixed
and mirrored in the back-end: comparing a scalar or text value to
`none` emitted invalid IR (ordering against `none` is E305;
equality follows §12.8 — pinned by `nonecmp` and `noneord`); the
try depth on the `give` path was reset before the given value was
computed, letting an error raised by the value escape its
`attempt` (pinned by `attemptgiver`); and the make-global scan
missed names inside dict literals, so a power call inside a dict
inside a make crashed code generation (pinned by `powerdict`).
Two §12.5-family divergences are pinned in the native harness,
not hidden: a provisional-`none` name whose slot later adopts a
concrete category compares as that category's zero value, not as
`none` (`provnone_cmp`), and a make whose `none` give is discarded
by return inference returns the locked category's zero value on
the none path (`provnone_ret`).

The closing full-suite run found **a fourth defect, in both
compilers**: the list-concatenation paths never released the left
operand (expression context) or the `convert()` boxes, so every
`xs = xs + [x]` in a loop leaked the previous list and retained
memory grew quadratically — the natively compiled front-end,
whose lexer and parser accumulate by concatenation, was killed
past 5.9 GB parsing `compiler/backend.sion` while the seed
front-end completed. Fixed in `sagionc.py` (`binop` list/alist/any
paths, `binop_values` alist path) and mirrored in
`compiler/backend.sion`; pinned by `concatbuild` and `concatnum`.
With the fix, the native front-end parses the 115 KB back-end
source and its dump is byte-identical to the reference.

### 12.14 Stage 4 slice 3 — the fixpoint, `use sys`, golden diagnostics (v0.10.0)

Slice 3 completes Stage 4: the Sagion-written compiler compiles
itself to a **fixed point on the compiler source**, plus spot-case
parity through the self-compiled compiler (`tests/run_fixpoint_check.py`:
sagionc builds the back-end → that compiles `compiler/backend.sion` →
the self-compiled compiler compiles it again → IR byte-identical;
corpus spot cases compiled by the self-compiled compiler match the
seed). That is strong bootstrap evidence, not a proof of identical
behaviour on every input. `sagionc.py` is no longer in the build path
for the compiler itself; the `sagion` launcher builds programs with
the self-hosted compiler (`build/backend.bin`, bootstrapped once
via sagionc, thereafter self-rebuilt), assembling with clang +
`runtime.c`. Self-compile takes ~100–230 s in this VM depending on load
(measured 99.5 s / 111.3 s unloaded, 219.7 s / 232.1 s under
shared-CPU throttling, 2026-12-12).

Self-compilation exposed five defects invisible to the corpus,
each fixed and pinned: generated IR names colliding with user
locals (all generated names now contain a dot Sagion identifiers
cannot: `%t.1`, `%arg.0`, `entry.0`; `namecollide`); sibling module
calls emitted as main-unit calls (`sibcall` fixture; the same shape
inside a module kind's method is a loud refusal, mirroring sagionc's
E901); diagnostics printed before raising, flooding stdout with
3,500 caught speculative errors on a successful self-compile
(errors now record and raise silently; only the driver prints);
a name first assigned inside a `failed` handler crashing code
generation in both compilers (`handlerlocal`); and global symbol
collisions — underscore-joined method/module symbols, and, worse,
two modules defining the same kind name silently sharing one kind
identity. Kind identity is now (unit, name, occurrence) in both
compilers and method symbols are unit-qualified
(`@sagion_m.<unit>.<kind>.<occurrence>.<method>`, module functions
`@sagion_mf.<mod>.<fn>`); pinned by `kindcollide` and `kindunits`.
The occurrence component (review follow-up, same day) covers
redefinition in one unit: `kind Player` twice — earlier instances
keep the first kind's methods, as in the seed (`kindredef` parity).
Residual, stated: a construct site binds lexically to the latest
definition above it, where the seed binds the name at call time —
a make defined before a redefinition and called after it builds
the first kind natively, the second in the seed (`kindredef_make`
pinned divergence). The noise fix also unmasked a masked divergence:
function values used as values now refuse loudly in the back-end
(E901 class), matching sagionc.

**`use sys`** joins `file`/`web` as a gated power (seed 0.3.5,
both compilers, runtime): `sys.args()` gives the arguments after
the program name as a list of text (seed: after `prog.sion` in
`sagion.py run prog.sion …`; REPL: `[]`; each call a fresh snapshot;
non-UTF-8 OS arguments follow the native byte-text profile);
`sys.error(text)` writes text + newline to stderr; `sys.exit(code)`
leaves the program and cannot be caught by `attempt`/`failed`
(pinned by `sysargs`/`sysexit`). The wasm profile refuses
`use sys` (E901, pinned in the wasm check); a WASI host must
supply argv for the entry shim. The back-end driver takes
`[input.sion [output.ll]]` from `sys.args()` (zero/one/two args;
more is the usage diagnostic `BACKEND-ERROR Line 0 [E206] -
usage: backend [input.sion [output.ll]]` on stderr, exit 1), so the
self-hosted compiler is invoked on named files; the launcher
removes any pre-existing output before invoking it, closing the
stale-output limitation without a `file.delete` power. When the
launcher rebuilds `build/backend.bin` itself it assembles to a
temporary path and replaces the compiler only on success, so a
failed self-rebuild never deletes the last working compiler.

**Golden diagnostics.** The back-end is the user-facing driver, so
its diagnostics are interface: representative failures (E302,
E201, E901-unsupported, syntax, usage) pin channel (stderr), full
line, exit code 1, empty stdout and absence of `output.ll`, in the
back-end check on both hostings and through the self-compiled
compiler in the fixpoint check. Error recording rules: the record
is cleared when the driver starts; an escaping error overwrites
any speculative record; a non-recorded escape prints a defined
generic line (`BACKEND-INTERNAL - …`, or
`BACKEND-ERROR - syntax error: …` from the front-end's record —
the front-end now records and raises silently, drivers own the
channel), never a stale speculative line. Success prints one line
to stdout naming the output written. Seed-vs-native diagnostic
text divergence otherwise stands as §12 states it (E401/E402).

**v0.4.1 — 2026-12-07** (native-profile amendment, after the slice-1 brief
review). Adds §12 as above; corrects no seed behaviour. Compiler fixes in the
same pass: E901/E302 reclassification (§12.4 cases), compile errors can no
longer leak a Python traceback from the inference phase, failed builds remove
stale binaries, E302 messages use correct articles ("an int"). Native harness
at 18/18 including pinned overflow, parity for promotion and float edges
(`0.1 + 0.2` prints identically), and the return-unification pin (int/float
gives -> float return, §12.2). Build pin recorded in `requirements.txt`
(llvmlite 0.50.0; gcc 13.3; CPython 3.12.3).

**v0.5.0 — Stage 3 slice 2 (7 Dec 2026).** §12.4 and §12.6 rewritten and
§12.8 added, per the slice-2 build: boxed `any` (design in `DESIGN-any.md`),
dictionaries, mixed lists, scope-exit release with an owned-temp
convention, the second builtin batch (`abs sqrt floor ceil round min max
contains starts_with trim replace split lines join range`), list/text
repetition and concatenation, and the §5 modulo sign rule. No seed
behaviour changed. Native harness at 21/21; benchmarks unchanged.
*Post-review correction, same day:* the first v0.5.0 delivery carried this
log entry ahead of the §12 body — the body amendments were applied in the
correction pass, together with the dict-key dispositions (none keys at
parity; bool↔int aliasing at parity; non-whole float keys E209),
representation-selection rules, cycle behaviour, the E303 checks
(`sqrt` of a negative, `num` of non-numeric text), and the compile-time
E204/E206/E207/E304 placements recorded in §12.1. Native harness at
32/32 after the correction pass.

**v0.5.1 — editorial tidy-up (7 Dec 2026), after the slice-2 acceptance
check.** §5's Dict keys row corrected to measured seed behaviour (`none`
keys are legal; the row had omitted them, contradicting §12.8). §12.8
gained the nested-list widening sentence and an explicit depth-limits
clause: the >64-level equality E900 and the 200-level printing backstop
are labelled native divergences for deep acyclic values, and the
no-crash statement is scoped to cyclic values. One engine fix rode along:
reassigning a list-containing-list to a numeric-list variable now widens
instead of rejecting with E302 (loop-merge type joins had the same gap;
both fixed and pinned as the `nestedlists` case). The slice-2 design
spike gained an outcomes annotation. Native harness at 33/33; seed
unchanged at 57/57.

**v0.6.0 — 2026-12-07** (Stage 3 slice 3, on Sam's word "move"). New
§12.9: `attempt`/`failed` via the `sagion_raise` router + setjmp/longjmp
landing pads; `kind` objects (dict-backed fields, registry dispatch,
boxed method signature); `use` modules (build-time graph, per-execution
init functions, runtime cycle stack). Headline parity: `tests/stage2.sion`
— kinds, attempt and modules together — is byte-identical on both
engines. Native harness 33 → 36 (kinds, attempts, modstate fixture,
missing-module E405); seed 57/57 unchanged. Benchmarks in the slice-1
class (loop 0.0087 s, fib(25) 0.0031 s, medians of 5); leak program
~12 MB peak. Two compiler bugs found and fixed on the way: `cat()` let
a TEXT rule outrank ANY in mixed binops (nested any-text concats
compiled to a bogus literal), and the dict-key ownership convention
(rc 2 for order+keys) was violated by the new obj/module key setters
(use-after-free under ASan). A seed bug is recorded in §12.9:
interpolation paths through instances crash the seed with E900;
native follows the spec. Compiler 0.6.0.

**v0.6.1 — 2026-12-07** (slice-3 review fixes; the review accepted the
engine and flagged the document). §12.1's E901 list is amended to the
actual boundaries (kind/use/attempt/dicts/any-widening removed; the
two-files module rejection is assigned compile-time E405 and the
compiler now prints it in the standard format). The v0.5.1 log entry,
split by the v0.6.0 insertion, is restored whole. §12.9 corrections:
the module-resolution cross-reference is §3, not §6; the caught-error
leak is labelled unbounded over repeated catches, with unwind releases
first in slice 4's queue; kind definition timing is now specified and
at parity — a kind is constructible only once its statement executes
(runtime E201 before that point), probed both ways; the method-name
signature union is probed (int-returning and text-returning same-named
methods dispatch correctly); the kind paragraph cross-references the
module-state E901. The review's `cat()`-class probe also caught a
fourth instance, now fixed: interpolation `{path}` steps were dropped
by the native path walker (`"{d.s}"` rendered the base value's
fallthrough, printing `none`), and `to_text` fell through to a literal
`"none"` for any/dict/list-object values — paths are now compiled
through the ordinary expression machinery and `to_text` renders heap
values properly. Native harness 36 → 40 (catmatrix, condkind,
methodunion, kind_before_def); seed 57/57. Compiler 0.6.1.

**v0.7.0 (2026-12-08, slice 4)** — §12.10 added: unwind releases via a
runtime frame registry (caught-error leak closed for registered
frame locals within the registry caps of §12.10; stale module cycle-stack entries closed with it), `ask` native,
`use file` / `use web` native (JSON fetch), the wasm32-wasi target
(`--target wasm`) with its own E901 set, explicit-width runtime
integers, two measured call-path optimisations (empty-frame skip,
no-attempt try-base skip), and the first Rust/C/CPython comparison
table, stated without a faster-than-Rust claim. §12.1 E901 list
updated. Native harness 40 → 43 (askline, unwind, filepower); wasm
check 2/2; seed 57/57. Compiler 0.7.0.

Correction note (v0.7.0, 2026-12-08, post-review): the slice-4
acceptance check's corrections are recorded in §12.10 and the
slice-4 brief §10 — the CPython speed range restated from measured
rows only (~4–94×; the '~200×' figure was an unmeasured
extrapolation, withdrawn), redirects followed in `web.fetch`
(FOLLOWLOCATION, parity break found by probe and fixed), JSON
integers beyond the signed 64-bit range stated to arrive as floats,
the no-libcurl E401 behaviour stated, 'leak closed' scoped to
registered frame locals within the registry caps, and the browser
page's detached-DataView bug (first delivery, broken for hello
itself) fixed at the root cause. Compiler unchanged at 0.7.0;
native harness at 43/43, seed at 57/57, wasm check 2/2.

**v0.7.1 — 2026-12-08** (Stage 4 slice 1; compiler bugfix release).
The front-end of the compiler now exists in Sagion (`compiler/
frontend.sion`, §12.11, DESIGN-stage4.md), triple-verified over the
31-file corpus with one pinned §12.2 divergence. Seven native
compiler/runtime defects it exposed are fixed and pinned by seven
new harness cases (native harness at 50/50; seed unchanged at
57/57; wasm check 2/2): forward/mutual-recursion return typing,
interpolation escape scanning ({{ }} and }}-only strings),
entry-hoisted allocas, loop-body inference merging with
function-wide representation widening, a double release when
looping over a boxed list, mixed-representation list concatenation
in `sagion_any_add`, and exact integer parsing in `num()`. SPEC
v0.7.1: §12.8 widening paragraph extended, §12.10 `num()` note,
§12.11 added. Compiler 0.7.1.

**v0.8.0 — 2026-12-08** (Stage 4 slice 2a, on Sam's word "yes").
§12.12 added: the back-end in Sagion (`compiler/backend.sion`) —
inference + LLVM IR text for the core surface, dual-hosted
byte-identical IR, output parity over the eligible corpus, loud
refusal of the 2b surface (`kind`/`use`/`attempt`/`ask`/`web` in
target programs), which completes the slice when it lands. The
front-end became the shared `compiler/frontlib.sion` module (its
number tokens now carry raw source text); the driver contract is
fixed paths via `use file`, no new language surface. Two
`sagionc.py` defects found by the build and fixed: single-pass
cross-unit signature inference (spurious E202 → misleading E201)
and module calls inside a `make` crashing code generation;
both pinned by the `modcall` fixture. Conformance: seed 57/57,
native 51/51, wasm 2/2, front-end check 35/35, back-end check
50/50. Compiler 0.8.0.
*Post-review clarifications, same day (slice-2a acceptance):*
§12.12 gained the precedence qualifier (SPEC + seed behaviour
outrank `sagionc.py`, which is the port's reference, not its
authority) and the beyond-i64 literal emission rule (raw digits,
clang wraps mod 2^64, identical from both compilers — measured).
The review's namespace probe was run and found a genuine
two-way definition-order divergence, recorded for 2b in the
slice-2 spike's checklist: a `make` reading a plain global
assigned later is accepted by the seed (call-time lookup) and
rejected E201 by the native compiler, while a `make` calling a
module bound by a loop-nested `use` is rejected E201 by the seed
(the nested `use` does not pre-register) and accepted natively
(namespaces are collected unit-wide; the loop re-`use` rebinds
the module global, fresh state per iteration — output 1, 1 on
both iterations where the seed runs the equivalent top-level
shape). Neither shape is in the harness today; 2b decides parity
direction under the precedence rule above.

**v0.8.1 — 2026-12-08** (Stage 4 slice 2b, part 1: definition-order
parity; compiler bugfix release). The 2a review's parked decision
was taken under §12.12's precedence rule — match the seed on both
shapes — and probing widened it: the native compiler had rejected
a `make` reading ANY main-level global, even one assigned before
the make (a latent bug against §5's assignment rule; the canonical
counter pattern is exactly a make reading/writing a global). §12.5
now states the rule: direct top-level names are visible inside
makes in any order and live in typed LLVM globals with
write-through (captured-environment semantics); nested-only names
and nested-`use` modules are invisible inside makes (E201, both
engines); calling before the assignment executes reads the zero
value (the §12.5 family, pinned as `deforder_early_call`). The
rules are mirrored in `compiler/backend.sion`. Pinned by new
harness cases `deforder`, `defordermod`, `deforder_loopuse`,
`deforder_loopvar`. Conformance: seed 57/57, native 56/56, wasm
2/2, front-end check 37/37, back-end check 54/54. Compiler 0.8.1.
The rest of slice 2b (`kind`/`use`/`attempt`/`ask`/`file`/`web`
in the back-end's target programs) follows in v0.9.0.

**v0.9.0 — 2026-12-09** (Stage 4 slice 2b, part 2: the back-end's
full surface; slice 2 complete). §12.13 added: `compiler/
backend.sion` now compiles `kind`, `use`, `attempt`/`failed`,
`ask`, and `use file`/`use web` in target programs — nothing in
the corpus is refused. The back-end check grew its check-local
extension (stage2 capstone, module fixtures, dynamic-escape
shapes probed against both engines) to 68 cases. Three `sagionc.py`
defects found by the build and fixed (none-comparison invalid IR;
`give`-path try-depth reset order; make-global scan missing
dict-literal pairs), each mirrored in the back-end and pinned
(`nonecmp`, `noneord`, `attemptgiver`, `powerdict`); two
§12.5-family provisional-none divergences pinned (`provnone_cmp`,
`provnone_ret`). A fourth defect — list-concat operand/box leaks
making loop concatenation retain memory quadratically, which
OOM-killed the natively compiled front-end on the back-end's own
source — was found by the closing full-suite run, fixed in both
compilers, and pinned (`concatbuild`, `concatnum`); the shipped
`build/frontend.bin` was rebuilt from current sources in the same
pass. Conformance: seed 57/57, native 64/64, wasm 2/2, front-end
check 37/37, back-end check 68/68. Compiler 0.9.0. Slice 3 (the
fixpoint: the back-end compiling the compiler itself, and the
`use sys` driver decision) starts only on Sam's word.

**v0.9.1 — 2026-12-09** (correction pass on the slice-2 review).
Five documentary points from the review were probed against the
engines; two were code defects, both fixed. (1) The brief's
"missing module is runtime E404" was a wording error — the code
always raised E405 via the §12.9 stub; §12.13 and the brief now
state the stub behaviour explicitly. (2) The legacy
`fetch "..." as json` form was genuinely miscompiled: the
back-end compiled it to a successful `web.fetch` and `sagionc.py`
refused it E901. Both compilers now emit a runtime stub
(`sagion_fetch_removed`) that raises **E403 when evaluated** and
never fetches, matching the seed's §3 behaviour including
`attempt` catchability; pinned by `legacyfetch` (runtime E403)
and `legacyfetch_caught` (parity). (3) The "nothing is refused"
claim is scoped to the pre-existing corpus in §12.13 and the
brief. (4) Module-function extraction is aligned to §12.1/§12.9:
direct extraction (`f = mod.fn`) is compile-time **E901** in both
compilers (previously `sagionc.py` deferred it to a runtime E202 and
the back-end used E202); reading a missing module member is
compile-time E202 in both. (5) `esc_modlist`'s seed result is now
stated (the seed succeeds; the native E207 is the §12.7
limitation expressed dynamically). §12.12 gained a superseded-by
pointer. Conformance: seed 57/57, native 66/66, wasm 2/2,
front-end check 37/37, back-end check 70/70. Compiler 0.9.1.
Slice 3 still starts only on Sam's word.

**v0.10.0 — 2026-12-12** (Stage 4 slice 3, on Sam's word "move";
decisions F3/F4/F5 approved with reviewer constraints). New
§12.14: the fixpoint (self-compiled compiler rebuilds itself
byte-identically, spot-case parity), `use sys`
(args/error/exit; seed 0.3.5), the named-file driver + `sagion`
launcher, and golden diagnostics. Five self-compilation defects
fixed and pinned (`namecollide`, `sibcall`, `handlerlocal`,
`kindcollide`, `kindunits`); kind identity is (unit, name) in both
compilers. Conformance: seed 57/57, native 73/73, wasm 3/3,
front-end check 42/42, back-end check 81/81, fixpoint check all
passing. Compiler 0.10.0; 1.0 reserved for the scheduled release
decisions (fetch/as/json sunset, builtin aliases, name/trademark re-examination). Ratification addendum, same day:
`sys.error`/`sys.exit` ratified as part of gated `use sys` once
their contract was completed in §1.4/§3/§5c/§11 (argument kinds,
E202/E206/E304 pattern, float truncation, modulo-256 host status,
flush/no-cleanup, none return); kind identity extended to
(unit, name, occurrence) after the redefinition probe; launcher
self-rebuild made replace-on-success. Counts after addendum pins:
native 77/77, back-end check 83/83 (seed/wasm/front-end/fixpoint
unchanged).

**push builtin — 2026-12-13** (Sam's approval on a voice call;
Stage 5 slice before licence/packaging). New builtin
`push(list, value)` (§5b): appends in place, amortised O(1),
returns none, aliases see the new element exactly like index
assignment. E304 on wrong arity or a non-list first argument
(native compile-time when statically known, seed runtime, same
code). Native representation rules in §12.8: hetero push widens
the whole local alias group; a parameter that may widen is boxed
and a hetero push through it (or through a global/any shared
numeric list) raises E305 where the seed widens — stated
divergence; sole-owner boxed numeric lists widen in place.
Libraries and compiler sources retrained from `xs = xs + [v]`
accumulation to `push` where semantics are identical (234 sites;
multi-element concat and the front-end dump accumulator, now a
box, deliberately handled separately). Conformance: seed 61/61,
native 88/88, wasm 4/4, front-end check 65/65, back-end check
94/94, libraries and web checks all passing, fixpoint all
passing. No version bump: seed stays 0.3.5, compiler/SPEC stay
0.10.0 until Sam's release decision.


**SAGION_HOME stdlib resolution + sys.env — 2026-12-13** (clean-room
defect fix, Sam approved). Launcher exports `SAGION_HOME`;
`$SAGION_HOME/lib` is the last module-resolution candidate in all
engines (§6); `sys.env(name)` added to §5c. Missing-module E405
parity restored in both compilers. Pinned by
`tests/run_foreign_cwd_check.py`. No version bump.
