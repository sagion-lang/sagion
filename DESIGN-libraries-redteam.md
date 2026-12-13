# Libraries + Red-Team Report — 2026-12-12 night

Creator: Samiul Haque Samir. Status: 15 new libraries built and tested.
Name lock (Pidust) and licence choice are still Sam's decisions; nothing
was published, renamed, or released tonight.

## 1. আজ রাতে যা বানানো হলো — 15টা নতুন library

আগে ছিল 2টা (`mathx`, `textx`)। এখন মোট **17টা**, সব One ভাষাতেই লেখা:

| Library | কাজ |
|---|---|
| `statsx` | mean, median, variance, stdev, percentile, summary |
| `listx` | sort, reverse, unique, take, drop, chunk, flatten, count |
| `dictx` | keys, values, get_or, merge, count_values, pick |
| `textkit` | title case, slug, word count, padding, initials |
| `moneyx` | discount, tax, split bill, taka format (`Tk 1,234.50`) |
| `timex` | clock (`01:02:03`), duration, seconds conversion |
| `datex` | leap year, weekday, age, ISO date |
| `randx` | deterministic dice, coin, shuffle (same seed = same result) |
| `csvx` | CSV parse (quoted field সহ), column, CSV লেখা |
| `htmlx` | safe escaped HTML — link, list, page |
| `urlx` | URL encode/decode, query build/parse |
| `validatex` | email check, Bangladesh phone check, password strength |
| `shopx` | cart total, discount, delivery fee, receipt |
| `tablex` | spreadsheet-এর মতো rows — filter, sort, group sum/count |
| `searchx` | binary search, closest value, text match |

Catalog: `lib/README.md` · Demo: `examples/libraries_demo.one`

## 2. Test — প্রমাণসহ

- `tests/libraries_test.one` — **89টা check, 89 PASS, 0 FAIL**।
- Seed interpreter আর native compiler — দুটোর output **byte-identical**
  (demo, library suite, field test — তিনটাই)।
- চালানোর command: `python3 tests/run_libraries_check.py`

### 100-user field test — সৎ কথা

`datasets/field_test_100.csv`-তে **100 জন synthetic user** (student,
shopkeeper, creator, office, farmer — প্রত্যেকে 20 জন; 5টা শহর; 15টা
library-তে task ভাগ করা)। `tests/field_test.one` আমাদের library দিয়েই
dataset পড়ে analysis করেছে, আর Python দিয়ে আলাদা হিসাব করে মিলিয়ে
দেখা হয়েছে — সব aggregate মিলেছে:

- users 100 · libraries used 15 · total amount 99,350
- mean score 64.65 · median 65 · 50+ পেয়েছে 70 জন
- শহরভিত্তিক amount: Dhaka 20,220 · Khulna 22,770 · Sylhet 22,090 ·
  Rajshahi 16,160 · Chattogram 18,110

**কিন্তু এরা আসল মানুষ না।** এটা load/coverage harness — libraryগুলো
100 জনের data সামলাতে পারে কিনা তার প্রমাণ। আসল 100 জন মানুষের field
test এখনো বাকি; সেটার plan §7-এ। Synthetic-কে real বলে চালানো হবে না।

### Benchmark — ভালো আর খারাপ দুটোই

- fib(32) (2026-12-08 measured): One native **0.0211s**, Rust 0.0117s,
  CPython 0.407s → Python-এর চেয়ে ~19× fast, Rust-এর চেয়ে ~2× slow।
- Table workload আজ রাতে (20,000 rows, group sum): Python **0.042s**।
  One native, `rows = rows + [row]` pattern-এ **1.088s — Python-এর
  চেয়ে ~26× slow!** কারণ প্রতিবার পুরো list copy হয় (O(n²))।
  Pre-allocate pattern-এ (`rows = [none] * 20000`, তারপর index-এ বসানো)
  One native **0.032s** — Python-এর চেয়ে সামান্য fast।
- শিক্ষা: numeric কাজে আমরা fast, কিন্তু list বাড়ানোর সহজ pattern-টা
  slow। **Fix দরকার: `push` builtin অথবা compiler-এ
  `x = x + [item]`-কে in-place append বানানো।** এটা 1.0-র আগের
  সবচেয়ে বড় performance কাজ। User-কে pre-allocate শেখানো যাবে না —
  সহজ pattern-টাই fast হতে হবে।

### Library বানাতে গিয়ে পাওয়া 3টা compiler defect

Workaround দিয়ে library চালানো হয়েছে, কিন্তু defectগুলো আসল এবং
1.0-র আগে pin + fix করা উচিত:

1. Module function-এর ভিতরে `contains(dict, key)` native-এ E302 দেয়
   (main file-এ ঠিক চলে)। Workaround: loop দিয়ে `has_key`।
2. Module function-এ loop variable সরাসরি `give item` করলে E201।
   Workaround: আগে variable-এ রেখে তারপর give।
3. Module function-এ conditional assignment (`best = n` loop-এর ভিতরে)
   native-এ ভুল result দিয়েছে (`closest` 20-এর বদলে 10)। Workaround:
   gap track করে index দিয়ে বসানো।

