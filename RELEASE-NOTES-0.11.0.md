# Sagion 0.11.0 preview — release notes

Creator: Samiul Haque Samir. Licence: Apache-2.0 (LICENSE, NOTICE).
Small syntax. Native strike. Build anything.

Self-hosting compiler (fixpoint byte-identical), native + wasm,
18 libraries (including jsonx JSON encoding, depth cap 64),
kind_of/code/char/fail builtins, push, TLS-verified web.fetch,
gated use file/web/sys, sys.env allowlisted (--allow-env),
--trusted-stdlib mode. Suites: seed 68/68, native 93/93.

Known limitations (honest list):
- .sion extension has niche prior uses: SION data format and
  SIONlib HPC binaries. Kept for preview as recorded risk
  acceptance; re-decided before 1.0.
- Native profile divergences in SPEC §12 (int64 wrap, byte text,
  E901 function values/kind-in-make, hetero push into shared numeric
  list E305, provisional-none cases).
- web.fetch: all HTTP >=400 collapse to E401 (status distinction
  lost, seed parity); https->http downgrade refused.
- Pure refcounting: reference cycles leak by design.
- Linux x86_64 prebuilt; needs clang (or ziglang) to assemble and
  libcurl.so.4 for web.fetch. Source bootstrap needs Python +
  llvmlite (requirements.txt) once.
- No package registry, debugger or LSP yet. Ecosystem is young.
- jsonx.encode rejects depth >64, kind instances, non-finite numbers, and none keys (E406); duplicate JSON member names can arise from coerced keys (last wins in parsers); native text handling is byte/ASCII-profiled.
