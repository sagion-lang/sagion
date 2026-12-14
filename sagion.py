#!/usr/bin/env python3
"""
Sagion — a programming language by Samiul Haque Samir.
Sagion language. Build anything.
Version 0.1.0 — built from scratch: lexer, parser, interpreter in this file.

Sagion's own words (not Python's, not Rust's):
    show   -> print output
    make   -> define a function
    give   -> return a value from a function
    when   -> if condition
    else   -> otherwise
    loop N times:        -> repeat a block N times
    loop x in list:      -> repeat for each item
    ask "prompt"         -> read input (expression)
    fetch "url" as json  -> get JSON from the web (expression)
"""
import sys, math, json, urllib.request

VERSION = "0.3.5"

KEYWORDS = {"show","make","give","when","else","loop","times","in","and","or","not","true","false","none","ask","fetch","as","json","kind","attempt","failed","use","repeat","stop","skip"}

class SagionError(Exception):
    # Stable error codes (SPEC.md catalogue): E1xx lex/parse, E2xx name/data,
    # E3xx math/type, E4xx world (file/web), E5xx control.
    def __init__(self, msg, line=None, code=None):
        self.line, self.code, self.msg = line, code, msg
        tag = f" [{code}]" if code else ""
        super().__init__(f"Line {line}{tag} — {msg}" if line else (f"Sagion error{tag} — {msg}" if code else msg))

# ---------------- LEXER ----------------
class Tok:
    def __init__(self, type_, val, line):
        self.type, self.val, self.line = type_, val, line
    def __repr__(self): return f"Tok({self.type},{self.val!r})"

def tokenize(source):
    # Produce tokens with NEWLINE / INDENT / DEDENT like a clean indented language.
    tokens = []
    lines = source.splitlines()
    indent_stack = [0]
    for lineno, raw in enumerate(lines, 1):
        # strip comments (# outside strings) - simple scan
        line = ""
        in_str = False; esc = False
        for ch in raw:
            if esc: line += ch; esc = False; continue
            if ch == "\\" and in_str: line += ch; esc = True; continue
            if ch == '"': in_str = not in_str; line += ch; continue
            if ch == "#" and not in_str: break
            line += ch
        if line.strip() == "":
            continue
        indent = len(line) - len(line.lstrip(" "))
        content = line.strip()
        if indent > indent_stack[-1]:
            indent_stack.append(indent); tokens.append(Tok("INDENT", None, lineno))
        while indent < indent_stack[-1]:
            indent_stack.pop(); tokens.append(Tok("DEDENT", None, lineno))
        i = 0
        while i < len(content):
            c = content[i]
            if c in " \t": i += 1; continue
            if c == '"':
                j = i + 1; buf = ""
                while j < len(content):
                    if content[j] == "\\" and j + 1 < len(content):
                        nxt = content[j+1]
                        buf += {"n":"\n","t":"\t",'"':'"', "\\":"\\"}.get(nxt, nxt); j += 2; continue
                    if content[j] == '"': break
                    buf += content[j]; j += 1
                if j >= len(content): raise SagionError("a string is missing its closing \"", lineno, "E101")
                tokens.append(Tok("STRING", buf, lineno)); i = j + 1; continue
            if c.isdigit():
                j = i; dot = False
                while j < len(content) and (content[j].isdigit() or (content[j]=="." and not dot)):
                    if content[j]==".": dot = True
                    j += 1
                num = content[i:j]
                tokens.append(Tok("NUMBER", float(num) if dot else int(num), lineno)); i = j; continue
            if c.isalpha() or c == "_":
                j = i
                while j < len(content) and (content[j].isalnum() or content[j]=="_"): j += 1
                word = content[i:j]
                tokens.append(Tok("KW" if word in KEYWORDS else "NAME", word, lineno)); i = j; continue
            two = content[i:i+2]
            if two in ("==","!=",">=","<=","+=","-=","*=","/=","->"):
                tokens.append(Tok("OP", two, lineno)); i += 2; continue
            if c in "+-*/%<>=(),:[]{}.":
                tokens.append(Tok("OP", c, lineno)); i += 1; continue
            raise SagionError(f"I don't know this character yet: {c!r}", lineno)
        tokens.append(Tok("NEWLINE", None, lineno))
    while len(indent_stack) > 1:
        indent_stack.pop(); tokens.append(Tok("DEDENT", None, len(lines)))
    tokens.append(Tok("EOF", None, len(lines)))
    return tokens

# ---------------- PARSER ----------------
class Node:
    def __init__(self, kind, line, **kw): self.kind, self.line, self.__dict__.update(kw) if False else (setattr(self,'line',line), self.__dict__.update(kw))

def N(kind, line, **kw):
    n = object.__new__(Node); n.kind = kind; n.line = line; n.__dict__.update(kw); return n

