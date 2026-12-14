#!/usr/bin/env python3
"""sagionc — the Sagion native compiler (Stage 3).

Compiles Sagion source to a native executable: Sagion's own lexer/parser (from
sagion.py) -> type inference (SPEC.md §7 rules) -> LLVM IR (llvmlite) -> object
file -> linked with runtime.c (reference-counted strings/number-lists).

Stage 3 slice 1 coverage: int/float/text/bool/none values, number lists,
make/give functions, when/else-when/else, loop times / loop in / repeat when,
stop/skip, string interpolation, and the builtins len/text/num/upper/lower/sum.
kind, dict, use, attempt, ask and the gated web/file modules are not in this
slice yet — they fail at compile time with a plain message (the interpreter
runs them today). Type labels and category locking ARE enforced at compile
time: a violation is rejected before the program runs (SPEC.md §7, the
documented seed-to-native breaking migration).
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sagion as seed
from llvmlite import ir, binding

VERSION = "0.10.0"

INT, FLOAT, TEXT, BOOL, LIST, NONE, ANY, DICT, ALIST, OBJ = "int", "float", "text", "bool", "list", "none", "any", "dict", "alist", "obj"
NUMS = (INT, FLOAT)


class CompileError(Exception):
    def __init__(self, line, code, msg):
        self.line, self.code, self.msg = line, code, msg
        super().__init__(msg)


def art(t):
    return ("an " if t in ("int", "any") else "a ") + t


def unsupported(node, what):
    raise CompileError(node.line, "E901",
                       f"{what} is not in the native compiler yet (Stage 3) — "
                       f"the interpreter runs it today: python3 sagion.py run <file>")


# ---------------------------------------------------------------- inference
class Infer:
    """Pass A: compute the locked category of every name, per SPEC.md §7."""

    def __init__(self, prog, units=None, file_uses=None):
        self.funcs = {}          # name -> {"params": [(name, type)], "ret": type, "node": node}
        self.mod_funcs = {}      # module name -> {fn name -> sig}
        self.kinds = {}          # (unit, kind name, occurrence) -> kind node
        self.methods = {}        # (unit, kind, occurrence, method) -> sig
        self.method_ret = {}     # method name -> return category (union across kinds)
        self.cur_params = set()
        self.units = units or {}
        self.file_uses = file_uses or {}
        self.node_unit = {}      # id(make/kind node) -> unit key (None = main)
        self.cur_unit = None

        self.mod_vars = {}
        all_units = [(None, prog)] + list(self.units.items())
        for unit, uprog in all_units:
            self.mod_vars[unit] = set() if unit is None else self._scan_mod_vars(uprog.body)
        # Definition-order parity (Stage 4 slice 2b, probed against the
        # seed): a make body may reference names made by DIRECT top-level
        # statements of its unit (assignments and uses), in any order —
        # the seed pre-registers them; names made only inside nested
        # statements do not count. prereg serves that lookup inside make
        # bodies (in_make); top_uses is the use subset, for module calls.
        self.prereg = {}
        self.top_uses = {}
        for unit, uprog in all_units:
            names = set()
            uses = set()
            for st in uprog.body:
                if st.kind == "assign" and st.target.kind == "name":
                    names.add(st.target.name)
                elif st.kind == "use":
                    names.add(st.mod)
                    uses.add(st.mod)
            self.prereg[unit] = names
            self.top_uses[unit] = uses
        self.in_make = False
        self.make_globals = set()
        self._alias_cur = {}
        self._cur_param_names = ()
        # Two passes (found by Stage 4 slice 2): registration for ALL
        # units must complete before ANY unit's return inference,
        # because a make in one unit may call another unit's
        # functions — inferring returns first raised a spurious E202
        # inside block_top (swallowed), then a misleading E201 in
        # scan_gives for any give naming a loop-assigned local.
        for unit, uprog in all_units:
            self.collect_funcs(uprog.body, unit, infer=False)
        for unit, uprog in all_units:
            self.collect_funcs(uprog.body, unit, infer=True)
        # Main-unit names that make/method bodies reference: Gen stores
        # these in LLVM globals (one storage, call-time semantics like
        # the seed's captured env). Over-approximation is safe: a name
        # the make also assigns locally is in its allocas, which win.
        def scan_names(e, acc):
            if e is None or not hasattr(e, "kind"):
                return
            if e.kind == "name" and e.name in self.prereg.get(None, ()):
                acc.add(e.name)
            for v in vars(e).values():
                for c in (v if isinstance(v, (list, tuple)) else [v]):
                    if hasattr(c, "kind"):
                        scan_names(c, acc)
                    elif isinstance(c, (list, tuple)):
                        for cc in c:
                            if hasattr(cc, "kind"):
                                scan_names(cc, acc)
        for sig in list(self.funcs.values()) + list(self.methods.values()):
            scan_names(sig["node"], self.make_globals)

    @staticmethod
    def _scan_mod_vars(body):
        out = set()
        def walk(stmts):
            for st in stmts:
                if st.kind == "assign" and st.target.kind == "name":
                    out.add(st.target.name)
                if st.kind == "use":
                    out.add(st.mod)
                for attr in ("body", "other"):
                    sub = getattr(st, attr, None)
                    if isinstance(sub, list) and sub and hasattr(sub[0], "kind") and st.kind != "make":
                        walk(sub)
        walk(body)
        return out

    def walk_make_body(self, node, env):
        prev = self.in_make
        self.in_make = True
        try:
            return self.block_top(node.body, env, tuple(node.params))
        finally:
            self.in_make = prev

    # ---- static category of an expression, given an env {name: type}
    def has_kind(self, unit, name):
        return any(u == unit and n == name for (u, n, _o) in self.kinds)

    def resolve_kind(self, unit, name, line):
        # Redefinition: identity is (unit, name, occurrence). A construct
        # site binds lexically to the latest definition at or before it
        # (first definition if none precedes it); earlier instances keep
        # their kind, as in the seed (SPEC SS12.14).
        occs = sorted((o, node.line) for (u, n, o), node in self.kinds.items()
                      if u == unit and n == name)
        chosen = occs[0][0]
        for occ, dline in occs:
            if dline <= line:
                chosen = occ
        return (unit, name, chosen)

    def cat(self, e, env):
        k = e.kind
        if k == "num":
            return FLOAT if isinstance(e.val, float) else INT
        if k == "str":
            return TEXT
        if k == "bool":
            return BOOL
        if k == "none":
            return NONE
        if k == "name":
            if e.name in env:
                return env[e.name]
            if e.name in self.mod_vars.get(self.cur_unit, ()):
                return ANY
            if self.in_make and e.name in self.prereg.get(self.cur_unit, ()):
                return ANY
            if e.name in self.funcs:
                unsupported(e, "function values (storing or passing a make)")
            if self.has_kind(self.cur_unit, e.name):
                unsupported(e, "kind values (using a kind without calling it)")
            if e.name in seed.BUILTINS:
                return ANY
            raise CompileError(e.line, "E201", f"'{e.name}' isn't made yet. Make it before you use it.")
        if k == "list":
            cats = [self.cat(it, env) for it in e.items]
            return LIST if all(c in NUMS + (NONE,) for c in cats) else ALIST
        if k == "dict":
            for kk, vv in e.pairs:
                kc = self.cat(kk, env)
                if kc not in (INT, FLOAT, TEXT, BOOL, NONE, ANY):
                    raise CompileError(kk.line, "E209", "that kind of value can't be a dictionary key")
                self.cat(vv, env)
            return DICT
        if k == "index":
            t = self.cat(e.obj, env)
            if t == LIST:
                return FLOAT
            if t == TEXT:
                return TEXT
            if t in (ANY, DICT, ALIST):
                return ANY
            raise CompileError(e.line, "E305", "that kind of value can't be indexed")
        if k == "attr":
            if e.obj.kind == "name":
                uses = self.file_uses.get(self.cur_unit, {})
                if e.obj.name in uses:
                    mod = uses[e.obj.name]
                    if mod in ("web", "file", "sys"):
                        table = {"file": ("read", "write"), "web": ("fetch",),
                                 "sys": ("args", "error", "exit", "env")}[mod]
                        if e.attr in table:
                            unsupported(e, "power values (reading a gated power without calling it)")
                        raise CompileError(e.line, "E202", f"this data has no '{e.attr}'")
                    if mod is not None:
                        if e.attr in self.mod_funcs.get(mod, {}):
                            unsupported(e, "module-function extraction (storing or passing a module function)")
                        if e.attr in self.mod_vars.get(mod, ()):
                            return ANY
                        raise CompileError(e.line, "E202", f"module '{mod}' has no '{e.attr}'")
            if self.cat(e.obj, env) in (DICT, ANY, OBJ):
                return ANY
            unsupported(e, "field/method access on that kind of value")
        if k == "un":
            return BOOL if e.op == "not" else self.cat(e.v, env)
        if k == "bin":
            op = e.op
            if op in ("and", "or"):
                return BOOL
            if op in ("==", "!=", "<", "<=", ">", ">="):
                return BOOL
            lt, rt = self.cat(e.l, env), self.cat(e.r, env)
            if lt == ANY or rt == ANY:
                return ANY
            if op == "+" and (lt == TEXT or rt == TEXT):
                return TEXT
            if op == "*" and lt == TEXT and rt in NUMS:
                return TEXT
            if op == "*" and rt == TEXT and lt in NUMS:
                return TEXT
            if op == "*" and lt == LIST and rt in NUMS:
                return LIST
            if op == "*" and rt == LIST and lt in NUMS:
                return LIST
            if op == "+" and lt == LIST and rt == LIST:
                return LIST
            if op == "+" and (lt == ALIST or rt == ALIST):
                return ALIST
            if lt in NUMS and rt in NUMS:
                if op == "/":
                    return FLOAT
                return FLOAT if FLOAT in (lt, rt) else INT
            if lt == ANY or rt == ANY:
                return ANY
            raise CompileError(e.line, "E305", f"can't use '{op}' on {lt} and {rt}")
        if k == "interp":
            return TEXT
        if k == "ask":
            return TEXT
        if k == "fetch":
            return ANY          # legacy form: evaluating it raises E403
        if k == "call":
            return self.call_cat(e, env)
        unsupported(e, f"expressions of kind '{k}'")

    def call_cat(self, e, env):
        if e.fn.kind == "attr":
            if e.fn.obj.kind == "name":
                uses = self.file_uses.get(self.cur_unit, {})
                if e.fn.obj.name in uses:
                    if self.in_make and e.fn.obj.name not in self.top_uses.get(self.cur_unit, ()):
                        raise CompileError(e.line, "E201", f"'{e.fn.obj.name}' isn't made yet. Make it before you use it.")
                    mod = uses[e.fn.obj.name]
                    if mod is None:
                        return ANY          # the use itself raises E405 when executed
                    if mod in ("web", "file", "sys"):
                        table = {"file": {"read": (1, TEXT), "write": (2, NONE)},
                                 "web": {"fetch": (1, ANY)},
                                 "sys": {"args": (0, ALIST), "error": (1, NONE),
                                         "exit": (1, NONE), "env": (1, ANY)}}[mod]
                        if e.fn.attr not in table:
                            raise CompileError(e.line, "E202", f"this data has no '{e.fn.attr}'")
                        want, ret = table[e.fn.attr]
                        if len(e.args) != want:
                            raise CompileError(e.line, "E206",
                                               f"'{e.fn.attr}' needs {want} value(s) but got {len(e.args)}")
                        return ret
                    msig = self.mod_funcs.get(mod, {}).get(e.fn.attr)
                    if msig is not None:
                        if len(e.args) != len(msig["params"]):
                            raise CompileError(e.line, "E206",
                                               f"'{e.fn.attr}' needs {len(msig['params'])} value(s) but got {len(e.args)}")
                        return msig["ret"] if msig["ret"] is not None else ANY
                    if e.fn.attr in self.mod_vars.get(mod, ()):
                        raise CompileError(e.line, "E207", "that isn't something you can run")
                    raise CompileError(e.line, "E202", f"this data has no '{e.fn.attr}'")
            oc = self.cat(e.fn.obj, env)
            if oc == ANY:
                return ANY
            if oc == OBJ:
                return self.method_ret.get(e.fn.attr, ANY)
            if oc == DICT:
                unsupported(e, "calling a value held in data (function values)")
            unsupported(e, "method calls on that kind of value")
        if e.fn.kind != "name":
            unsupported(e, "calling a computed value")
        name = e.fn.name
        if self.cur_unit is not None and name in self.mod_funcs.get(self.cur_unit, {}):
            msig = self.mod_funcs[self.cur_unit][name]
            if len(e.args) != len(msig["params"]):
                raise CompileError(e.line, "E206",
                                   f"'{name}' needs {len(msig['params'])} value(s) but got {len(e.args)}")
            return msig["ret"] if msig["ret"] is not None else ANY
        if self.has_kind(self.cur_unit, name):
            kkey = self.resolve_kind(self.cur_unit, name, e.line)
            knode = self.kinds[kkey]
            if "start" not in knode.methods and e.args:
                raise CompileError(e.line, "E205",
                                   f"'{name}' has no start method, so it takes no values")
            if "start" in knode.methods:
                want = len(self.methods[kkey + ("start",)]["params"])
                if len(e.args) != want:
                    raise CompileError(e.line, "E206",
                                       f"'{name}' needs {want} value(s) but got {len(e.args)}")
            return OBJ
        if name in self.funcs:
            want = len(self.funcs[name]["params"])
            if len(e.args) != want:
                raise CompileError(e.line, "E206",
                                   f"'{name}' needs {want} value(s) but got {len(e.args)}")
            ret = self.funcs[name]["ret"]
            return ret if ret is not None else ANY   # callee not yet return-inferred (forward/mutual recursion): any
        if name == "len":
            return INT
        if name == "text":
            return TEXT
        if name == "num":
            if e.args and self.cat(e.args[0], env) in (TEXT, ANY):
                return ANY          # text parsing: int or float, decided by the text (seed _num)
            return FLOAT
        if name in ("upper", "lower", "trim", "replace", "kind_of", "char"):
            return TEXT
        if name == "code":
            return INT
        if name == "fail":
            return ANY
        if name in ("sum", "abs", "sqrt", "floor", "ceil", "min", "max"):
            # Codegen returns a boxed any when an argument is any
            # (e.g. abs(any)); the category must say so, or a later
            # comparison reads the box pointer as a float (silent
            # miscompile found via searchx.closest, 2026-12-12).
            if any(self.cat(a, env) == ANY for a in e.args):
                return ANY
            return FLOAT
        if name == "round":
            return INT
        if name in ("contains", "has", "starts_with", "starts"):
            return BOOL
        if name in ("split", "lines"):
            return ALIST
        if name in ("range", "range_list"):
            return LIST
        if name == "join":
            return TEXT
        if name == "push":
            if len(e.args) != 2:
                raise CompileError(e.line, "E304",
                                   "push() needs a list and a value")
            return NONE
        if name in seed.BUILTINS:
            unsupported(e, f"the builtin '{name}'")
        if name in env:
            if e.fn.name in env and e.fn.name not in self.cur_params:
                raise CompileError(e.line, "E207", "that isn't something you can run")
            unsupported(e, "calling a value that is not a make")
        raise CompileError(e.line, "E201", f"'{name}' isn't made yet. Make it before you use it.")

    def _box_widening_params(self, sig):
        """A LIST param that the body may widen (hetero push/index
        write, directly or through a local alias) becomes ANY: the
        caller boxes the shared header, numeric pushes still mutate
        in place and stay alias-visible, and a hetero push raises
        E305 at runtime instead of misreading a widened slot."""
        params = sig["params"]
        if not any(t == LIST for _p, t in params):
            return
        env = dict(params)
        groups = self._alias_groups(sig["node"].body)
        targets = self._hetero_targets(sig["node"].body, env)
        widened_names = set()
        for name in targets:
            widened_names |= groups.get(name, {name})
        sig["params"] = [(p, ANY if t == LIST and p in widened_names else t)
                         for p, t in params]

    # ---- function signatures, inferred before any body is walked
    def collect_funcs(self, body, unit=None, infer=True):
        self.cur_unit = unit
        registry = self.funcs if unit is None else self.mod_funcs.setdefault(unit, {})
        for st in body:
            if st.kind != "make":
                continue
            self.node_unit[id(st)] = unit
            params = []
            for pname in st.params:
                label = st.ptypes.get(pname)
                if label is None:
                    params.append([pname, None])      # infer from call sites below
                elif label == "num":
                    params.append([pname, FLOAT])
                elif label == "text":
                    params.append([pname, TEXT])
                elif label == "bool":
                    params.append([pname, BOOL])
                elif label == "list":
                    params.append([pname, LIST])
                else:
                    params.append([pname, ANY])       # kind names etc.: not in this slice if used
            registry[st.name] = {"params": params, "ret": None, "node": st}
        def collect_kinds(stmts):
            for st in stmts:
                if st.kind == "kind":
                    occ = sum(1 for (u, n, _o) in self.kinds
                              if u == unit and n == st.name)
                    st._occ = occ
                    self.kinds[(unit, st.name, occ)] = st
                    for mnode in st.methods.values():
                        self.node_unit[id(mnode)] = unit
                    for mname, mnode in st.methods.items():
                        params = []
                        for pname in mnode.params:
                            label = mnode.ptypes.get(pname)
                            if label is None:
                                params.append([pname, None])
                            elif label == "num":
                                params.append([pname, FLOAT])
                            elif label == "text":
                                params.append([pname, TEXT])
                            elif label == "bool":
                                params.append([pname, BOOL])
                            elif label == "list":
                                params.append([pname, LIST])
                            else:
                                params.append([pname, ANY])
                        self.methods[(unit, st.name, occ, mname)] = {"params": params, "ret": None, "node": mnode}
                    continue
                if st.kind == "make":
                    continue
                for attr in ("body", "other", "handler"):
                    sub = getattr(st, attr, None)
                    if isinstance(sub, list) and sub and hasattr(sub[0], "kind"):
                        collect_kinds(sub)
        collect_kinds(body)
        if not infer:
            return
        # infer unlabelled params from call sites
        calls = []
        mcalls = []
        def scan_expr(e):
            if e is None:
                return
            if e.kind == "call" and e.fn.kind == "name" and e.fn.name in registry:
                calls.append(e)
            if e.kind == "call" and e.fn.kind == "attr":
                mcalls.append(e)
            for v in vars(e).values():
                if hasattr(v, "kind"):
                    scan_expr(v)
                elif isinstance(v, list):
                    for c in v:
                        if hasattr(c, "kind"):
                            scan_expr(c)
                        elif isinstance(c, tuple):
                            for cc in c:
                                if hasattr(cc, "kind"):
                                    scan_expr(cc)
        def scan_block(stmts):
            for st in stmts:
                scan_expr(st)
        scan_block(body)
        for fname, sig in registry.items():
            for i, (pname, ptype) in enumerate(sig["params"]):
                if ptype is not None:
                    continue
                seen = set()
                for c in calls:
                    if c.fn.name == fname and i < len(c.args):
                        try:
                            seen.add(self.cat(c.args[i], {}))
                        except CompileError:
                            pass          # arg mentions caller names: no evidence
                seen.discard(ANY)
                seen.discard(NONE)
                if not seen:
                    sig["params"][i][1] = ANY        # no evidence: any (SPEC §7)
                elif seen <= set(NUMS):
                    sig["params"][i][1] = FLOAT if FLOAT in seen else INT
                elif len(seen) == 1:
                    sig["params"][i][1] = seen.pop()
                elif seen == {LIST, ALIST}:
                    sig["params"][i][1] = ALIST
                else:
                    sig["params"][i][1] = ANY        # mixed kinds: any (SPEC §7)
            sig["params"] = [(p, t) for p, t in sig["params"]]
        for sig in registry.values():
            self._box_widening_params(sig)
        # infer return categories from give statements (ignoring self-recursion)
        for fname, sig in registry.items():
            env = dict(sig["params"])
            self.cur_params = {p for p, _ in sig["params"]}
            try:
                env = self.walk_make_body(sig["node"], dict(env))
            except CompileError:
                pass
            rets = []
            def scan_gives(stmts, senv=None):
                if senv is None:
                    senv = env
                for st in stmts:
                    if st.kind == "loop_in":
                        child = dict(senv)
                        try:
                            it = self.cat(st.it, senv)
                        except CompileError:
                            it = ANY
                        child[st.var] = FLOAT if it == LIST else TEXT if it == TEXT else ANY
                        scan_gives(st.body, child)
                        continue
                    if st.kind == "give" and st.val is not None:
                        def has_self(e):
                            if e.kind == "call" and e.fn.kind == "name" and e.fn.name == fname:
                                return True
                            return any(has_self(c) for v in vars(e).values()
                                       for c in (v if isinstance(v, list) else [v])
                                       if hasattr(c, "kind"))
                        if not has_self(st.val):
                            rets.append(self.cat(st.val, senv))
                    for attr in ("body", "other"):
                        sub = getattr(st, attr, None)
                        if isinstance(sub, list) and sub and hasattr(sub[0], "kind"):
                            scan_gives(sub, senv)
                    if st.kind == "when" and getattr(st, "other", None) is None:
                        pass
            prev = self.in_make
            self.in_make = True
            try:
                scan_gives(sig["node"].body)
            finally:
                self.in_make = prev
            if ANY in rets:
                sig["ret"] = ANY
                continue
            rets = [r for r in rets if r != NONE]
            if not rets:
                sig["ret"] = NONE if not any(st.kind == "give" for st in sig["node"].body) else INT
            elif set(rets) <= set(NUMS):
                sig["ret"] = FLOAT if FLOAT in rets else INT
            elif len(set(rets)) == 1:
                sig["ret"] = rets[0]
            elif set(rets) == {LIST, ALIST}:
                sig["ret"] = ALIST
            else:
                sig["ret"] = ANY
        # methods: params from same-name call sites (union across kinds)
        for (unit, kname, _occ, mname), sig in self.methods.items():
            for i, (pname, ptype) in enumerate(sig["params"]):
                if ptype is not None:
                    continue
                seen = set()
                for c in mcalls:
                    if c.fn.attr == mname and i < len(c.args):
                        try:
                            seen.add(self.cat(c.args[i], {}))
                        except CompileError:
                            pass
                seen.discard(ANY)
                seen.discard(NONE)
                if not seen:
                    sig["params"][i][1] = ANY
                elif seen <= set(NUMS):
                    sig["params"][i][1] = FLOAT if FLOAT in seen else INT
                elif len(seen) == 1:
                    sig["params"][i][1] = seen.pop()
                elif seen == {LIST, ALIST}:
                    sig["params"][i][1] = ALIST
                else:
                    sig["params"][i][1] = ANY
            sig["params"] = [(p, t) for p, t in sig["params"]]
        for sig in self.methods.values():
            self._box_widening_params(sig)
        for (unit, kname, _occ, mname), sig in self.methods.items():
            env = dict(sig["params"])
            env["this"] = OBJ
            self.cur_unit = self.node_unit.get(id(sig["node"]))
            try:
                env = self.walk_make_body(sig["node"], dict(env))
            except CompileError:
                pass
            rets = []
            def scan_gives_m(stmts):
                for st in stmts:
                    if st.kind == "give" and st.val is not None:
                        try:
                            rets.append(self.cat(st.val, env))
                        except CompileError:
                            pass
                    for attr in ("body", "other"):
                        sub = getattr(st, attr, None)
                        if isinstance(sub, list) and sub and hasattr(sub[0], "kind"):
                            scan_gives_m(sub)
            prev = self.in_make
            self.in_make = True
            try:
                scan_gives_m(sig["node"].body)
            finally:
                self.in_make = prev
            if ANY in rets:
                sig["ret"] = ANY
            else:
                rets = [r for r in rets if r != NONE]
                if not rets:
                    sig["ret"] = NONE
                elif set(rets) <= set(NUMS):
                    sig["ret"] = FLOAT if FLOAT in rets else INT
                elif len(set(rets)) == 1:
                    sig["ret"] = rets[0]
                elif set(rets) == {LIST, ALIST}:
                    sig["ret"] = ALIST
                else:
                    sig["ret"] = ANY
            prev = self.method_ret.get(mname)
            self.method_ret[mname] = sig["ret"] if prev is None else self.join_type(
                prev if prev != NONE else sig["ret"], sig["ret"])

    @staticmethod
    def join_type(a, b):
        if a is None or a == NONE:
            return b
        if b is None or b == NONE or a == b:
            return a
        if a in NUMS and b in NUMS:
            return FLOAT if FLOAT in (a, b) else INT
        if {a, b} == {LIST, ALIST}:
            return ALIST
        return ANY

    # ---- statement walk: returns the env after the block
    def block(self, stmts, env):
        env = dict(env)
        for st in stmts:
            self.stmt(st, env)
        return env

    def _alias_groups(self, stmts):
        """Union-find over plain `b = a` assignments in one body
        (not crossing make/kind boundaries): names that may share
        one list object, so a representation widening must widen
        the whole group or the assignment converts (copies) and
        alias mutation silently breaks."""
        parent = {}
        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        def walk(n):
            if n is None or not hasattr(n, "kind"):
                return
            if n.kind in ("make", "kind"):
                return
            if (n.kind == "assign" and getattr(n, "op", "=") == "="
                    and n.target.kind == "name" and n.val.kind == "name"):
                ra, rb = find(n.target.name), find(n.val.name)
                if ra != rb:
                    parent[rb] = ra
            for v in vars(n).values():
                if hasattr(v, "kind"):
                    walk(v)
                elif isinstance(v, (list, tuple)):
                    for c in v:
                        if hasattr(c, "kind"):
                            walk(c)
                        elif isinstance(c, (list, tuple)):
                            for cc in c:
                                if hasattr(cc, "kind"):
                                    walk(cc)
                        elif isinstance(c, dict):
                            for cc in c.values():
                                if hasattr(cc, "kind"):
                                    walk(cc)
        for st in stmts:
            walk(st)
        groups = {}
        for name in list(parent):
            groups.setdefault(find(name), set()).add(name)
        return {name: groups[find(name)] for name in parent}

    def _hetero_targets(self, stmts, env):
        """Names whose numeric-list representation must widen to
        boxed form: push(name, non-num) (none/bool/any included --
        a number list cannot hold them) and the pre-existing
        name[i] = non-num write (none excluded there, preserving
        its long-standing zero-value behaviour)."""
        out = set()
        push_is_builtin = ("push" not in self.funcs
                           and "push" not in self.mod_funcs.get(self.cur_unit, {}))
        def elem_cat(e):
            try:
                return self.cat(e, env)
            except CompileError:
                return ANY
        def walk(n):
            if n is None or not hasattr(n, "kind"):
                return
            if n.kind in ("make", "kind"):
                return
            if (push_is_builtin and n.kind == "call" and n.fn.kind == "name"
                    and n.fn.name == "push" and len(n.args) == 2
                    and n.args[0].kind == "name"
                    and elem_cat(n.args[1]) not in NUMS):
                out.add(n.args[0].name)
            if (n.kind == "assign" and n.target.kind == "index"
                    and n.target.obj.kind == "name"
                    and elem_cat(n.val) not in NUMS + (NONE,)):
                out.add(n.target.obj.name)
            for v in vars(n).values():
                if hasattr(v, "kind"):
                    walk(v)
                elif isinstance(v, (list, tuple)):
                    for c in v:
                        if hasattr(c, "kind"):
                            walk(c)
                        elif isinstance(c, (list, tuple)):
                            for cc in c:
                                if hasattr(cc, "kind"):
                                    walk(cc)
                        elif isinstance(c, dict):
                            for cc in c.values():
                                if hasattr(cc, "kind"):
                                    walk(cc)
        for st in stmts:
            walk(st)
        return out

    def block_top(self, stmts, env, param_names=()):
        """Function-level env walk. A name whose representation widens
        (LIST -> ALIST) anywhere in the body must carry the widened type
        for the WHOLE function: a loop back-edge re-executes earlier
        statements with the widened value already in the slot (found by
        Stage 4 slice 1: acc = acc + [c] inside a loop read the slot
        back as a numlist). So: walk once, and if any name widened,
        walk again from the final env so every statement sees the
        final types. push()/index writes of non-numbers widen the
        target's whole alias group (push slice, 2026-12-13); params
        are never widened here -- a param that may widen is boxed
        (ANY) at signature level instead, because callers pass the
        numeric header directly and a widened slot would misread it."""
        groups = self._alias_groups(stmts)
        prev_alias, prev_params = self._alias_cur, self._cur_param_names
        self._alias_cur, self._cur_param_names = groups, tuple(param_names)
        try:
            return self._block_top_walks(stmts, env, groups, param_names)
        finally:
            self._alias_cur, self._cur_param_names = prev_alias, prev_params

    def _block_top_walks(self, stmts, env, groups, param_names):
        env_cur = env
        for i in range(4):
            env1 = self.block(stmts, env_cur)
            widened = dict(env1)
            for name in self._hetero_targets(stmts, env1):
                for member in groups.get(name, {name}):
                    if member not in param_names and widened.get(member) == LIST:
                        widened[member] = ALIST
            if widened != env1:
                env_cur = widened
                continue
            if i == 0 and env1 != env:
                env_cur = env1
                continue
            return env1
        return env1

    def assign_type(self, st, env):
        """Enforce §7 locking; returns (name, locked_type)."""
        name = st.target.name
        if name not in env and name in self.mod_vars.get(self.cur_unit, ()):
            self.cat(st.val, env)
            return name, ANY
        if self.in_make and name not in env and name in self.prereg.get(self.cur_unit, ()):
            # Write-through: the seed's captured env — assigning a
            # main-level name inside a make writes the global, it does
            # not create a local (probed: count += 1 in a make moves
            # the global). Not added to env: no local exists.
            vt0 = self.cat(st.val, env)
            if st.op == "=":
                return name, ANY
            return name, ANY
        vt = self.cat(st.val, env)
        if st.op != "=":
            cur = env.get(name)
            if cur is None:
                raise CompileError(st.line, "E201", f"'{name}' isn't made yet. Make it before you use it.")
            vt = cur
        label = getattr(st, "vtype", None)
        if label:
            want = {"num": None, "text": TEXT, "bool": BOOL, "list": LIST}.get(label, ANY)
            if want is not None and vt not in (want, NONE) and not (want is None):
                pass
            if label == "num" and vt not in NUMS + (NONE, ANY):
                raise CompileError(st.line, "E302", f"'{name}' needs to be a num, but it is {art(vt)}")
            if label in ("text", "bool", "list") and vt not in (want, NONE, ANY):
                raise CompileError(st.line, "E302", f"'{name}' needs to be a {label}, but it is {art(vt)}")
            env[name] = FLOAT if label == "num" else (want if want else vt)
            return name, env[name]
        cur = env.get(name)
        if cur is None or cur == NONE:
            env[name] = vt                     # first assignment / provisional adopts
        elif vt == NONE or vt == ANY:
            pass                               # provisional value changes nothing
        elif cur == ANY:
            pass                               # once any, stays any
        elif cur in NUMS and vt in NUMS:
            env[name] = FLOAT if FLOAT in (cur, vt) else INT
        elif cur == LIST and vt == ALIST:
            env[name] = ALIST                  # nested/hetero value widens the representation
        elif cur == ALIST and vt == LIST:
            pass                               # numlist value into a widened slot: converts up
        elif cur != vt:
            raise CompileError(st.line, "E302",
                               f"'{name}' is {art(cur)} — it can't become {art(vt)} "
                               f"(type locked at compile time, SPEC.md §7)")
        return name, env[name]

    def stmt(self, st, env):
        k = st.kind
        if k in ("make", "kind"):
            return                              # signatures already collected
        # Widen before categorizing this statement: a hetero push
        # must widen its target (and alias group) now, or a later
        # loop over the list categorizes elements as numbers.
        for name in self._hetero_targets([st], env):
            for member in self._alias_cur.get(name, {name}):
                if member not in self._cur_param_names and env.get(member) == LIST:
                    env[member] = ALIST
        if k == "attempt":
            benv = self.block(st.body, env)
            for n, t in benv.items():
                env[n] = self.join_type(env.get(n), t)
            if st.handler:
                henv = dict(env)
                if st.err_name:
                    henv[st.err_name] = TEXT
                henv = self.block(st.handler, henv)
                for n in list(env):
                    if n in henv:
                        env[n] = self.join_type(env[n], henv[n])
            return
        if k == "use":
            env[st.mod] = DICT
            return
        if k == "show":
            for e in st.exprs:
                self.cat(e, env)
        elif k == "expr_stmt":
            self.cat(st.val, env)
        elif k == "assign":
            if st.target.kind == "index":
                oc = self.cat(st.target.obj, env)
                if oc not in (LIST, ALIST, DICT, ANY):
                    unsupported(st, "index assignment on that kind of value")
                self.cat(st.target.idx, env)
                vc = self.cat(st.val, env)
                if (oc == LIST and vc not in NUMS + (NONE,)
                        and st.target.obj.kind == "name"
                        and st.target.obj.name not in self._cur_param_names):
                    env[st.target.obj.name] = ALIST   # representation selection: hetero write widens
            elif st.target.kind == "attr":
                if self.cat(st.target.obj, env) not in (DICT, ANY, OBJ):
                    unsupported(st, "field assignment on that kind of value")
                self.cat(st.val, env)
            else:
                self.assign_type(st, env)
        elif k == "when":
            self.cat(st.cond, env)
            benv = self.block(st.body, env)
            oenv = self.block(st.other, env) if st.other is not None else dict(env)
            for name in set(benv) | set(oenv):
                bt, ot = benv.get(name), oenv.get(name)
                if bt is None or ot is None:
                    env[name] = bt or ot
                elif bt == ot:
                    env[name] = bt
                elif bt in NUMS and ot in NUMS:
                    env[name] = FLOAT if FLOAT in (bt, ot) else INT
                elif NONE in (bt, ot):
                    env[name] = ot if bt == NONE else bt
                elif {bt, ot} == {LIST, ALIST}:
                    env[name] = ALIST
                else:
                    env[name] = ANY                  # branch disagreement widens (SPEC §7)
        elif k == "loop_times":
            if self.cat(st.count, env) not in NUMS + (ANY,):
                raise CompileError(st.line, "E204", "loop count must be a number")
            for n, t in self.block(st.body, env).items():
                env[n] = self.join_type(env.get(n), t)
        elif k == "repeat_when":
            self.cat(st.cond, env)
            for n, t in self.block(st.body, env).items():
                env[n] = self.join_type(env.get(n), t)
        elif k == "loop_in":
            it = self.cat(st.it, env)
            if it in (INT, FLOAT, BOOL, NONE):
                raise CompileError(st.line, "E204",
                                   "can't loop over that kind of value — loop works on a list, text, or dictionary")
            if it == LIST:
                child = dict(env); child[st.var] = FLOAT
                benv = self.block(st.body, child)
            elif it in (DICT, ALIST, ANY):
                child = dict(env); child[st.var] = ANY
                benv = self.block(st.body, child)
            elif it == TEXT:
                child = dict(env); child[st.var] = TEXT
                benv = self.block(st.body, child)
            else:
                benv = None
            if benv is not None:
                # Body assignments merge back (as loop_times/repeat_when
                # already did): a name widened in the body — e.g. a numlist
                # becoming an alist — must be seen widened after the loop,
                # or the slot's static type disagrees with the value the
                # back-edge leaves in it. The loop variable itself is
                # per-iteration and does not merge.
                for n, t in benv.items():
                    if n != st.var:
                        env[n] = self.join_type(env.get(n), t)
            elif it == ANY:
                pass
            else:
                raise CompileError(st.line, "E204", f"a {it} can't be looped over")
        elif k == "give":
            if st.val is not None:
                self.cat(st.val, env)
        elif k in ("stop", "skip"):
            pass
        else:
            unsupported(st, f"statements of kind '{k}'")


# ----------------------------------------------------------------- codegen
I64 = ir.IntType(64)
I32 = ir.IntType(32)
I1 = ir.IntType(1)
F64 = ir.DoubleType()
PTR = ir.PointerType()
LLT = {INT: I64, FLOAT: F64, BOOL: I1, TEXT: PTR, LIST: PTR, NONE: I64, ANY: PTR, DICT: PTR, ALIST: PTR, OBJ: PTR}

RUNTIME = {
    "sagion_str_new": ir.FunctionType(PTR, [ir.PointerType(ir.IntType(8)), I64]),
    "sagion_str_concat": ir.FunctionType(PTR, [PTR, PTR]),
    "sagion_str_eq": ir.FunctionType(I64, [PTR, PTR]),
    "sagion_str_cmp": ir.FunctionType(I64, [PTR, PTR]),
    "sagion_str_len": ir.FunctionType(I64, [PTR]),
    "sagion_str_at": ir.FunctionType(PTR, [PTR, I64, I64]),
    "sagion_str_incref": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_str_decref": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_str_from_int": ir.FunctionType(PTR, [I64]),
    "sagion_str_from_float": ir.FunctionType(PTR, [F64]),
    "sagion_str_from_bool": ir.FunctionType(PTR, [I64]),
    "sagion_str_from_list": ir.FunctionType(PTR, [PTR]),
    "sagion_str_to_num": ir.FunctionType(F64, [PTR]),
    "sagion_str_upper": ir.FunctionType(PTR, [PTR]),
    "sagion_str_lower": ir.FunctionType(PTR, [PTR]),
    "sagion_list_new": ir.FunctionType(PTR, []),
    "sagion_list_push": ir.FunctionType(PTR, [PTR, F64]),
    "sagion_list_append": ir.FunctionType(ir.VoidType(), [PTR, F64]),
    "sagion_any_push": ir.FunctionType(ir.VoidType(), [PTR, PTR, I64]),
    "sagion_list_push_any": ir.FunctionType(ir.VoidType(), [PTR, PTR, I64]),
    "sagion_list_get": ir.FunctionType(F64, [PTR, I64, I64]),
    "sagion_list_set": ir.FunctionType(ir.VoidType(), [PTR, I64, F64, I64]),
    "sagion_list_len": ir.FunctionType(I64, [PTR]),
    "sagion_list_sum": ir.FunctionType(F64, [PTR]),
    "sagion_list_incref": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_list_decref": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_print_int": ir.FunctionType(ir.VoidType(), [I64]),
    "sagion_print_float": ir.FunctionType(ir.VoidType(), [F64]),
    "sagion_print_bool": ir.FunctionType(ir.VoidType(), [I64]),
    "sagion_print_text": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_print_none": ir.FunctionType(ir.VoidType(), []),
    "sagion_print_list": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_print_space": ir.FunctionType(ir.VoidType(), []),
    "sagion_print_nl": ir.FunctionType(ir.VoidType(), []),
    "sagion_err_div0": ir.FunctionType(ir.VoidType(), [I64]),
    "sagion_err_index": ir.FunctionType(ir.VoidType(), [I64]),
    "fmod": ir.FunctionType(F64, [F64, F64]),
    "sqrt": ir.FunctionType(F64, [F64]),
    "floor": ir.FunctionType(F64, [F64]),
    "ceil": ir.FunctionType(F64, [F64]),
    "rint": ir.FunctionType(F64, [F64]),
    "fabs": ir.FunctionType(F64, [F64]),
    "sagion_val_none": ir.FunctionType(PTR, []),
    "sagion_val_int": ir.FunctionType(PTR, [I64]),
    "sagion_val_float": ir.FunctionType(PTR, [F64]),
    "sagion_val_bool": ir.FunctionType(PTR, [I64]),
    "sagion_val_text": ir.FunctionType(PTR, [PTR]),
    "sagion_val_list": ir.FunctionType(PTR, [PTR]),
    "sagion_val_alist": ir.FunctionType(PTR, [PTR]),
    "sagion_val_dict": ir.FunctionType(PTR, [PTR]),
    "sagion_val_incref": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_val_decref": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_alist_new": ir.FunctionType(PTR, []),
    "sagion_alist_push": ir.FunctionType(ir.VoidType(), [PTR, PTR]),
    "sagion_alist_get": ir.FunctionType(PTR, [PTR, I64, I64]),
    "sagion_alist_set": ir.FunctionType(ir.VoidType(), [PTR, I64, PTR, I64]),
    "sagion_alist_len": ir.FunctionType(I64, [PTR]),
    "sagion_alist_incref": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_alist_decref": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_dict_new": ir.FunctionType(PTR, []),
    "sagion_dict_set": ir.FunctionType(ir.VoidType(), [PTR, PTR, PTR]),
    "sagion_dict_get": ir.FunctionType(PTR, [PTR, PTR, I64]),
    "sagion_dict_len": ir.FunctionType(I64, [PTR]),
    "sagion_dict_has": ir.FunctionType(I64, [PTR, PTR]),
    "sagion_any_contains": ir.FunctionType(I64, [PTR, PTR, I64]),
    "sagion_dict_keys": ir.FunctionType(PTR, [PTR]),
    "sagion_dict_incref": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_dict_decref": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_any_add": ir.FunctionType(PTR, [PTR, PTR, I64]),
    "sagion_any_sub": ir.FunctionType(PTR, [PTR, PTR, I64]),
    "sagion_any_mul": ir.FunctionType(PTR, [PTR, PTR, I64]),
    "sagion_any_div": ir.FunctionType(PTR, [PTR, PTR, I64]),
    "sagion_any_mod": ir.FunctionType(PTR, [PTR, PTR, I64]),
    "sagion_any_cmp": ir.FunctionType(I64, [PTR, PTR, I64, I64]),
    "sagion_any_truthy": ir.FunctionType(I64, [PTR]),
    "sagion_any_print": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_any_len": ir.FunctionType(I64, [PTR, I64]),
    "sagion_any_abs": ir.FunctionType(PTR, [PTR, I64]),
    "sagion_val_render": ir.FunctionType(PTR, [PTR]),
    "sagion_unbox_int": ir.FunctionType(I64, [PTR, I64]),
    "sagion_unbox_float": ir.FunctionType(F64, [PTR, I64]),
    "sagion_unbox_text": ir.FunctionType(PTR, [PTR, I64]),
    "sagion_unbox_bool": ir.FunctionType(I64, [PTR]),
    "sagion_unbox_alist": ir.FunctionType(PTR, [PTR, I64]),
    "sagion_unbox_dict": ir.FunctionType(PTR, [PTR, I64]),
    "sagion_key_from_val": ir.FunctionType(PTR, [PTR, I64]),
    "sagion_str_contains": ir.FunctionType(I64, [PTR, PTR]),
    "sagion_str_starts": ir.FunctionType(I64, [PTR, PTR]),
    "sagion_str_trim": ir.FunctionType(PTR, [PTR]),
    "sagion_kind_of": ir.FunctionType(PTR, [PTR]),
    "sagion_code": ir.FunctionType(I64, [PTR, I64]),
    "sagion_char": ir.FunctionType(PTR, [I64, I64]),
    "sagion_fail": ir.FunctionType(PTR, [PTR, I64]),
    "sagion_str_replace": ir.FunctionType(PTR, [PTR, PTR, PTR]),
    "sagion_str_split": ir.FunctionType(PTR, [PTR, PTR]),
    "sagion_str_split_ws": ir.FunctionType(PTR, [PTR]),
    "sagion_str_lines": ir.FunctionType(PTR, [PTR]),
    "sagion_alist_join": ir.FunctionType(PTR, [PTR, PTR, I64]),
    "sagion_err_msg": ir.FunctionType(ir.VoidType(), [I64, ir.PointerType(ir.IntType(8)), ir.PointerType(ir.IntType(8))]),
    "sagion_try_enter": ir.FunctionType(PTR, []),
    "sagion_try_leave": ir.FunctionType(ir.VoidType(), []),
    "sagion_try_depth_now": ir.FunctionType(I64, []),
    "sagion_try_set_depth": ir.FunctionType(ir.VoidType(), [I64]),
    "sagion_err_text": ir.FunctionType(PTR, []),
    "sagion_err_value": ir.FunctionType(PTR, []),
    "sagion_obj_new": ir.FunctionType(PTR, [I64, I64]),
    "sagion_kind_define": ir.FunctionType(ir.VoidType(), [I64]),
    "sagion_frame_push": ir.FunctionType(ir.VoidType(), []),
    "sagion_ask": ir.FunctionType(PTR, [PTR, I64]),
    "sagion_file_read": ir.FunctionType(PTR, [PTR, I64]),
    "sagion_file_write": ir.FunctionType(ir.VoidType(), [PTR, PTR, I64]),
    "sagion_web_fetch": ir.FunctionType(PTR, [PTR, I64]),
    "sagion_fetch_removed": ir.FunctionType(PTR, [I64]),
    "sagion_sys_init": ir.FunctionType(ir.VoidType(), [I64, PTR]),
    "sagion_sys_args": ir.FunctionType(PTR, []),
    "sagion_sys_error": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_sys_exit": ir.FunctionType(ir.VoidType(), [I64]),
    "sagion_sys_exit_any": ir.FunctionType(ir.VoidType(), [PTR, I64]),
    "sagion_sys_exit_float": ir.FunctionType(ir.VoidType(), [F64, I64]),
    "sagion_sys_env": ir.FunctionType(PTR, [PTR]),
    "sagion_frame_pop": ir.FunctionType(ir.VoidType(), []),
    "sagion_frame_track": ir.FunctionType(ir.VoidType(), [PTR, PTR]),
    "sagion_obj_inc": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_obj_dec": ir.FunctionType(ir.VoidType(), [PTR]),
    "sagion_obj_field": ir.FunctionType(PTR, [PTR, PTR, I64]),
    "sagion_obj_set_field": ir.FunctionType(ir.VoidType(), [PTR, PTR, PTR]),
    "sagion_method_call": ir.FunctionType(PTR, [PTR, PTR, PTR, I64, I64]),
    "sagion_kind_register": ir.FunctionType(ir.VoidType(), [I64, PTR]),
    "sagion_method_register": ir.FunctionType(ir.VoidType(), [I64, PTR, PTR]),
    "sagion_val_obj": ir.FunctionType(PTR, [PTR]),
    "sagion_unbox_obj": ir.FunctionType(PTR, [PTR, I64]),
    "sagion_arity": ir.FunctionType(ir.VoidType(), [I64, PTR, I64, I64]),
    "sagion_mod_enter": ir.FunctionType(ir.VoidType(), [PTR, I64]),
    "sagion_mod_leave": ir.FunctionType(ir.VoidType(), []),
    "sagion_mod_missing": ir.FunctionType(PTR, [PTR, I64]),
    "sagion_dict_get_text": ir.FunctionType(PTR, [PTR, PTR, I64]),
    "sagion_dict_set_text": ir.FunctionType(ir.VoidType(), [PTR, PTR, PTR]),
    "setjmp": ir.FunctionType(ir.IntType(32), [PTR]),
    "sagion_any_index": ir.FunctionType(PTR, [PTR, PTR, I64]),
    "sagion_any_index_set": ir.FunctionType(ir.VoidType(), [PTR, PTR, PTR, I64]),
    "sagion_alist_sum": ir.FunctionType(F64, [PTR, I64]),
    "sagion_list_concat": ir.FunctionType(PTR, [PTR, PTR]),
    "sagion_str_repeat": ir.FunctionType(PTR, [PTR, I64]),
    "sagion_list_repeat": ir.FunctionType(PTR, [PTR, I64]),
    "sagion_list_contains": ir.FunctionType(I64, [PTR, F64]),
    "sagion_alist_contains": ir.FunctionType(I64, [PTR, PTR]),
    "sagion_list_range": ir.FunctionType(PTR, [I64]),
    "sagion_list_to_alist": ir.FunctionType(PTR, [PTR]),
    "sagion_any_iterable": ir.FunctionType(PTR, [PTR, I64]),
    "sagion_sqrt_checked": ir.FunctionType(F64, [F64, I64]),
    "sagion_num_from_val": ir.FunctionType(PTR, [PTR, I64]),
}


class Gen:
    def __init__(self, infer, prog, units=None):
        self.inf = infer
        self.units = units or {}
        self.cur_unit = None
        self.cur_mod_vars = ()
        self.cur_ns_alloca = None
        self.mod = ir.Module(name="sagion_module")
        self.rt = {n: ir.Function(self.mod, t, name=n) for n, t in RUNTIME.items()}
        self.funcs = {}
        for name, sig in infer.funcs.items():
            fty = ir.FunctionType(LLT[sig["ret"]],
                                  [LLT[t] for _, t in sig["params"]])
            self.funcs[name] = ir.Function(self.mod, fty, name="sagion_fn_" + name)
        self.loop_stack = []
        self.cur_ret = NONE
        self.method_mode = False
        self.cur_entry = None
        self.in_frame = False
        self.track_list = []
        self.entry_name = "main"
        self.has_attempt = False
        self._cstrs = {}
        self.mod_globals = {}
        self.main_globals = {}
        self.main_final = {}
        self.kind_ids = {key: i + 1 for i, key in enumerate(infer.kinds)}
        self.method_funcs = {}
        mty = ir.FunctionType(PTR, [PTR, PTR, I64, I64])
        for (unit, kname, occ, mname) in infer.methods:
            self.method_funcs[(unit, kname, occ, mname)] = ir.Function(
                self.mod, mty, name=f"sagion_m.{unit or ''}.{kname}.{occ}.{mname}")
        self.modfuncs = {}
        for mod, fns in infer.mod_funcs.items():
            for fname, sig in fns.items():
                fty = ir.FunctionType(LLT[sig["ret"]], [PTR] + [LLT[t] for _, t in sig["params"]])
                self.modfuncs[(mod, fname)] = ir.Function(self.mod, fty, name=f"sagion_mf.{mod}.{fname}")
        ity = ir.FunctionType(PTR, [I64])
        self.mod_inits = {mod: ir.Function(self.mod, ity, name=f"sagion_init_{mod}") for mod in infer.units}

    # ---------- helpers
    def cstr(self, b, text):
        g = self._cstrs.get(text)
        if g is None:
            data = text.encode("utf-8") + b"\x00"
            arr = ir.Constant(ir.ArrayType(ir.IntType(8), len(data)), bytearray(data))
            g = ir.GlobalVariable(self.mod, arr.type, name=f".cstr{len(self._cstrs)}")
            g.global_constant = True
            g.initializer = arr
            g.linkage = "private"
            self._cstrs[text] = g
        return b.gep(g, [ir.Constant(I32, 0), ir.Constant(I32, 0)])

    def str_lit(self, b, s):
        data = s.encode("utf-8")
        arr = ir.Constant(ir.ArrayType(ir.IntType(8), len(data) + 1),
                          bytearray(data + b"\x00"))
        g = ir.GlobalVariable(self.mod, arr.type, name=f".str{len(self.mod.globals)}")
        g.global_constant = True
        g.initializer = arr
        g.linkage = "private"
        ptr = b.gep(g, [ir.Constant(I32, 0), ir.Constant(I32, 0)])
        return b.call(self.rt["sagion_str_new"], [ptr, ir.Constant(I64, len(data))])

    def zero(self, b, t):
        if t == INT or t == NONE:
            return ir.Constant(I64, 0)
        if t == FLOAT:
            return ir.Constant(F64, 0.0)
        if t == BOOL:
            return ir.Constant(I1, 0)
        if t == TEXT:
            return self.str_lit(b, "")
        if t == LIST:
            return b.call(self.rt["sagion_list_new"], [])
        if t == ANY:
            return b.call(self.rt["sagion_val_none"], [])
        if t == DICT:
            return b.call(self.rt["sagion_dict_new"], [])
        if t == ALIST:
            return b.call(self.rt["sagion_alist_new"], [])
        return ir.Constant(PTR, None)

    RC_INC = {TEXT: "sagion_str_incref", LIST: "sagion_list_incref", ALIST: "sagion_alist_incref", OBJ: "sagion_obj_inc",
              DICT: "sagion_dict_incref", ANY: "sagion_val_incref"}
    RC_DEC = {TEXT: "sagion_str_decref", LIST: "sagion_list_decref", ALIST: "sagion_alist_decref", OBJ: "sagion_obj_dec",
              DICT: "sagion_dict_decref", ANY: "sagion_val_decref"}

    def box(self, b, v, t):
        if t == ANY:
            b.call(self.rt["sagion_val_incref"], [v])
            return v
        if t == INT:
            return b.call(self.rt["sagion_val_int"], [v])
        if t == FLOAT:
            return b.call(self.rt["sagion_val_float"], [v])
        if t == BOOL:
            return b.call(self.rt["sagion_val_bool"], [b.zext(v, I64)])
        if t == TEXT:
            b.call(self.rt["sagion_str_incref"], [v])
            return b.call(self.rt["sagion_val_text"], [v])
        if t == LIST:
            b.call(self.rt["sagion_list_incref"], [v])
            return b.call(self.rt["sagion_val_list"], [v])
        if t == ALIST:
            b.call(self.rt["sagion_alist_incref"], [v])
            return b.call(self.rt["sagion_val_alist"], [v])
        if t == DICT:
            b.call(self.rt["sagion_dict_incref"], [v])
            return b.call(self.rt["sagion_val_dict"], [v])
        if t == OBJ:
            b.call(self.rt["sagion_obj_inc"], [v])
            return b.call(self.rt["sagion_val_obj"], [v])
        return b.call(self.rt["sagion_val_none"], [])

    def convert(self, b, v, frm, to, line=0):
        if frm == to:
            return v
        if to == ANY:
            return self.box(b, v, frm)
        if frm == ANY:
            ln = ir.Constant(I64, line)
            if to == INT:
                return b.call(self.rt["sagion_unbox_int"], [v, ln])
            if to == FLOAT:
                return b.call(self.rt["sagion_unbox_float"], [v, ln])
            if to == TEXT:
                return b.call(self.rt["sagion_unbox_text"], [v, ln])
            if to == BOOL:
                return b.icmp_unsigned("!=", b.call(self.rt["sagion_unbox_bool"], [v]), ir.Constant(I64, 0))
            if to == ALIST:
                return b.call(self.rt["sagion_unbox_alist"], [v, ln])
            if to == DICT:
                return b.call(self.rt["sagion_unbox_dict"], [v, ln])
            if to == OBJ:
                return b.call(self.rt["sagion_unbox_obj"], [v, ln])
            if to == LIST:
                al = b.call(self.rt["sagion_unbox_alist"], [v, ln])
                return al  # numlist-from-any not supported; alist pointer used where a list is read
            return v
        if frm == LIST and to == ALIST:
            return b.call(self.rt["sagion_list_to_alist"], [v])
        if frm == NONE:
            return self.zero(b, to)
        if frm == INT and to == FLOAT:
            return b.sitofp(v, F64)
        if frm == FLOAT and to == INT:
            return b.fptosi(v, I64)
        if frm == BOOL and to == INT:
            return b.zext(v, I64)
        if frm == BOOL and to == FLOAT:
            return b.sitofp(b.zext(v, I64), F64)
        if to == TEXT:
            return self.to_text(b, v, frm)
        return v

    def to_text(self, b, v, t):
        if t == TEXT:
            return v
        if t == INT:
            return b.call(self.rt["sagion_str_from_int"], [v])
        if t == FLOAT:
            return b.call(self.rt["sagion_str_from_float"], [v])
        if t == BOOL:
            return b.call(self.rt["sagion_str_from_bool"], [b.zext(v, I64)])
        if t == LIST:
            return b.call(self.rt["sagion_str_from_list"], [v])
        if t == ANY:
            return b.call(self.rt["sagion_val_render"], [v])
        if t in (DICT, ALIST, OBJ):
            bv = self.box(b, v, t)
            r = b.call(self.rt["sagion_val_render"], [bv])
            b.call(self.rt["sagion_val_decref"], [bv])
            return r
        return self.str_lit(b, "none")

    def truthy(self, b, v, t):
        if t == BOOL:
            return v
        if t == INT:
            return b.icmp_signed("!=", v, ir.Constant(I64, 0))
        if t == FLOAT:
            return b.fcmp_ordered("!=", v, ir.Constant(F64, 0.0))
        if t == TEXT:
            return b.icmp_signed(">", b.call(self.rt["sagion_str_len"], [v]), ir.Constant(I64, 0))
        if t == LIST:
            return b.icmp_signed(">", b.call(self.rt["sagion_list_len"], [v]), ir.Constant(I64, 0))
        if t == ANY:
            return b.icmp_signed("!=", b.call(self.rt["sagion_any_truthy"], [v]), ir.Constant(I64, 0))
        if t == DICT:
            return b.icmp_signed(">", b.call(self.rt["sagion_dict_len"], [v]), ir.Constant(I64, 0))
        if t == ALIST:
            return b.icmp_signed(">", b.call(self.rt["sagion_alist_len"], [v]), ir.Constant(I64, 0))
        return ir.Constant(I1, 0)

    def ensure_alloca(self, b, name, t):
        if name not in self.allocas:
            # Hoist the alloca (and its zero-init) to the function entry:
            # a slot created inside a branch must still dominate the exit
            # block's release loads (found by Stage 4 slice 1: loop vars
            # first touched inside when branches failed LLVM verify).
            # Same builder, position saved/restored — a second IRBuilder
            # positioned at the same block scrambles insertion order.
            saved = b.block
            b.position_at_start(self.cur_entry)
            self.allocas[name] = b.alloca(LLT[t], name=name)
            b.store(self.zero(b, t), self.allocas[name])
            b.position_at_end(saved)
            if t in self.RC_INC:
                self.release_list.append((self.allocas[name], t))
                if self.in_frame:
                    self.track_list.append((self.allocas[name], t))
                    b.call(self.rt["sagion_frame_track"],
                           [self.allocas[name], b.bitcast(self.rt[self.RC_DEC[t]], PTR)])
        return self.allocas[name]

    def entry_alloca(self, b, typ, name):
        # Every alloca must live in the function entry block. An alloca
        # emitted inside a loop body is executed on every iteration and
        # grows the native stack until it overflows (found 2026-12-12:
        # bubble sort segfaulted at 1,500 elements). Hoisting to entry
        # makes the slot reusable across iterations.
        saved = b.block
        b.position_at_start(self.cur_entry)
        slot = b.alloca(typ, name=name)
        b.position_at_end(saved)
        return slot

    def body_has_attempt(self, stmts):
        for st in stmts:
            if st.kind == "attempt":
                return True
            for attr in ("body", "other", "handler"):
                sub = getattr(st, attr, None)
                if isinstance(sub, list) and sub and hasattr(sub[0], "kind"):
                    if self.body_has_attempt(sub):
                        return True
        return False

    def frame_begin(self, b):
        # Frames with no reference-counted locals have nothing to unwind;
        # skipping their registration keeps hot call paths (fib) free of
        # registry overhead.
        self.frame_pushed = bool(self.track_list)
        if not self.frame_pushed:
            return
        b.call(self.rt["sagion_frame_push"], [])
        for slot, t in self.track_list:
            b.call(self.rt["sagion_frame_track"],
                   [slot, b.bitcast(self.rt[self.RC_DEC[t]], PTR)])

    def release(self, b, v, t):
        if t in self.RC_DEC:
            b.call(self.rt[self.RC_DEC[t]], [v])

    # ---------- expressions: returns (value, type)
    def expr(self, b, e, env):
        k = e.kind
        if k == "num":
            if isinstance(e.val, float):
                return ir.Constant(F64, e.val), FLOAT
            return ir.Constant(I64, e.val), INT
        if k == "bool":
            return ir.Constant(I1, 1 if e.val else 0), BOOL
        if k == "none":
            return ir.Constant(I64, 0), NONE
        if k == "str":
            return self.string_value(b, e, env), TEXT
        if k == "ask":
            return b.call(self.rt["sagion_ask"], [self.cstr(b, e.prompt),
                                                ir.Constant(I64, e.line)]), TEXT
        if k == "fetch":
            # Legacy form (SPEC SS3): recognised only to raise E403 when
            # evaluated, exactly like the seed; it never fetches.
            return b.call(self.rt["sagion_fetch_removed"],
                          [ir.Constant(I64, e.line)]), ANY
        if k == "name":
            if e.name not in self.allocas and e.name in self.cur_mod_vars:
                if self.cur_ns_alloca is None:
                    unsupported(e, "module-level names inside kind methods")
                ns = b.load(self.cur_ns_alloca)
                return b.call(self.rt["sagion_dict_get_text"], [ns, self.cstr(b, e.name),
                                                             ir.Constant(I64, e.line)]), ANY
            if e.name not in self.allocas and e.name in self.main_globals:
                g, t = self.main_globals[e.name]
                v = b.load(g, typ=LLT[t])
                if t in self.RC_INC:
                    b.call(self.rt[self.RC_INC[t]], [v])
                return v, t
            slot = self.allocas[e.name]
            v = b.load(slot)
            t = env[e.name]
            if t in self.RC_INC:
                b.call(self.rt[self.RC_INC[t]], [v])
            return v, t
        if k == "list":
            lt = self.inf.cat(e, env)
            if lt == LIST:
                lst = b.call(self.rt["sagion_list_new"], [])
                for it in e.items:
                    v, t = self.expr(b, it, env)
                    lst = b.call(self.rt["sagion_list_push"], [lst, self.convert(b, v, t, FLOAT)])
                    self.release(b, v, t)
                return lst, LIST
            al = b.call(self.rt["sagion_alist_new"], [])
            for it in e.items:
                v, t = self.expr(b, it, env)
                b.call(self.rt["sagion_alist_push"], [al, self.convert(b, v, t, ANY, e.line)])
                if t in (LIST, ALIST, DICT, OBJ):
                    self.release(b, v, t)
            return al, ALIST
        if k == "dict":
            d = b.call(self.rt["sagion_dict_new"], [])
            for kk, vv in e.pairs:
                kv, kt = self.expr(b, kk, env)
                key = b.call(self.rt["sagion_key_from_val"],
                             [self.convert(b, kv, kt, ANY, e.line), ir.Constant(I64, e.line)])
                v2, t2 = self.expr(b, vv, env)
                b.call(self.rt["sagion_dict_set"], [d, key, self.convert(b, v2, t2, ANY, e.line)])
                if kt in (LIST, ALIST, DICT, OBJ):
                    self.release(b, kv, kt)
                if t2 in (LIST, ALIST, DICT, OBJ):
                    self.release(b, v2, t2)
            return d, DICT
        if k == "index":
            ov, ot = self.expr(b, e.obj, env)
            if ot == DICT:
                kv, kt = self.expr(b, e.idx, env)
                key = b.call(self.rt["sagion_key_from_val"],
                             [self.convert(b, kv, kt, ANY, e.line), ir.Constant(I64, e.line)])
                r = b.call(self.rt["sagion_dict_get"], [ov, key, ir.Constant(I64, e.line)])
                self.release(b, ov, ot); self.release(b, kv, kt)
                b.call(self.rt["sagion_val_decref"], [key])
                return r, ANY
            if ot == ANY:
                iv, it = self.expr(b, e.idx, env)
                r = b.call(self.rt["sagion_any_index"],
                           [ov, self.convert(b, iv, it, ANY, e.line),
                            ir.Constant(I64, e.line)])
                self.release(b, ov, ot); self.release(b, iv, it)
                return r, ANY
            if ot == ALIST:
                iv, it = self.expr(b, e.idx, env)
                r = b.call(self.rt["sagion_alist_get"],
                           [ov, self.convert(b, iv, it, INT, e.line), ir.Constant(I64, e.line)])
                self.release(b, ov, ot); self.release(b, iv, it)
                return r, ANY
            iv, it = self.expr(b, e.idx, env)
            iv2 = self.convert(b, iv, it, INT)
            if ot == LIST:
                r = b.call(self.rt["sagion_list_get"], [ov, iv2, ir.Constant(I64, e.line)])
                self.release(b, ov, ot); self.release(b, iv, it)
                return r, FLOAT
            r = b.call(self.rt["sagion_str_at"], [ov, iv2, ir.Constant(I64, e.line)])
            self.release(b, ov, ot); self.release(b, iv, it)
            return r, TEXT
        if k == "attr":
            ov, ot = self.expr(b, e.obj, env)
            if ot == OBJ:
                r = b.call(self.rt["sagion_obj_field"], [ov, self.cstr(b, e.attr), ir.Constant(I64, e.line)])
                self.release(b, ov, ot)
                return r, ANY
            dv = ov if ot == DICT else b.call(self.rt["sagion_unbox_dict"], [ov, ir.Constant(I64, e.line)])
            key = b.call(self.rt["sagion_val_text"], [self.str_lit(b, e.attr)])
            r = b.call(self.rt["sagion_dict_get"], [dv, key, ir.Constant(I64, e.line)])
            self.release(b, ov, ot)
            b.call(self.rt["sagion_val_decref"], [key])
            return r, ANY
        if k == "un":
            v, t = self.expr(b, e.v, env)
            if e.op == "not":
                return b.xor(self.truthy(b, v, t), ir.Constant(I1, 1)), BOOL
            if t == INT:
                return b.neg(v), INT
            return b.fneg(v), FLOAT
        if k == "bin":
            return self.binop(b, e, env)
        if k == "call":
            return self.call(b, e, env)
        unsupported(e, f"expressions of kind '{k}'")

    def string_value(self, b, e, env):
        raw = e.val
        if "{" not in raw and "}}" not in raw:
            return self.str_lit(b, raw)
        parts, cur, i = [], "", 0
        while i < len(raw):
            if raw.startswith("{{", i):
                cur += "{"; i += 2
            elif raw.startswith("}}", i):
                cur += "}"; i += 2
            elif raw[i] == "{":
                # matching close, mirroring the seed scan (braces nest, quotes hide)
                depth, j, in_str = 0, i, False
                while j < len(raw):
                    c = raw[j]
                    if in_str:
                        if c == '"': in_str = False
                    elif c == '"': in_str = True
                    elif c == "{": depth += 1
                    elif c == "}":
                        depth -= 1
                        if depth == 0: break
                    j += 1
                if j >= len(raw):
                    cur += raw[i]; i += 1; continue
                if cur:
                    parts.append(("lit", cur)); cur = ""
                parts.append(("path", raw[i + 1:j].strip()))
                i = j + 1
            else:
                cur += raw[i]; i += 1
        if cur:
            parts.append(("lit", cur))
        values = []
        result = None
        for kind, piece in parts:
            if kind == "lit":
                v = self.str_lit(b, piece)
            else:
                v = self.path_value(b, piece, e, env)
            values.append(v)
            result = v if result is None else b.call(self.rt["sagion_str_concat"], [result, v])
        if len(values) > 1:
            for v in values:
                b.call(self.rt["sagion_str_decref"], [v])
        return result if result is not None else self.str_lit(b, "")

    def path_value(self, b, path, e, env):
        # {path}: a name, then .field / [index] steps — built as AST nodes
        # so the ordinary expression machinery (and its types) applies.
        i, n = 0, len(path)
        def read_name():
            nonlocal i
            j = i
            while j < n and (path[j].isalnum() or path[j] == "_"):
                j += 1
            name = path[i:j]
            i = j
            return name
        node = seed.N("name", e.line, name=read_name())
        while i < n:
            if path[i] == ".":
                i += 1
                node = seed.N("attr", e.line, obj=node, attr=read_name())
            elif path[i] == "[":
                j = path.index("]", i)
                inner = path[i + 1:j].strip()
                i = j + 1
                if inner.lstrip("-").isdigit():
                    idx = seed.N("num", e.line, val=int(inner))
                else:
                    idx = seed.N("name", e.line, name=inner)
                node = seed.N("index", e.line, obj=node, idx=idx)
            else:
                i += 1
        v, t = self.expr(b, node, env)
        r = self.to_text(b, v, t)
        if t != TEXT:
            self.release(b, v, t)
        return r

    def binop(self, b, e, env):
        op = e.op
        lt0 = self.inf.cat(e.l, env)
        rt0 = self.inf.cat(e.r, env)
        if op not in ("and", "or") and (lt0 == ANY or rt0 == ANY):
            lv, lt = self.expr(b, e.l, env)
            rv, rt = self.expr(b, e.r, env)
            ln = ir.Constant(I64, e.line)
            bv1 = self.convert(b, lv, lt, ANY, e.line)
            bv2 = self.convert(b, rv, rt, ANY, e.line)
            if op in ("==", "!=", "<", "<=", ">", ">="):
                code = {"==": 0, "!=": 1, "<": 2, "<=": 3, ">": 4, ">=": 5}[op]
                r = b.call(self.rt["sagion_any_cmp"],
                           [bv1, bv2, ir.Constant(I64, code), ln])
                if lt != ANY:
                    b.call(self.rt["sagion_val_decref"], [bv1])
                if rt != ANY:
                    b.call(self.rt["sagion_val_decref"], [bv2])
                self.release(b, lv, lt); self.release(b, rv, rt)
                return b.icmp_signed("!=", r, ir.Constant(I64, 0)), BOOL
            fn = {"+" : "sagion_any_add", "-": "sagion_any_sub", "*": "sagion_any_mul",
                  "/": "sagion_any_div", "%": "sagion_any_mod"}[op]
            r = b.call(self.rt[fn], [bv1, bv2, ln])
            if lt != ANY:
                b.call(self.rt["sagion_val_decref"], [bv1])
            if rt != ANY:
                b.call(self.rt["sagion_val_decref"], [bv2])
            self.release(b, lv, lt); self.release(b, rv, rt)
            return r, ANY
        if op in ("and", "or"):
            lv, lt = self.expr(b, e.l, env)
            lb = self.truthy(b, lv, lt)
            self.release(b, lv, lt)
            lhs_block = b.block
            fn = b.function
            rhs_bb = fn.append_basic_block("bool_rhs")
            end_bb = fn.append_basic_block("bool_end")
            if op == "and":
                b.cbranch(lb, rhs_bb, end_bb)
            else:
                b.cbranch(lb, end_bb, rhs_bb)
            b.position_at_end(rhs_bb)
            rv, rt = self.expr(b, e.r, env)
            rb = self.truthy(b, rv, rt)
            self.release(b, rv, rt)
            b.branch(end_bb)
            rhs_end = b.block
            b.position_at_end(end_bb)
            phi = b.phi(I1)
            phi.add_incoming(ir.Constant(I1, 1 if op == "or" else 0), lhs_block)
            phi.add_incoming(rb, rhs_end)
            return phi, BOOL
        lv, lt = self.expr(b, e.l, env)
        rv, rt = self.expr(b, e.r, env)
        if op == "+" and lt == LIST and rt == LIST:
            r = b.call(self.rt["sagion_list_concat"], [lv, rv])
            self.release(b, lv, lt); self.release(b, rv, rt)
            return r, LIST
        if op == "+" and (lt == ALIST or rt == ALIST):
            bv1 = self.convert(b, lv, lt, ANY, e.line)
            bv2 = self.convert(b, rv, rt, ANY, e.line)
            r = b.call(self.rt["sagion_any_add"],
                       [bv1, bv2, ir.Constant(I64, e.line)])
            u = b.call(self.rt["sagion_unbox_alist"], [r, ir.Constant(I64, e.line)])
            b.call(self.rt["sagion_val_decref"], [r])
            if lt != ANY:
                b.call(self.rt["sagion_val_decref"], [bv1])
            if rt != ANY:
                b.call(self.rt["sagion_val_decref"], [bv2])
            self.release(b, lv, lt); self.release(b, rv, rt)
            return u, ALIST
        if op == "+" and (lt == TEXT or rt == TEXT):
            r = b.call(self.rt["sagion_str_concat"],
                       [self.to_text(b, lv, lt), self.to_text(b, rv, rt)])
            self.release(b, lv, lt); self.release(b, rv, rt)
            return r, TEXT
        if op in ("==", "!=", "<", "<=", ">", ">="):
            r = self.compare(b, op, lv, lt, rv, rt, e)
            self.release(b, lv, lt); self.release(b, rv, rt)
            return r, BOOL
        if op == "*" and lt == TEXT and rt in NUMS:
            r = b.call(self.rt["sagion_str_repeat"], [lv, self.convert(b, rv, rt, INT, e.line)])
            self.release(b, lv, lt)
            return r, TEXT
        if op == "*" and rt == TEXT and lt in NUMS:
            r = b.call(self.rt["sagion_str_repeat"], [rv, self.convert(b, lv, lt, INT, e.line)])
            self.release(b, rv, rt)
            return r, TEXT
        if op == "*" and lt == LIST and rt in NUMS:
            r = b.call(self.rt["sagion_list_repeat"], [lv, self.convert(b, rv, rt, INT, e.line)])
            self.release(b, lv, lt)
            return r, LIST
        if op == "*" and rt == LIST and lt in NUMS:
            r = b.call(self.rt["sagion_list_repeat"], [rv, self.convert(b, lv, lt, INT, e.line)])
            self.release(b, rv, rt)
            return r, LIST
        # numeric arithmetic
        if lt == FLOAT or rt == FLOAT or op == "/":
            x = self.convert(b, lv, lt, FLOAT)
            y = self.convert(b, rv, rt, FLOAT)
            if op in ("/", "%"):
                self.zero_check_float(b, y, e.line)
            if op == "+":
                return b.fadd(x, y), FLOAT
            if op == "-":
                return b.fsub(x, y), FLOAT
            if op == "*":
                return b.fmul(x, y), FLOAT
            if op == "/":
                return b.fdiv(x, y), FLOAT
            if op == "%":
                r = b.call(self.rt["fmod"], [x, y])
                nz = b.fcmp_ordered("!=", r, ir.Constant(F64, 0.0))
                diff = b.fcmp_ordered("<", r, ir.Constant(F64, 0.0))
                yneg = b.fcmp_ordered("<", y, ir.Constant(F64, 0.0))
                adj = b.and_(nz, b.xor(diff, yneg))
                return b.select(adj, b.fadd(r, y), r), FLOAT
        x, y = lv, rv
        if op in ("/", "%"):
            self.zero_check_int(b, y, e.line)
        if op == "+":
            return b.add(x, y), INT
        if op == "-":
            return b.sub(x, y), INT
        if op == "*":
            return b.mul(x, y), INT
        if op == "%":
            r = b.srem(x, y)
            nz = b.icmp_signed("!=", r, ir.Constant(I64, 0))
            diff = b.icmp_signed("<", r, ir.Constant(I64, 0))
            yneg = b.icmp_signed("<", y, ir.Constant(I64, 0))
            adj = b.and_(nz, b.xor(diff, yneg))
            return b.select(adj, b.add(r, y), r), INT
        raise CompileError(e.line, "E305", f"can't use '{op}' on {lt} and {rt}")

    def zero_check_int(self, b, y, line):
        isz = b.icmp_signed("==", y, ir.Constant(I64, 0))
        fn = b.function
        err = fn.append_basic_block("div0")
        ok = fn.append_basic_block("divok")
        b.cbranch(isz, err, ok)
        b.position_at_end(err)
        b.call(self.rt["sagion_err_div0"], [ir.Constant(I64, line)])
        b.unreachable()
        b.position_at_end(ok)

    def zero_check_float(self, b, y, line):
        isz = b.fcmp_ordered("==", y, ir.Constant(F64, 0.0))
        fn = b.function
        err = fn.append_basic_block("div0f")
        ok = fn.append_basic_block("divokf")
        b.cbranch(isz, err, ok)
        b.position_at_end(err)
        b.call(self.rt["sagion_err_div0"], [ir.Constant(I64, line)])
        b.unreachable()
        b.position_at_end(ok)

    def compare(self, b, op, lv, lt, rv, rt, e):
        if lt == NONE or rt == NONE:
            if op not in ("==", "!="):
                raise CompileError(e.line, "E305",
                                   f"those values can't be combined with '{op}' \u2014 check the types on both sides")
            if lt == NONE and rt == NONE:
                return ir.Constant(I1, 1 if op == "==" else 0)
            ov, ot = (rv, rt) if lt == NONE else (lv, lt)
            if ot == ANY:
                ln = ir.Constant(I64, e.line)
                r = b.call(self.rt["sagion_any_cmp"],
                           [self.convert(b, lv, lt, ANY, e.line),
                            self.convert(b, rv, rt, ANY, e.line),
                            ir.Constant(I64, 0), ln])
                eq = b.icmp_signed("!=", r, ir.Constant(I64, 0))
                return b.xor(eq, ir.Constant(I1, 1)) if op == "!=" else eq
            if ot in (TEXT, LIST, ALIST, DICT, OBJ):
                return b.icmp_unsigned(op, ov, ir.Constant(PTR, None))
            return ir.Constant(I1, 0 if op == "==" else 1)
        if lt == TEXT and rt == TEXT:
            if op in ("==", "!="):
                eq = b.call(self.rt["sagion_str_eq"], [lv, rv])
                r = b.icmp_signed("==", eq, ir.Constant(I64, 1))
                return b.xor(r, ir.Constant(I1, 1)) if op == "!=" else r
            c = b.call(self.rt["sagion_str_cmp"], [lv, rv])
            return b.icmp_signed({"<": "<", "<=": "<=", ">": ">", ">=": ">="}[op],
                                 c, ir.Constant(I64, 0))
        if lt == BOOL and rt == BOOL:
            if op == "==":
                return b.icmp_unsigned("==", lv, rv)
            if op == "!=":
                return b.icmp_unsigned("!=", lv, rv)
            raise CompileError(e.line, "E305", f"can't use '{op}' on bool and bool")
        if lt in (LIST, ALIST, DICT) or rt in (LIST, ALIST, DICT):
            if op in ("==", "!="):
                ln = ir.Constant(I64, e.line)
                r = b.call(self.rt["sagion_any_cmp"],
                           [self.convert(b, lv, lt, ANY, e.line),
                            self.convert(b, rv, rt, ANY, e.line),
                            ir.Constant(I64, 0), ln])
                eq = b.icmp_signed("!=", r, ir.Constant(I64, 0))
                return b.xor(eq, ir.Constant(I1, 1)) if op == "!=" else eq
            unsupported(e, "ordering on lists or dictionaries")
        if lt == FLOAT or rt == FLOAT:
            x = self.convert(b, lv, lt, FLOAT)
            y = self.convert(b, rv, rt, FLOAT)
            fop = {"==": "==", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}[op]
            return b.fcmp_ordered(fop, x, y)
        return b.icmp_signed(op, lv, rv)

    def use_stmt(self, b, st, env):
        mod = self.inf.file_uses.get(self.cur_unit, {}).get(st.mod, st.mod)
        if mod in ("web", "file", "sys"):
            ns = b.call(self.rt["sagion_dict_new"], [])
            self.store_var(b, st.mod, ns, DICT, env, st.line)
            return
        if mod is None:
            b.call(self.rt["sagion_mod_missing"], [self.cstr(b, st.mod), ir.Constant(I64, st.line)])
            ns = b.call(self.rt["sagion_dict_new"], [])
        else:
            ns = b.call(self.mod_inits[mod], [ir.Constant(I64, st.line)])
        self.store_var(b, st.mod, ns, DICT, env, st.line)
        if self.cur_ret == "main" and mod is not None and mod not in ("web", "file", "sys"):
            # A top-level use also publishes the namespace in a global,
            # so makes (which capture it lexically in the seed) can call
            # the module's functions (found by Stage 4 slice 2).
            g = self.mod_globals.get(mod)
            if g is None:
                g = ir.GlobalVariable(self.mod, PTR, name="sagion_ns_" + mod)
                g.initializer = ir.Constant(PTR, None)
                self.mod_globals[mod] = g
            b.store(ns, g)

    def module_call(self, b, e, env, mod):
        sig = self.inf.mod_funcs[mod][e.fn.attr]
        if e.fn.obj.kind == "name" and e.fn.obj.name in self.allocas:
            nsv, nst = self.expr(b, e.fn.obj, env)
            ns = self.convert(b, nsv, nst, DICT, e.line)
            ns_owned = (nsv, nst)
        else:
            g = self.mod_globals.get(mod)
            if g is None:
                unsupported(e, "module calls inside a make without a top-level use")
            ns = b.load(g, typ=PTR)
            ns_owned = None
        args = [self.expr(b, a, env) for a in e.args]
        vals = [ns] + [self.convert(b, v, t, pt, e.line) for (v, t), (_, pt) in zip(args, sig["params"])]
        r = b.call(self.modfuncs[(mod, e.fn.attr)], vals)
        for v, t in args:
            self.release(b, v, t)
        if ns_owned is not None:
            self.release(b, ns_owned[0], ns_owned[1])
        return r, sig["ret"]

    def power_call(self, b, e, env, mod):
        nsv, nst = self.expr(b, e.fn.obj, env)
        args = [self.expr(b, a, env) for a in e.args]
        ln = ir.Constant(I64, e.line)
        if mod == "file" and e.fn.attr == "read":
            p = self.convert(b, args[0][0], args[0][1], TEXT, e.line)
            r = b.call(self.rt["sagion_file_read"], [p, ln])
            out = (r, TEXT)
        elif mod == "file" and e.fn.attr == "write":
            p = self.convert(b, args[0][0], args[0][1], TEXT, e.line)
            t = self.convert(b, args[1][0], args[1][1], TEXT, e.line)
            b.call(self.rt["sagion_file_write"], [p, t, ln])
            out = (ir.Constant(I64, 0), NONE)
        elif mod == "sys" and e.fn.attr == "args":
            out = (b.call(self.rt["sagion_sys_args"], []), ALIST)
        elif mod == "sys" and e.fn.attr == "env":
            nm = self.convert(b, args[0][0], args[0][1], TEXT, e.line)
            out = (b.call(self.rt["sagion_sys_env"], [nm]), ANY)
        elif mod == "sys" and e.fn.attr == "error":
            if args[0][1] == NONE:
                t = self.str_lit(b, "none")
            else:
                t = self.convert(b, args[0][0], args[0][1], TEXT, e.line)
            b.call(self.rt["sagion_sys_error"], [t])
            out = (ir.Constant(I64, 0), NONE)
        elif mod == "sys" and e.fn.attr == "exit":
            if args[0][1] == ANY:
                b.call(self.rt["sagion_sys_exit_any"], [args[0][0], ln])
            elif args[0][1] == FLOAT:
                b.call(self.rt["sagion_sys_exit_float"], [args[0][0], ln])
            elif args[0][1] in NUMS + (BOOL,):
                c = self.convert(b, args[0][0], args[0][1], INT, e.line)
                b.call(self.rt["sagion_sys_exit"], [c])
            else:
                raise CompileError(e.line, "E304", "sys.exit needs a num code")
            out = (ir.Constant(I64, 0), NONE)
        else:  # web.fetch
            u = self.convert(b, args[0][0], args[0][1], TEXT, e.line)
            out = (b.call(self.rt["sagion_web_fetch"], [u, ln]), ANY)
        for v, t in args:
            self.release(b, v, t)
        self.release(b, nsv, nst)
        return out

    def method_call(self, b, e, env):
        ov, ot = self.expr(b, e.fn.obj, env)
        if ot not in (OBJ, ANY):
            unsupported(e, "method calls on that kind of value")
        args = [self.expr(b, a, env) for a in e.args]
        n = len(args)
        arr = self.entry_alloca(b, ir.ArrayType(PTR, max(n, 1)), "margs")
        boxes = []
        for i, (v, t) in enumerate(args):
            bv = self.convert(b, v, t, ANY, e.line)
            boxes.append(bv)
            b.store(bv, b.gep(arr, [ir.Constant(I32, 0), ir.Constant(I32, i)]))
        if ot == OBJ:
            b.call(self.rt["sagion_obj_inc"], [ov])
            selfbox = b.call(self.rt["sagion_val_obj"], [ov])
        else:
            selfbox = ov
        arrptr = b.gep(arr, [ir.Constant(I32, 0), ir.Constant(I32, 0)])
        r = b.call(self.rt["sagion_method_call"], [selfbox, self.cstr(b, e.fn.attr), arrptr,
                                                ir.Constant(I64, n), ir.Constant(I64, e.line)])
        if ot == OBJ:
            b.call(self.rt["sagion_val_decref"], [selfbox])
        for bv in boxes:
            b.call(self.rt["sagion_val_decref"], [bv])
        for v, t in args:
            self.release(b, v, t)
        self.release(b, ov, ot)
        ret = self.inf.method_ret.get(e.fn.attr, ANY) if ot == OBJ else ANY
        if ret == ANY:
            return r, ANY
        v = self.convert(b, r, ANY, ret, e.line)
        b.call(self.rt["sagion_val_decref"], [r])
        return v, ret

    def construct(self, b, e, name, args):
        kkey = self.inf.resolve_kind(self.cur_unit, name, e.line)
        obj = b.call(self.rt["sagion_obj_new"], [ir.Constant(I64, self.kind_ids[kkey]),
                                              ir.Constant(I64, e.line)])
        knode = self.inf.kinds[kkey]
        if "start" in knode.methods:
            n = len(args)
            arr = self.entry_alloca(b, ir.ArrayType(PTR, max(n, 1)), "sargs")
            boxes = []
            for i, (v, t) in enumerate(args):
                bv = self.convert(b, v, t, ANY, e.line)
                boxes.append(bv)
                b.store(bv, b.gep(arr, [ir.Constant(I32, 0), ir.Constant(I32, i)]))
            b.call(self.rt["sagion_obj_inc"], [obj])
            selfbox = b.call(self.rt["sagion_val_obj"], [obj])
            arrptr = b.gep(arr, [ir.Constant(I32, 0), ir.Constant(I32, 0)])
            r = b.call(self.rt["sagion_method_call"], [selfbox, self.cstr(b, "start"), arrptr,
                                                    ir.Constant(I64, n), ir.Constant(I64, e.line)])
            b.call(self.rt["sagion_val_decref"], [r])
            b.call(self.rt["sagion_val_decref"], [selfbox])
            for bv in boxes:
                b.call(self.rt["sagion_val_decref"], [bv])
        return obj, OBJ

    def call(self, b, e, env):
        if e.fn.kind == "attr":
            if e.fn.obj.kind == "name":
                uses = self.inf.file_uses.get(self.cur_unit, {})
                if e.fn.obj.name in uses and uses[e.fn.obj.name] is None:
                    # Missing module: the use raises E405 at runtime;
                    # the call itself is unreachable in that execution.
                    for a in e.args:
                        v, t = self.expr(b, a, env)
                        self.release(b, v, t)
                    return b.call(self.rt["sagion_val_none"], []), ANY
                if e.fn.obj.name in uses and uses[e.fn.obj.name] is not None:
                    if uses[e.fn.obj.name] in ("web", "file", "sys"):
                        return self.power_call(b, e, env, uses[e.fn.obj.name])
                    return self.module_call(b, e, env, uses[e.fn.obj.name])
            return self.method_call(b, e, env)
        if e.fn.kind != "name":
            unsupported(e, "calling a computed value")
        name = e.fn.name
        args = [self.expr(b, a, env) for a in e.args]
        result = self._call_args(b, e, name, args, env)
        for v, t in args:
            self.release(b, v, t)
        return result

    def _call_args(self, b, e, name, args, env):
        if self.cur_unit is not None and name in self.inf.mod_funcs.get(self.cur_unit, {}):
            if self.cur_ns_alloca is None:
                unsupported(e, "module functions called from a kind method")
            sig = self.inf.mod_funcs[self.cur_unit][name]
            ns = b.load(self.cur_ns_alloca)
            vals = [ns] + [self.convert(b, v, t, pt, e.line) for (v, t), (_, pt) in zip(args, sig["params"])]
            return b.call(self.modfuncs[(self.cur_unit, name)], vals), sig["ret"]
        if self.inf.has_kind(self.cur_unit, name):
            return self.construct(b, e, name, args)
        if name in self.funcs:
            sig = self.inf.funcs[name]
            vals = [self.convert(b, v, t, pt) for (v, t), (_, pt) in zip(args, sig["params"])]
            return b.call(self.funcs[name], vals), sig["ret"]
        ln = ir.Constant(I64, e.line)
        if name == "len":
            v, t = args[0]
            if t in (INT, FLOAT, BOOL, NONE):
                raise CompileError(e.line, "E304", "len() needs a text, list or dictionary")
            if t == ANY:
                return b.call(self.rt["sagion_any_len"], [v, ln]), INT
            if t == DICT:
                return b.call(self.rt["sagion_dict_len"], [v]), INT
            if t == ALIST:
                return b.call(self.rt["sagion_alist_len"], [v]), INT
            fn = "sagion_list_len" if t == LIST else "sagion_str_len"
            return b.call(self.rt[fn], [v]), INT
        if name == "text":
            v, t = args[0]
            if t == TEXT:
                b.call(self.rt["sagion_str_incref"], [v])
                return v, TEXT
            if t == ANY:
                return b.call(self.rt["sagion_val_render"], [v]), TEXT
            if t == DICT or t == ALIST:
                return b.call(self.rt["sagion_val_render"], [self.box(b, v, t)]), TEXT
            return self.to_text(b, v, t), TEXT
        if name == "num":
            v, t = args[0]
            if t in (TEXT, ANY):
                box = self.convert(b, v, t, ANY, e.line)
                r = b.call(self.rt["sagion_num_from_val"], [box, ln])
                if t == TEXT:
                    self.release(b, box, ANY)
                return r, ANY
            return self.convert(b, v, t, FLOAT, e.line), FLOAT
        if name in ("upper", "lower"):
            v, t = args[0]
            v = self.convert(b, v, t, TEXT, e.line)
            return b.call(self.rt["sagion_str_" + name], [v]), TEXT
        if name == "kind_of":
            v, t = args[0]
            return b.call(self.rt["sagion_kind_of"], [self.convert(b, v, t, ANY, e.line)]), TEXT
        if name == "code":
            v, t = args[0]
            return b.call(self.rt["sagion_code"], [self.convert(b, v, t, TEXT, e.line), ln]), INT
        if name == "char":
            v, t = args[0]
            return b.call(self.rt["sagion_char"], [self.convert(b, v, t, INT, e.line), ln]), TEXT
        if name == "fail":
            v, t = args[0]
            return b.call(self.rt["sagion_fail"], [self.convert(b, v, t, TEXT, e.line), ln]), ANY
        if name == "trim":
            v, t = args[0]
            return b.call(self.rt["sagion_str_trim"], [self.convert(b, v, t, TEXT, e.line)]), TEXT
        if name == "replace":
            (v, t), (f, ft), (w, wt) = args
            return b.call(self.rt["sagion_str_replace"],
                          [self.convert(b, v, t, TEXT, e.line),
                           self.convert(b, f, ft, TEXT, e.line),
                           self.convert(b, w, wt, TEXT, e.line)]), TEXT
        if name in ("contains", "has"):
            (v, t), (n, nt) = args
            if t == LIST:
                r = b.call(self.rt["sagion_list_contains"],
                           [v, self.convert(b, n, nt, FLOAT, e.line)])
                return b.icmp_signed("!=", r, ir.Constant(I64, 0)), BOOL
            if t == DICT:
                key = b.call(self.rt["sagion_key_from_val"],
                             [self.convert(b, n, nt, ANY, e.line), ln])
                r = b.call(self.rt["sagion_dict_has"], [v, key])
                b.call(self.rt["sagion_val_decref"], [key])
                return b.icmp_signed("!=", r, ir.Constant(I64, 0)), BOOL
            if t == ANY:
                r = b.call(self.rt["sagion_any_contains"],
                           [v, self.convert(b, n, nt, ANY, e.line), ln])
                return b.icmp_signed("!=", r, ir.Constant(I64, 0)), BOOL
            if t == ALIST:
                r = b.call(self.rt["sagion_alist_contains"],
                           [v, self.convert(b, n, nt, ANY, e.line)])
                return b.icmp_signed("!=", r, ir.Constant(I64, 0)), BOOL
            r = b.call(self.rt["sagion_str_contains"],
                       [self.convert(b, v, t, TEXT, e.line), self.convert(b, n, nt, TEXT, e.line)])
            return b.icmp_signed("!=", r, ir.Constant(I64, 0)), BOOL
        if name in ("starts_with", "starts"):
            (v, t), (n, nt) = args
            r = b.call(self.rt["sagion_str_starts"],
                       [self.convert(b, v, t, TEXT, e.line), self.convert(b, n, nt, TEXT, e.line)])
            return b.icmp_signed("!=", r, ir.Constant(I64, 0)), BOOL
        if name == "split":
            sv, st2 = args[0]
            sep = self.convert(b, sv, st2, TEXT, e.line)
            if len(args) == 1:
                return b.call(self.rt["sagion_str_split_ws"], [sep]), ALIST
            v, t = args[1]
            return b.call(self.rt["sagion_str_split"],
                          [self.convert(b, v, t, TEXT, e.line), sep]), ALIST
        if name == "lines":
            v, t = args[0]
            return b.call(self.rt["sagion_str_lines"], [self.convert(b, v, t, TEXT, e.line)]), ALIST
        if name == "join":
            (sv, st2), (v, t) = args
            al = v if t == ALIST else self.convert(b, v, t, ALIST, e.line)
            return b.call(self.rt["sagion_alist_join"],
                          [al, self.convert(b, sv, st2, TEXT, e.line), ln]), TEXT
        if name in ("range", "range_list"):
            v, t = args[0]
            return b.call(self.rt["sagion_list_range"], [self.convert(b, v, t, INT, e.line)]), LIST
        if name == "sum":
            v, t = args[0]
            if t == ALIST or t == ANY:
                al = self.convert(b, v, t, ALIST, e.line)
                return b.call(self.rt["sagion_alist_sum"], [al, ln]), FLOAT
            return b.call(self.rt["sagion_list_sum"], [v]), FLOAT
        if name == "abs":
            v, t = args[0]
            if t == ANY:
                return b.call(self.rt["sagion_any_abs"], [v, ln]), ANY
            if t == INT:
                neg = b.icmp_signed("<", v, ir.Constant(I64, 0))
                return b.select(neg, b.neg(v), v), INT
            v = self.convert(b, v, t, FLOAT, e.line)
            return b.call(self.rt["fabs"], [v]), FLOAT
        if name == "sqrt":
            v, t = args[0]
            return b.call(self.rt["sagion_sqrt_checked"],
                          [self.convert(b, v, t, FLOAT, e.line), ln]), FLOAT
        if name in ("floor", "ceil"):
            v, t = args[0]
            return b.call(self.rt[name], [self.convert(b, v, t, FLOAT, e.line)]), FLOAT
        if name == "round":
            v, t = args[0]
            return b.fptosi(b.call(self.rt["rint"], [self.convert(b, v, t, FLOAT, e.line)]), I64), INT
        if name in ("min", "max"):
            vals = [self.convert(b, v, t, FLOAT, e.line) for v, t in args]
            best = vals[0]
            for v in vals[1:]:
                c = b.fcmp_ordered("<" if name == "min" else ">", v, best)
                best = b.select(c, v, best)
            return best, FLOAT
        if name == "push":
            if len(args) != 2:
                raise CompileError(e.line, "E304",
                                   "push() needs a list and a value")
            (v, t), (ev, et) = args
            if t == LIST and et in NUMS:
                b.call(self.rt["sagion_list_append"],
                       [v, self.convert(b, ev, et, FLOAT, e.line)])
            elif t in (LIST, ALIST, ANY):
                ev2 = self.convert(b, ev, et, ANY, e.line)
                if et == ANY:
                    b.call(self.rt["sagion_val_incref"], [ev2])
                if t == ALIST:
                    b.call(self.rt["sagion_alist_push"], [v, ev2])
                elif t == ANY:
                    b.call(self.rt["sagion_any_push"], [v, ev2, ln])
                else:
                    b.call(self.rt["sagion_list_push_any"], [v, ev2, ln])
            else:
                raise CompileError(e.line, "E304", "push() needs a list first")
            return ir.Constant(I64, 0), NONE
        unsupported(e, f"calling '{name}'")

    # ---------- statements
    def store_var(self, b, name, v, t, env, line=0):
        if name not in self.allocas and name in self.cur_mod_vars:
            ns = b.load(self.cur_ns_alloca)
            bv = self.convert(b, v, t, ANY, line)
            b.call(self.rt["sagion_dict_set_text"], [ns, self.cstr(b, name), bv])
            return
        if name not in self.allocas and name in self.main_globals:
            slot, want = self.main_globals[name]
            if want in self.RC_INC:
                old = b.load(slot, typ=LLT[want])
                nv = self.convert(b, v, t, want, line)
                b.call(self.rt[self.RC_DEC[want]], [old])
                b.store(nv, slot)
            else:
                b.store(self.convert(b, v, t, want, line), slot)
            return
        # ensure_alloca, not allocas[name]: a name first assigned inside
        # a failed handler is absent from the final env (handler scope
        # is local, seed E201s reads after the attempt), so setup_slots
        # never made its slot (found by the slice-3 driver wrap).
        want = env.get(name, t)
        slot = self.ensure_alloca(b, name, want)
        env[name] = want
        if want in self.RC_INC:
            old = b.load(slot)
            nv = self.convert(b, v, t, want, line)
            b.call(self.rt[self.RC_DEC[want]], [old])
            b.store(nv, slot)
        else:
            b.store(self.convert(b, v, t, want, line), slot)

    def block(self, b, stmts, env):
        for st in stmts:
            if b.block.is_terminated:
                break
            self.stmt(b, st, env)

    def stmt(self, b, st, env):
        k = st.kind
        if k == "make":
            return
        if k == "kind":
            if not hasattr(st, "_occ"):
                unsupported(st, "kind definitions inside a make")
            b.call(self.rt["sagion_kind_define"],
                   [ir.Constant(I64, self.kind_ids[(self.cur_unit, st.name, st._occ)])])
            return
        if k == "show":
            for i, e in enumerate(st.exprs):
                v, t = self.expr(b, e, env)
                if i:
                    b.call(self.rt["sagion_print_space"], [])
                if t == INT:
                    b.call(self.rt["sagion_print_int"], [v])
                elif t == FLOAT:
                    b.call(self.rt["sagion_print_float"], [v])
                elif t == BOOL:
                    b.call(self.rt["sagion_print_bool"], [b.zext(v, I64)])
                elif t == TEXT:
                    b.call(self.rt["sagion_print_text"], [v])
                elif t == LIST:
                    b.call(self.rt["sagion_print_list"], [v])
                elif t == ANY:
                    b.call(self.rt["sagion_any_print"], [v])
                elif t in (DICT, ALIST, OBJ):
                    b.call(self.rt["sagion_any_print"], [self.box(b, v, t)])
                else:
                    b.call(self.rt["sagion_print_none"], [])
                self.release(b, v, t)
            b.call(self.rt["sagion_print_nl"], [])
        elif k == "expr_stmt":
            v, t = self.expr(b, st.val, env)
            self.release(b, v, t)
        elif k == "assign":
            self.assign(b, st, env)
        elif k == "when":
            self.when(b, st, env)
        elif k == "loop_times":
            cnt, ct = self.expr(b, st.count, env)
            cnt = self.convert(b, cnt, ct, INT)
            neg = b.icmp_signed("<", cnt, ir.Constant(I64, 0))
            cnt = b.select(neg, ir.Constant(I64, 0), cnt)
            self.counted_loop(b, cnt, lambda bb: self.block(bb, st.body, env))
        elif k == "repeat_when":
            fn = b.function
            head = fn.append_basic_block("rep_head")
            body_bb = fn.append_basic_block("rep_body")
            end = fn.append_basic_block("rep_end")
            b.branch(head)
            b.position_at_end(head)
            cv, ct = self.expr(b, st.cond, env)
            cond = self.truthy(b, cv, ct)
            self.release(b, cv, ct)
            b.cbranch(cond, body_bb, end)
            b.position_at_end(body_bb)
            self.loop_stack.append((head, end, self.loop_depth_alloca(b)))
            self.block(b, st.body, env)
            self.loop_stack.pop()
            if not b.block.is_terminated:
                b.branch(head)
            b.position_at_end(end)
        elif k == "loop_in":
            self.loop_in(b, st, env)
        elif k == "attempt":
            self.attempt(b, st, env)
        elif k == "use":
            self.use_stmt(b, st, env)
        elif k == "give":
            # The try depth is reset only AFTER the give value has been
            # computed and stored: an error raised while computing the
            # value still belongs to an enclosing attempt (Stage 4
            # slice 2b found the reset running first, which let
            # `give 1 / 0` inside an attempt escape it).
            if self.cur_ret == "main":
                if self.has_attempt:
                    self.reset_try(b, None)
                b.branch(self.exit_bb)
            elif self.method_mode:
                if st.val is not None:
                    v0, t0 = self.expr(b, st.val, env)
                    bv = self.convert(b, v0, t0, ANY, st.line)
                    b.call(self.rt["sagion_val_incref"], [bv])
                    b.store(bv, self.ret_slot)
                    self.release(b, v0, t0)
                if self.has_attempt:
                    self.reset_try(b, None)
                b.branch(self.exit_bb)
            else:
                if st.val is not None:
                    v0, t0 = self.expr(b, st.val, env)
                    v = self.convert(b, v0, t0, self.cur_ret, st.line)
                else:
                    v = self.zero(b, self.cur_ret)
                    v0, t0 = v, NONE
                if self.cur_ret in self.RC_INC:
                    b.call(self.rt[self.RC_INC[self.cur_ret]], [v])
                b.store(v, self.ret_slot)
                if st.val is not None:
                    self.release(b, v0, t0)
                if self.has_attempt:
                    self.reset_try(b, None)
                b.branch(self.exit_bb)
        elif k == "stop":
            self.reset_try(b, self.loop_stack[-1][2])
            b.branch(self.loop_stack[-1][1])
        elif k == "skip":
            self.reset_try(b, self.loop_stack[-1][2])
            b.branch(self.loop_stack[-1][0])
        else:
            unsupported(st, f"statements of kind '{k}'")

    def loop_depth_alloca(self, b):
        a = self.entry_alloca(b, I64, "loop_try_depth")
        b.store(b.call(self.rt["sagion_try_depth_now"], []), a)
        return a

    def reset_try(self, b, target):
        v = b.load(self.fn_try_base) if target is None else b.load(target)
        b.call(self.rt["sagion_try_set_depth"], [v])

    def attempt(self, b, st, env):
        fn = b.function
        body_bb = fn.append_basic_block("try_body")
        catch_bb = fn.append_basic_block("try_catch")
        after_bb = fn.append_basic_block("try_after")
        slot = b.call(self.rt["sagion_try_enter"], [])
        r = b.call(self.rt["setjmp"], [slot])
        b.cbranch(b.icmp_signed("==", r, ir.Constant(ir.IntType(32), 0)), body_bb, catch_bb)
        b.position_at_end(body_bb)
        self.block(b, st.body, env)
        if not b.block.is_terminated:
            b.call(self.rt["sagion_try_leave"], [])
            b.branch(after_bb)
        b.position_at_end(catch_bb)
        if st.handler:
            henv = dict(env)
            saved = None
            if st.err_name:
                henv[st.err_name] = TEXT
                saved = self.allocas.get(st.err_name)
                slot_a = self.entry_alloca(b, PTR, "err_slot")
                b.store(b.call(self.rt["sagion_err_value"], []), slot_a)
                self.allocas[st.err_name] = slot_a
            self.block(b, st.handler, henv)
            if st.err_name:
                if saved is None:
                    del self.allocas[st.err_name]
                else:
                    self.allocas[st.err_name] = saved
        if not b.block.is_terminated:
            b.branch(after_bb)
        b.position_at_end(after_bb)

    def counted_loop(self, b, cnt, body_fn):
        fn = b.function
        head = fn.append_basic_block("loop_head")
        body_bb = fn.append_basic_block("loop_body")
        incr = fn.append_basic_block("loop_incr")
        end = fn.append_basic_block("loop_end")
        ctr = self.entry_alloca(b, I64, "ctr")
        b.store(ir.Constant(I64, 0), ctr)
        b.branch(head)
        b.position_at_end(head)
        cur = b.load(ctr)
        b.cbranch(b.icmp_signed("<", cur, cnt), body_bb, end)
        b.position_at_end(body_bb)
        self.loop_stack.append((incr, end, self.loop_depth_alloca(b)))
        body_fn(b)
        self.loop_stack.pop()
        if not b.block.is_terminated:
            b.branch(incr)
        b.position_at_end(incr)
        b.store(b.add(b.load(ctr), ir.Constant(I64, 1)), ctr)
        b.branch(head)
        b.position_at_end(end)
        return ctr

    def loop_in(self, b, st, env):
        iv, it = self.expr(b, st.it, env)
        if it in (DICT, ALIST, ANY):
            if it == DICT:
                seq = b.call(self.rt["sagion_dict_keys"], [iv])
            elif it == ALIST:
                seq = iv
            else:
                seq = b.call(self.rt["sagion_any_iterable"], [iv, ir.Constant(I64, st.line)])
            child = dict(env); child[st.var] = ANY
            self.ensure_alloca(b, st.var, ANY)
            ln = b.call(self.rt["sagion_alist_len"], [seq])
            fn = b.function
            head = fn.append_basic_block("ain_head")
            body_bb = fn.append_basic_block("ain_body")
            incr = fn.append_basic_block("ain_incr")
            end = fn.append_basic_block("ain_end")
            ctr = self.entry_alloca(b, I64, "aidx")
            b.store(ir.Constant(I64, 0), ctr)
            b.branch(head)
            b.position_at_end(head)
            b.cbranch(b.icmp_signed("<", b.load(ctr), ln), body_bb, end)
            b.position_at_end(body_bb)
            self.loop_stack.append((incr, end, self.loop_depth_alloca(b)))
            val = b.call(self.rt["sagion_alist_get"], [seq, b.load(ctr), ir.Constant(I64, st.line)])
            self.store_var(b, st.var, val, ANY, child, st.line)
            self.block(b, st.body, child)
            self.loop_stack.pop()
            if not b.block.is_terminated:
                b.branch(incr)
            b.position_at_end(incr)
            b.store(b.add(b.load(ctr), ir.Constant(I64, 1)), ctr)
            b.branch(head)
            b.position_at_end(end)
            if it != ALIST:
                self.release(b, seq, ALIST)   # seq is a fresh list (dict keys / any iterable)
            self.release(b, iv, it)            # for ALIST, seq IS iv: release once
            return
        child = dict(env)
        if it == LIST:
            child[st.var] = FLOAT
            ln = b.call(self.rt["sagion_list_len"], [iv])
            idx = [None]
            self.ensure_alloca(b, st.var, FLOAT)
            def body(bb):
                val = bb.call(self.rt["sagion_list_get"], [iv, bb.load(idx[0]), ir.Constant(I64, st.line)])
                bb.store(val, self.allocas[st.var])
                self.block(bb, st.body, child)
            # counted loop with index exposure
            fn = b.function
            head = fn.append_basic_block("in_head")
            body_bb = fn.append_basic_block("in_body")
            end = fn.append_basic_block("in_end")
            ctr = self.entry_alloca(b, I64, "idx")
            idx[0] = ctr
            incr = fn.append_basic_block("in_incr")
            b.store(ir.Constant(I64, 0), ctr)
            b.branch(head)
            b.position_at_end(head)
            b.cbranch(b.icmp_signed("<", b.load(ctr), ln), body_bb, end)
            b.position_at_end(body_bb)
            self.loop_stack.append((incr, end, self.loop_depth_alloca(b)))
            body(b)
            self.loop_stack.pop()
            if not b.block.is_terminated:
                b.branch(incr)
            b.position_at_end(incr)
            b.store(b.add(b.load(ctr), ir.Constant(I64, 1)), ctr)
            b.branch(head)
            b.position_at_end(end)
        elif it == TEXT:
            child[st.var] = TEXT
            self.ensure_alloca(b, st.var, TEXT)
            ln = b.call(self.rt["sagion_str_len"], [iv])
            fn = b.function
            head = fn.append_basic_block("in_head")
            body_bb = fn.append_basic_block("in_body")
            end = fn.append_basic_block("in_end")
            ctr = self.entry_alloca(b, I64, "idx")
            incr = fn.append_basic_block("in_incr")
            b.store(ir.Constant(I64, 0), ctr)
            b.branch(head)
            b.position_at_end(head)
            b.cbranch(b.icmp_signed("<", b.load(ctr), ln), body_bb, end)
            b.position_at_end(body_bb)
            self.loop_stack.append((incr, end, self.loop_depth_alloca(b)))
            ch = b.call(self.rt["sagion_str_at"], [iv, b.load(ctr), ir.Constant(I64, st.line)])
            self.store_var(b, st.var, ch, TEXT, child)
            self.block(b, st.body, child)
            self.loop_stack.pop()
            if not b.block.is_terminated:
                b.branch(incr)
            b.position_at_end(incr)
            b.store(b.add(b.load(ctr), ir.Constant(I64, 1)), ctr)
            b.branch(head)
            b.position_at_end(end)
            self.release(b, iv, it)

    def when(self, b, st, env):
        cv, ct = self.expr(b, st.cond, env)
        cond = self.truthy(b, cv, ct)
        self.release(b, cv, ct)
        fn = b.function
        then_bb = fn.append_basic_block("when_then")
        else_bb = fn.append_basic_block("when_else") if st.other is not None else None
        end_bb = fn.append_basic_block("when_end")
        b.cbranch(cond, then_bb, else_bb if else_bb else end_bb)
        b.position_at_end(then_bb)
        self.block(b, st.body, dict(env))
        if not b.block.is_terminated:
            b.branch(end_bb)
        if else_bb:
            b.position_at_end(else_bb)
            self.block(b, st.other, dict(env))
            if not b.block.is_terminated:
                b.branch(end_bb)
        b.position_at_end(end_bb)

    def assign(self, b, st, env):
        if st.target.kind == "index":
            ov, ot = self.expr(b, st.target.obj, env)
            iv, it = self.expr(b, st.target.idx, env)
            v, t = self.expr(b, st.val, env)
            ln = ir.Constant(I64, st.line)
            if ot == DICT:
                key = b.call(self.rt["sagion_key_from_val"],
                             [self.convert(b, iv, it, ANY, st.line), ln])
                if st.op != "=":
                    cur = b.call(self.rt["sagion_dict_get"], [ov, key, ln])
                    key2 = b.call(self.rt["sagion_key_from_val"],
                                  [self.convert(b, iv, it, ANY, st.line), ln])
                    nv, nt = self.binop_values(b, st.op[0], cur, ANY, v, t, st)
                    b.call(self.rt["sagion_dict_set"], [ov, key2, self.convert(b, nv, nt, ANY, st.line)])
                else:
                    b.call(self.rt["sagion_dict_set"], [ov, key, self.convert(b, v, t, ANY, st.line)])
                self.release(b, ov, ot); self.release(b, iv, it)
                if st.op == "=":
                    if t in (LIST, ALIST, DICT, OBJ):
                        self.release(b, v, t)
                return
            if ot == ALIST:
                if st.op != "=":
                    cur = b.call(self.rt["sagion_alist_get"], [ov, self.convert(b, iv, it, INT, st.line), ln])
                    v, t = self.binop_values(b, st.op[0], cur, ANY, v, t, st)
                b.call(self.rt["sagion_alist_set"], [ov, self.convert(b, iv, it, INT, st.line),
                                                  self.convert(b, v, t, ANY, st.line), ln])
                self.release(b, ov, ot); self.release(b, iv, it)
                if st.op == "=":
                    if t in (LIST, ALIST, DICT, OBJ):
                        self.release(b, v, t)
                return
            if ot == ANY:
                if st.op != "=":
                    cur = b.call(self.rt["sagion_any_index"], [ov, self.convert(b, iv, it, ANY, st.line), ln])
                    v, t = self.binop_values(b, st.op[0], cur, ANY, v, t, st)
                b.call(self.rt["sagion_any_index_set"], [ov, self.convert(b, iv, it, ANY, st.line),
                                                      self.convert(b, v, t, ANY, st.line), ln])
                self.release(b, ov, ot); self.release(b, iv, it)
                if st.op == "=":
                    if t in (LIST, ALIST, DICT, OBJ):
                        self.release(b, v, t)
                return
            if st.op != "=":
                cur = b.call(self.rt["sagion_list_get"], [ov, self.convert(b, iv, it, INT), ir.Constant(I64, st.line)])
                v, t = self.binop_values(b, st.op[0], cur, FLOAT, v, t, st)
            if t not in NUMS + (NONE,):
                raise CompileError(
                    st.line, "E305",
                    "that kind of value can't be stored in a number list")
            b.call(self.rt["sagion_list_set"], [ov, self.convert(b, iv, it, INT),
                                             self.convert(b, v, t, FLOAT), ir.Constant(I64, st.line)])
            self.release(b, ov, ot); self.release(b, iv, it)
            return
        if st.target.kind == "attr":
            ov, ot = self.expr(b, st.target.obj, env)
            if ot == OBJ:
                v, t = self.expr(b, st.val, env)
                ln2 = ir.Constant(I64, st.line)
                if st.op != "=":
                    cur = b.call(self.rt["sagion_obj_field"], [ov, self.cstr(b, st.target.attr), ln2])
                    v, t = self.binop_values(b, st.op[0], cur, ANY, v, t, st)
                b.call(self.rt["sagion_obj_set_field"], [ov, self.cstr(b, st.target.attr),
                                                      self.convert(b, v, t, ANY, st.line)])
                self.release(b, ov, ot)
                if st.op == "=":
                    if t in (LIST, ALIST, DICT, OBJ):
                        self.release(b, v, t)
                return
            dv = ov if ot == DICT else b.call(self.rt["sagion_unbox_dict"], [ov, ir.Constant(I64, st.line)])
            v, t = self.expr(b, st.val, env)
            ln = ir.Constant(I64, st.line)
            if st.op != "=":
                key = b.call(self.rt["sagion_val_text"], [self.str_lit(b, st.target.attr)])
                cur = b.call(self.rt["sagion_dict_get"], [dv, key, ln])
                v, t = self.binop_values(b, st.op[0], cur, ANY, v, t, st)
            key = b.call(self.rt["sagion_val_text"], [self.str_lit(b, st.target.attr)])
            b.call(self.rt["sagion_dict_set"], [dv, key, self.convert(b, v, t, ANY, st.line)])
            self.release(b, ov, ot)
            if st.op == "=":
                if t in (LIST, ALIST, DICT, OBJ):
                    self.release(b, v, t)
            return
        name = st.target.name
        if st.op == "=":
            v, t = self.expr(b, st.val, env)
            self.store_var(b, name, v, t, env)
            if name not in self.allocas and name in self.cur_mod_vars:
                if t in (LIST, ALIST, DICT, OBJ):
                    self.release(b, v, t)
        elif name not in self.allocas and name in self.main_globals:
            g, gt = self.main_globals[name]
            cur = b.load(g, typ=LLT[gt])
            v, t = self.expr(b, st.val, env)
            nv, nt = self.binop_values(b, st.op[0], cur, gt, v, t, st)
            self.store_var(b, name, nv, nt, env)
        elif name not in self.allocas and name in self.cur_mod_vars:
            ns = b.load(self.cur_ns_alloca)
            cur = b.call(self.rt["sagion_dict_get_text"], [ns, self.cstr(b, name),
                                                        ir.Constant(I64, st.line)])
            v, t = self.expr(b, st.val, env)
            nv, nt = self.binop_values(b, st.op[0], cur, ANY, v, t, st)
            self.store_var(b, name, nv, nt, env)
        else:
            cur = b.load(self.allocas[name])
            v, t = self.expr(b, st.val, env)
            nv, nt = self.binop_values(b, st.op[0], cur, env[name], v, t, st)
            self.store_var(b, name, nv, nt, env)

    def binop_values(self, b, op, lv, lt, rv, rt, st):
        if lt == ANY or rt == ANY:
            fn = {"+" : "sagion_any_add", "-": "sagion_any_sub", "*": "sagion_any_mul",
                  "/": "sagion_any_div", "%": "sagion_any_mod"}[op]
            return b.call(self.rt[fn],
                          [self.convert(b, lv, lt, ANY, st.line),
                           self.convert(b, rv, rt, ANY, st.line),
                           ir.Constant(I64, st.line)]), ANY
        if op == "+" and lt == LIST and rt == LIST:
            r = b.call(self.rt["sagion_list_concat"], [lv, rv])
            self.release(b, rv, rt)   # lv is the caller's borrowed current value — never released here
            return r, LIST
        if op == "+" and (lt == ALIST or rt == ALIST):
            bv1 = self.convert(b, lv, lt, ANY, st.line)
            bv2 = self.convert(b, rv, rt, ANY, st.line)
            r = b.call(self.rt["sagion_any_add"],
                       [bv1, bv2, ir.Constant(I64, st.line)])
            u = b.call(self.rt["sagion_unbox_alist"], [r, ir.Constant(I64, st.line)])
            b.call(self.rt["sagion_val_decref"], [r])
            if lt != ANY:
                b.call(self.rt["sagion_val_decref"], [bv1])
            if rt != ANY:
                b.call(self.rt["sagion_val_decref"], [bv2])
            self.release(b, rv, rt)   # lv is borrowed here — never released
            return u, ALIST
        if op == "+" and (lt == TEXT or rt == TEXT):
            r = b.call(self.rt["sagion_str_concat"],
                       [self.to_text(b, lv, lt), self.to_text(b, rv, rt)])
            self.release(b, rv, rt)   # lv is borrowed here — never released
            return r, TEXT
        if lt == FLOAT or rt == FLOAT or op == "/":
            x = self.convert(b, lv, lt, FLOAT)
            y = self.convert(b, rv, rt, FLOAT)
            if op in ("/", "%"):
                self.zero_check_float(b, y, st.line)
            if op == "+": return b.fadd(x, y), FLOAT
            if op == "-": return b.fsub(x, y), FLOAT
            if op == "*": return b.fmul(x, y), FLOAT
            if op == "/": return b.fdiv(x, y), FLOAT
            if op == "%": return b.call(self.rt["fmod"], [x, y]), FLOAT
        if op in ("/", "%"):
            self.zero_check_int(b, rv, st.line)
        if op == "+": return b.add(lv, rv), INT
        if op == "-": return b.sub(lv, rv), INT
        if op == "*": return b.mul(lv, rv), INT
        if op == "%":
            r = b.srem(lv, rv)
            nz = b.icmp_signed("!=", r, ir.Constant(I64, 0))
            diff = b.icmp_signed("<", r, ir.Constant(I64, 0))
            yneg = b.icmp_signed("<", rv, ir.Constant(I64, 0))
            adj = b.and_(nz, b.xor(diff, yneg))
            return b.select(adj, b.add(r, rv), r), INT
        raise CompileError(st.line, "E305", f"can't use '{op}=' here")

    # ---------- whole functions
    def build_function(self, fn_ir, node, sig):
        self.cur_unit = self.inf.node_unit.get(id(node))
        self.inf.cur_unit = self.cur_unit
        self.cur_mod_vars = ()
        self.cur_ns_alloca = None
        entry = fn_ir.append_basic_block("entry")
        self.cur_entry = entry
        b = ir.IRBuilder(entry)
        param_env = dict(sig["params"])
        final = self.inf.walk_make_body(node, param_env)
        self.exit_bb = fn_ir.append_basic_block("exit")
        self.allocas = {}
        for name, t in final.items():
            self.allocas[name] = b.alloca(LLT[t], name=name)
        self.ret_slot = b.alloca(LLT[sig["ret"]], name="retval")
        b.store(self.zero(b, sig["ret"]), self.ret_slot)
        self.release_list = [(self.allocas[n], t) for n, t in final.items() if t in self.RC_INC]
        self.track_list = list(self.release_list)
        for (pname, ptype), arg in zip(sig["params"], fn_ir.args):
            b.store(arg, self.allocas[pname])
            if ptype in self.RC_INC:
                b.call(self.rt[self.RC_INC[ptype]], [arg])
        for name, t in final.items():
            if name not in dict(sig["params"]):
                b.store(self.zero(b, t), self.allocas[name])
        self.cur_ret = sig["ret"]
        self.inf.cur_params = {p for p, _ in sig["params"]}
        self.has_attempt = self.body_has_attempt(node.body)
        self.fn_try_base = None
        if self.has_attempt:
            self.fn_try_base = b.alloca(I64, name="try_base")
            b.store(b.call(self.rt["sagion_try_depth_now"], []), self.fn_try_base)
        self.frame_begin(b)
        self.in_frame = self.frame_pushed
        self.block(b, node.body, dict(final))
        if not b.block.is_terminated:
            b.branch(self.exit_bb)
        b.position_at_end(self.exit_bb)
        for slot, t in self.release_list:
            b.call(self.rt[self.RC_DEC[t]], [b.load(slot)])
        if self.frame_pushed:
            b.call(self.rt["sagion_frame_pop"], [])
        b.ret(b.load(self.ret_slot))

    def build_method(self, fn_ir, kname, mname, sig):
        node = sig["node"]
        self.cur_unit = self.inf.node_unit.get(id(node))
        self.inf.cur_unit = self.cur_unit
        self.cur_mod_vars = self.inf.mod_vars.get(self.cur_unit, ()) if self.cur_unit else ()
        self.cur_ns_alloca = None
        entry = fn_ir.append_basic_block("entry")
        self.cur_entry = entry
        b = ir.IRBuilder(entry)
        param_env = dict(sig["params"])
        param_env["this"] = OBJ
        final = self.inf.walk_make_body(node, param_env)
        self.exit_bb = fn_ir.append_basic_block("exit")
        self.allocas = {}
        for name, t in final.items():
            self.allocas[name] = b.alloca(LLT[t], name=name)
        self.ret_slot = b.alloca(PTR, name="retval")
        b.store(b.call(self.rt["sagion_val_none"], []), self.ret_slot)
        self.release_list = [(self.allocas[n], t) for n, t in final.items() if t in self.RC_INC]
        self.track_list = list(self.release_list)
        want = len(sig["params"])
        is_bad = b.icmp_signed("!=", fn_ir.args[2], ir.Constant(I64, want))
        with b.if_then(is_bad):
            b.call(self.rt["sagion_arity"], [fn_ir.args[3], self.cstr(b, mname),
                                          ir.Constant(I64, want), fn_ir.args[2]])
        this_obj = b.call(self.rt["sagion_unbox_obj"], [fn_ir.args[0], ir.Constant(I64, 0)])
        b.store(this_obj, self.allocas["this"])
        b.call(self.rt["sagion_obj_inc"], [this_obj])
        for i, (pname, ptype) in enumerate(sig["params"]):
            bv = b.load(b.gep(fn_ir.args[1], [ir.Constant(I64, i)], source_etype=PTR), typ=PTR)
            v = self.convert(b, bv, ANY, ptype, node.line)
            if ptype == ANY:
                b.call(self.rt["sagion_val_incref"], [v])
            b.store(v, self.allocas[pname])
        for name, t in final.items():
            if name not in param_env:
                b.store(self.zero(b, t), self.allocas[name])
        self.cur_ret = sig["ret"]
        self.method_mode = True
        self.inf.cur_params = {p for p, _ in sig["params"]}
        self.has_attempt = self.body_has_attempt(node.body)
        self.fn_try_base = None
        if self.has_attempt:
            self.fn_try_base = b.alloca(I64, name="try_base")
            b.store(b.call(self.rt["sagion_try_depth_now"], []), self.fn_try_base)
        self.frame_begin(b)
        self.in_frame = self.frame_pushed
        self.block(b, node.body, dict(final))
        if not b.block.is_terminated:
            b.branch(self.exit_bb)
        b.position_at_end(self.exit_bb)
        for slot, t in self.release_list:
            b.call(self.rt[self.RC_DEC[t]], [b.load(slot)])
        if self.frame_pushed:
            b.call(self.rt["sagion_frame_pop"], [])
        b.ret(b.load(self.ret_slot))
        self.method_mode = False

    def build_mod_function(self, fn_ir, node, sig, mod):
        self.cur_unit = mod
        self.inf.cur_unit = mod
        self.cur_mod_vars = self.inf.mod_vars.get(mod, ())
        entry = fn_ir.append_basic_block("entry")
        self.cur_entry = entry
        b = ir.IRBuilder(entry)
        param_env = dict(sig["params"])
        final = self.inf.walk_make_body(node, param_env)
        self.exit_bb = fn_ir.append_basic_block("exit")
        self.allocas = {}
        for name, t in final.items():
            self.allocas[name] = b.alloca(LLT[t], name=name)
        self.cur_ns_alloca = b.alloca(PTR, name="sagion_ns")
        b.store(fn_ir.args[0], self.cur_ns_alloca)
        self.ret_slot = b.alloca(LLT[sig["ret"]], name="retval")
        b.store(self.zero(b, sig["ret"]), self.ret_slot)
        self.release_list = [(self.allocas[n], t) for n, t in final.items() if t in self.RC_INC]
        self.track_list = list(self.release_list)
        for (pname, ptype), arg in zip(sig["params"], fn_ir.args[1:]):
            b.store(arg, self.allocas[pname])
            if ptype in self.RC_INC:
                b.call(self.rt[self.RC_INC[ptype]], [arg])
        for name, t in final.items():
            if name not in dict(sig["params"]):
                b.store(self.zero(b, t), self.allocas[name])
        self.cur_ret = sig["ret"]
        self.method_mode = False
        self.inf.cur_params = {p for p, _ in sig["params"]}
        self.has_attempt = self.body_has_attempt(node.body)
        self.fn_try_base = None
        if self.has_attempt:
            self.fn_try_base = b.alloca(I64, name="try_base")
            b.store(b.call(self.rt["sagion_try_depth_now"], []), self.fn_try_base)
        self.frame_begin(b)
        self.in_frame = self.frame_pushed
        self.block(b, node.body, dict(final))
        if not b.block.is_terminated:
            b.branch(self.exit_bb)
        b.position_at_end(self.exit_bb)
        for slot, t in self.release_list:
            b.call(self.rt[self.RC_DEC[t]], [b.load(slot)])
        if self.frame_pushed:
            b.call(self.rt["sagion_frame_pop"], [])
        b.ret(b.load(self.ret_slot))
        self.cur_ns_alloca = None

    def build_init(self, fn_ir, mod, prog):
        self.cur_unit = mod
        self.inf.cur_unit = mod
        mv = self.inf.mod_vars.get(mod, ())
        self.cur_mod_vars = mv
        entry = fn_ir.append_basic_block("entry")
        self.cur_entry = entry
        b = ir.IRBuilder(entry)
        raw = self.inf.block_top(prog.body, {})
        final = {n: (ANY if n in mv else t) for n, t in raw.items()}
        self.exit_bb = fn_ir.append_basic_block("exit")
        self.allocas = {}
        for name, t in final.items():
            if name not in mv:
                self.allocas[name] = b.alloca(LLT[t], name=name)
        self.cur_ns_alloca = b.alloca(PTR, name="sagion_ns")
        ns = b.call(self.rt["sagion_dict_new"], [])
        b.store(ns, self.cur_ns_alloca)
        self.release_list = []
        self.track_list = [(self.allocas[n], t) for n, t in final.items()
                           if n not in mv and t in self.RC_INC]
        b.call(self.rt["sagion_mod_enter"], [self.cstr(b, mod), fn_ir.args[0]])
        for name, t in final.items():
            if name not in mv:
                b.store(self.zero(b, t), self.allocas[name])
        self.cur_ret = "main"
        self.method_mode = False
        self.inf.cur_params = set()
        self.has_attempt = self.body_has_attempt(prog.body)
        self.fn_try_base = None
        if self.has_attempt:
            self.fn_try_base = b.alloca(I64, name="try_base")
            b.store(b.call(self.rt["sagion_try_depth_now"], []), self.fn_try_base)
        self.frame_begin(b)
        self.in_frame = self.frame_pushed
        self.block(b, prog.body, dict(final))
        if not b.block.is_terminated:
            b.branch(self.exit_bb)
        b.position_at_end(self.exit_bb)
        for slot, t in self.release_list:
            b.call(self.rt[self.RC_DEC[t]], [b.load(slot)])
        b.call(self.rt["sagion_mod_leave"], [])
        if self.frame_pushed:
            b.call(self.rt["sagion_frame_pop"], [])
        b.ret(b.load(self.cur_ns_alloca))
        self.cur_ns_alloca = None

    def build_main(self, prog):
        self.cur_unit = None
        self.inf.cur_unit = None
        self.cur_mod_vars = ()
        self.cur_ns_alloca = None
        main = ir.Function(self.mod, ir.FunctionType(I32, [I32, PTR]),
                           name=self.entry_name)
        entry = main.append_basic_block("entry")
        self.cur_entry = entry
        b = ir.IRBuilder(entry)
        b.call(self.rt["sagion_sys_init"],
               [b.sext(main.args[0], I64), main.args[1]])
        final = self.inf.block_top(prog.body, {})
        self.main_final = final
        for name in sorted(self.inf.make_globals):
            if name in final:
                ty = LLT[final[name]]
                g = ir.GlobalVariable(self.mod, ty, name="sagion_g_" + name)
                g.initializer = ir.Constant(PTR, None) if ty is PTR else ir.Constant(ty, 0)
                self.main_globals[name] = (g, final[name])
        self.exit_bb = main.append_basic_block("exit")
        self.allocas = {}
        for name, t in final.items():
            if name not in self.main_globals:
                self.allocas[name] = b.alloca(LLT[t], name=name)
        self.release_list = [(self.allocas[n], t) for n, t in final.items()
                             if t in self.RC_INC and n in self.allocas]
        self.release_list += [(g, t) for g, t in self.main_globals.values() if t in self.RC_INC]
        self.track_list = list(self.release_list)
        for name, t in final.items():
            if name in self.allocas:
                b.store(self.zero(b, t), self.allocas[name])
        self.cur_ret = "main"
        self.inf.cur_params = set()
        self.has_attempt = self.body_has_attempt(prog.body)
        self.fn_try_base = None
        if self.has_attempt:
            self.fn_try_base = b.alloca(I64, name="try_base")
            b.store(b.call(self.rt["sagion_try_depth_now"], []), self.fn_try_base)
        self.frame_begin(b)
        self.in_frame = self.frame_pushed
        for (unit, kname, occ), kid in self.kind_ids.items():
            b.call(self.rt["sagion_kind_register"], [ir.Constant(I64, kid), self.cstr(b, kname)])
            for (uu, kk, oo, mname) in self.inf.methods:
                if uu == unit and kk == kname and oo == occ:
                    b.call(self.rt["sagion_method_register"],
                           [ir.Constant(I64, kid), self.cstr(b, mname),
                            b.bitcast(self.method_funcs[(uu, kk, oo, mname)], PTR)])
        self.block(b, prog.body, dict(final))
        if not b.block.is_terminated:
            b.branch(self.exit_bb)
        b.position_at_end(self.exit_bb)
        for slot, t in self.release_list:
            b.call(self.rt[self.RC_DEC[t]], [b.load(slot, typ=LLT[t])])
        if self.frame_pushed:
            b.call(self.rt["sagion_frame_pop"], [])
        b.ret(ir.Constant(I32, 0))
        for name, sig in self.inf.funcs.items():
            self.build_function(self.funcs[name], sig["node"], sig)
        for (unit, kname, occ, mname), sig in self.inf.methods.items():
            self.build_method(self.method_funcs[(unit, kname, occ, mname)], kname, mname, sig)
        for mod, fns in self.inf.mod_funcs.items():
            for fname, sig in fns.items():
                self.build_mod_function(self.modfuncs[(mod, fname)], sig["node"], sig, mod)
        for mod, uprog in self.units.items():
            self.build_init(self.mod_inits[mod], mod, uprog)
        return main


# ------------------------------------------------------------------ driver
def compile_file(src_path, out_path, target="native"):
    with open(src_path, encoding="utf-8") as f:
        src = f.read()
    if os.path.exists(out_path):
        os.unlink(out_path)      # a failed build must never leave a stale binary
    try:
        prog = seed.Parser(seed.tokenize(src)).parse()
    except seed.SagionError as ex:
        print(f"Sagion compile error in {src_path}: {ex}", file=sys.stderr)
        return 1
    # resolve the module graph (SPEC §6 search order, per importing file)
    units = {}          # module name -> parsed program
    unit_paths = {}     # module name -> resolved path
    file_uses = {}      # unit key (None = main) -> {used name: module name or None}
    def find_uses(body):
        found = []
        def walk(stmts):
            for st in stmts:
                if st.kind == "use":
                    found.append((st.mod, st.line))
                for attr in ("body", "other"):
                    sub = getattr(st, attr, None)
                    if isinstance(sub, list) and sub and hasattr(sub[0], "kind") and st.kind != "kind":
                        walk(sub)
                if st.kind == "kind":
                    for m in st.methods.values():
                        walk(m.body)
        walk(body)
        return found
    def resolve(mod, importer_path):
        cur = os.path.dirname(os.path.abspath(importer_path))
        dirs = [cur, os.path.join(cur, "lib"), os.getcwd(), os.path.join(os.getcwd(), "lib")]
        home = os.environ.get("SAGION_HOME")
        if home and os.environ.get("SAGION_TRUSTED_STDLIB") == "1":
            dirs.insert(0, os.path.join(home, "lib"))
        elif home: dirs.append(os.path.join(home, "lib"))
        for d in dirs:
            cand = os.path.join(d, mod + ".sion")
            if os.path.exists(cand):
                return cand
        return None
    queue = [(None, src_path, prog)]
    while queue:
        unit, upath, uprog = queue.pop(0)
        uses = {}
        for mod, mod_line in find_uses(uprog.body):
            if mod in ("web", "file", "sys"):
                uses[mod] = mod
                continue
            path = resolve(mod, upath)
            if path is None:
                uses[mod] = None
                continue
            uses[mod] = mod
            if mod in unit_paths and unit_paths[mod] != path:
                print(f"Sagion compile error in {src_path}: Line {mod_line} [E405] — module "
                      f"'{mod}' resolves to two different files in one program — not "
                      f"supported in the native profile", file=sys.stderr)
                return 1
            if mod not in units:
                unit_paths[mod] = path
                with open(path, encoding="utf-8") as f:
                    msrc = f.read()
                try:
                    mprog = seed.Parser(seed.tokenize(msrc)).parse()
                except seed.SagionError as ex:
                    print(f"Sagion compile error in {path}: {ex}", file=sys.stderr)
                    return 1
                units[mod] = mprog
                queue.append((mod, path, mprog))
        file_uses[unit] = uses
    if target == "wasm":
        bad = []
        def scan(stmts):
            for st in stmts:
                if st.kind == "attempt":
                    bad.append((st.line, "attempt/failed"))
                if st.kind == "use" and st.mod in ("web", "file", "sys"):
                    bad.append((st.line, f"use {st.mod}"))
                for attr in ("body", "other", "handler"):
                    sub = getattr(st, attr, None)
                    if isinstance(sub, list) and sub and hasattr(sub[0], "kind"):
                        scan(sub)
                if st.kind == "kind":
                    for m in st.methods.values():
                        scan(m.body)
        scan(prog.body)
        for uprog in units.values():
            scan(uprog.body)
        if bad:
            line, what = bad[0]
            print(f"Sagion compile error in {src_path}: Line {line} [E901] — {what} is not in "
                  f"the wasm profile yet — the native target covers it", file=sys.stderr)
            return 1
    try:
        infer = Infer(prog, units, file_uses)
        infer.cur_unit = None
        infer.block_top(prog.body, {})
        gen = Gen(infer, prog, units)
        gen.entry_name = "sagion_main" if target == "wasm" else "main"
        gen.build_main(prog)
    except CompileError as ex:
        print(f"Sagion compile error in {src_path}: Line {ex.line} [{ex.code}] — {ex.msg}",
              file=sys.stderr)
        return 1
    if target == "wasm":
        return link_wasm(gen, src_path, out_path)
    binding.initialize_native_target()
    binding.initialize_native_asmprinter()
    mod = binding.parse_assembly(str(gen.mod))
    mod.verify()
    tm = binding.Target.from_default_triple().create_target_machine(opt=2, reloc="pic")
    obj = tm.emit_object(mod)
    obj_path = out_path + ".o"
    with open(obj_path, "wb") as f:
        f.write(obj)
    here = os.path.dirname(os.path.abspath(__file__))
    r = subprocess.run(["gcc", os.path.join(here, "runtime.c"), obj_path,
                        "-lm", "-O2", "-o", out_path])
    os.unlink(obj_path)
    return r.returncode


def link_wasm(gen, src_path, out_path):
    """--target wasm: emit a wasm32-wasi object and link it against the
    wasm build of the runtime (zig cc supplies the WASI libc)."""
    binding.initialize_all_targets()
    binding.initialize_all_asmprinters()
    mod = binding.parse_assembly(str(gen.mod))
    mod.triple = "wasm32-unknown-wasi"
    tm = binding.Target.from_triple("wasm32-unknown-wasi").create_target_machine(opt=2)
    mod.data_layout = str(tm.target_data)
    mod.verify()
    obj = tm.emit_object(mod)
    obj_path = out_path + ".o"
    with open(obj_path, "wb") as f:
        f.write(obj)
    here = os.path.dirname(os.path.abspath(__file__))
    cache = os.path.join(here, ".wasm-cache")
    os.makedirs(cache, exist_ok=True)
    rt_src = os.path.join(here, "runtime.c")
    rt_obj = os.path.join(cache, "runtime_wasi.o")
    if not os.path.exists(rt_obj) or os.path.getmtime(rt_obj) < os.path.getmtime(rt_src):
        r = subprocess.run([sys.executable, "-m", "ziglang", "cc", "-target", "wasm32-wasi",
                            "-O2", "-DSAGION_WASM", "-c", rt_src, "-o", rt_obj])
        if r.returncode != 0:
            os.unlink(obj_path)
            print("Sagion compile error: could not build the wasm runtime (zig cc failed)",
                  file=sys.stderr)
            return 1
    shim = os.path.join(cache, "sagion_entry.c")
    with open(shim, "w") as f:
        f.write("int sagion_main(int, char**);\nint main(int argc, char** argv) { return sagion_main(argc, argv); }\n")
    r = subprocess.run([sys.executable, "-m", "ziglang", "cc", "-target", "wasm32-wasi",
                        "-O2", "-s", shim, rt_obj, obj_path, "-o", out_path])
    os.unlink(obj_path)
    return r.returncode


def main():
    args = sys.argv[1:]
    if args and args[0] == "--version":
        print(f"Sagion native compiler {VERSION}")
        return 0
    if len(args) >= 2 and args[0] == "build":
        src = args[1]
        target = "wasm" if "--target" in args and args[args.index("--target") + 1] == "wasm" else "native"
        out = src.rsplit(".",1)[0] if src.endswith(".sion") else src + ".bin"
        if target == "wasm" and "-o" not in args:
            out = src.rsplit(".",1)[0] + ".wasm" if src.endswith(".sion") else src + ".wasm"
        if "-o" in args:
            out = args[args.index("-o") + 1]
        return compile_file(src, out, target)
    print("Usage: python3 sagionc.py build <file.sion> [-o <output>]")
    return 2


if __name__ == "__main__":
    sys.exit(main())
