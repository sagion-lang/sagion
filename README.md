<p align="center"><img src="assets/sagion-logo-dark.png" width="200" alt="Sagion logo"></p>

# Sagion

**Sagion — build anything.**

Created by **Samiul Haque Samir**. A general-purpose programming language
with its own voice — as simple to write as Python, compiled to native
code (and WebAssembly) for speed. Websites, apps, AI, games, automation,
software: a small simple core plus libraries.

The name: **Sag** from *Sagittarius serpentarius*, the Secretary Bird —
the archer of snakes, sole member of its family, whose stomp lands in
about 15 milliseconds — plus **ion**, the charged particle. The bird is
the mascot; dust is the origin story.

## Run it

```
./sagion run examples/hello.sion      # build and run
./sagion build examples/hello.sion    # native binary ./hello
```

## Example — `hello.sion`

```
name = "Sam"
score = 100
show "Hello, {name}"

make add(a, b):
    give a + b

show add(20, 22)

when score > 90:
    show "Top level"

loop 3 times:
    show "Sagion"
```

## Its own words

| Sagion word | What it does |
|---|---|
| `show` | print output |
| `make` | define a function |
| `give` | return a value |
| `when` / `else when` / `else` | condition |
| `loop N times:` | repeat a block |
| `loop x in list:` | repeat for each item |
| `repeat when cond:` | while loop |
| `kind` | classes, with `this` and a `start` maker |
| `attempt:` / `failed e:` | safe error handling |
| `use mathx` | modules and libraries |
| `use file` / `use web` / `use sys` | gated powers, declared in source |
| `ask "..."` | read input |
| `push(list, value)` | append to a list in place (aliases see it) |

## Honest status

Stage 4 complete (v0.10.0): the compiler is written in Sagion itself and
rebuilds itself byte-identically (fixpoint-proven). 17 libraries ship in
`lib/`. Stage 5 (public release) in progress: Apache-2.0 licensed,
0.11.0 preview packaged (source + Linux x86_64 prebuilt, checksums,
clean-room verified); trademark clearance remains before 1.0.
`web.fetch` verifies TLS certificates by default and fails on HTTP
error statuses (E401), at parity with the seed. `push(list, value)`
appends in place in amortised O(1) — growing a list the easy way is
no longer quadratic. Measured, not claimed: on a fib(32) benchmark Sagion runs about
19x faster than CPython and about 2x slower than Rust, with no
optimisation pass yet. Known limits are stated in `SPEC.md` §12.