class Parser:
    def __init__(self, tokens): self.toks, self.pos = tokens, 0
    def peek(self): return self.toks[self.pos]
    def next(self): t = self.toks[self.pos]; self.pos += 1; return t
    def at_op(self, v): t=self.peek(); return t.type=="OP" and t.val==v
    def at_kw(self, v): t=self.peek(); return t.type=="KW" and t.val==v
    def expect_op(self, v):
        t=self.next()
        if not (t.type=="OP" and t.val==v): raise SagionError(f"expected '{v}' but found '{t.val}'", t.line, "E106")
    def expect(self, type_):
        t=self.next()
        if t.type!=type_: raise SagionError(f"expected {type_} but found '{t.val}'", t.line, "E106")
        return t
    def skip_newlines(self):
        while self.peek().type=="NEWLINE": self.next()

    def parse(self):
        body = self.parse_block(top=True)
        return N("program", 1, body=body)

    def parse_block(self, top=False):
        stmts = []
        self.skip_newlines()
        while True:
            t = self.peek()
            if t.type in ("EOF","DEDENT"): break
            stmts.append(self.parse_stmt())
            self.skip_newlines()
        return stmts

    def parse_indented_block(self, line):
        self.expect("NEWLINE")
        self.expect("INDENT")
        body = self.parse_block()
        self.expect("DEDENT")
        return body

    def parse_stmt(self):
        t = self.peek()
        if t.type=="KW" and t.val=="show":
            self.next(); exprs=[self.parse_expr()]
            while self.at_op(","): self.next(); exprs.append(self.parse_expr())
            return N("show", t.line, exprs=exprs)
        if t.type=="KW" and t.val=="make":
            self.next(); name=self.expect("NAME").val
            self.expect_op("("); params=[]; ptypes={}
            if not self.at_op(")"):
                while True:
                    p=self.expect("NAME").val; params.append(p)
                    if self.at_op(":"):
                        self.next(); ptypes[p]=self.expect("NAME").val
                    if self.at_op(","): self.next(); continue
                    break
            self.expect_op(")"); self.expect_op(":")
            body=self.parse_indented_block(t.line)
            return N("make", t.line, name=name, params=params, ptypes=ptypes, body=body)
        if t.type=="KW" and t.val=="give":
            self.next()
            val=None if self.peek().type=="NEWLINE" else self.parse_expr()
            return N("give", t.line, val=val)
        if t.type=="KW" and t.val=="when":
            self.next(); cond=self.parse_expr(); self.expect_op(":")
            body=self.parse_indented_block(t.line)
            other=[]
            self.skip_newlines()
            if self.at_kw("else"):
                et=self.next()
                if self.at_kw("when"):
                    # else when ... — a chained condition, same line
                    other=[self.parse_stmt()]
                else:
                    self.expect_op(":"); other=self.parse_indented_block(et.line)
            return N("when", t.line, cond=cond, body=body, other=other)
        if t.type=="KW" and t.val=="repeat":
            self.next()
            if not self.at_kw("when"): raise SagionError("repeat needs 'when' — e.g. repeat when x < 10:", t.line, "E103")
            self.next(); cond=self.parse_expr(); self.expect_op(":")
            body=self.parse_indented_block(t.line)
            return N("repeat_when", t.line, cond=cond, body=body)
        if t.type=="KW" and t.val in ("stop","skip"):
            self.next(); return N(t.val, t.line)
        if t.type=="KW" and t.val=="loop":
            self.next()
            # loop NAME in expr:   OR   loop expr times:
            save=self.pos
            if self.peek().type=="NAME":
                var=self.next().val
                if self.at_kw("in"):
                    self.next(); it=self.parse_expr(); self.expect_op(":")
                    body=self.parse_indented_block(t.line)
                    return N("loop_in", t.line, var=var, it=it, body=body)
                self.pos=save
            count=self.parse_expr()
            if not self.at_kw("times"): raise SagionError("a loop needs 'times' or 'in' — e.g. loop 5 times: / loop x in items:", t.line)
            self.next(); self.expect_op(":")
            body=self.parse_indented_block(t.line)
            return N("loop_times", t.line, count=count, body=body)
        if t.type=="KW" and t.val=="kind":
            self.next(); name=self.expect("NAME").val; self.expect_op(":")
            body=self.parse_indented_block(t.line)
            methods={}
            for s in body:
                if s.kind!="make": raise SagionError("inside a kind, only 'make' methods belong", s.line)
                methods[s.name]=s
            return N("kind", t.line, name=name, methods=methods)
        if t.type=="KW" and t.val=="attempt":
            self.next(); self.expect_op(":")
            body=self.parse_indented_block(t.line)
            err_name=None; handler=[]
            self.skip_newlines()
            if self.at_kw("failed"):
                ft=self.next()
                if self.peek().type=="NAME": err_name=self.next().val
                self.expect_op(":"); handler=self.parse_indented_block(ft.line)
            return N("attempt", t.line, body=body, err_name=err_name, handler=handler)
        if t.type=="KW" and t.val=="use":
            self.next(); mod=self.expect("NAME").val
            return N("use", t.line, mod=mod)
        # annotated assignment:  name: type = expr
        if (t.type=="NAME" and self.pos+3 < len(self.toks)
            and self.toks[self.pos+1].type=="OP" and self.toks[self.pos+1].val==":"
            and self.toks[self.pos+2].type=="NAME"
            and self.toks[self.pos+3].type=="OP" and self.toks[self.pos+3].val=="="):
            name=self.next().val; self.next(); vtype=self.next().val; self.next()
            val=self.parse_expr()
            return N("assign", t.line, target=N("name", t.line, name=name), op="=", val=val, vtype=vtype)
        # assignment or expression statement
        expr=self.parse_expr()
        if self.at_op("=") or self.at_op("+=") or self.at_op("-=") or self.at_op("*=") or self.at_op("/="):
            op=self.next().val
            if expr.kind not in ("name","index","attr"): raise SagionError("you can only assign to a name, item or field", t.line, "E107")
            root = expr
            while root.kind in ("index","attr"): root = root.obj
            if root.kind != "name": raise SagionError("you can only assign into something held by a name", t.line, "E107")
            val=self.parse_expr()
            return N("assign", t.line, target=expr, op=op, val=val)
        return N("expr_stmt", t.line, val=expr)

    # expressions, lowest to highest precedence
    def parse_expr(self): return self.parse_or()
    def parse_or(self):
        n=self.parse_and()
        while self.at_kw("or"): t=self.next(); n=N("bin",t.line,op="or",l=n,r=self.parse_and())
        return n
    def parse_and(self):
        n=self.parse_cmp()
        while self.at_kw("and"): t=self.next(); n=N("bin",t.line,op="and",l=n,r=self.parse_cmp())
        return n
    def parse_cmp(self):
        n=self.parse_add()
        if self.peek().type=="OP" and self.peek().val in ("==","!=",">","<",">=","<="):
            t=self.next(); n=N("bin",t.line,op=t.val,l=n,r=self.parse_add())
            if self.peek().type=="OP" and self.peek().val in ("==","!=",">","<",">=","<="):
                raise SagionError("comparisons don't chain in Sagion — combine them with 'and'", t.line, "E105")
        return n
    def parse_add(self):
        n=self.parse_mul()
        while self.peek().type=="OP" and self.peek().val in ("+","-"):
            t=self.next(); n=N("bin",t.line,op=t.val,l=n,r=self.parse_mul())
        return n
    def parse_mul(self):
        n=self.parse_unary()
        while self.peek().type=="OP" and self.peek().val in ("*","/","%"):
            t=self.next(); n=N("bin",t.line,op=t.val,l=n,r=self.parse_unary())
        return n
    def parse_unary(self):
        t=self.peek()
        if t.type=="OP" and t.val=="-": self.next(); return N("un",t.line,op="-",v=self.parse_unary())
        if t.type=="KW" and t.val=="not": self.next(); return N("un",t.line,op="not",v=self.parse_unary())
        return self.parse_postfix()
    def parse_postfix(self):
        n=self.parse_atom()
        while True:
            if self.at_op("("):
                self.next(); args=[]
                if not self.at_op(")"):
                    args.append(self.parse_expr())
                    while self.at_op(","): self.next(); args.append(self.parse_expr())
                self.expect_op(")"); n=N("call",n.line,fn=n,args=args)
            elif self.at_op("["):
                self.next(); idx=self.parse_expr(); self.expect_op("]"); n=N("index",n.line,obj=n,idx=idx)
            elif self.at_op("."):
                self.next()
                at=self.peek()
                if at.type in ("NAME","KW"): attr=self.next().val  # module members may share a keyword's spelling, e.g. web.fetch
                else: raise SagionError(f"expected a name after '.' but found '{at.val}'", at.line, "E104")
                n=N("attr",n.line,obj=n,attr=attr)
            else: break
        return n
    def parse_atom(self):
        t=self.next()
        if t.type=="NUMBER": return N("num",t.line,val=t.val)
        if t.type=="STRING": return N("str",t.line,val=t.val)
        if t.type=="NAME": return N("name",t.line,name=t.val)
        if t.type=="KW":
            if t.val=="true": return N("bool",t.line,val=True)
            if t.val=="false": return N("bool",t.line,val=False)
            if t.val=="none": return N("none",t.line)
            if t.val=="ask":
                prompt=self.next()
                if prompt.type!="STRING": raise SagionError('ask needs a question in quotes — e.g. ask "Your name?"', t.line)
                return N("ask",t.line,prompt=prompt.val)
            if t.val=="fetch":
                url=self.next()
                if url.type!="STRING": raise SagionError('fetch needs a web address in quotes', t.line)
                if not self.at_kw("as"): raise SagionError("fetch needs 'as json' — e.g. fetch \"https://...\" as json", t.line)
                self.next()
                if not self.at_kw("json"): raise SagionError("for now fetch supports 'as json'", t.line)
                self.next(); return N("fetch",t.line,url=url.val)
            raise SagionError(f"'{t.val}' can't start a value here", t.line)
        if t.type=="OP" and t.val=="(":
            n=self.parse_expr(); self.expect_op(")"); return n
        if t.type=="OP" and t.val=="[":
            items=[]
            if not self.at_op("]"):
                items.append(self.parse_expr())
                while self.at_op(","): self.next(); items.append(self.parse_expr())
            self.expect_op("]"); return N("list",t.line,items=items)
        if t.type=="OP" and t.val=="{":
            pairs=[]
            if not self.at_op("}"):
                k=self.parse_expr(); self.expect_op(":"); v=self.parse_expr(); pairs.append((k,v))
                while self.at_op(","):
                    self.next(); k=self.parse_expr(); self.expect_op(":"); v=self.parse_expr(); pairs.append((k,v))
            self.expect_op("}"); return N("dict",t.line,pairs=pairs)
        raise SagionError(f"unexpected '{t.val}'", t.line)