## 3. Python/Rust-এর library কে বানালো, কেন দিলো

কোনো এক কোম্পানি বানায়নি। **লক্ষ লক্ষ developer নিজে বানিয়ে free
দিয়েছে**, একটা central registry-তে:

- **Python:** PyPI (Python Package Index), চালায় Python Software
  Foundation (nonprofit)। 2026-11-16-তে homepage-এ **943,245টা project**
  দেখা গেছে। যে কেউ free account খুলে package publish করতে পারে।
- **Rust:** crates.io, Rust Foundation-এর অধীনে, Cargo-র সাথে বাঁধা।
  2026-12-09-এ **402,756টা crate**।

কেন free দেয়? Research-এ দেখা যায় মূল কারণ: নিজের দরকারে বানিয়েছে
(এক survey-তে 60% core contributor বলেছে তারা নিজেরাই project-টা
ব্যবহার করে), শেখা, reputation/career, আর community-কে ফেরত দেওয়া।
কোম্পানিগুলোও দেয় — নিজেদের tool open করলে user বাড়ে, hiring সহজ
হয়, standard নিজের হাতে থাকে। Registry চালানোর খরচ foundation +
sponsor (AWS, Fastly ইত্যাদি) দেয়, user-এর কাছ থেকে টাকা নেওয়া হয় না।

সময় লেগেছে: PyPI শুরু 2003-এ — **23 বছর** ধরে জমেছে। এটা এক রাতে
বা এক বছরে copy করা যাবে না। এটাই Python-এর আসল দুর্গ: ভাষা না,
library-র পাহাড় + চাকরি + অভ্যাস।

## 4. আমাদের library কে দেবে? আমরা কীভাবে পাবো?

সৎ উত্তর: **শুরুতে কেউ দেবে না।** আমরাই বানাবো। চারটা রাস্তা:

1. **নিজেরা বানানো (library factory):** আজ রাতে 15টা হলো। Sam + Muse
   মিলে প্রতি সপ্তাহে দরকারি library বানানো + test সহ — এটাই এখন
   একমাত্র আসল রাস্তা। Core 50টা ভালো library হলে 90% সাধারণ কাজ
   হয়ে যাবে।
2. **Python-এর পাহাড় ধার করা (judo):** 943k package আবার বানানোর
   বদলে Python script-কে আমাদের ভাষায় translate করার bridge, আর
   transition-এর সময় Python library call করার পথ। শত্রুর শক্তিকে
   নিজের দিকে ঘোরানো।
3. **C library বাঁধা (FFI):** database, image, network-এর মতো ভারী
   কাজে তৈরি C library (SQLite, libcurl — web.fetch-এ ইতিমধ্যে
   libcurl আছে) বেঁধে দেওয়া।
4. **Community registry:** user আসার পর। আগে user, তারপর registry।
   উল্টো করলে খালি দোকান হবে।

কে আমাদের সাথে কাজ করবে? প্রথমে কেউ না — তারপর প্রথম 100 user-এর
মধ্যে যারা নিজের দরকারে কিছু বানাবে, তারাই প্রথম contributor।
Company sponsor আসে adoption-এর পরে, আগে না।

## 5. Red-team: "10 টাকার product free দিলে customer কার কাছে যাবে?"

এখানেই ফাঁদ, Sam। **Python-ও free। Rust-ও free।** দামে আমরা জিততে
পারব না, কারণ ওদের দামও শূন্য। Customer দাম দেখে না — দেখে:

- আমার কাজটা হবে তো? (library আছে কিনা)
- চাকরি পাবো তো? (market-এ চাহিদা)
- আটকে গেলে সাহায্য পাবো তো? (community, tutorial)
- Company ঝুঁকি নেবে তো? (trust, longevity)

তাই "free + ভালো quality" যথেষ্ট না। জিততে হবে **total cost**-এ:
শেখার সময়, deploy-এর ঝামেলা, server খরচ, ভুলের খরচ — সব মিলিয়ে
যেখানে Python দুর্বল, ঠিক সেখানে।

## 6. Angle যেটা কেউ কল্পনা করে না

Python-কে তার নিজের মাঠে (library count) হারানো যাবে না। মাঠটাই
বদলে দিতে হবে। চারটা angle একসাথে:

1. **Batteries welded-in, pip নেই:** Python-এ কাজ মানেই pip install,
   venv, version conflict, internet। আমাদের ভাষায় দরকারি library
   ভাষার সাথেই বাঁধা, একটা single native binary — copy করলেই চলে,
   install লাগে না। "Download, double-click, done।"
2. **Capability safety — চোখে দেখা যায় এমন নিরাপত্তা:** Python-এ যেকোনো
   import নীরবে file পড়তে, internet-এ যেতে পারে। আমাদের ভাষায়
   ক্ষমতা ঘোষণা করতে হয়: `use file`, `use web`, `use sys` — file-এর
   মাথায় দেখলেই বোঝা যায় program-টা কী করতে পারে। Compiler এই
   তালিকা print করে দেবে। Supply-chain attack-এর যুগে এটা এমন
   safety যেটা Python দিতে পারে না, Rust-ও সহজে দেয় না।
