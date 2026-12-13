# Design spike — boxed `any`, dictionaries, error propagation (Stage 3 slice 2)

Written before slice-2 code, per the slice-1 review's advice: the boxed
representation is foundational, so it is designed once, on paper, before the
direct representations harden around it.

## 1. The boxed value: `OneVal`

```c
typedef struct OneVal {
    long rc;          // reference count, first field like every heap value
    long tag;         // T_NONE T_INT T_FLOAT T_TEXT T_BOOL T_LIST(numlist) T_ALIST T_DICT
    union { long i; double f; void* p; } u;
} OneVal;
```

- A variable of category `any` holds a `OneVal*`. Concrete categories keep
  their direct representations (i64, double, OneStr*, OneList*) — static
  programs pay nothing for `any`.
- Boxing takes ownership of one reference of the payload (text/list/dict are
  shared, not copied). Unboxing a heap payload increfs it for the new owner.
- `one_val_decref` cascades: text → str decref, numlist → list decref,
  alist → decref each element then free, dict → decref keys/values then free.
- Heterogeneous lists are a distinct runtime type, `OneAList`
  (`OneVal** items`), so the fast numeric list stays unboxed. A list literal
  is a numlist iff every element is statically num; otherwise an alist.
  Category in the language is still just `list` — representation is chosen by
  the compiler, and the two representations convert at `any` boundaries
  (numlist boxes element-wise into an alist; never the reverse implicitly).

## 2. Dictionaries

```c
typedef struct OneDict {
    long rc; long len; long cap;      // open addressing, linear probe
    OneVal** keys; OneVal** vals;     // boxed keys/values
    OneVal** order;                   // insertion order, for printing/looping
} OneDict;
```

- Keys: boxed int / text / bool / none (float keys that are whole numbers
  canonicalise to int; non-whole float keys are a runtime E209 in this
  profile — a stated divergence, the seed accepts them).
- Hashing: FNV-1a over text bytes; splitmix64 for ints. Equality is the
  language's structural equality for those key types.
- Missing key read → runtime E202 (same as the seed). `d.name` is sugar for
  `d["name"]`. Loop-in over a dict iterates keys in insertion order.

## 3. Operations on `any`

All dynamic operations live in the runtime as dispatch functions mirroring
the seed's semantics tables (§5): `one_any_add/sub/mul/div/mod`,
`one_any_cmp` (equality structural, deep for lists/dicts), `one_any_truthy`,
`one_any_print`, `one_any_to_text` (the `fmt` rules), `one_any_len`.
Numeric rules inside dispatch are the language's: true division, int/float
promotion, text concatenation when either side is text, E301 on zero
division, E305 on meaningless pairs (e.g. text − num).

## 4. Error propagation model

Two tiers, chosen now because slice 3's `attempt` must fit it:

- **Uncaught runtime errors** print the One-style coded line to stderr and
  exit 1 (as slices 1–2 do today, via `one_err_*`).
- **Checked conversions** (unboxing an `any` into a locked concrete slot,
  label checks that only exist at runtime for `any` values) fail with
  runtime **E302** carrying the source line — the same code and wording the
  seed produces at runtime.
- Slice 3 note (design constraint recorded, not built here): `attempt` will
  need errors as *values*. The runtime therefore routes every error through
  one function, `one_raise(line, code, msg)`, which today prints and exits;
  slice 3 can switch it to a longjmp/value channel without touching call
  sites. No slice-2 code calls `exit` directly except through `one_raise`
  and the slice-1 `one_err_*` wrappers, which forward to it.

## 5. Scope-exit release (closing §12.6's temporary leak)

- Each function gets an **exit block**. `give` converts its value, increfs it
  if it is a heap value (the caller owns that reference), stores it in a
  return slot, and branches to the exit block. Fall-through reaches the exit
  block too.
- The exit block decrefs every pointer-typed local (including parameters,
  which were increfed at entry) and returns the slot's value.
- Expression *temporaries* (intermediate results never stored in a named
  local) are still not released in slice 2 — they are the remaining leak
  class, bounded per expression, recorded honestly in the slice-2 brief.
  Named locals — the class §12.6 flagged — are fully released.

## 6. What this design deliberately does not do

- No tagged-pointer or NaN-boxing tricks: clarity over cleverness at this
  stage; the box is one heap allocation per `any` value.
- No change to concrete representations, so slice-1 parity and benchmarks
  are unaffected by construction.