# ---------------- INTERPRETER ----------------
class GiveSignal(Exception):
    def __init__(self, val): self.val = val
class BreakSignal(Exception): pass
class ContinueSignal(Exception): pass

class SagionFunction:
    def __init__(self, name, params, body, env, ptypes=None): self.name, self.params, self.body, self.env, self.ptypes = name, params, body, env, (ptypes or {})

def type_name_of(v):
    if isinstance(v, bool): return "bool"
    if isinstance(v, (int, float)): return "num"
    if isinstance(v, str): return "text"
    if isinstance(v, list): return "list"
    if isinstance(v, dict): return "dict"
    if v is None: return "none"
    return "thing"

def _num(v):
    try: return float(v) if "." in str(v) else int(v)
    except (ValueError, TypeError): raise SagionError(f"num can't read '{v}' as a number", None, "E303")

def _sqrt(v):
    if isinstance(v, (int, float)) and v < 0: raise SagionError("sqrt needs a number that is 0 or more", None, "E303")
    return math.sqrt(v)

def check_type(val, want, ctx, line):
    if want in (None, "any"): return
    got = type_name_of(val)
    if got != want: raise SagionError(f"{ctx} needs to be a {want}, but it is a {got}", line, "E302")

class SagionClass:
    def __init__(self, name, methods, env): self.name, self.methods, self.env = name, methods, env

