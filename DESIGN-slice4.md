# One — Stage Three, Slice 4: Design Spike (pre-code)

> **Outcomes (2026-12-08, compiler 0.7.0 / SPEC v0.7.0 §12.10):** all
> five designs landed. D1 frame registry shipped as drawn (handler
> frame untouched, module depth restored — the stale cycle-stack entry
> closed with it); two call-path optimisations the spike did not
> foresee came out of D5's measurements (empty-frame skip, no-attempt
> try-base skip; fib32 0.0825 → 0.0211 s). D2 ask and D3 file/web
> landed at parity (web transport is dlopen'd libcurl, as the spike's
> probe decided). D4 wasm shipped as a wasm32-wasi target — the C
> entry shim the spike did not foresee was forced by LLVM's wasm
> backend rewriting a function literally named `main`; the runtime
> also moved to explicit-width integers so one ABI serves both
> targets. D5 ran against real Rust (rustc -O, installed for the
> purpose): One ties Rust at fib(25), sits ~1.8× behind at fib(32),
> ~4–94× ahead of CPython (measured rows only; the '~200×' in the first delivery was an unmeasured extrapolation, withdrawn in the post-review pass); no faster-than-Rust claim made. The
> original spike text follows unchanged.

# One — Stage Three, Slice 4: Design Spike (pre-code)

Written 2026-12-08, on Sam's "yes" to the slice-4 queue. Queue order is
the review's: unwind releases first, then ask, web/file, WASM, and the
honest speed-class benchmarking.

## D1 — Unwind releases (the repeated-catch leak)

Problem: `one_raise` longjmps past abandoned frames; their locals are
never released, so a loop catching an error per round leaks per round.

Design: a runtime **frame registry**. Each compiled function (make,
method, module function, module init, main) pushes a frame at entry
and registers every pointer-typed local's *slot address* with its
decref function (`one_frame_track(slot, dec)`). Slots are allocas —
stable addresses — and hold the slot's current value, so the registry
always sees the live reference. `one_raise`, before longjmp, walks
frames pushed *after* the target handler's try-depth and decrefs
every registered slot, then pops those frames; the handler's own
frame is untouched (its locals stay live, matching the seed's shared
env across attempt/handler). Normal exit pops the frame without
releasing (the exit block already did). Each frame also records the
module-stack depth at push, so unwinding restores `one_mod_depth` —
closing slice 3's stale cycle-stack entry as a side effect.

Stated limits: in-flight expression temporaries inside the raising
function (SSA values, not slots) still leak per catch — small and
bounded; registry caps (256 frames × 96 slots) beyond which tracking
silently stops and the old behaviour returns for those frames.

## D2 — ask

Seed: `ask "prompt"` prints `prompt + " "`, reads one line, returns
text; EOF → E407 "ask reached the end of the input". Runtime:
`one_ask(prompt, line)` → OneStr* (getline, strip trailing newline;
EOF before any byte → raise E407). Category TEXT, an ordinary
expression.

## D3 — use web / use file (gated power, SPEC decision 4)

Seed contracts: `file.read(path)` → whole file as text, failures E402
"could not read '<path>' — <why>"; `file.write(path, text)` → writes,
returns none, failures E402. `web.fetch(url)` → fetches and **parses
JSON**, returning the parsed value (data, not text); failures E401
"fetch failed — <why>".

Native shape: web/file compile to built-in module units whose three
functions are compiler-recognised calls (no init body; the namespace
is a marker dict). Runtime: file I/O in C directly. web transport via
libcurl if linkable in the build environment, else stated E901 —
decided by probe, not preference. JSON parsing: a small recursive
parser in the runtime producing One values (dict/list/text/num/bool/
none). `attempt` can catch E401/E402 (they route through one_raise).

## D4 — WASM target

`onec build --target wasm` emits a wasm32 object via llvmlite and
links a wasm-specific runtime (imports for output instead of stdio):
`one_wasm_runtime.c` providing the same OneVal machinery with
`show` routed to an imported `env.print` function. Deliverable: a
`.wasm` module + a small HTML/JS harness page that runs a One
program in the browser and shows its output. Subset honesty: ask,
web and file have no browser meaning in this profile and stay E901
under `--target wasm` (ask could map to a JS prompt import later;
not in this slice). Memory model identical (the same runtime code,
compiled for wasm32 with a hosted-libc shim or a no-libc subset —
decided by what clang/wasm tooling exists in the environment; if no
wasm-capable C compiler exists, the fallback is emitting the module
from llvmlite with a minimal hand-written runtime surface, stated
plainly either way).

## D5 — Speed-class benchmarking (honest)

Equivalent programs (loop sum, fib, plus a text/dict workload where
One's dynamic side shows) in One-native vs the fastest available
reference. Rust is the named target from earlier paperwork; if no
Rust toolchain is obtainable in the environment, C (gcc -O2) stands
in as the native-speed reference and the substitution is stated in
the report, with CPython as the ease-baseline. Medians, same machine,
process-start overhead included and its share stated. The claim
budget from Stage 1 stands: "Rust's speed class — matching it,
beating it on specific benchmarks" is only printable where the
numbers actually show it.

## Order and verification

D1 (probe: catch-in-a-loop RSS before/after) → D2 → D3 → D4 → D5.
Each step lands with harness pins and both suites green; paperwork
(SPEC §12.10, brief) follows the established loop.
