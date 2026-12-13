# Stage 4 slice 2 design spike — the back-end, written in One
(written before code, 2026-12-08; slice opened by Sam's word "yes")

Slice 1 put the compiler's front-end in One. Slice 2 puts the
**back-end** in One: type inference and LLVM IR emission, so a
program written in One takes a `.one` source file and produces a
native binary. Slice 3 is then the fixpoint — this compiler
compiling itself.

## The driver question (D3, carried from the slice-1 spike) — decided for slice 2

Slice 1 deferred how a One-written compiler receives its input and
output paths. Options considered:

- **A. `use sys` (new language surface):** a gated module exposing
  the argument list. This is the right eventual answer for a real
  CLI driver, but it is a *language change*: it must be designed,
  specced, and implemented identically in the seed interpreter and
  the native compiler before the back-end can rely on it, and it
  deserves its own review (what else belongs in `sys`? exit codes?
  environment?).
- **B. Fixed-path contract (slice 1's D3, extended):** the back-end
  reads `input.one` and writes `output.ll` via `use file` — which
  already has `read` **and** `write` in both engines (seed §6;
  native §12.10). No new language surface at all.

**Decision: B for slice 2.** The back-end's job is inference and
code generation, not CLI design. `use sys` is formally proposed for
slice 3's spike, where the real self-compile driver needs it, and
will be decided there on its own merits. Nothing in slice 2 invents
surface silently.

## Staging inside the slice (stated openly, mirroring Stage 3's own slicing)

`onec.py` is 2,530 lines; its back-end (Infer + Gen) is ~2,300 of
them. Porting it in one pass, untested until the end, is how
compilers die. Slice 2 therefore builds in two passes, and **the
slice is not complete until both land**:

- **2a — the core back-end:** inference + IR text for numbers,
  text (incl. interpolation), bools, logic/comparison, numeric and
  boxed lists, dicts, functions (incl. forward/mutual recursion),
  `when` chains, all loop forms, `stop`/`skip`, `give`, indexed
  assignment, and the core builtins. Target programs using `kind`,
  `use`, `attempt`/`failed`, `ask`, `use file`/`use web` are
  refused with a loud unsupported marker (the E901 shape), never
  silently miscompiled.
- **2b — the remaining surface:** `kind` + methods, `use` modules
  (per-execution init), `attempt`/`failed` (setjmp + frame
  registry), `ask`, `use file`/`use web` in target programs. This
  completes the back-end at parity with `onec.py`.

## Decisions

- **B1 — shared front-end module.** Slice 1's lexer/parser/dump
  move from `compiler/frontend.one` into `compiler/frontlib.one`
  (a module, no driver code), exposing the tokenizer, the parser
  entry, and the dump. `compiler/frontend.one` becomes a thin
  driver over it (its behaviour — and the slice-1 check — must not
  change), and `compiler/backend.one` builds on the same module.
  Module resolution already searches beside the importing file, so
  no path machinery is needed.
- **B2 — IR as text.** The back-end emits LLVM IR **text**
  (`.ll`), assembled and linked by clang against the existing
  `runtime.c` object — the same runtime `onec.py` links. The
  runtime is the language's library, not part of the compiler being
  ported; it stays C in this stage (as it does for `onec.py`).
- **B3 — mirror `onec.py`'s scheme, don't redesign it.** Same
  categories (int/float/bool/text/list/alist/dict/any/none), same
  alloca-based variable scheme (allocas hoisted to the function
  entry — the v0.7.1 lesson applied by construction), same runtime
  function names and signatures, same widening and release rules.
  Where `onec.py`'s inference has a rule, the port has the same
  rule; divergences are defects, not choices. The emitted IR need
  not be byte-identical to llvmlite's — the **program output** must
  be.
- **B4 — house style, continued.** State in threaded dicts, ASTs
  as plain dicts (frontlib's shape), no closures, no mutated
  globals — the back-end must run identically hosted on the seed
  interpreter and compiled natively, because that dual hosting is
  the verification.
- **B5 — error shape.** Inference/codegen failures in target
  programs raise the same coded errors `onec.py` raises where the
  port covers them (E201/E202/E206/E302/E305 class), via the
  front-end's loud-failure path; uncovered surface raises the
  unsupported marker. Full diagnostic parity is judged in 2b's
  review, not claimed here.

## Verification contract (2a)

`tests/run_backend_check.py`, in the slice-1 triple-check spirit:

1. **Corpus:** every native-harness case whose AST uses only 2a
   surface (eligibility by AST node kinds, not by name), plus
   `examples/hello.one`. Cases using 2b surface must be *refused
   loudly* by the back-end, and the check verifies the refusal —
   a silent success on a 2b case fails the check.
2. **Dual hosting:** the back-end runs (i) on the seed interpreter
   and (ii) compiled natively by `onec.py`; the two emitted
   `output.ll` files must be **byte-identical** to each other.
3. **Behaviour:** each emitted IR is assembled with clang, linked
   with the runtime object, run, and its stdout compared
   **byte-for-byte** with the harness's expected output.
4. **No regressions:** seed 57/57, native 50/50, wasm 2/2,
   front-end check 31/31 all still pass (B1's refactor included).

When 2a lands: compiler 0.8.0, SPEC v0.8.0 with §12.12 stating the
2a contract and the 2b remainder in the same breath. 2b follows in
this slice, on the same record, before slice 3 is proposed.

## Outcomes (2026-12-08, after the 2a build)

- **D3/B-driver: as decided.** Fixed paths (`input.one` →
  `output.ll`) via `use file`; no new surface. `use sys` stays
  proposed for slice 3's spike.
- **B1 done.** `compiler/frontlib.one` is the shared module;
  `frontend.one` is a thin driver; the front-end check passes at
  35/35 (corpus grew: the split, `backend.one` itself, and the
  `modcall` fixture pair). One addition the spike did not foresee:
  frontlib number tokens now carry their **raw source text** —
  One's `text()` renders whole floats as integers on both engines,
  so the literal's int/float nature is unrecoverable from the value
  alone; the dump format is unchanged.
- **B3 held, with interest.** The port mirrors `onec.py`'s rules;
  writing it surfaced two genuine `onec.py` defects (cross-unit
  inference ordering; module calls inside a `make` crashing
  codegen), fixed in v0.8.0 and pinned by the `modcall` fixture —
  the same rent slice 1's front-end paid.
- **2a contract met:** back-end check 50/50 — dual-hosted IR
  byte-identical on every eligible case, program output
  byte-identical to the seed, 2b cases refused loudly,
  compile-error codes matched. Seed 57/57, native 51/51, wasm 2/2.
- **2b remains** (kind/use/attempt/ask/file/web in target
  programs). The slice completes when 2b lands; slice 3
  (fixpoint) is proposed only after that.

## 2b checklist additions (from the slice-2a review, 2026-12-08)

- **Precedence when porting:** SPEC §12.1–§12.10 + seed behaviour
  first, `onec.py` as implementation reference second (now stated
  in §12.12). 2b mirrors onec's kind/use/attempt codegen under
  that rule, not blindly.
- **Definition-order parity — DECIDED AND BUILT (2026-12-08,
  first 2b work item).** Direction per the precedence rule: match
  the seed on both shapes. Further probing widened shape (a):
  the native compiler rejected a make reading ANY main-level
  global (even assigned before the make), and the seed's rule is
  exact — names made by DIRECT top-level statements of the unit
  (assigns, uses, makes) are visible inside makes in any order;
  names made only inside nested statements are not (both engines
  reject those, E201). Write-through is part of the semantics:
  `count += 1` or `count = 99` inside a make writes the seed's
  global (probed), so the fix implements captured-environment
  semantics — main globals referenced by makes live in typed
  LLVM globals (one storage) in `onec.py`, mirrored in
  `backend.one`. Shape (b) fixed by restricting make-body module
  resolution to top-level uses (nested uses still bind for
  same-scope code). Calling a make before the assignment executes
  reads the global's zero value where the seed raises E201 —
  the §12.5 divergence family, pinned as `deforder_early_call`.
  Pinned in the native harness (56/56): parity cases `deforder`,
  `defordermod`; compile-error cases `deforder_loopuse`,
  `deforder_loopvar`. Back-end check 54/54 with the mirrored
  rules; seed 57/57, wasm 2/2, front-end check 37/37.
- **Diagnostic text parity:** 2a pins codes only. When 2b makes
  the back-end a real driver for target programs, decide whether
  message texts join the contract. **Outcome (v0.9.0): still
  undecided, carried to slice 3** — the back-end is not yet a
  user-facing driver (fixed input/output paths), so codes remain
  the pinned contract and texts mirror `onec.py` unpinned.
- **Refusal coverage is the net, not the filter:** the back-end
  check's eligibility is AST-kind-based; dynamic escapes (e.g. a
  module function reached through an `any`-held value) are caught
  only by the back-end's own refusal paths. 2b's check extension
  must include escape shapes, not just node-kind eligibility.
  **Done (v0.9.0):** the extension landed as check-local cases —
  the stage2 capstone, the `usetime`/`modcycle` fixtures, and
  five probed escape shapes (`esc_obj`, `esc_modvar` at parity;
  `esc_modlist` runtime E207 matching `onec.py`; `esc_nscall`
  refused E901; `esc_funcread` refused E202 at compile time).
  With the surface complete the refusal net now guards only the
  E901 boundary (function values and kin), which is where it
  belongs.

## Slice 2 outcome (v0.9.0, 2026-12-09) — SLICE COMPLETE

2b part 2 built the remaining surface in `compiler/backend.one`
(§12.13): powers (`ask`, `fetch`, `use file`/`use web`), `use`
modules as a compiled graph, `attempt`/`failed`, and `kind`.
Three `onec.py` defects were found and fixed on the way (none
comparisons emitting invalid IR; `give`-path try-depth reset
order; the make-global scan missing dict-literal pairs), plus a
fourth at the closing full-suite run: list-concat operand/box
leaks in both compilers made loop concatenation retain memory
quadratically and OOM-killed the natively compiled front-end on
the back-end's own 115 KB source. All five suites green: seed
57/57, native 64/64, wasm 2/2, front-end check 37/37, back-end
check 68/68. Slice 3 (fixpoint + the `use sys` driver decision)
is next, on Sam's word only.

**Correction pass (v0.9.1, 2026-12-09):** the slice-2 review's
five points were probed and closed — brief/SPEC wording for the
missing-module E405 stub; a real legacy-`fetch` miscompile fixed
in both compilers (runtime E403 stub, pinned `legacyfetch` /
`legacyfetch_caught`); module-function extraction aligned to
compile-time E901 in both compilers; "nothing refused" scoped to
the pre-existing corpus; `esc_modlist`'s seed success stated.
Counts: native 66/66, back-end check 70/70, others unchanged.