class SagionInstance:
    def __init__(self, cls): self.cls, self.fields = cls, {}
    def __repr__(self): return f"<{self.cls.name} {self.fields}>"

class SagionBoundMethod:
    def __init__(self, inst, fn): self.inst, self.fn = inst, fn

import os
MODULE_DIRS = [os.getcwd(), os.path.join(os.getcwd(), "lib")]

class Env:
    def __init__(self, parent=None): self.vars, self.parent, self.labels = {}, parent, {}
    def find_label(self, name):
        if name in self.labels: return self.labels[name]
        return self.parent.find_label(name) if self.parent else None
    def get(self, name, line):
        if name in self.vars: return self.vars[name]
        if self.parent: return self.parent.get(name, line)
        if name in ("read", "write"):
            raise SagionError(f"'{name}' moved — write: use file, then file.{name}(...)", line, "E403")
        raise SagionError(f"'{name}' isn't made yet. Make it before you use it.", line, "E201")
    def set(self, name, val): self.vars[name] = val
    def find(self, name):
        if name in self.vars: return self
        return self.parent.find(name) if self.parent else None

def fmt(v, _seen=None):
    if v is True: return "true"
    if v is False: return "false"
    if v is None: return "none"
    if isinstance(v, float):
        if v != v: return "nan"
        if v in (float("inf"), float("-inf")): return "inf" if v > 0 else "-inf"
        if v.is_integer() and -9223372036854775808.0 <= v < 9223372036854775808.0: return str(int(v))
    if isinstance(v, (list, dict, SagionInstance)):
        _seen = _seen if _seen is not None else set()
        if id(v) in _seen: return "..."
        _seen = _seen | {id(v)}
        if isinstance(v, list): return "[" + ", ".join(fmt(x, _seen) for x in v) + "]"
        if isinstance(v, dict): return "{" + ", ".join(f"{k}: {fmt(x, _seen)}" for k, x in v.items()) + "}"
        return v.cls.name + "(" + ", ".join(f"{k}={fmt(x, _seen)}" for k, x in v.fields.items()) + ")"
    return str(v)

def truthy(v): return bool(v)

