# Stage 4 slice 3 design spike — the fixpoint (written 2026-12-12)

> Sam's word "move" (2026-12-12) opened slice 3. This spike records
> the fixpoint contract, what the opening probe measured, and the
> defects self-compilation exposed. Decisions F3 (`use sys`), F4
> (diagnostic pinning) and F5 (version 0.10.0) were approved by the
> reviewer 2026-12-12 with the constraints folded in below.
> Precedence rule unchanged: SPEC §12.1–§12.10 + seed behaviour
> outrank `onec.py`; the back-end mirrors the contract, not the
> other way.

## The contract

Stage 4's ladder (DESIGN-stage4.md): slice 1 front-end in One,
slice 2 back-end in One, **slice 3 the fixpoint** — the One-written
compiler compiles itself to a fixed point on the compiler source,
plus spot-case parity through the self-compiled compiler. (Not
universal indistinguishability: byte-identical IR on `backend.one`
plus spot cases is strong bootstrap evidence, not a proof over all
inputs.) Concretely, `tests/run_fixpoint_check.py`:

1. **Stage A** — `onec.py` compiles `compiler/backend.one` → backendA.
2. **Stage B** — backendA compiles `backend.one` (as `input.one`,
   `frontlib.one` beside it) → IR_B; IR_B + `runtime.c` assembled →
   backendB, the self-compiled compiler.
3. **Stage C** — backendB compiles `backend.one` → IR_C.
   **Fixpoint: IR_B == IR_C byte for byte.**
4. Corpus spot cases (hello, the stage-2 capstone with `lib/`
   modules, the sibling-call fixture) compiled by backendB,
   assembled, run, stdout equal to the seed's; one compile-error
   case rejected by backendB with a single diagnostic line,
   non-zero exit, no `output.ll`.
5. Compiler stdout at stages B and C is exactly one line
   (`backend: wrote output.ll`) — the noise-leak pin below.

When this holds, `onec.py` is no longer in the build path for the
compiler itself: backendB rebuilds backendB. `one.py` remains the
reference semantics; `runtime.c` + an LLVM assembler/linker remain
external, as a linker does for Rust.

## Opening probe (measured 2026-12-12, before the harness existed)

- backendA (onec-built) compiled `backend.one` in ~100 s, emitting
  ~3.16 MB of IR — **invalid IR**, and 3,500 spurious
  `BACKEND-ERROR` lines on stdout. Three defects, each invisible to
  the 70-case corpus, each now fixed and pinned:
  1. **Generated-name collisions.** The target's own locals named
     `t1`/`t2` (backend.one uses them) collided with the back-end's
     `%t1` temps; same class for params `%a0`, `%retval`,
     `%try_base`, loop counters, and the `entry`/`exit` labels vs
     locals of those names. Fix: every generated local name gained
     a dot (`%t.1`, `%arg.0`, `%ret.slot`, `%try.base`, `%ctr.1`,
     `entry.0`, `exit.0`) — One identifiers cannot contain dots, so
     collision is impossible by construction. Pin: `namecollide`.
  2. **Sibling module calls.** A module function calling a sibling
     by plain name (`frontlib.parse_stmt` → `at_kw`) was emitted as
     a main-unit call `@one_fn_at_kw`, which does not exist. Fix:
     plain-name calls inside a module unit resolve to
     `@one_mf_<unit>_<name>` with the namespace argument; the same
     shape inside a module kind's method is now a loud refusal,
     mirroring onec's E901. Pin: `sibcall` fixture.
  3. **Diagnostic noise leak.** `fail_at` printed before raising;
     speculative inference catches those raises, so a successful
     self-compile printed 3,500 caught errors. Fix: `fail_at` /
     `unsupported_at` record into `ERRBOX` and raise silently; the
     driver (now `run_compiler()` under a top-level
     `attempt`/`failed`) prints the recorded line once, only if the
     error escapes. This exposed a fourth, masked divergence:
     `closure_value` was passing the back-end check on speculative
     `BACKEND-UNSUPPORTED` noise while its real escaping error was
     E207; function-values-as-values now refuse loudly in the
     back-end (E901 class), matching onec.
