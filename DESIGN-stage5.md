# Stage 5 design spike — public release (v0.10.0 → 1.0)

Authorised by Sam's "move" 2026-12-12. Stage 4 closed accepted
cleanly at v0.10.0. Stage 5 makes One public: name decision,
licence, packaging/bootstrap, docs/examples, the scheduled 1.0
decisions, and a release channel. Nothing is published until Sam
approves the name, licence and channel explicitly.

## S1 — The name (researched 2026-12-12, harsh truth first)

"One" is already taken in exactly our space:

- **The One Programming Language** — onelang.org, GitHub
  One-Language/One, created 2019 (Max Base), GPL-3.0, self-hosted
  system language, **`.one` file extension**. Same name, same
  extension, same claim shape.
- **One** (onestack.dev, Nate Wienert) — active React framework,
  ships a **`one` command binary**, npm package `one`. Command
  collision on any machine with both installed.
- OneScript (1C, oscript.io) and Samsung ONE (neural engine) are
  distinct names/fields; low risk.

Publishing as plain "One" means: unsearchable, confused with two
live projects, `.one` files ambiguous, `one` command colliding.
Options:

- **A. Keep "One", qualify publicly** — "One by Samiul Haque
  Samir", repo/package names qualified (e.g. `one-samir`,
  `one-lang-samir`). Language, extension, command unchanged.
  Searchability stays poor; confusion remains but attribution is
  clear. Zero code churn.
- **B. Rename the language** — new distinctive name, `.one` and
  `one` command change with it. Clean search/trademark ground,
  real churn (spec, docs, symbols are internal only; user-facing
  churn is name/extension/command). Sam rejected Eka/Omni/Alo
  earlier; any batch must be genuinely cool, not abstract.
- **C. Compound keeping One** — e.g. One + a distinctive second
  word as the public name, language still called One in prose.
  Middle ground; compound must not collide (OneLang, OneScript,
  OneStack all taken).

Recommendation: **B or C before any public release**; A only if
Sam consciously accepts permanent confusion. This is Sam's call,
with reviewer input; no packaging work depends on it except
names in docs/repo.

## S2 — Licence (Sam's decision)

No licence file exists yet; default copyright = nobody may use,
copy or contribute. Candidates: MIT (permissive, language-ecosystem
standard: Rust/Go/Swift style), Apache-2.0 (MIT + patent grant),
GPL-3.0 (copyleft; note onelang uses it), or source-available
proprietary. Recommendation: **MIT or Apache-2.0** for adoption;
creator credit "Samiul Haque Samir" in LICENSE + README either way.

## S3 — Packaging and bootstrap (honest constraints)

What a user needs today: the `one` launcher, `build/backend.bin`
(self-hosted compiler), `runtime.c`, clang to assemble, `lib/`.
Bootstrap from source needs Python + llvmlite once (onec), then
the compiler rebuilds itself. Release shapes:

- **Source tarball/zip** — launcher + compiler sources + runtime +
  lib + examples + SPEC + docs; `one build` bootstraps on first
  run (needs python3, llvmlite, clang). Works anywhere those
  exist; first build slow (~2–4 min self-compile).
- **Prebuilt compiler binary** — ship `backend.bin` for Linux
  x86_64 (buildable/verified here). Windows/macOS binaries cannot
  be built or verified in this VM honestly; claiming them without
  testing repeats the guessing failure. Windows users (Sam
  included) bootstrap from source or wait for a verified build.
- **`one run prog.one`** — compile-and-run convenience; small
  launcher addition, decide in build slice.

Recommendation: source release first (honest, verifiable), Linux
prebuilt alongside, `one run` included. Version: release as
**1.0.0** only when S5 decisions land; otherwise 0.11.0 public
preview. Recommendation: do S5 in the same stage, ship 1.0.0.

## S4 — Docs and examples

README is stale (v0.3.0, fetch form advertised). Release docs:
README (what/why/install/hello/creator), a language tour
(`docs/tour.md`: values, make/give, when/loop, kind, attempt,
use modules, gated powers, sys), examples that all run
(hello, a CLI tool using sys.args/file, a kind example, a
web.fetch example), SPEC as the contract, CHANGELOG from the
amendment log. Every example executed in verification, both
seed and native where applicable.

## S5 — Scheduled 1.0 decisions

- **fetch/as/json sunset:** the legacy form raises E403 today;
  `fetch`, `as`, `json` stay reserved only for that message.
  Sunset = remove the form and unreserve the words (they become
  ordinary names); legacy code then fails as syntax/name error
  instead of the migration message. Breaking, intended for 1.0.
  Recommendation: sunset at 1.0, keep E403 through 0.x.
- **Builtin aliases:** seed already carries pairs
  (range_list/range, starts_with/starts, contains/has). Decide
  canonical spellings for 1.0 and whether aliases stay forever
  (cheap) or sunset. Recommendation: canonical = range,
  starts_with, contains; aliases kept, documented as aliases.
  Native parity for every alias must be pinned either way.
- **`web.fetch` TLS:** verification disabled, HTTP error statuses
  not failures (known, unstated in spec). Before public release:
  state it in §5c at minimum; fixing needs runtime work.
  Recommendation: state honestly in 1.0 docs, schedule fix.

## S6 — Channel

GitHub repo under Sam's account (login saved) is the natural
home; repo name follows S1. Publishing is an outward action:
explicit Sam approval of name + licence + repo before anything
is pushed. No package-registry claims (npm `one` is taken;
PyPI/crates names follow S1 if ever wanted).

## Build order after decisions

1. S5 code changes (sunset/aliases/TLS statement) + pins + suites.
2. Docs + examples (all executed).
3. Release packaging script + tarball; clean-room test: unpack
   elsewhere, bootstrap, build hello, run.
4. Brief + reviewer loop; publish only on Sam's explicit word.
