# Standard library

Written in Sagion itself. Use a library with `use name`, then call
`name.function(...)`. Every library below is verified on both the seed
interpreter and the native compiler by `tests/run_libraries_check.py`
(89 checks in `tests/libraries_test.sion`, plus the demo and the
100-user synthetic field test).

| Library | What it does | Example |
|---|---|---|
| `mathx` | square, cube, clamp, average | `mathx.clamp(99, 0, 50)` |
| `textx` | shout, greet | `textx.shout("one")` |
| `statsx` | mean, median, variance, stdev, percentile, summary | `statsx.median([10, 20, 30])` |
| `listx` | sort, reverse, unique, take, drop, chunk, flatten, count | `listx.sort_nums([3, 1, 2])` |
| `dictx` | keys, values, get_or, merge, count_values, pick | `dictx.get_or(data, "a", 9)` |
| `textkit` | title case, slug, word count, padding, initials | `textkit.slug("Hello World")` |
| `moneyx` | discount, tax, split bill, grouped digits, taka format | `moneyx.taka(1234.5)` |
| `timex` | clock text, durations, seconds conversion | `timex.clock(3723)` |
| `datex` | leap year, month lengths, weekday, age, ISO date | `datex.weekday_name(2026, 12, 12)` |
| `randx` | deterministic random: dice, coin, shuffle, choice | `randx.dice(42, 6)` |
| `csvx` | parse CSV (quoted fields), column, write CSV | `csvx.parse("a,b\n1,2")` |
| `htmlx` | escaped HTML: tags, links, images, lists, page | `htmlx.link(url, label)` |
| `urlx` | percent encode/decode, query build/parse (ASCII) | `urlx.encode("sam builds")` |
| `validatex` | email, Bangladesh phone, password strength, digits | `validatex.email_ok(s)` |
| `shopx` | cart subtotal, discount, delivery, receipt lines | `shopx.grand_total(cart, 10, 500, 60)` |
| `tablex` | spreadsheet rows: filter, sort, group sum/count, top | `tablex.group_sum(rows, "city", "amount")` |
| `jsonx` | strict JSON encode (E406 on non-finite/kind/none-key/depth>128) | `jsonx.encode({"a": 1})` |
| `searchx` | index, binary search, closest, text matches | `searchx.binary_index([10, 20, 30], 20)` |

Libraries accumulate with `push(...)` (in-place append), not
`xs = xs + [v]` concatenation, so building large results stays linear.

Honest limits: `urlx`/`textkit` are ASCII-profile in the native
compiler; `randx` is deterministic (same seed, same sequence) and is
for tests/games, not security; there is no web server,
database, or package registry yet.