- The driver wrap exposed a fifth defect, in **onec**: a name first
  assigned inside a `failed` handler crashed codegen (`KeyError`),
  because handler scope is local and the name has no slot in the
  final env. Fix: `store_var` ensures the slot (both compilers;
  the back-end also records the category in the handler env copy).
  Pin: `handlerlocal`.
- After the fixes, the probe fixpoint held: backendB compiled
  `backend.one` to IR **byte-identical** to backendA's output
  (3,164,750 bytes), and compiled the collision program correctly.
  Counts after pins: native **70/70**, back-end **74/74**
  (including the dot-join pin below).

## Decisions (approved 2026-12-12, reviewer constraints folded in)

- **F3 — `use sys` driver, exact contract.** Gated `use sys`;
  `sys.args()` → list of text, the arguments after the program
  name (seed: after `prog.one` in `one.py run prog.one …`; REPL:
  `[]`; repeated calls return equivalent fresh snapshots; wasm
  profile refuses `use sys` E901; non-UTF-8 OS arguments follow
  the native byte-text profile). Driver arity: zero args →
  `input.one`/`output.ll` defaults; one → input path; two →
  input + output; more → coded usage diagnostic, exit 1. The `one`
  launcher removes any pre-existing output before invoking the
  compiler, closing the stale-`output.ll` limitation without a
  `file.delete` power. No `sys.run` / process execution.
  - One extension beyond `sys.args()`, flagged for ratification:
    **`sys.error(text)`** (stderr + newline) and **`sys.exit(code)`**
    (uncatchable by `attempt`/`failed`). F4's channel/exit pinning
    is impossible without them: `show` is stdout-only, and exiting
    via a raised error pollutes stderr with host-format text that
    differs between hostings.
- **F4 — golden diagnostics.** The back-end is now the user-facing
  driver, so its diagnostics are interface. Representative failures
  (E302, E201, E901-unsupported, syntax, usage) pin channel
  (stderr), full line, exit code (1), empty stdout, and absence of
  `output.ll`, in the back-end check on both hostings and in the
  fixpoint check through the self-compiled compiler. ERRBOX rules:
  cleared when `run_compiler()` starts; an escaping `fail_at`
  overwrites any speculative record; a non-`fail_at` escape prints
  a defined generic line (`BACKEND-INTERNAL - …`, or the syntax
  line from the front-end record), never a stale speculative one;
  success line to stdout, diagnostics to stderr.
- **F5 — version 0.10.0.** 1.0 waits for the scheduled decisions
  (fetch/as/json sunset, builtin aliases, "One" name/trademark
  re-examination).

## Defect class fixed in this slice (not a decision)

- **Global symbol underscore-join.** `@one_m_<kind>_<method>` and
  `@one_mf_<mod>_<fn>` collide when names contain underscores:
  kinds `m` (method `x_y`) and `m_x` (method `y`) both yield
  `@one_m_m_x_y` — probed 2026-12-12: seed prints 1/2, onec
  crashes `DuplicatedNameError`, the back-end would emit duplicate
  defines. Same class as defect 1, global namespace. Fixed:
  dot-join (`@one_m.m.x_y`, `@one_mf.<mod>.<fn>`) in both compilers,
  pinned by `kindcollide`. Reviewer follow-up probed and confirmed
  worse: two modules defining the same kind name silently shared
  one kind identity (native printed "from b" twice where the seed
  prints "from a"/"from b"). Kind identity is now (unit, name) in
  both compilers, method symbols unit-qualified
  (`@one_m.<unit>.<kind>.<method>`), pinned by `kindunits`.

## Stated limitations

- Self-compile is slow: ~100 s hosted on the onec-built binary,
  ~145 s hosted on the self-compiled binary assembled without
  optimisation (zig cc fallback in this VM; clang absent). The
  fixpoint check therefore takes several minutes. Optimising the
  emitted IR / assembling with `-O2` is future work, not claimed.
- A failed compile leaves any pre-existing `output.ll` in place
  (One has no file-delete power); checks run in fresh directories.
  F3 could add `file.delete` — not proposed silently.
- The fixpoint proves the compiler rebuilds itself identically; it
  does not prove the corpus under backendB beyond the spot cases.
  The 74-case dual-hosted check remains the corpus proof for the
  back-end's behaviour; B ≡ A on the compiler itself is the
  bootstrap proof.
