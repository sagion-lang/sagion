# Stage 4 design spike — self-hosting (written before code, 2026-12-08)

> **Outcomes (2026-12-08, after the build).** Slice 1 landed the same
> day: `compiler/frontend.one` (lexer + parser + canonical dump,
> ~740 lines of One) is triple-verified over the 31-file corpus —
> seed reference dump, seed-run, and natively compiled — byte-identical
> except one pinned §12.2 divergence (a beyond-int64 literal in a
> scratch probe file). The corpus includes `frontend.one` parsing
> itself. Writing real compiler code in One found **seven defects in
> the native compiler/runtime** (forward-recursion return typing,
> interpolation escape scanning, branch allocas, loop-body inference
> merging, a boxed-list double release, mixed list concatenation,
> `num()` precision), all fixed and pinned: compiler **0.7.1**,
> SPEC **v0.7.1** (§12.11), native harness 48/48, seed 57/57,
> wasm 2/2, front-end check 31/31. D1–D5 held as drawn; the D3
> fixed-path driver contract was used for the check harness. The
> `use sys` / arguments question (D3) remains open for slice 2's
> spike. Slice 2 starts on Sam's word.


Stage 4's goal, in Sam's direction from Stage 1: One's own programs help
build One itself, until One's compiler is written in One and the borrowed
engines (the Python seed `one.py` and the Python compiler `onec.py`) retire
to reference/spec roles. This spike covers the whole stage; each slice
still starts on Sam's word.

## The bootstrap shape

Every self-hosting language climbs the same ladder (Rust: OCaml → Rust;
Go: C → Go):

1. A compiler written in the *host* language exists and is trusted
   (done: `onec.py`, v0.7.0, native 43/43, seed 57/57).
2. The same compiler is rewritten in the *target* language (One).
3. The host compiler compiles the rewrite → a working self-compiler.
4. The self-compiler compiles *itself*; the two binaries' behaviour is
   compared on the whole corpus. When they agree, the host compiler is
   no longer in the build path.

Stage 4 slices follow the compiler's own pipeline:

- **Slice 1 — front-end in One.** Lexer + parser + canonical AST dump,
  written in One (`compiler/frontend.one`). Proof: for every `.one` file
  in the project corpus, three independent runs produce byte-identical
  dumps — (a) the seed parser's dump (Python reference), (b) the
  front-end running on the seed interpreter, (c) the front-end compiled
  natively by `onec` 0.7.0. The corpus includes `frontend.one` itself.
- **Slice 2 — back-end in One.** Type inference + LLVM IR *text*
  emission (the same IR `onec.py` builds via llvmlite, written out as
  text and handed to clang/gcc + `runtime.c` by a thin driver). Proof:
  the One-written compiler, compiled by `onec.py`, compiles the native
  corpus; program outputs match the current native harness.
- **Slice 3 — fixpoint.** The One-written compiler compiles itself; the
  self-compiled compiler compiles the corpus with identical results.
  `one.py`/`onec.py` leave the build path. Compiler version becomes
  0.8.x at slice 2 (first end-to-end self-compile); slice 1 changes no
  shipped compiler, so `onec` stays 0.7.0.

## Decisions

- **D1 — AST as data.** Nodes are plain dicts (`{"k": kind, "line": n,
  ...}`), children in lists. One's dynamic dicts are the natural fit; no
  kind machinery needed inside the compiler. Parser state is one dict
  threaded through every function (`st["pos"]`), because native One
  functions cannot mutate another function's locals — code must be
  written to run identically on the seed and natively. This constraint
  (explicit state, no globals, no closures) is the house style for all
  compiler-in-One code.
- **D2 — canonical dump as the slice-1 contract.** One line per node:
  `<kind>@<line>` plus scalar attributes in a fixed per-kind order
  (numbers via `text()` formatting, strings backslash-escaped), children
  indented two spaces in a fixed per-kind order. The Python reference
  dumper (`tools/ast_dump.py`) reads the seed parser's nodes and emits
  the same format; the One front-end must match it byte for byte.
  `ptypes` and kind `methods` are dumped in source order on both sides.
- **D3 — driver contract for slice 1.** The front-end reads a fixed
  relative path, `input.one`, via `use file`, and shows the dump.
  One has no command-line-argument access today; rather than invent one
  silently, slice 2's spike will propose the smallest honest addition
  (candidate: a gated `use sys` exposing the argument list) for Sam's
  and the reviewer's decision. Slice 1 needs no new language surface.
- **D4 — error paths deferred, stated.** Slice 1 proves parity on the
  valid corpus. Lex/parse *error* parity (E101–E107 texts) is real work
  (One programs cannot raise coded errors of their own yet) and is
  scheduled with slice 2's diagnostics design; the slice-1 front-end
  fails loudly (marker + runtime error, non-zero exit) instead of
  silently mis-parsing.
- **D5 — ASCII-exact lexer.** The One lexer classifies names/digits by
  explicit ASCII sets. The seed lexer uses Python's unicode `isalpha`,
  so it accepts non-ASCII names the One lexer will not; no corpus file
  or spec example uses one. Recorded here so the difference is a stated
  profile fact, not a surprise.

## House notes for compiler-in-One code

- No `append` builtin exists; the idiom is `xs = xs + [x]` (list
  concat). Fine at compiler scale; a future `push` is a language-design
  question for Sam, not assumed here.
- Dict membership tests are avoided in hot paths (native `contains`
  covers text/lists); keyword lookup uses a list + `contains`.
- All compiler source is pure ASCII so seed (character) and native
  (byte) text indexing agree exactly.