3. **Python bridge (judo):** Python developer-কে বলা — "তোমার code
   ফেলতে হবে না। Translate করে আনো, speed পাও, binary পাও।" শত্রুর
   943k package-এর user-রাই আমাদের প্রথম user।
4. **Bangladesh wedge:** Bangla documentation, shop/school/bKash-ধাঁচের
   example, কমদামি laptop-এ চলা, offline কাজ। Python-এর docs English,
   pip-এর জন্য internet লাগে। প্রথম 100 user এখান থেকেই আসবে —
   যেখানে Python পৌঁছায়নি, সেখানে আগে পৌঁছানো।

এক লাইনে: **"Python-এর মতো সহজ, binary-র মতো deploy, ক্ষমতা চোখে
দেখা যায় — আর তোমার পুরনো Python code-ও সাথে আসতে পারে।"**

## 7. আসল 100-user field test-এর plan

Synthetic হয়ে গেছে। আসলটা release-এর পর:

- 100 জন: 40 student, 25 shopkeeper/small business, 20 creator,
  15 office/automation user — Bangladesh থেকে শুরু।
- প্রত্যেকে 1টা আসল কাজ করবে (হিসাব, list, report, ছোট website)।
- মাপা হবে: কত মিনিটে প্রথম program চললো, কোথায় আটকালো, কোন
  library চাইলো যেটা নেই, 7 দিন পর আবার ব্যবহার করলো কিনা।
- যে library সবচেয়ে বেশি চাওয়া হবে, সেটাই পরের বানানো হবে।
  User-এর চাওয়া = আমাদের roadmap।

## 8. পরের কাজ, order অনুযায়ী

1. **Sam-এর সিদ্ধান্ত:** Pidust নাম lock + licence (MIT / Apache-2.0)।
   এটা ছাড়া rename/release শুরু হবে না।
2. `web.fetch` TLS + status fix (reviewer-এর 1.0 blocker)।
3. List append performance fix (`push` / in-place concat) + উপরের
   3টা compiler defect pin করে fix।
4. Rename + packaging + README/tour + clean-room test।
5. Library factory চালু রাখা: web server, JSON encode, database
   (SQLite FFI) — পরের 3টা বড় library।
6. Python bridge-এর design spike।
7. Release → আসল 100-user field test।

*"Work so hard that even one year feels like two or three months."*
আজ রাতে 15টা library + 89টা test + 100-user harness হলো। এটাই গতি।

Sources: PyPI count 2026-11-16 —
https://programming.tamnd.com/python/the-python-package-index/ ·
crates.io count 2026-12-09 —
https://commandlinux.com/statistics/package-manager-downloads-npm-pypi-cargo/ ·
PyPI operated by PSF — https://pyfound.blogspot.com/2024/03/ ·
crates.io announcement — https://blog.rust-lang.org/2014/11/20/Cargo.html ·
contributor motivation survey — https://arxiv.org/pdf/1803.05741

## 9. Expose addendum — same night, scale probe

Sam ordered the system challenged without mercy. A scale probe found a
fourth, serious defect: native bubble-sort swap over a boxed list
**segfaults at 1,500 elements** (1,000 OK in 0.036s; 1,500/2,000/5,000
crash, exit 139), in both module and main-file form, with concat-copy
and preallocated copy. Python sorts the same 5,000 numbers in ~0.001s
of sort time. Seed bubble sort of 5,000 did not finish in 30s.
Counterweight, also measured: hello binary is 68K and starts in
~0.001s vs CPython hello ~0.034s. Verdict: startup/deployment already
wins; data-structure scale and memory safety do not — a segfault is
the opposite of the safety story, so this defect outranks new
libraries until pinned and fixed. 1000x faster than Python is only
credible on narrow numeric/vectorisable workloads, never as a general
claim; the honest target is Python-like ease, Rust-class speed on
measured workloads, and no crashes at scale.

### Resolution — same night

Root cause was not reference counting: `onec.py` emitted the loop
try-depth alloca (and loop counters, method-arg arrays, error slot)
inside loop bodies, so every iteration allocated native stack that was
never reclaimed; ~1,500 bubble-sort passes exhausted the 8 MB stack.
Fix: all such allocas hoisted to the function entry block
(`entry_alloca`); the One-written back-end already spliced allocas
into entry, so it needed no change. Bubble sort in `listx`, `statsx`
and `tablex` also replaced with median-pivot quicksort. Verified:
5,000-element sort now completes (0.62s bubble path through the
self-hosted back-end; quicksort library path sorts 20,000), regression
pinned as native case `loopstack` (200,000-iteration loop + nested
loops). Suites after fix: seed 57/57, native 78/78, wasm 3/3,
front-end 60/60, back-end 84/84, libraries ALL PASS. Back-end rebuilt
via launcher self-rebuild. Working name per Sam: **PyDust for now**,
final name not fixed.
