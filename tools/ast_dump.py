#!/usr/bin/env python3
"""Canonical AST dump of a .sion file, using the seed parser (reference).

Format (DESIGN-stage4.md D2): one line per node, `<kind>@<line>` plus
scalar attributes in a fixed per-kind order; children indented two
spaces, in a fixed per-kind order. compiler/frontend.sion must match
this byte for byte.
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("sagion_seed", os.path.join(HERE, "..", "sagion.py"))
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)


def esc(s):
    out = ""
    for ch in s:
        if ch == "\\":
            out += "\\\\"
        elif ch == '"':
            out += '\\"'
        elif ch == "\n":
            out += "\\n"
        elif ch == "\t":
            out += "\\t"
        elif ch == "\r":
            out += "\\r"
        else:
            out += ch
    return out


def header(n):
    k = n.kind
    base = f"{k}@{n.line}"
    if k == "num":
        return base + " val=" + seed.fmt(n.val)
    if k == "str":
        return base + ' val="' + esc(n.val) + '"'
    if k == "name":
        return base + " name=" + n.name
    if k == "bool":
        return base + " val=" + ("true" if n.val else "false")
    if k == "ask":
        return base + ' prompt="' + esc(n.prompt) + '"'
    if k == "fetch":
        return base + ' url="' + esc(n.url) + '"'
    if k == "make":
        params = ",".join(n.params) if n.params else "-"
        if n.ptypes:
            pt = ",".join(f"{p}:{n.ptypes[p]}" for p in n.params if p in n.ptypes)
        else:
            pt = "-"
        return base + f" name={n.name} params={params} ptypes={pt}"
    if k == "loop_in":
        return base + " var=" + n.var
    if k == "kind":
        return base + " name=" + n.name
    if k == "attempt":
        return base + " err=" + (n.err_name if n.err_name else "-")
    if k == "use":
        return base + " mod=" + n.mod
    if k == "assign":
        vt = getattr(n, "vtype", None)
        return base + f" op={n.op} vtype={vt if vt else '-'}"
    if k == "bin" or k == "un":
        return base + " op=" + n.op
    if k == "attr":
        return base + " attr=" + n.attr
    return base


def children(n):
    k = n.kind
    if k == "program":
        return list(n.body)
    if k == "show":
        return list(n.exprs)
    if k == "make":
        return list(n.body)
    if k == "give":
        return [n.val] if n.val is not None else []
    if k == "when":
        return [n.cond] + list(n.body) + list(n.other)
    if k == "repeat_when":
        return [n.cond] + list(n.body)
    if k == "loop_in":
        return [n.it] + list(n.body)
    if k == "loop_times":
        return [n.count] + list(n.body)
    if k == "kind":
        return list(n.methods.values())
    if k == "attempt":
        return list(n.body) + list(n.handler)
    if k == "assign":
        return [n.target, n.val]
    if k == "expr_stmt":
        return [n.val]
    if k == "bin":
        return [n.l, n.r]
    if k == "un":
        return [n.v]
    if k == "call":
        return [n.fn] + list(n.args)
    if k == "index":
        return [n.obj, n.idx]
    if k == "attr":
        return [n.obj]
    if k == "list":
        return list(n.items)
    if k == "dict":
        out = []
        for a, b in n.pairs:
            out.append(a)
            out.append(b)
        return out
    return []


def dump(n, ind, acc):
    acc.append(ind + header(n))
    for c in children(n):
        dump(c, ind + "  ", acc)
    return acc


def main():
    with open(sys.argv[1]) as f:
        src = f.read()
    prog = seed.Parser(seed.tokenize(src)).parse()
    lines = dump(prog, "", [])
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
