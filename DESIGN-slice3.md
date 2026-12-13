# One — Stage Three, Slice 3: Design Spike (pre-code)

> **Outcomes annotation (7 Dec 2026, after slice 3 shipped).** Built
> the same day on Sam's "move"; shipped as compiler **0.6.0**, SPEC
> **v0.6.0** (§12.9). All three designs landed as drawn: D1's longjmp
> router (with the stated abandoned-frame leak), D2's dict-backed
> fields + registry dispatch, D3's init functions + runtime cycle
> stack. Headline parity achieved: `tests/stage2.one` byte-identical
> on both engines. Native harness 33 → 36; seed 57/57. Three real
> bugs were found and fixed on the way (a pre-existing `cat()` ANY/TEXT
> ranking bug, a dict-key ownership violation in the new setters, a
> missing return incref in method `give`) and one seed bug was
> recorded (interpolation paths through instances crash the seed,
> E900; native follows the spec). Details: slice-3 brief §4, SPEC
> §12.9 and its v0.6.0 log entry.
>

Scope: `kind`, `use`, `attempt`/`failed` — the last three E901 features of
the seed surface. Written before code, per the reviewer's advice.
Seed semantics below are read from `one.py`, not assumed.

## D1 — attempt/failed: longjmp on the one_raise router

Seed: the handler runs in a child env; the error variable binds the full
formatted text `Line N [CODE] — message`; `give`/`stop`/`skip` signals are
NOT caught. Runtime (runtime.c): a handler stack of `jmp_buf`s plus a
global error slot (line, code, formatted text). `one_raise`: if a handler
is active, fill the slot and `longjmp`; otherwise print + exit 1 (today's
behaviour, unchanged). Codegen: an `attempt` statement emits a `setjmp`
landing pad — body on the zero path; on catch, pop the frame, bind the
error name to the slot's text, run the handler. Control leaving the body
via `give`/`stop`/`skip` first restores the handler depth recorded at the
construct that owns the jump (function entry / loop entry), so no stale
frame can be landed in. Known cost, stated: frames abandoned by a caught
error do not run their scope-exit releases — caught errors leak the
abandoned frames' locals (bounded per error; same accepted class as the
cycle leak, recorded in SPEC).

## D2 — kind: dict-backed fields, registered method dispatch

Seed: fields are dynamic (external creation works, E202 on missing);
field beats method on read; printing is `Kind(f1=v1, f2=v2)` in field
insertion order; instance equality is identity; calling a kind with
values but no `start` is E205; bound-method extraction works in the seed.
Native design: `OneObj { rc, kind_id, fields: OneDict* }` — dict-backed
fields give dynamic creation, insertion order and E202 for free. Each
kind registers (id, name, method table) in a runtime registry populated
by compiler-generated code. Methods compile to a uniform boxed
signature — `OneVal* m(OneVal* this, OneVal** args)` — with parameter and
return categories inferred exactly like makes; dispatch is by
(kind_id, method name) at runtime. `this` is the instance; `this.x` is a
fields-dict access. Construction allocates the object and calls `start`
if present (E205 rule kept). Instances box into `any` (new tag T_OBJ);
print/equality/truthiness route through the kind registry.
Boundaries kept, stated: bound-method extraction (`f = p.m`) stays E901
(it is a function value, §12.7); `kind` statements are supported at file
and module top level (a `kind` inside a `make` body is E901 in this
profile); kinds as values (not called) are E901.

## D3 — use: compiled module graph, init functions, runtime cycle stack

Seed (v0.3.3): a module executes **every time** its `use` statement
executes, in a fresh root env; the namespace is that env's vars dict;
resolution order is beside the importing file, its `lib/`, the working
folder, its `lib/`; cycles are E404 (by module name, on the live loading
stack); unknown modules are E405; `attempt` catches both.
Native design: the compiler resolves the whole module graph at build
time (same search order, per importing file) and compiles each module's
top level into an **init function** returning a fresh namespace dict
(boxed values) — called at every `use` execution, preserving
re-execution semantics exactly. Module `make`s compile to functions with
a hidden first parameter: the namespace dict of their defining
execution, so a module function sees its own execution's module-level
names (the seed's captured env). Calls through a namespace
(`mathx.square(x)`) resolve statically to that module's function, with
the namespace value the caller holds passed as the hidden argument.
Runtime cycle stack: init pushes its module name; a name already on the
stack raises E404 at runtime (so an unexecuted cyclic `use` never
errors, as in the seed). A module that cannot be found compiles to a
stub init that raises E405 when executed (not a compile error — same
reason). `use web` / `use file` stay E901 in this profile (gated power
is slice 4). Module-level names that are functions are not stored in the
namespace dict (function values, §12.7); extracting one (`f =
mathx.square`) is E901; calling through the namespace is the supported
form. Modules may themselves use modules, define kinds, and use attempt.

## Order

attempt (router exists) → kind → use. Headline parity target:
`tests/stage2.one` (kind + attempt + use together) byte-identical on
both engines, plus `examples/demo.one` minus its `use file` section.