def _fetch_json(url):
    import urllib.request, json as _json
    class _NoDowngrade(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if req.full_url.startswith("https://") and newurl.startswith("http://"):
                raise ValueError("https to http redirect refused")
            return super().redirect_request(req, fp, code, msg, headers, newurl)
    opener = urllib.request.build_opener(_NoDowngrade)
    try:
        with opener.open(url, timeout=10) as r:
            data = r.read(16 * 1024 * 1024 + 1)
            if len(data) > 16 * 1024 * 1024: raise ValueError("response too large (16 MiB cap)")
            return _json.loads(data.decode())
    except Exception as e: raise SagionError(f"fetch failed — {e}", None, "E401")

def _read_file(p):
    try: return open(p).read()
    except Exception as e: raise SagionError(f"could not read '{p}' — {e}", None, "E402")

def _write_file(p, txt):
    try:
        open(p, "w").write(str(txt)); return None
    except Exception as e: raise SagionError(f"could not write '{p}' — {e}", None, "E402")

def _push(lst, val):
    # push(list, value): appends in place (aliases see it, exactly
    # like index assignment) and gives back none (SPEC SS5b).
    if not isinstance(lst, list):
        raise SagionError("push() needs a list first", None, "E304")
    lst.append(val)
    return None

def _sys_error(txt):
    # Any value, formatted exactly like text(v) / show (SPEC SS5c).
    print(fmt(txt), file=sys.stderr); return None

def _sys_env(name):
    # sys.env(name): allowlisted only (SPEC SS5c). Default: SAGION_HOME
    # alone; the user widens via SAGION_ENV_ALLOW=name1,name2 (launcher
    # --allow-env). A library cannot read secrets the user never granted.
    import os as _os
    name = str(name)
    allow = {"SAGION_HOME", "SAGION_TRUSTED_STDLIB"} | {x for x in _os.environ.get("SAGION_ENV_ALLOW", "").split(",") if x}
    if name not in allow: return None
    return _os.environ.get(name)

def _sys_exit(code):
    # SystemExit is not an Exception, so attempt/failed cannot catch it:
    # sys.exit always leaves the program (Stage 4 slice 3, F3/F4).
    if isinstance(code, bool):
        code = int(code)
    if not isinstance(code, (int, float)):
        raise SagionError("sys.exit needs a num code", None, "E304")
    if isinstance(code, float) and not (-9223372036854775808.0 <= code < 9223372036854775808.0):
        raise SagionError("sys.exit code is out of range", None, "E304")
    if isinstance(code, int) and not (-9223372036854775808 <= code < 9223372036854775808):
        raise SagionError("sys.exit code is out of range", None, "E304")
    raise SystemExit(int(code))

# Built-in gated modules (SPEC.md Decision 4): power lives behind `use`.
# "sys" is built per-interpreter in exec_stmt (it closes over argv).
BUILTIN_MODULES = {
    "web": {"fetch": _fetch_json},
    "file": {"read": _read_file, "write": _write_file},
}

def _code(v):
    if not isinstance(v, str) or len(v) < 1:
        raise SagionError("code() needs a character", None, "E304")
    return ord(v[0])

def _char(n):
    if isinstance(n, bool) or not isinstance(n, (int, float)) or n < 0 or n > 255:
        raise SagionError("char() needs a number from 0 to 255", None, "E304")
    return chr(int(n))

def _fail(msg):
    raise SagionError(fmt(msg), None, "E406")

def _kind_of(v):
    if v is None: return "none"
    if isinstance(v, bool): return "bool"
    if isinstance(v, (int, float)): return "num"
    if isinstance(v, str): return "text"
    if isinstance(v, list): return "list"
    if isinstance(v, dict): return "dict"
    return "kind"

BUILTINS = {
    "len": len,
    "text": lambda v: fmt(v),
    "num": _num,
    "sum": lambda v: sum(v),
    "min": lambda *a: min(*a),
    "max": lambda *a: max(*a),
    "round": round, "abs": abs, "sqrt": _sqrt, "floor": math.floor, "ceil": math.ceil,
    "upper": lambda s: str(s).upper(), "lower": lambda s: str(s).lower(),
    "join": lambda sep, lst: str(sep).join(fmt(x) for x in lst),
    "range_list": lambda n: list(range(int(n))),
    "range": lambda n: list(range(int(n))),
    "contains": lambda c, part: part in c,
    "starts_with": lambda s, part: str(s).startswith(str(part)),
    "split": lambda sep, s: str(s).split(str(sep)),
    "lines": lambda s: str(s).splitlines(),
    "has": lambda s, part: str(part) in str(s),
    "trim": lambda s: str(s).strip(),
    "replace": lambda s, a, b: str(s).replace(str(a), str(b)),
    "starts": lambda s, part: str(s).startswith(str(part)),
    "push": _push,
    "kind_of": _kind_of,
    "code": _code,
    "char": _char,
    "fail": _fail,
}

class Interpreter:
    def __init__(self, args=None):
        self.global_env = Env(); self.loading = set(); self.dir_stack = [os.getcwd()]
        self.args = list(args) if args else []
    def run(self, node): self.exec_block(node.body, self.global_env)
    def exec_block(self, body, env):
        for s in body: self.exec_stmt(s, env)
    def exec_stmt(self, s, env):
        k = s.kind
        if k == "kind":
            methods = {name: SagionFunction(name, m.params, m.body, env, m.ptypes) for name, m in s.methods.items()}
            env.set(s.name, SagionClass(s.name, methods, env)); return
        if k == "attempt":
            try: self.exec_block(s.body, env)
            except (GiveSignal, BreakSignal, ContinueSignal): raise
            except Exception as e:
                child = Env(env)
                if s.err_name: child.set(s.err_name, str(e))
                self.exec_block(s.handler, child)
            return
        if k == "use":
            if s.mod == "sys":
                env.set("sys", {"args": lambda: list(self.args),
                                "error": _sys_error, "exit": _sys_exit,
                                "env": _sys_env}); return
            if s.mod in BUILTIN_MODULES:
                env.set(s.mod, dict(BUILTIN_MODULES[s.mod])); return
            path = None
            cur = self.dir_stack[-1]
            search = []
            dirs = [cur, os.path.join(cur, "lib"), os.getcwd(), os.path.join(os.getcwd(), "lib")]
            home = os.environ.get("SAGION_HOME")
            if home and os.environ.get("SAGION_TRUSTED_STDLIB") == "1":
                dirs.insert(0, os.path.join(home, "lib"))
            elif home: dirs.append(os.path.join(home, "lib"))
            for d in dirs:
                if d not in search: search.append(d)
            for d in search:
                cand = os.path.join(d, s.mod + ".sion")
                if os.path.exists(cand): path = cand; break
            if not path: raise SagionError(f"I can't find a module named '{s.mod}' — looked beside the importing file, in its lib/, in the working folder, and in $SAGION_HOME/lib", s.line, "E405")
            if s.mod in self.loading: raise SagionError(f"module '{s.mod}' is trying to use itself — module cycles aren't allowed", s.line, "E404")
            with open(path) as f: src = f.read()
            mod_env = Env()
            self.loading.add(s.mod); self.dir_stack.append(os.path.dirname(os.path.abspath(path)))
            try: self.exec_block(Parser(tokenize(src)).parse().body, mod_env)
            finally: self.loading.discard(s.mod); self.dir_stack.pop()
            env.set(s.mod, mod_env.vars); return
        if k == "show":
            print(" ".join(fmt(self.eval(e, env)) for e in s.exprs)); return
        if k == "make":
            env.set(s.name, SagionFunction(s.name, s.params, s.body, env, s.ptypes)); return
        if k == "give": raise GiveSignal(self.eval(s.val, env) if s.val else None)
        if k == "when":
            self.exec_block(s.body if truthy(self.eval(s.cond, env)) else s.other, env); return
        if k == "stop": raise BreakSignal()
        if k == "skip": raise ContinueSignal()
        if k == "repeat_when":
            while truthy(self.eval(s.cond, env)):
                try: self.exec_block(s.body, env)
                except ContinueSignal: continue
                except BreakSignal: break
            return
        if k == "loop_times":
            cnt = self.eval(s.count, env)
            if isinstance(cnt, bool) or not isinstance(cnt, (int, float)):
                raise SagionError(f"loop needs a number of times, not a {type_name_of(cnt)}", s.line, "E204")
            for _ in range(max(0, int(cnt))):
                try: self.exec_block(s.body, env)
                except ContinueSignal: continue
                except BreakSignal: break
            return
        if k == "loop_in":
            it = self.eval(s.it, env)
            if not isinstance(it, (list, str, dict)):
                raise SagionError(f"can't loop over a {type_name_of(it)} — loop works on a list, text, or data", s.line, "E204")
            for item in it:
                child = Env(env); child.set(s.var, item)
                try: self.exec_block(s.body, child)
                except ContinueSignal: continue
                except BreakSignal: break
            return
        if k == "assign":
            val = self.eval(s.val, env)
            if s.op != "=":
                cur = self.eval(s.target, env)
                val = self.apply(s.op[0], cur, val, s.line)
            if getattr(s, "vtype", None) and s.target.kind == "name":
                check_type(val, s.vtype, f"'{s.target.name}'", s.line)
                holder = env.find(s.target.name)
                (holder or env).labels[s.target.name] = s.vtype
            self.assign(s.target, val, env, s.line); return
        if k == "expr_stmt": self.eval(s.val, env); return
        raise SagionError(f"I don't know how to run '{k}' yet", s.line)
    def call_bound(self, bound, args, line):
        fn = bound.fn
        if len(args) != len(fn.params): raise SagionError(f"'{fn.name}' needs {len(fn.params)} values, got {len(args)}", line, "E206")
        child = Env(fn.env); child.set("this", bound.inst)
        for p, a in zip(fn.params, args):
            if p in fn.ptypes: check_type(a, fn.ptypes[p], f"'{p}' in '{fn.name}'", line)
            child.set(p, a)
        try: self.exec_block(fn.body, child)
        except GiveSignal as g: return g.val
        except (BreakSignal, ContinueSignal): raise SagionError("'stop' and 'skip' belong to a loop in the same make — they can't cross into another make", line, "E501")
        return None
    def assign(self, target, val, env, line):
        if target.kind == "name":
            if target.name == "this": raise SagionError("you can't reassign 'this' — it is the thing itself", line, "E208")
            lab = env.find_label(target.name)
            if lab: check_type(val, lab, f"'{target.name}'", line)
            holder = env.find(target.name)
            (holder or env).set(target.name, val); return
        if target.kind == "index":
            obj = self.eval(target.obj, env); idx = self.eval(target.idx, env)
            if isinstance(obj, dict) and not isinstance(idx, (str, int, float, bool)):
                raise SagionError("data keys must be text, a number, or true/false", line, "E209")
            try: obj[idx] = val
            except IndexError: raise SagionError(f"index {idx} is out of range", line, "E203")
            except TypeError: raise SagionError(f"a {type_name_of(obj)} can't be indexed like that", line, "E203")
            return
        if target.kind == "attr":
            obj = self.eval(target.obj, env)
            if isinstance(obj, dict): obj[target.attr] = val; return
            if isinstance(obj, SagionInstance): obj.fields[target.attr] = val; return
            raise SagionError("that value has no fields to set", line)
        raise SagionError("can't assign to that", line)
    def apply(self, op, l, r, line):
        try:
            if op == "+":
                if isinstance(l, str) or isinstance(r, str): return fmt(l) + fmt(r)
                if isinstance(l, list) and isinstance(r, list): return l + r
                return l + r
            if op == "-": return l - r
            if op == "*":
                if isinstance(l, str) and isinstance(r, (int, float)): return l * int(r)
                return l * r
            if op == "/": return l / r
            if op == "%": return l % r
            if op == "==": return l == r
            if op == "!=": return l != r
            if op == ">": return l > r
            if op == "<": return l < r
            if op == ">=": return l >= r
            if op == "<=": return l <= r
        except ZeroDivisionError: raise SagionError("division by zero", line, "E301")
        except TypeError: raise SagionError(f"those values can't be combined with '{op}' — check the types on both sides", line, "E305")
        except Exception as e: raise SagionError(str(e), line)
        raise SagionError(f"unknown operator {op}", line)
    def interpolate(self, text, env, line):
        out, i = "", 0
        while i < len(text):
            if text.startswith("{{", i): out += "{"; i += 2; continue
            if text.startswith("}}", i): out += "}"; i += 2; continue
            if text[i] == "{" :
                # find the matching } — braces nest, quotes hide braces
                depth, j, in_str = 0, i, False
                while j < len(text):
                    c = text[j]
                    if in_str:
                        if c == '"': in_str = False
                    elif c == '"': in_str = True
                    elif c == "{": depth += 1
                    elif c == "}":
                        depth -= 1
                        if depth == 0: break
                    j += 1
                if j >= len(text): out += text[i]; i += 1; continue
                expr_src = text[i+1:j].strip()
                # tiny evaluator for a name / dotted / indexed path inside { }
                val = env.get(expr_src.split(".")[0].split("[")[0], line)
                rest = expr_src[len(expr_src.split(".")[0].split("[")[0]):]
                # handle .attr and [idx] chains simply
                cur = val; k = 0
                while k < len(rest):
                    if rest[k] == ".": 
                        m = k+1
                        while m < len(rest) and (rest[m].isalnum() or rest[m]=="_"): m += 1
                        cur = cur[rest[k+1:m]] if isinstance(cur, dict) else getattr(cur, rest[k+1:m]); k = m
                    elif rest[k] == "[":
                        m = rest.find("]", k); cur = cur[int(rest[k+1:m])]; k = m+1
                    else: k += 1
                out += fmt(cur); i = j + 1
            else: out += text[i]; i += 1
        return out
    def eval(self, n, env):
        k = n.kind
        if k == "num": return n.val
        if k == "bool": return n.val
        if k == "none": return None
        if k == "str": return self.interpolate(n.val, env, n.line)
        if k == "name":
            if n.name in BUILTINS and env.find(n.name) is None: return BUILTINS[n.name]
            return env.get(n.name, n.line)
        if k == "list": return [self.eval(x, env) for x in n.items]
        if k == "dict": return {self.eval(a, env): self.eval(b, env) for a, b in n.pairs}
        if k == "un":
            v = self.eval(n.v, env); return -v if n.op == "-" else (not truthy(v))
        if k == "bin":
            if n.op == "and": return truthy(self.eval(n.l, env)) and truthy(self.eval(n.r, env))
            if n.op == "or": return truthy(self.eval(n.l, env)) or truthy(self.eval(n.r, env))
            return self.apply(n.op, self.eval(n.l, env), self.eval(n.r, env), n.line)
        if k == "index":
            obj = self.eval(n.obj, env); idx = self.eval(n.idx, env)
            try: return obj[idx]
            except KeyError: raise SagionError(f"this data has no '{idx}'", n.line, "E202")
            except IndexError: raise SagionError(f"index {idx} is out of range", n.line, "E203")
            except TypeError: raise SagionError(f"a {type_name_of(obj)} can't be indexed like that", n.line, "E203")
        if k == "attr":
            obj = self.eval(n.obj, env)
            if isinstance(obj, SagionInstance):
                if n.attr in obj.fields: return obj.fields[n.attr]
                if n.attr in obj.cls.methods: return SagionBoundMethod(obj, obj.cls.methods[n.attr])
                raise SagionError(f"this {obj.cls.name} has no '{n.attr}'", n.line, "E202")
            if isinstance(obj, dict):
                if n.attr not in obj: raise SagionError(f"this data has no '{n.attr}'", n.line, "E202")
                return obj[n.attr]
            return getattr(obj, n.attr)
        if k == "ask":
            try: return input(n.prompt + " ")
            except EOFError: raise SagionError("ask reached the end of the input", n.line, "E407")
        if k == "fetch":
            raise SagionError("fetch now lives behind a door — write: use web, then web.fetch(\"...\")", n.line, "E403")
        if k == "call":
            fn = self.eval(n.fn, env); args = [self.eval(a, env) for a in n.args]
            if isinstance(fn, SagionClass):
                inst = SagionInstance(fn)
                if "start" in fn.methods:
                    self.call_bound(SagionBoundMethod(inst, fn.methods["start"]), args, n.line)
                elif args: raise SagionError(f"'{fn.name}' has no start method, so it takes no values", n.line, "E205")
                return inst
            if isinstance(fn, SagionBoundMethod):
                return self.call_bound(fn, args, n.line)
            if isinstance(fn, SagionFunction):
                if len(args) != len(fn.params): raise SagionError(f"'{fn.name}' needs {len(fn.params)} values, got {len(args)}", n.line, "E206")
                child = Env(fn.env)
                for p, a in zip(fn.params, args):
                    if p in fn.ptypes: check_type(a, fn.ptypes[p], f"'{p}' in '{fn.name}'", n.line)
                    child.set(p, a)
                try: self.exec_block(fn.body, child)
                except GiveSignal as g: return g.val
                except (BreakSignal, ContinueSignal): raise SagionError("'stop' and 'skip' belong to a loop in the same make — they can't cross into another make", n.line, "E501")
                return None
            if callable(fn):
                try: return fn(*args)
                except SagionError as e:
                    if e.line is None and e.code:
                        raise SagionError(e.msg, n.line, e.code)
                    raise
                except TypeError: raise SagionError("a builtin got the wrong number or kind of values", n.line, "E304")
                except Exception as e: raise SagionError(str(e), n.line, "E304")
            raise SagionError("that isn't something you can run", n.line, "E207")
        raise SagionError(f"I don't know how to work out '{k}' yet", n.line)

def run_source(source, label="<sagion>", base_dir=None, args=None):
    try:
        ast = Parser(tokenize(source)).parse()
        interp = Interpreter(args)
        if base_dir: interp.dir_stack = [base_dir]
        interp.run(ast)
    except SagionError as e:
        print(f"Sagion error in {label}: {e}", file=sys.stderr); return 1
    except GiveSignal:
        print(f"Sagion error in {label}: [E102] 'give' can only be used inside a make", file=sys.stderr); return 1
    except (BreakSignal, ContinueSignal):
        print(f"Sagion error in {label}: [E501] 'stop' and 'skip' can only be used inside a loop", file=sys.stderr); return 1
    except RecursionError:
        print(f"Sagion error in {label}: [E900] the program recursed too deeply for the seed engine", file=sys.stderr); return 1
    except Exception as e:
        print(f"Sagion error in {label}: [E900] unexpected problem in the seed engine — {e}", file=sys.stderr); return 1
    return 0

def repl():
    print(f"Sagion {VERSION} — by Samiul Haque Samir. Type Sagion code, 'exit' to stop.")
    buf = ""
    while True:
        try: line = input("sagion> " if not buf else "...> ")
        except EOFError: break
        if line.strip() == "exit": break
        buf += line + "\n"
        if line.strip() == "" or not line.startswith((" ", "\t")):
            if buf.strip(): run_source(buf); buf = ""

def main(argv):
    if len(argv) >= 2 and argv[1] == "--version":
        print(f"Sagion {VERSION}"); return 0
    if len(argv) >= 3 and argv[1] == "run":
        with open(argv[2]) as f: return run_source(f.read(), argv[2], os.path.dirname(os.path.abspath(argv[2])), argv[3:])
    if len(argv) >= 2 and argv[1].endswith(".sion"):
        with open(argv[1]) as f: return run_source(f.read(), argv[1], os.path.dirname(os.path.abspath(argv[1])), argv[2:])
    if len(argv) == 1: repl(); return 0
    print("Use:  sagion run yourfile.sion    |    python3 sagion.py  (for the live REPL)"); return 2

if __name__ == "__main__":
    sys.exit(main(sys.argv))
