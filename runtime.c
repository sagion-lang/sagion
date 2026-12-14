/* Sagion native runtime — Stage 3 slice 1.
   Reference-counted strings and number-lists (SPEC.md §1: deterministic RC).
   Every heap value starts with a refcount as its first field. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <math.h>
#include <stdint.h>
#include <inttypes.h>
#ifndef SAGION_WASM
#include <setjmp.h>
#endif

typedef struct { int64_t rc; int64_t len; char data[]; } SagionStr;
/* items is a separate allocation (not inline): push() must grow a
   numeric list in place while aliases hold the same SagionList*,
   so growth reallocs only the items array, never the header. */
typedef struct { int64_t rc; int64_t len; int64_t cap; double* items; } SagionList;

/* ---------- errors (Sagion-style, coded, exit 1) ---------- */
#ifdef SAGION_WASM
/* wasm (WASI) profile: no setjmp/longjmp (needs the wasm exception
   proposal); attempt is E901 at compile time under --target wasm, so
   the handler stack is inert and every raise is uncaught. */
static int sagion_try_depth = 0;
#define sagion_try_enter() ((void*)0)
#define sagion_try_leave() ((void)0)
#define sagion_jb 0
#else
static jmp_buf sagion_jb[64];
static int sagion_try_depth = 0;
#endif
static char sagion_err_text_buf[1200];
#ifndef SAGION_WASM
void *sagion_try_enter(void) { return (void*)sagion_jb[sagion_try_depth++]; }
void sagion_try_leave(void) { sagion_try_depth--; }
#endif
int64_t sagion_try_depth_now(void) { return sagion_try_depth; }
void sagion_try_set_depth(int64_t d) { sagion_try_depth = (int)d; }
const char *sagion_err_text(void) { return sagion_err_text_buf; }
static char sagion_mod_stack[64][64];
static int64_t sagion_mod_depth = 0;
/* ---- frame registry: unwind releases for caught errors (slice 4) ---- */
typedef void (*SagionDecFn)(void*);
typedef struct { void** slot; SagionDecFn dec; } SagionSlotEnt;
#define SAGION_FRAME_MAXSLOTS 96
#define SAGION_FRAME_MAXDEPTH 256
typedef struct { int n; int64_t try_td; int64_t mod_td; SagionSlotEnt ents[SAGION_FRAME_MAXSLOTS]; } SagionFrame;
static SagionFrame sagion_frames[SAGION_FRAME_MAXDEPTH];
static int sagion_frame_depth = 0;
void sagion_frame_push(void) {
    if (sagion_frame_depth >= SAGION_FRAME_MAXDEPTH) return;
    SagionFrame* f = &sagion_frames[sagion_frame_depth++];
    f->n = 0; f->try_td = sagion_try_depth; f->mod_td = sagion_mod_depth;
}
void sagion_frame_pop(void) { if (sagion_frame_depth > 0) sagion_frame_depth--; }
void sagion_frame_track(void** slot, void* dec) {
    if (sagion_frame_depth <= 0) return;
    SagionFrame* f = &sagion_frames[sagion_frame_depth - 1];
    if (f->n >= SAGION_FRAME_MAXSLOTS) return;
    f->ents[f->n].slot = slot; f->ents[f->n].dec = (SagionDecFn)dec; f->n++;
}
static void sagion_unwind_to(int64_t handler_td) {
    while (sagion_frame_depth > 0) {
        SagionFrame* f = &sagion_frames[sagion_frame_depth - 1];
        if (f->try_td <= handler_td) break;
        for (int i = f->n - 1; i >= 0; i--) {
            void* v = *f->ents[i].slot;
            if (v) f->ents[i].dec(v);
        }
        sagion_mod_depth = f->mod_td;
        sagion_frame_depth--;
    }
}
void sagion_raise(int64_t line, const char* code, const char* msg) {
    if (sagion_try_depth > 0) {
        snprintf(sagion_err_text_buf, sizeof sagion_err_text_buf, "Line %" PRId64 " [%s] \u2014 %s", line, code, msg);
        sagion_try_depth--;
        sagion_unwind_to(sagion_try_depth);
#ifndef SAGION_WASM
        longjmp(sagion_jb[sagion_try_depth], 1);
#endif
    }
    fprintf(stderr, "Sagion error: Line %" PRId64 " [%s] — %s\n", line, code, msg);
    exit(1);
}
void sagion_err_div0(int64_t line) { sagion_raise(line, "E301", "division by zero"); }
void sagion_err_index(int64_t line) { sagion_raise(line, "E203", "index out of range"); }
void sagion_err_msg(int64_t line, const char* code, const char* msg) { sagion_raise(line, code, msg); }

/* ---------- strings ---------- */
SagionStr* sagion_str_new(const char* s, int64_t len) {
    SagionStr* r = (SagionStr*)malloc(sizeof(SagionStr) + len + 1);
    r->rc = 1; r->len = len;
    memcpy(r->data, s, len); r->data[len] = 0;
    return r;
}
SagionStr* sagion_str_concat(SagionStr* a, SagionStr* b) {
    SagionStr* r = (SagionStr*)malloc(sizeof(SagionStr) + a->len + b->len + 1);
    r->rc = 1; r->len = a->len + b->len;
    memcpy(r->data, a->data, a->len);
    memcpy(r->data + a->len, b->data, b->len);
    r->data[r->len] = 0;
    return r;
}
int64_t sagion_str_eq(SagionStr* a, SagionStr* b) {
    return a->len == b->len && memcmp(a->data, b->data, a->len) == 0;
}
int64_t sagion_str_len(SagionStr* a) { return a->len; }
void sagion_str_incref(SagionStr* a) { if (a) a->rc++; }
void sagion_str_decref(SagionStr* a) { if (a && --a->rc == 0) free(a); }

/* Cast sweep: float->int64 only inside [-2^63, 2^63); outside is UB. */
static int sagion_i64_safe(double v) { return isfinite(v) && v >= -9223372036854775808.0 && v < 9223372036854775808.0; }
static int64_t sagion_f2i(double v) { return sagion_i64_safe(v) ? (int64_t)v : 0; }

static void fmt_float(char* buf, double v) {
    /* Finite guard FIRST: casting inf/nan/huge to int64 is UB in C.
       Non-finite prints defined: inf / -inf / nan (seed parity). */
    if (!isfinite(v)) { strcpy(buf, isnan(v) ? "nan" : (v > 0 ? "inf" : "-inf")); return; }
    if (sagion_i64_safe(v) && v == (double)(int64_t)v) { sprintf(buf, "%" PRId64 "", (int64_t)v); return; }
    /* shortest representation that round-trips — matches Python str(float) */
    for (int p = 1; p <= 17; p++) {
        sprintf(buf, "%.*g", p, v);
        if (strtod(buf, NULL) == v) return;
    }
}
SagionStr* sagion_str_from_int(int64_t v) { char b[32]; sprintf(b, "%" PRId64 "", v); return sagion_str_new(b, strlen(b)); }
SagionStr* sagion_str_from_float(double v) { char b[64]; fmt_float(b, v); return sagion_str_new(b, strlen(b)); }
SagionStr* sagion_str_from_bool(int64_t v) { return sagion_str_new(v ? "true" : "false", v ? 4 : 5); }
double sagion_str_to_num(SagionStr* a) { return strtod(a->data, NULL); }
SagionStr* sagion_str_upper(SagionStr* a) {
    SagionStr* r = sagion_str_new(a->data, a->len);
    for (int64_t i = 0; i < r->len; i++) if (r->data[i] >= 'a' && r->data[i] <= 'z') r->data[i] -= 32;
    return r;
}
SagionStr* sagion_str_lower(SagionStr* a) {
    SagionStr* r = sagion_str_new(a->data, a->len);
    for (int64_t i = 0; i < r->len; i++) if (r->data[i] >= 'A' && r->data[i] <= 'Z') r->data[i] += 32;
    return r;
}

SagionStr* sagion_str_at(SagionStr* a, int64_t idx, int64_t line) {
    if (idx < 0) idx += a->len;
    if (idx < 0 || idx >= a->len) sagion_err_index(line);
    return sagion_str_new(a->data + idx, 1);
}
int64_t sagion_str_cmp(SagionStr* a, SagionStr* b) {
    int64_t n = a->len < b->len ? a->len : b->len;
    int c = memcmp(a->data, b->data, n);
    if (c) return c;
    return a->len - b->len;
}

/* ---------- number lists ---------- */
SagionList* sagion_list_new(void) {
    SagionList* r = (SagionList*)malloc(sizeof(SagionList));
    r->rc = 1; r->len = 0; r->cap = 4;
    r->items = (double*)malloc(4 * sizeof(double));
    return r;
}
/* Amortised O(1) append, in place: aliases sharing this header see
   the new element (push builtin, SPEC SS5b). Returns the same header
   so existing builder call sites can keep assigning the result. */
SagionList* sagion_list_push(SagionList* l, double v) {
    if (l->len == l->cap) {
        l->cap *= 2;
        l->items = (double*)realloc(l->items, l->cap * sizeof(double));
    }
    l->items[l->len++] = v;
    return l;
}
void sagion_list_append(SagionList* l, double v) { sagion_list_push(l, v); }
double sagion_list_get(SagionList* l, int64_t idx, int64_t line) {
    if (idx < 0) idx += l->len;
    if (idx < 0 || idx >= l->len) sagion_err_index(line);
    return l->items[idx];
}
void sagion_list_set(SagionList* l, int64_t idx, double v, int64_t line) {
    if (idx < 0) idx += l->len;
    if (idx < 0 || idx >= l->len) sagion_err_index(line);
    l->items[idx] = v;
}
int64_t sagion_list_len(SagionList* l) { return l->len; }
double sagion_list_sum(SagionList* l) { double s = 0; for (int64_t i = 0; i < l->len; i++) s += l->items[i]; return s; }
void sagion_list_incref(SagionList* l) { if (l) l->rc++; }
void sagion_list_decref(SagionList* l) { if (l && --l->rc == 0) { free(l->items); free(l); } }

/* ---------- printing (show) ---------- */
void sagion_print_int(int64_t v) { printf("%" PRId64 "", v); }
void sagion_print_float(double v) { char b[64]; fmt_float(b, v); printf("%s", b); }
void sagion_print_bool(int64_t v) { printf(v ? "true" : "false"); }
void sagion_print_text(SagionStr* a) { fwrite(a->data, 1, a->len, stdout); }
void sagion_print_none(void) { printf("none"); }
void sagion_print_list(SagionList* l) {
    printf("[");
    for (int64_t i = 0; i < l->len; i++) { if (i) printf(", "); sagion_print_float(l->items[i]); }
    printf("]");
}
SagionStr* sagion_str_from_list(SagionList* l) {
    char tmp[8192]; int off = 0;
    off += sprintf(tmp + off, "[");
    for (int64_t i = 0; i < l->len && off < 8000; i++) {
        if (i) off += sprintf(tmp + off, ", ");
        char b[64]; fmt_float(b, l->items[i]); off += sprintf(tmp + off, "%s", b);
    }
    sprintf(tmp + off, "]");
    return sagion_str_new(tmp, strlen(tmp));
}
void sagion_print_space(void) { printf(" "); }
void sagion_print_nl(void) { printf("\n"); }

/* ================= Stage 3 slice 2: boxed any, alist, dict ================= */
enum { T_NONE = 0, T_INT = 1, T_FLOAT = 2, T_TEXT = 3, T_BOOL = 4, T_LIST = 5, T_ALIST = 6, T_DICT = 7, T_OBJ = 8 };
typedef struct SagionVal { int64_t rc; int64_t tag; union { int64_t i; double f; void* p; } u; } SagionVal;
typedef struct SagionAList { int64_t rc; int64_t len; int64_t cap; SagionVal** items; } SagionAList;
typedef struct SagionDict { int64_t rc; int64_t len; int64_t cap; SagionVal** keys; SagionVal** vals; SagionVal** order; } SagionDict;

SagionVal* sagion_val_new(int64_t tag) { SagionVal* v = (SagionVal*)malloc(sizeof(SagionVal)); v->rc = 1; v->tag = tag; v->u.i = 0; return v; }
SagionVal* sagion_val_none(void) { return sagion_val_new(T_NONE); }
SagionVal* sagion_fetch_removed(int64_t line) { sagion_raise(line, "E403", "fetch now lives behind a door \u2014 write: use web, then web.fetch(\"https://...\")"); return NULL; }
SagionVal* sagion_val_int(int64_t x) { SagionVal* v = sagion_val_new(T_INT); v->u.i = x; return v; }
SagionVal* sagion_val_float(double x) { SagionVal* v = sagion_val_new(T_FLOAT); v->u.f = x; return v; }
SagionVal* sagion_val_bool(int64_t x) { SagionVal* v = sagion_val_new(T_BOOL); v->u.i = x; return v; }
SagionVal* sagion_val_text(SagionStr* s) { SagionVal* v = sagion_val_new(T_TEXT); v->u.p = s; return v; }
SagionVal* sagion_val_list(SagionList* l) { SagionVal* v = sagion_val_new(T_LIST); v->u.p = l; return v; }
SagionVal* sagion_val_alist(SagionAList* l) { SagionVal* v = sagion_val_new(T_ALIST); v->u.p = l; return v; }
SagionVal* sagion_val_dict(SagionDict* d) { SagionVal* v = sagion_val_new(T_DICT); v->u.p = d; return v; }

void sagion_val_incref(SagionVal* v) { if (v) v->rc++; }
void sagion_alist_incref(SagionAList* l) { if (l) l->rc++; }
void sagion_dict_incref(SagionDict* d) { if (d) d->rc++; }
void sagion_val_decref(SagionVal* v);
void sagion_obj_dec_any(void* p);
void sagion_alist_decref(SagionAList* l) {
    if (l && --l->rc == 0) { for (int64_t i = 0; i < l->len; i++) sagion_val_decref(l->items[i]); free(l->items); free(l); }
}
void sagion_dict_decref(SagionDict* d) {
    if (d && --d->rc == 0) {
        for (int64_t i = 0; i < d->len; i++) { sagion_val_decref(d->order[i]); }
        for (int64_t i = 0; i < d->cap; i++) if (d->keys[i]) { sagion_val_decref(d->keys[i]); sagion_val_decref(d->vals[i]); }
        free(d->keys); free(d->vals); free(d->order); free(d);
    }
}
void sagion_val_decref(SagionVal* v) {
    if (!v || --v->rc != 0) return;
    if (v->tag == T_TEXT) sagion_str_decref((SagionStr*)v->u.p);
    else if (v->tag == T_LIST) sagion_list_decref((SagionList*)v->u.p);
    else if (v->tag == T_ALIST) sagion_alist_decref((SagionAList*)v->u.p);
    else if (v->tag == T_DICT) sagion_dict_decref((SagionDict*)v->u.p);
    else if (v->tag == T_OBJ) sagion_obj_dec_any(v->u.p);
    free(v);
}

/* ---------- any-list ---------- */
SagionAList* sagion_alist_new(void) { SagionAList* l = (SagionAList*)malloc(sizeof(SagionAList)); l->rc = 1; l->len = 0; l->cap = 4; l->items = (SagionVal**)malloc(4 * sizeof(SagionVal*)); return l; }
void sagion_alist_push(SagionAList* l, SagionVal* v) {
    if (l->len == l->cap) { l->cap *= 2; l->items = (SagionVal**)realloc(l->items, l->cap * sizeof(SagionVal*)); }
    l->items[l->len++] = v;
}
SagionVal* sagion_alist_get(SagionAList* l, int64_t idx, int64_t line) {
    if (idx < 0) idx += l->len;
    if (idx < 0 || idx >= l->len) sagion_err_index(line);
    sagion_val_incref(l->items[idx]);
    return l->items[idx];
}
void sagion_alist_set(SagionAList* l, int64_t idx, SagionVal* v, int64_t line) {
    if (idx < 0) idx += l->len;
    if (idx < 0 || idx >= l->len) sagion_err_index(line);
    sagion_val_decref(l->items[idx]); l->items[idx] = v;
}
int64_t sagion_alist_len(SagionAList* l) { return l->len; }

/* ---------- dict ---------- */
static uint64_t hash_val(SagionVal* k) {
    if (k->tag == T_TEXT) { SagionStr* s = (SagionStr*)k->u.p; uint64_t h = 1469598103934665603UL; for (int64_t i = 0; i < s->len; i++) { h ^= (unsigned char)s->data[i]; h *= 1099511628211UL; } return h; }
    uint64_t x = (uint64_t)(k->u.i + 0x9e3779b97f4a7c15UL); x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9UL; x = (x ^ (x >> 27)) * 0x94d049bb133111ebUL; return x ^ (x >> 31);
}
static int key_eq(SagionVal* a, SagionVal* b) {
    if (a->tag != b->tag) return 0;
    if (a->tag == T_TEXT) return sagion_str_eq((SagionStr*)a->u.p, (SagionStr*)b->u.p);
    if (a->tag == T_NONE) return 1;
    return a->u.i == b->u.i;
}
SagionDict* sagion_dict_new(void) {
    SagionDict* d = (SagionDict*)malloc(sizeof(SagionDict)); d->rc = 1; d->len = 0; d->cap = 16;
    d->keys = (SagionVal**)calloc(16, sizeof(SagionVal*)); d->vals = (SagionVal**)calloc(16, sizeof(SagionVal*));
    d->order = (SagionVal**)malloc(16 * sizeof(SagionVal*)); return d;
}
static void dict_grow(SagionDict* d) {
    int64_t ncap = d->cap * 2; SagionVal** nk = (SagionVal**)calloc(ncap, sizeof(SagionVal*)); SagionVal** nv = (SagionVal**)calloc(ncap, sizeof(SagionVal*));
    for (int64_t i = 0; i < d->cap; i++) if (d->keys[i]) { uint64_t h = hash_val(d->keys[i]) & (ncap - 1); while (nk[h]) h = (h + 1) & (ncap - 1); nk[h] = d->keys[i]; nv[h] = d->vals[i]; }
    free(d->keys); free(d->vals); d->keys = nk; d->vals = nv; d->cap = ncap;
    d->order = (SagionVal**)realloc(d->order, ncap * sizeof(SagionVal*));
}
void sagion_dict_set(SagionDict* d, SagionVal* k, SagionVal* v) {
    if ((d->len + 1) * 4 > d->cap * 3) dict_grow(d);
    uint64_t h = hash_val(k) & (d->cap - 1);
    while (d->keys[h]) { if (key_eq(d->keys[h], k)) { sagion_val_decref(d->vals[h]); d->vals[h] = v; sagion_val_decref(k); return; } h = (h + 1) & (d->cap - 1); }
    d->keys[h] = k; d->vals[h] = v; d->order[d->len++] = k; sagion_val_incref(k);
}
SagionVal* sagion_dict_get(SagionDict* d, SagionVal* k, int64_t line) {
    uint64_t h = hash_val(k) & (d->cap - 1);
    while (d->keys[h]) { if (key_eq(d->keys[h], k)) { sagion_val_incref(d->vals[h]); return d->vals[h]; } h = (h + 1) & (d->cap - 1); }
    sagion_raise(line, "E202", "this dictionary has no such key");
    return NULL;
}
int64_t sagion_dict_has(SagionDict* d, SagionVal* k) {
    uint64_t h = hash_val(k) & (d->cap - 1);
    while (d->keys[h]) { if (key_eq(d->keys[h], k)) return 1; h = (h + 1) & (d->cap - 1); }
    return 0;
}
int64_t sagion_dict_len(SagionDict* d) { return d->len; }
SagionAList* sagion_dict_keys(SagionDict* d) { SagionAList* l = sagion_alist_new(); for (int64_t i = 0; i < d->len; i++) { sagion_val_incref(d->order[i]); sagion_alist_push(l, d->order[i]); } return l; }

/* ---------- any semantics (mirrors SPEC §5) ---------- */
static int is_num(SagionVal* v) { return v->tag == T_INT || v->tag == T_FLOAT; }
static double as_num(SagionVal* v) { return v->tag == T_INT ? (double)v->u.i : v->u.f; }
void sagion_any_print(SagionVal* v);
SagionStr* sagion_val_render(SagionVal* v);
SagionStr* sagion_any_to_text(SagionVal* v) {
    char b[64];
    switch (v->tag) {
        case T_NONE: return sagion_str_new("none", 4);
        case T_INT: return sagion_str_from_int(v->u.i);
        case T_FLOAT: return sagion_str_from_float(v->u.f);
        case T_BOOL: return sagion_str_from_bool(v->u.i);
        case T_TEXT: sagion_str_incref((SagionStr*)v->u.p); return (SagionStr*)v->u.p;
        case T_LIST: return sagion_str_from_list((SagionList*)v->u.p);
        default: return sagion_val_render(v);
    }
    (void)b;
}
void sagion_obj_print_any(void* o, int64_t depth);
SagionStr* sagion_obj_render_any(void* o, int64_t depth);
static SagionVal* print_anc[256];
static int print_anc_n = 0;
static void print_val_d(SagionVal* v, int64_t depth) {
    if (depth > 200) { printf("..."); return; }
    if ((v->tag == T_ALIST || v->tag == T_DICT || v->tag == T_OBJ) && depth > 0) {
        for (int i = 0; i < print_anc_n; i++) if (print_anc[i]->u.p == v->u.p) { printf("..."); return; }
    }
    switch (v->tag) {
        case T_NONE: printf("none"); break;
        case T_INT: printf("%" PRId64 "", v->u.i); break;
        case T_FLOAT: { char b[64]; fmt_float(b, v->u.f); printf("%s", b); } break;
        case T_BOOL: printf(v->u.i ? "true" : "false"); break;
        case T_TEXT: { SagionStr* s = (SagionStr*)v->u.p; fwrite(s->data, 1, s->len, stdout); } break;
        case T_LIST: sagion_print_list((SagionList*)v->u.p); break;
        case T_ALIST: { SagionAList* l = (SagionAList*)v->u.p; print_anc[print_anc_n++] = v; printf("["); for (int64_t i = 0; i < l->len; i++) { if (i) printf(", "); print_val_d(l->items[i], depth + 1); } printf("]"); print_anc_n--; } break;
        case T_DICT: { SagionDict* d = (SagionDict*)v->u.p; print_anc[print_anc_n++] = v; printf("{"); for (int64_t i = 0; i < d->len; i++) { if (i) printf(", "); print_val_d(d->order[i], depth + 1); printf(": "); uint64_t h = hash_val(d->order[i]) & (d->cap - 1); while (!key_eq(d->keys[h], d->order[i])) h = (h + 1) & (d->cap - 1); print_val_d(d->vals[h], depth + 1); } printf("}"); print_anc_n--; } break;
        case T_OBJ: { print_anc[print_anc_n++] = v; sagion_obj_print_any(v->u.p, depth); print_anc_n--; } break;
    }
}
void sagion_any_print(SagionVal* v) { print_val_d(v, 0); }
static SagionStr* render_d(SagionVal* v, int64_t depth);
SagionStr* sagion_val_render(SagionVal* v) { return render_d(v, 0); }
static SagionVal* rend_anc[256];
static int rend_anc_n = 0;
static SagionStr* render_d(SagionVal* v, int64_t depth) {
    if (depth > 200) return sagion_str_new("...", 3);
    if ((v->tag == T_ALIST || v->tag == T_DICT || v->tag == T_OBJ) && depth > 0) {
        for (int i = 0; i < rend_anc_n; i++) if (rend_anc[i]->u.p == v->u.p) return sagion_str_new("...", 3);
    }
    if (v->tag == T_OBJ) { rend_anc[rend_anc_n++] = v; SagionStr* rr = sagion_obj_render_any(v->u.p, depth); rend_anc_n--; return rr; }
    /* render any value to text (fmt rules) — used by interpolation/text() */
    if (v->tag == T_ALIST || v->tag == T_DICT) {
        /* manual render (print_val writes to stdout; this builds a string) */
        if (v->tag == T_ALIST) {
            rend_anc[rend_anc_n++] = v;
            SagionAList* l = (SagionAList*)v->u.p; SagionStr* r = sagion_str_new("[", 1);
            for (int64_t i = 0; i < l->len; i++) { if (i) { SagionStr* c = sagion_str_concat(r, sagion_str_new(", ", 2)); sagion_str_decref(r); r = c; } SagionStr* part = render_d(l->items[i], depth + 1); SagionStr* c = sagion_str_concat(r, part); sagion_str_decref(r); sagion_str_decref(part); r = c; }
            SagionStr* c = sagion_str_concat(r, sagion_str_new("]", 1)); sagion_str_decref(r); rend_anc_n--; return c;
        }
        rend_anc[rend_anc_n++] = v;
        SagionDict* d = (SagionDict*)v->u.p; SagionStr* r = sagion_str_new("{", 1);
        for (int64_t i = 0; i < d->len; i++) { if (i) { SagionStr* c = sagion_str_concat(r, sagion_str_new(", ", 2)); sagion_str_decref(r); r = c; } SagionStr* kp = render_d(d->order[i], depth + 1); SagionStr* c1 = sagion_str_concat(r, kp); sagion_str_decref(r); sagion_str_decref(kp); SagionStr* c2 = sagion_str_concat(c1, sagion_str_new(": ", 2)); sagion_str_decref(c1); uint64_t h = hash_val(d->order[i]) & (d->cap - 1); while (!key_eq(d->keys[h], d->order[i])) h = (h + 1) & (d->cap - 1); SagionStr* vp = render_d(d->vals[h], depth + 1); SagionStr* c3 = sagion_str_concat(c2, vp); sagion_str_decref(c2); sagion_str_decref(vp); r = c3; }
        SagionStr* c = sagion_str_concat(r, sagion_str_new("}", 1)); sagion_str_decref(r); rend_anc_n--; return c;
    }
    return sagion_any_to_text(v);
}
int64_t sagion_any_truthy(SagionVal* v) {
    switch (v->tag) {
        case T_NONE: return 0;
        case T_INT: case T_BOOL: return v->u.i != 0;
        case T_FLOAT: return v->u.f != 0.0;
        case T_TEXT: return ((SagionStr*)v->u.p)->len > 0;
        case T_LIST: return ((SagionList*)v->u.p)->len > 0;
        case T_ALIST: return ((SagionAList*)v->u.p)->len > 0;
        case T_DICT: return ((SagionDict*)v->u.p)->len > 0;
        case T_OBJ: return 1;
    }
    return 0;
}
SagionAList* sagion_list_to_alist(SagionList* l);
SagionVal* sagion_any_add(SagionVal* a, SagionVal* b, int64_t line) {
    if (a->tag == T_TEXT || b->tag == T_TEXT) { SagionStr* x = sagion_val_render(a); SagionStr* y = sagion_val_render(b); SagionStr* r = sagion_str_concat(x, y); sagion_str_decref(x); sagion_str_decref(y); return sagion_val_text(r); }
    if (is_num(a) && is_num(b)) {
        if (a->tag == T_FLOAT || b->tag == T_FLOAT) return sagion_val_float(as_num(a) + as_num(b));
        return sagion_val_int(a->u.i + b->u.i);
    }
    if (a->tag == T_LIST && b->tag == T_LIST) { SagionList* x = (SagionList*)a->u.p; SagionList* y = (SagionList*)b->u.p; SagionList* r = sagion_list_new(); for (int64_t i = 0; i < x->len; i++) r = sagion_list_push(r, x->items[i]); for (int64_t i = 0; i < y->len; i++) r = sagion_list_push(r, y->items[i]); return sagion_val_list(r); }
    if (a->tag == T_ALIST && b->tag == T_ALIST) { SagionAList* x = (SagionAList*)a->u.p; SagionAList* y = (SagionAList*)b->u.p; SagionAList* r = sagion_alist_new(); for (int64_t i = 0; i < x->len; i++) { sagion_val_incref(x->items[i]); sagion_alist_push(r, x->items[i]); } for (int64_t i = 0; i < y->len; i++) { sagion_val_incref(y->items[i]); sagion_alist_push(r, y->items[i]); } return sagion_val_alist(r); }
    if ((a->tag == T_LIST && b->tag == T_ALIST) || (a->tag == T_ALIST && b->tag == T_LIST)) { SagionAList* x = (a->tag == T_ALIST) ? (SagionAList*)a->u.p : sagion_list_to_alist((SagionList*)a->u.p); SagionAList* y = (b->tag == T_ALIST) ? (SagionAList*)b->u.p : sagion_list_to_alist((SagionList*)b->u.p); SagionAList* r = sagion_alist_new(); for (int64_t i = 0; i < x->len; i++) { sagion_val_incref(x->items[i]); sagion_alist_push(r, x->items[i]); } for (int64_t i = 0; i < y->len; i++) { sagion_val_incref(y->items[i]); sagion_alist_push(r, y->items[i]); } if (a->tag == T_LIST) sagion_alist_decref(x); if (b->tag == T_LIST) sagion_alist_decref(y); return sagion_val_alist(r); }
    sagion_raise(line, "E305", "can't add those two kinds of value");
    return NULL;
}
static SagionVal* any_arith(SagionVal* a, SagionVal* b, char op, int64_t line) {
    if (!is_num(a) || !is_num(b)) { sagion_raise(line, "E305", "that operation needs numbers"); return NULL; }
    if (op == '/') { double y = as_num(b); if (y == 0.0) sagion_err_div0(line); return sagion_val_float(as_num(a) / y); }
    if (op == '%') { double y = as_num(b); if (y == 0.0) sagion_err_div0(line); if (a->tag == T_INT && b->tag == T_INT) { int64_t r = a->u.i % b->u.i; if (r != 0 && ((r < 0) != (b->u.i < 0))) r += b->u.i; return sagion_val_int(r); } double r = fmod(as_num(a), y); if (r != 0.0 && ((r < 0) != (y < 0))) r += y; return sagion_val_float(r); }
    if (a->tag == T_FLOAT || b->tag == T_FLOAT) { double x = as_num(a), y = as_num(b); return sagion_val_float(op == '-' ? x - y : x * y); }
    return sagion_val_int(op == '-' ? a->u.i - b->u.i : a->u.i * b->u.i);
}
SagionVal* sagion_any_sub(SagionVal* a, SagionVal* b, int64_t line) { return any_arith(a, b, '-', line); }
SagionVal* sagion_any_mul(SagionVal* a, SagionVal* b, int64_t line) {
    if (a->tag == T_TEXT && is_num(b)) { SagionStr* s = (SagionStr*)a->u.p; int64_t n = b->tag == T_INT ? b->u.i : sagion_f2i(b->u.f); if (n < 0) n = 0; SagionStr* r = sagion_str_new("", 0); for (int64_t i = 0; i < n; i++) { SagionStr* c = sagion_str_concat(r, s); sagion_str_decref(r); r = c; } return sagion_val_text(r); }
    if (is_num(a) && b->tag == T_TEXT) return sagion_any_mul(b, a, line);
    return any_arith(a, b, '*', line);
}
SagionVal* sagion_any_div(SagionVal* a, SagionVal* b, int64_t line) { return any_arith(a, b, '/', line); }
SagionVal* sagion_any_mod(SagionVal* a, SagionVal* b, int64_t line) { return any_arith(a, b, '%', line); }
static int any_eq_d(SagionVal* a, SagionVal* b, int64_t depth, int64_t line) {
    if (a->tag == T_OBJ || b->tag == T_OBJ) return a->tag == b->tag && a->u.p == b->u.p;
    if (depth > 64) { if (line) sagion_raise(line, "E900", "values nested too deeply to compare"); return 0; }
    if (is_num(a) && is_num(b)) return as_num(a) == as_num(b);
    if ((a->tag == T_LIST || a->tag == T_ALIST) && (b->tag == T_LIST || b->tag == T_ALIST)) {
        int64_t la = a->tag == T_LIST ? ((SagionList*)a->u.p)->len : ((SagionAList*)a->u.p)->len;
        int64_t lb = b->tag == T_LIST ? ((SagionList*)b->u.p)->len : ((SagionAList*)b->u.p)->len;
        if (la != lb) return 0;
        for (int64_t i = 0; i < la; i++) {
            SagionVal* x; SagionVal* y; int xf = 0, yf = 0;
            if (a->tag == T_LIST) { x = sagion_val_float(((SagionList*)a->u.p)->items[i]); xf = 1; } else x = ((SagionAList*)a->u.p)->items[i];
            if (b->tag == T_LIST) { y = sagion_val_float(((SagionList*)b->u.p)->items[i]); yf = 1; } else y = ((SagionAList*)b->u.p)->items[i];
            int eq = any_eq_d(x, y, depth + 1, line);
            if (xf) sagion_val_decref(x);
            if (yf) sagion_val_decref(y);
            if (!eq) return 0;
        }
        return 1;
    }
    if (a->tag != b->tag) return 0;
    switch (a->tag) {
        case T_NONE: return 1;
        case T_INT: case T_BOOL: return a->u.i == b->u.i;
        case T_FLOAT: return a->u.f == b->u.f;
        case T_TEXT: return sagion_str_eq((SagionStr*)a->u.p, (SagionStr*)b->u.p);
        case T_DICT: { SagionDict* x = (SagionDict*)a->u.p; SagionDict* y = (SagionDict*)b->u.p; if (x->len != y->len) return 0; for (int64_t i = 0; i < x->len; i++) { if (!sagion_dict_has(y, x->order[i])) return 0; SagionVal* vx = sagion_dict_get(x, x->order[i], 0); SagionVal* vy = sagion_dict_get(y, x->order[i], 0); int eq = any_eq_d(vx, vy, depth + 1, line); sagion_val_decref(vx); sagion_val_decref(vy); if (!eq) return 0; } return 1; }
    }
    return 0;
}
static int any_eq(SagionVal* a, SagionVal* b) { return any_eq_d(a, b, 0, 0); }
int64_t sagion_any_cmp(SagionVal* a, SagionVal* b, int64_t op, int64_t line) {
    /* op: 0 ==, 1 !=, 2 <, 3 <=, 4 >, 5 >= */
    if (op == 0) return any_eq_d(a, b, 0, line);
    if (op == 1) return !any_eq_d(a, b, 0, line);
    int c;
    if (is_num(a) && is_num(b)) { double x = as_num(a), y = as_num(b); c = x < y ? -1 : x > y ? 1 : 0; }
    else if (a->tag == T_TEXT && b->tag == T_TEXT) { int64_t r = sagion_str_cmp((SagionStr*)a->u.p, (SagionStr*)b->u.p); c = r < 0 ? -1 : r > 0 ? 1 : 0; }
    else { sagion_raise(line, "E305", "those values can't be ordered"); return 0; }
    return op == 2 ? c < 0 : op == 3 ? c <= 0 : op == 4 ? c > 0 : c >= 0;
}
int64_t sagion_any_len(SagionVal* v, int64_t line) {
    switch (v->tag) {
        case T_TEXT: return ((SagionStr*)v->u.p)->len;
        case T_LIST: return ((SagionList*)v->u.p)->len;
        case T_ALIST: return ((SagionAList*)v->u.p)->len;
        case T_DICT: return ((SagionDict*)v->u.p)->len;
    }
    sagion_raise(line, "E304", "len() needs a text, list or dictionary");
    return 0;
}
/* checked unboxing into concrete slots */
int64_t sagion_unbox_int(SagionVal* v, int64_t line) {
    if (v->tag == T_INT) return v->u.i;
    if (v->tag == T_FLOAT) return sagion_f2i(v->u.f);
    if (v->tag == T_BOOL) return v->u.i;
    sagion_raise(line, "E302", "a value of the wrong kind reached a locked slot");
    return 0;
}
double sagion_unbox_float(SagionVal* v, int64_t line) {
    if (v->tag == T_INT) return (double)v->u.i;
    if (v->tag == T_FLOAT) return v->u.f;
    if (v->tag == T_BOOL) return (double)v->u.i;
    sagion_raise(line, "E302", "a value of the wrong kind reached a locked slot");
    return 0;
}
SagionStr* sagion_unbox_text(SagionVal* v, int64_t line) {
    if (v->tag == T_TEXT) { sagion_str_incref((SagionStr*)v->u.p); return (SagionStr*)v->u.p; }
    sagion_raise(line, "E302", "a value of the wrong kind reached a locked slot");
    return NULL;
}
int64_t sagion_unbox_bool(SagionVal* v) { return sagion_any_truthy(v); }
SagionVal* sagion_box_key_text(SagionStr* s) { return sagion_val_text(s); }
SagionVal* sagion_box_key_int(int64_t i) { return sagion_val_int(i); }
SagionVal* sagion_key_from_val(SagionVal* v, int64_t line) {
    if (v->tag == T_BOOL) { SagionVal* r = sagion_val_int(v->u.i); sagion_val_decref(v); return r; }
    if (v->tag == T_FLOAT) { if (sagion_i64_safe(v->u.f) && v->u.f == (double)(int64_t)v->u.f) { SagionVal* r = sagion_val_int((int64_t)v->u.f); sagion_val_decref(v); return r; } sagion_raise(line, "E209", "dictionary keys that are numbers must be whole in the native profile"); }
    if (v->tag == T_INT || v->tag == T_TEXT || v->tag == T_NONE) { sagion_val_incref(v); return v; }
    sagion_raise(line, "E209", "that kind of value can't be a dictionary key");
    return NULL;
}
/* ---------- text builtin helpers ---------- */
int64_t sagion_str_contains(SagionStr* a, SagionStr* b) { if (b->len == 0) return 1; for (int64_t i = 0; i + b->len <= a->len; i++) if (memcmp(a->data + i, b->data, b->len) == 0) return 1; return 0; }
int64_t sagion_str_starts(SagionStr* a, SagionStr* b) { return a->len >= b->len && memcmp(a->data, b->data, b->len) == 0; }
SagionStr* sagion_str_trim(SagionStr* a) { int64_t s = 0, e = a->len; while (s < e && (a->data[s] == ' ' || a->data[s] == '\t' || a->data[s] == '\n' || a->data[s] == '\r')) s++; while (e > s && (a->data[e-1] == ' ' || a->data[e-1] == '\t' || a->data[e-1] == '\n' || a->data[e-1] == '\r')) e--; return sagion_str_new(a->data + s, e - s); }
SagionStr* sagion_str_replace(SagionStr* a, SagionStr* from, SagionStr* to) {
    if (from->len == 0) { sagion_str_incref(a); return a; }
    SagionStr* r = sagion_str_new("", 0); int64_t i = 0;
    while (i < a->len) {
        if (i + from->len <= a->len && memcmp(a->data + i, from->data, from->len) == 0) { SagionStr* c = sagion_str_concat(r, to); sagion_str_decref(r); r = c; i += from->len; }
        else { SagionStr* ch = sagion_str_new(a->data + i, 1); SagionStr* c = sagion_str_concat(r, ch); sagion_str_decref(r); sagion_str_decref(ch); r = c; i++; }
    }
    return r;
}
SagionAList* sagion_str_split(SagionStr* a, SagionStr* sep) {
    SagionAList* l = sagion_alist_new();
    if (sep->len == 0) { for (int64_t i = 0; i < a->len; i++) sagion_alist_push(l, sagion_val_text(sagion_str_new(a->data + i, 1))); return l; }
    int64_t start = 0, i = 0;
    while (i + sep->len <= a->len) {
        if (memcmp(a->data + i, sep->data, sep->len) == 0) { sagion_alist_push(l, sagion_val_text(sagion_str_new(a->data + start, i - start))); i += sep->len; start = i; }
        else i++;
    }
    sagion_alist_push(l, sagion_val_text(sagion_str_new(a->data + start, a->len - start)));
    return l;
}
SagionAList* sagion_str_lines(SagionStr* a) {
    SagionAList* l = sagion_alist_new(); int64_t start = 0;
    for (int64_t i = 0; i < a->len; i++) if (a->data[i] == '\n') { int64_t e = i; if (e > start && a->data[e-1] == '\r') e--; sagion_alist_push(l, sagion_val_text(sagion_str_new(a->data + start, e - start))); start = i + 1; }
    if (start < a->len) sagion_alist_push(l, sagion_val_text(sagion_str_new(a->data + start, a->len - start)));
    return l;
}
SagionStr* sagion_alist_join(SagionAList* l, SagionStr* sep, int64_t line) {
    SagionStr* r = sagion_str_new("", 0);
    for (int64_t i = 0; i < l->len; i++) {
        if (i) { SagionStr* c = sagion_str_concat(r, sep); sagion_str_decref(r); r = c; }
        SagionStr* part = sagion_val_render(l->items[i]); SagionStr* c = sagion_str_concat(r, part); sagion_str_decref(r); sagion_str_decref(part); r = c;
    }
    (void)line; return r;
}
SagionVal* sagion_any_abs(SagionVal* v, int64_t line) {
    if (v->tag == T_INT) return sagion_val_int(v->u.i < 0 ? -v->u.i : v->u.i);
    if (v->tag == T_FLOAT) return sagion_val_float(v->u.f < 0 ? -v->u.f : v->u.f);
    sagion_raise(line, "E304", "abs() needs a number");
    return NULL;
}
SagionAList* sagion_unbox_alist(SagionVal* v, int64_t line) {
    if (v->tag == T_ALIST) { sagion_alist_incref((SagionAList*)v->u.p); return (SagionAList*)v->u.p; }
    if (v->tag == T_LIST) { SagionList* l = (SagionList*)v->u.p; SagionAList* r = sagion_alist_new(); for (int64_t i = 0; i < l->len; i++) sagion_alist_push(r, sagion_val_float(l->items[i])); return r; }
    sagion_raise(line, "E302", "a value of the wrong kind reached a locked slot");
    return NULL;
}
SagionDict* sagion_unbox_dict(SagionVal* v, int64_t line) {
    if (v->tag == T_DICT) { sagion_dict_incref((SagionDict*)v->u.p); return (SagionDict*)v->u.p; }
    sagion_raise(line, "E302", "a value of the wrong kind reached a locked slot");
    return NULL;
}
SagionAList* sagion_str_split_ws(SagionStr* a) {
    SagionAList* l = sagion_alist_new(); int64_t i = 0;
    while (i < a->len) {
        while (i < a->len && (a->data[i] == ' ' || a->data[i] == '\t' || a->data[i] == '\n' || a->data[i] == '\r')) i++;
        int64_t s = i;
        while (i < a->len && !(a->data[i] == ' ' || a->data[i] == '\t' || a->data[i] == '\n' || a->data[i] == '\r')) i++;
        if (i > s) sagion_alist_push(l, sagion_val_text(sagion_str_new(a->data + s, i - s)));
    }
    return l;
}
SagionVal* sagion_any_index(SagionVal* obj, SagionVal* idx, int64_t line) {
    if (obj->tag == T_DICT) return sagion_dict_get((SagionDict*)obj->u.p, sagion_key_from_val(idx, line), line);
    if (obj->tag == T_ALIST) { int64_t i = sagion_unbox_int(idx, line); return sagion_alist_get((SagionAList*)obj->u.p, i, line); }
    if (obj->tag == T_LIST) { int64_t i = sagion_unbox_int(idx, line); return sagion_val_float(sagion_list_get((SagionList*)obj->u.p, i, line)); }
    if (obj->tag == T_TEXT) { int64_t i = sagion_unbox_int(idx, line); return sagion_val_text(sagion_str_at((SagionStr*)obj->u.p, i, line)); }
    sagion_raise(line, "E305", "that kind of value can't be indexed");
    return NULL;
}
void sagion_any_index_set(SagionVal* obj, SagionVal* idx, SagionVal* val, int64_t line) {
    if (obj->tag == T_DICT) { sagion_dict_set((SagionDict*)obj->u.p, sagion_key_from_val(idx, line), val); return; }
    if (obj->tag == T_ALIST) { int64_t i = sagion_unbox_int(idx, line); sagion_alist_set((SagionAList*)obj->u.p, i, val, line); return; }
    sagion_raise(line, "E305", "index assignment needs a list or dictionary");
}
/* push(list, value) through a boxed any (SPEC SS5b). Consumes val.
   Alias mutation: the shared list object grows in place. A numeric
   list takes numeric values in place; a non-numeric value widens
   the box to boxed form only when this box is the numeric list's
   sole owner (rc == 1) -- if a typed alias also holds the numeric
   header it could never see the widened form, so that case raises
   E305 instead of silently widening only this box. */
void sagion_any_push(SagionVal* obj, SagionVal* val, int64_t line) {
    if (obj->tag == T_ALIST) { sagion_alist_push((SagionAList*)obj->u.p, val); return; }
    if (obj->tag == T_LIST) {
        SagionList* l = (SagionList*)obj->u.p;
        if (val->tag == T_INT || val->tag == T_FLOAT) {
            sagion_list_push(l, val->tag == T_INT ? (double)val->u.i : val->u.f);
            sagion_val_decref(val);
            return;
        }
        if (l->rc == 1) {
            SagionAList* r = sagion_alist_new();
            for (int64_t i = 0; i < l->len; i++) sagion_alist_push(r, sagion_val_float(l->items[i]));
            sagion_alist_push(r, val);
            sagion_list_decref(l);
            obj->tag = T_ALIST; obj->u.p = r;
            return;
        }
        sagion_val_decref(val);
        sagion_raise(line, "E305", "push() can't add that kind of value to a shared number list");
        return;
    }
    sagion_val_decref(val);
    sagion_raise(line, "E304", "push() needs a list first");
}
/* push() on a statically numeric list with a non-numeric value
   where inference could not widen the slot (temp/global/param).
   Consumes val. A sole-owner temp widens and is discarded; a
   shared list raises E305, as in sagion_any_push. */
void sagion_list_push_any(SagionList* l, SagionVal* val, int64_t line) {
    if (val->tag == T_INT || val->tag == T_FLOAT) {
        sagion_list_push(l, val->tag == T_INT ? (double)val->u.i : val->u.f);
        sagion_val_decref(val);
        return;
    }
    if (l->rc == 1) {
        SagionAList* r = sagion_alist_new();
        for (int64_t i = 0; i < l->len; i++) sagion_alist_push(r, sagion_val_float(l->items[i]));
        sagion_alist_push(r, val);
        sagion_alist_decref(r);
        sagion_list_decref(l);
        return;
    }
    sagion_val_decref(val);
    sagion_raise(line, "E305", "push() can't add that kind of value to a shared number list");
}
double sagion_alist_sum(SagionAList* l, int64_t line) {
    double s = 0;
    for (int64_t i = 0; i < l->len; i++) {
        SagionVal* v = l->items[i];
        if (v->tag == T_INT) s += (double)v->u.i;
        else if (v->tag == T_FLOAT) s += v->u.f;
        else sagion_raise(line, "E304", "sum() needs a list of numbers");
    }
    return s;
}
SagionList* sagion_list_concat(SagionList* a, SagionList* b) {
    SagionList* r = sagion_list_new();
    for (int64_t i = 0; i < a->len; i++) r = sagion_list_push(r, a->items[i]);
    for (int64_t i = 0; i < b->len; i++) r = sagion_list_push(r, b->items[i]);
    return r;
}
int64_t sagion_any_eq_pub(SagionVal* a, SagionVal* b) { return any_eq(a, b); }
int64_t sagion_alist_contains(SagionAList* l, SagionVal* v) { for (int64_t i = 0; i < l->len; i++) if (any_eq(l->items[i], v)) return 1; return 0; }
int64_t sagion_list_contains(SagionList* l, double x);
int64_t sagion_any_contains(SagionVal* v, SagionVal* n, int64_t line) {
    if (v->tag == T_DICT) { SagionVal* k = sagion_key_from_val(n, line); int64_t r = sagion_dict_has((SagionDict*)v->u.p, k); sagion_val_decref(k); return r; }
    if (v->tag == T_ALIST) return sagion_alist_contains((SagionAList*)v->u.p, n);
    if (v->tag == T_LIST) { if (!is_num(n)) return 0; return sagion_list_contains((SagionList*)v->u.p, as_num(n)); }
    if (v->tag == T_TEXT && n->tag == T_TEXT) return sagion_str_contains((SagionStr*)v->u.p, (SagionStr*)n->u.p);
    sagion_raise(line, "E305", "contains needs a list, dictionary, or text");
    return 0;
}
int64_t sagion_code(SagionStr* s, int64_t line) {
    if (s->len < 1) { sagion_raise(line, "E304", "code() needs a character"); return 0; }
    return (int64_t)(unsigned char)s->data[0];
}
SagionStr* sagion_char(int64_t n, int64_t line) {
    if (n < 0 || n > 255) { sagion_raise(line, "E304", "char() needs a number from 0 to 255"); return NULL; }
    char c = (char)n; return sagion_str_new(&c, 1);
}
SagionVal* sagion_fail(SagionStr* msg, int64_t line) {
    sagion_raise(line, "E406", msg->data);
    return NULL;
}
SagionStr* sagion_kind_of(SagionVal* v) {
    const char* n = "kind";
    switch (v->tag) {
        case T_NONE: n = "none"; break;
        case T_INT: case T_FLOAT: n = "num"; break;
        case T_TEXT: n = "text"; break;
        case T_BOOL: n = "bool"; break;
        case T_LIST: case T_ALIST: n = "list"; break;
        case T_DICT: n = "dict"; break;
        default: n = "kind"; break;
    }
    return sagion_str_new(n, (int64_t)strlen(n));
}
int64_t sagion_list_contains(SagionList* l, double x) { for (int64_t i = 0; i < l->len; i++) if (l->items[i] == x) return 1; return 0; }
SagionList* sagion_list_range(int64_t n) { SagionList* r = sagion_list_new(); for (int64_t i = 0; i < n; i++) r = sagion_list_push(r, (double)i); return r; }
SagionStr* sagion_str_repeat(SagionStr* s, int64_t n) {
    if (n < 0) n = 0;
    SagionStr* r = sagion_str_new("", 0);
    for (int64_t i = 0; i < n; i++) { SagionStr* c = sagion_str_concat(r, s); sagion_str_decref(r); r = c; }
    return r;
}
SagionList* sagion_list_repeat(SagionList* l, int64_t n) {
    if (n < 0) n = 0;
    SagionList* r = sagion_list_new();
    for (int64_t k = 0; k < n; k++) for (int64_t i = 0; i < l->len; i++) r = sagion_list_push(r, l->items[i]);
    return r;
}
SagionAList* sagion_list_to_alist(SagionList* l) {
    SagionAList* r = sagion_alist_new();
    for (int64_t i = 0; i < l->len; i++) sagion_alist_push(r, sagion_val_float(l->items[i]));
    return r;
}
SagionAList* sagion_any_iterable(SagionVal* v, int64_t line) {
    if (v->tag == T_ALIST) { sagion_alist_incref((SagionAList*)v->u.p); return (SagionAList*)v->u.p; }
    if (v->tag == T_LIST) return sagion_list_to_alist((SagionList*)v->u.p);
    if (v->tag == T_DICT) return sagion_dict_keys((SagionDict*)v->u.p);
    if (v->tag == T_TEXT) { SagionStr* t = (SagionStr*)v->u.p; SagionAList* r = sagion_alist_new(); for (int64_t i = 0; i < t->len; i++) sagion_alist_push(r, sagion_val_text(sagion_str_new(t->data + i, 1))); return r; }
    sagion_raise(line, "E204", "can't loop over that kind of value — loop works on a list, text, or dictionary");
    return NULL;
}
double sagion_sqrt_checked(double x, int64_t line) {
    if (x < 0) sagion_raise(line, "E303", "sqrt needs a number that is 0 or more");
    return sqrt(x);
}
SagionVal* sagion_num_from_val(SagionVal* v, int64_t line) {
    if (v->tag == T_INT) return sagion_val_int(v->u.i);
    if (v->tag == T_FLOAT) return sagion_val_float(v->u.f);
    if (v->tag != T_TEXT) sagion_raise(line, "E303", "that text isn't a number");
    SagionStr* t = (SagionStr*)v->u.p;
    if (t->len == 0) sagion_raise(line, "E303", "that text isn't a number");
    char* buf = (char*)malloc(t->len + 1); memcpy(buf, t->data, t->len); buf[t->len] = 0;
    /* integer-shaped text (optional sign, digits only) parses exactly */
    const char* p = buf; if (*p == '+' || *p == '-') p++;
    int digits = 0; while (*p >= '0' && *p <= '9') { p++; digits++; }
    if (digits > 0 && *p == 0) {
        errno = 0; char* end = NULL; long long iv = strtoll(buf, &end, 10);
        if (errno != ERANGE && end != buf && *end == 0) { free(buf); return sagion_val_int((int64_t)iv); }
    }
    char* end = NULL; double d = strtod(buf, &end);
    int ok = end != buf && *end == 0;
    free(buf);
    if (!ok) sagion_raise(line, "E303", "that text isn't a number");
    if (sagion_i64_safe(d) && d == (double)(int64_t)d) return sagion_val_int((int64_t)d);
    return sagion_val_float(d);
}

SagionStr* sagion_err_value(void) { return sagion_str_new(sagion_err_text_buf, (int64_t)strlen(sagion_err_text_buf)); }

/* ---------- kind objects (slice 3) ---------- */
typedef struct { int64_t rc; int64_t kind_id; SagionDict* fields; } SagionObj;
typedef SagionVal* (*SagionMethodFn)(SagionVal* self, SagionVal** args, int64_t nargs, int64_t line);
static const char* sagion_kind_names[256];
static struct { int64_t kind_id; char name[64]; SagionMethodFn fn; } sagion_methods[512];
static int sagion_method_count = 0;
static int sagion_kind_defined[256];
void sagion_kind_register(int64_t id, const char* name) { if (id >= 0 && id < 256) sagion_kind_names[id] = name; }
void sagion_kind_define(int64_t id) { if (id >= 0 && id < 256) sagion_kind_defined[id] = 1; }
void sagion_method_register(int64_t kind_id, const char* name, void* fn) {
    sagion_methods[sagion_method_count].kind_id = kind_id;
    snprintf(sagion_methods[sagion_method_count].name, 64, "%s", name);
    sagion_methods[sagion_method_count].fn = (SagionMethodFn)fn;
    sagion_method_count++;
}
static SagionMethodFn sagion_method_find(int64_t kind_id, const char* name) {
    for (int i = 0; i < sagion_method_count; i++)
        if (sagion_methods[i].kind_id == kind_id && strcmp(sagion_methods[i].name, name) == 0) return sagion_methods[i].fn;
    return NULL;
}
const char* sagion_kind_name_of(int64_t id) { return (id >= 0 && id < 256 && sagion_kind_names[id]) ? sagion_kind_names[id] : "kind"; }
void sagion_obj_dec(SagionObj* o);
void sagion_obj_dec_any(void* p) { sagion_obj_dec((SagionObj*)p); }
SagionObj* sagion_obj_new(int64_t kind_id, int64_t line) {
    if (kind_id < 0 || kind_id >= 256 || !sagion_kind_defined[kind_id]) {
        char buf[256];
        snprintf(buf, sizeof buf, "'%s' isn't made yet. Make it before you use it.", sagion_kind_name_of(kind_id));
        sagion_raise(line, "E201", buf);
    }
    SagionObj* o = (SagionObj*)malloc(sizeof(SagionObj));
    o->rc = 1; o->kind_id = kind_id; o->fields = sagion_dict_new();
    return o;
}
void sagion_obj_inc(SagionObj* o) { if (o) o->rc++; }
void sagion_obj_dec(SagionObj* o) {
    if (!o) return;
    if (--o->rc == 0) { sagion_dict_decref(o->fields); free(o); }
}
SagionVal* sagion_val_obj(SagionObj* o) { SagionVal* v = sagion_val_new(T_OBJ); v->u.p = o; return v; }
SagionObj* sagion_unbox_obj(SagionVal* v, int64_t line) {
    if (v->tag != T_OBJ) sagion_raise(line, "E302", "that value is not a kind object");
    return (SagionObj*)v->u.p;
}
SagionVal* sagion_obj_field(SagionObj* o, const char* name, int64_t line) {
    SagionVal* k = sagion_val_text(sagion_str_new(name, (int64_t)strlen(name)));
    int has = sagion_dict_has(o->fields, k);
    SagionVal* r = has ? sagion_dict_get(o->fields, k, line) : NULL;
    sagion_val_decref(k);
    if (!r) {
        char buf[256];
        snprintf(buf, sizeof buf, "this %s has no '%s'", sagion_kind_name_of(o->kind_id), name);
        sagion_raise(line, "E202", buf);
    }
    return r;
}
void sagion_obj_set_field(SagionObj* o, const char* name, SagionVal* val) {
    SagionVal* k = sagion_val_text(sagion_str_new(name, (int64_t)strlen(name)));
    sagion_dict_set(o->fields, k, val);   /* dict key convention: set owns the key (rc 2 for order+keys) */
}
SagionVal* sagion_method_call(SagionVal* self, const char* name, SagionVal** args, int64_t nargs, int64_t line) {
    if (self->tag != T_OBJ) sagion_raise(line, "E207", "that isn't something you can run");
    SagionObj* o = (SagionObj*)self->u.p;
    SagionMethodFn fn = sagion_method_find(o->kind_id, name);
    if (!fn) {
        char buf[256];
        snprintf(buf, sizeof buf, "this %s has no '%s'", sagion_kind_name_of(o->kind_id), name);
        sagion_raise(line, "E202", buf);
    }
    return fn(self, args, nargs, line);
}

void sagion_obj_print_any(void* op, int64_t depth) {
    SagionObj* o = (SagionObj*)op;
    SagionDict* d = o->fields;
    printf("%s(", sagion_kind_name_of(o->kind_id));
    for (int64_t i = 0; i < d->len; i++) {
        if (i) printf(", ");
        SagionVal* k = d->order[i];
        if (k->tag == T_TEXT) { SagionStr* ks = (SagionStr*)k->u.p; fwrite(ks->data, 1, (size_t)ks->len, stdout); }
        else print_val_d(k, depth + 1);
        printf("=");
        uint64_t h = hash_val(k) & (d->cap - 1);
        while (!key_eq(d->keys[h], k)) h = (h + 1) & (d->cap - 1);
        print_val_d(d->vals[h], depth + 1);
    }
    printf(")");
}
SagionStr* sagion_obj_render_any(void* op, int64_t depth) {
    SagionObj* o = (SagionObj*)op;
    SagionDict* d = o->fields;
    SagionStr* r = sagion_str_new(sagion_kind_name_of(o->kind_id), (int64_t)strlen(sagion_kind_name_of(o->kind_id)));
    SagionStr* c = sagion_str_concat(r, sagion_str_new("(", 1)); sagion_str_decref(r); r = c;
    for (int64_t i = 0; i < d->len; i++) {
        if (i) { SagionStr* cc = sagion_str_concat(r, sagion_str_new(", ", 2)); sagion_str_decref(r); r = cc; }
        SagionVal* k = d->order[i];
        SagionStr* kp = render_d(k, depth + 1);
        SagionStr* c1 = sagion_str_concat(r, kp); sagion_str_decref(r); sagion_str_decref(kp);
        SagionStr* c2 = sagion_str_concat(c1, sagion_str_new("=", 1)); sagion_str_decref(c1);
        uint64_t h = hash_val(k) & (d->cap - 1);
        while (!key_eq(d->keys[h], k)) h = (h + 1) & (d->cap - 1);
        SagionStr* vp = render_d(d->vals[h], depth + 1);
        SagionStr* c3 = sagion_str_concat(c2, vp); sagion_str_decref(c2); sagion_str_decref(vp); r = c3;
    }
    SagionStr* cc = sagion_str_concat(r, sagion_str_new(")", 1)); sagion_str_decref(r); return cc;
}

void sagion_arity(int64_t line, const char* name, int64_t want, int64_t got) {
    char buf[256];
    snprintf(buf, sizeof buf, "'%s' needs %" PRId64 " values, got %" PRId64 "", name, want, got);
    sagion_raise(line, "E206", buf);
}

/* ---------- modules (slice 3) ---------- */
void sagion_mod_enter(const char* name, int64_t line) {
    for (int i = 0; i < sagion_mod_depth; i++)
        if (strcmp(sagion_mod_stack[i], name) == 0) {
            char buf[256];
            snprintf(buf, sizeof buf, "module '%s' is trying to use itself — module cycles aren't allowed", name);
            sagion_raise(line, "E404", buf);
        }
    if (sagion_mod_depth < 64) { snprintf(sagion_mod_stack[sagion_mod_depth], 64, "%s", name); sagion_mod_depth++; }
}
void sagion_mod_leave(void) { if (sagion_mod_depth > 0) sagion_mod_depth--; }
void sagion_mod_missing(const char* name, int64_t line) {
    char buf[320];
    snprintf(buf, sizeof buf, "I can't find a module named '%s' — looked beside the importing file, in its lib/, in the working folder, and in $SAGION_HOME/lib", name);
    sagion_raise(line, "E405", buf);
}
SagionVal* sagion_dict_get_text(SagionDict* d, const char* name, int64_t line) {
    SagionVal* k = sagion_val_text(sagion_str_new(name, (int64_t)strlen(name)));
    if (!sagion_dict_has(d, k)) {
        char buf[256];
        snprintf(buf, sizeof buf, "'%s' isn't made yet. Make it before you use it.", name);
        sagion_val_decref(k);
        sagion_raise(line, "E201", buf);
    }
    SagionVal* r = sagion_dict_get(d, k, line);
    sagion_val_decref(k);
    return r;
}
void sagion_dict_set_text(SagionDict* d, const char* name, SagionVal* v) {
    SagionVal* k = sagion_val_text(sagion_str_new(name, (int64_t)strlen(name)));
    sagion_dict_set(d, k, v);   /* dict key convention: set owns the key (rc 2 for order+keys) */
}


/* ---------- ask (slice 4) ---------- */
SagionStr* sagion_ask(const char* prompt, int64_t line) {
    fputs(prompt, stdout); fputc(' ', stdout); fflush(stdout);
    char* buf = NULL; size_t cap = 0; ssize_t n = getline(&buf, &cap, stdin);
    if (n < 0) { free(buf); sagion_raise(line, "E407", "ask reached the end of the input"); }
    while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == '\r')) buf[--n] = 0;
    SagionStr* r = sagion_str_new(buf, n);
    free(buf);
    return r;
}

/* ---------- gated power: sys (Stage 4 slice 3, F3/F4) ---------- */
static int sagion_argc = 0;
static char** sagion_argv = NULL;
void sagion_sys_init(int64_t argc, char** argv) { sagion_argc = (int)argc; sagion_argv = argv; }
SagionAList* sagion_sys_args(void) {
    SagionAList* l = sagion_alist_new();
    for (int i = 1; i < sagion_argc; i++)
        sagion_alist_push(l, sagion_val_text(sagion_str_new(sagion_argv[i], (int64_t)strlen(sagion_argv[i]))));
    return l;
}
SagionVal* sagion_sys_env(SagionStr* name) {
    /* Allowlisted only: SAGION_HOME by default, user widens via
       SAGION_ENV_ALLOW=name1,name2 (launcher --allow-env). */
    if (strcmp(name->data, "SAGION_HOME") != 0 && strcmp(name->data, "SAGION_TRUSTED_STDLIB") != 0) {
        const char* allow = getenv("SAGION_ENV_ALLOW");
        int ok = 0;
        if (allow) {
            size_t nl = strlen(name->data);
            const char* p = allow;
            while (*p) {
                const char* comma = strchr(p, ',');
                size_t len = comma ? (size_t)(comma - p) : strlen(p);
                if (len == nl && strncmp(p, name->data, nl) == 0) { ok = 1; break; }
                if (!comma) break;
                p = comma + 1;
            }
        }
        if (!ok) return sagion_val_none();
    }
    const char* v = getenv(name->data);
    if (!v) return sagion_val_none();
    return sagion_val_text(sagion_str_new(v, (int64_t)strlen(v)));
}
void sagion_sys_error(SagionStr* text) {
    if (text->len > 0) fwrite(text->data, 1, (size_t)text->len, stderr);
    fputc('\n', stderr);
    fflush(stderr);
}
void sagion_sys_exit(int64_t code) { fflush(stdout); exit((int)code); }
void sagion_sys_exit_float(double v, int64_t line) {
    if (!sagion_i64_safe(v)) sagion_raise(line, "E304", "sys.exit code is out of range");
    fflush(stdout); exit((int)(int64_t)v);
}
void sagion_sys_exit_any(SagionVal* v, int64_t line) {
    /* sys.exit with a dynamically-typed code (SPEC SS5c): num only. */
    int64_t code;
    if (v->tag == T_INT || v->tag == T_BOOL) code = v->u.i;
    else if (v->tag == T_FLOAT) { sagion_sys_exit_float(v->u.f, line); code = 0; }
    else sagion_raise(line, "E304", "sys.exit needs a num code");
    fflush(stdout); exit((int)code);
}

/* ---------- gated power: file + web (slice 4) ---------- */
#include <errno.h>
#include <dlfcn.h>
SagionStr* sagion_file_read(SagionStr* path, int64_t line) {
    FILE* f = fopen(path->data, "rb");
    if (!f) { char buf[600]; snprintf(buf, sizeof buf, "could not read '%s' — %s", path->data, strerror(errno)); sagion_raise(line, "E402", buf); }
    fseek(f, 0, SEEK_END); int64_t n = ftell(f); fseek(f, 0, SEEK_SET);
    char* data = (char*)malloc(n + 1);
    if (n > 0 && fread(data, 1, n, f) != (size_t)n) { fclose(f); free(data); char buf[600]; snprintf(buf, sizeof buf, "could not read '%s' — read error", path->data); sagion_raise(line, "E402", buf); }
    fclose(f);
    SagionStr* r = sagion_str_new(data, n); free(data); return r;
}
void sagion_file_write(SagionStr* path, SagionStr* text, int64_t line) {
    FILE* f = fopen(path->data, "wb");
    if (!f) { char buf[600]; snprintf(buf, sizeof buf, "could not write '%s' — %s", path->data, strerror(errno)); sagion_raise(line, "E402", buf); }
    if (text->len > 0 && fwrite(text->data, 1, text->len, f) != (size_t)text->len) { fclose(f); char buf[600]; snprintf(buf, sizeof buf, "could not write '%s' — write error", path->data); sagion_raise(line, "E402", buf); }
    fclose(f);
}
/* JSON parser -> SagionVal */
typedef struct { const char* p; int64_t line; } JsonCur;
static void json_ws(JsonCur* c) { while (*c->p == ' ' || *c->p == '\t' || *c->p == '\n' || *c->p == '\r') c->p++; }
static SagionVal* json_value(JsonCur* c);
static void json_fail(JsonCur* c, const char* what) { char buf[300]; snprintf(buf, sizeof buf, "fetch failed — invalid JSON (%s)", what); sagion_raise(c->line, "E401", buf); }
static SagionStr* json_string_raw(JsonCur* c) {
    if (*c->p != '"') json_fail(c, "expected a string");
    c->p++;
    size_t cap = 32, n = 0; char* out = (char*)malloc(cap);
    while (*c->p && *c->p != '"') {
        uint64_t cp = 0;
        if (*c->p == '\\') {
            c->p++;
            char e = *c->p;
            if (e == 'u') {
                cp = strtoul(c->p + 1, NULL, 16); c->p += 5;
                if (cp >= 0xD800 && cp <= 0xDBFF && c->p[0] == '\\' && c->p[1] == 'u') {
                    uint64_t lo = strtoul(c->p + 2, NULL, 16);
                    if (lo >= 0xDC00 && lo <= 0xDFFF) { cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00); c->p += 6; }
                }
            } else {
                switch (e) { case 'n': cp = '\n'; break; case 't': cp = '\t'; break; case 'r': cp = '\r'; break; case 'b': cp = '\b'; break; case 'f': cp = '\f'; break; default: cp = (unsigned char)e; break; }
                c->p++;
            }
        } else { cp = (unsigned char)*c->p; c->p++; }
        char enc[4]; int en;
        if (cp < 0x80) { enc[0] = (char)cp; en = 1; }
        else if (cp < 0x800) { enc[0] = 0xC0 | (cp >> 6); enc[1] = 0x80 | (cp & 63); en = 2; }
        else if (cp < 0x10000) { enc[0] = 0xE0 | (cp >> 12); enc[1] = 0x80 | ((cp >> 6) & 63); enc[2] = 0x80 | (cp & 63); en = 3; }
        else { enc[0] = 0xF0 | (cp >> 18); enc[1] = 0x80 | ((cp >> 12) & 63); enc[2] = 0x80 | ((cp >> 6) & 63); enc[3] = 0x80 | (cp & 63); en = 4; }
        if (n + en > cap) { cap *= 2; out = (char*)realloc(out, cap); }
        memcpy(out + n, enc, en); n += en;
    }
    if (*c->p != '"') { free(out); json_fail(c, "unterminated string"); }
    c->p++;
    SagionStr* r = sagion_str_new(out, n); free(out); return r;
}
static SagionVal* json_value(JsonCur* c) {
    json_ws(c);
    char ch = *c->p;
    if (ch == '{') {
        c->p++; SagionDict* d = sagion_dict_new();
        json_ws(c);
        if (*c->p == '}') { c->p++; return sagion_val_dict(d); }
        while (1) {
            json_ws(c);
            SagionStr* ks = json_string_raw(c);
            SagionVal* key = sagion_val_text(ks);
            json_ws(c);
            if (*c->p != ':') json_fail(c, "expected ':'");
            c->p++;
            SagionVal* v = json_value(c);
            sagion_dict_set(d, key, v);
            json_ws(c);
            if (*c->p == ',') { c->p++; continue; }
            if (*c->p == '}') { c->p++; break; }
            json_fail(c, "expected ',' or '}'");
        }
        return sagion_val_dict(d);
    }
    if (ch == '[') {
        c->p++; SagionAList* l = sagion_alist_new();
        json_ws(c);
        if (*c->p == ']') { c->p++; return sagion_val_alist(l); }
        while (1) {
            SagionVal* v = json_value(c);
            sagion_alist_push(l, v);
            json_ws(c);
            if (*c->p == ',') { c->p++; continue; }
            if (*c->p == ']') { c->p++; break; }
            json_fail(c, "expected ',' or ']'");
        }
        return sagion_val_alist(l);
    }
    if (ch == '"') { SagionStr* s = json_string_raw(c); return sagion_val_text(s); }
    if (strncmp(c->p, "true", 4) == 0) { c->p += 4; return sagion_val_bool(1); }
    if (strncmp(c->p, "false", 5) == 0) { c->p += 5; return sagion_val_bool(0); }
    if (strncmp(c->p, "null", 4) == 0) { c->p += 4; return sagion_val_none(); }
    char* end = NULL; double dv = strtod(c->p, &end);
    if (end == c->p) json_fail(c, "unexpected character");
    c->p = end;
    if (dv == floor(dv) && sagion_i64_safe(dv) && !strchr(c->p - 1, '.')) return sagion_val_int((int64_t)dv);
    return sagion_val_float(dv);
}
typedef struct { char* data; size_t len, cap; } FetchBuf;
static size_t fetch_sink(void* ptr, size_t size, size_t nmemb, void* ud) {
    FetchBuf* b = (FetchBuf*)ud; size_t n = size * nmemb;
    if (b->len + n > (size_t)16 * 1024 * 1024) return 0; /* 16 MiB response cap */
    if (b->len + n > b->cap) { b->cap = (b->len + n) * 2 + 64; b->data = (char*)realloc(b->data, b->cap); }
    memcpy(b->data + b->len, ptr, n); b->len += n; return n;
}
SagionVal* sagion_web_fetch(SagionStr* url, int64_t line) {
    typedef void* (*CurlFn)(void); typedef int64_t (*CurlOpt)(void*, int64_t, ...); typedef int64_t (*CurlDo)(void*);
    typedef void (*CurlClean)(void*); typedef int64_t (*CurlInfo)(void*, int64_t, ...);
    static void* handle = NULL; static CurlFn p_init; static CurlOpt p_opt; static CurlDo p_do; static CurlClean p_cleanup; static CurlInfo p_info;
    if (!handle) {
        handle = dlopen("libcurl.so.4", RTLD_NOW);
        if (handle) {
            p_init = (CurlFn)dlsym(handle, "curl_easy_init");
            p_opt = (CurlOpt)dlsym(handle, "curl_easy_setopt");
            p_do = (CurlDo)dlsym(handle, "curl_easy_perform");
            p_cleanup = (CurlClean)dlsym(handle, "curl_easy_cleanup");
            p_info = (CurlInfo)dlsym(handle, "curl_easy_getinfo");
            if (!p_init || !p_opt || !p_do) handle = NULL;
        }
        if (!handle) sagion_raise(line, "E401", "fetch failed — web support is unavailable in this build");
    }
    void* curl = p_init();
    FetchBuf b = {NULL, 0, 0};
    p_opt(curl, 10002 /*URL*/, url->data);
    p_opt(curl, 20011 /*WRITEFUNCTION*/, fetch_sink);
    p_opt(curl, 10001 /*WRITEDATA*/, &b);
    p_opt(curl, 13 /*TIMEOUT*/, 10L);
    p_opt(curl, 78 /*CONNECTTIMEOUT*/, 5L);
    p_opt(curl, 52 /*FOLLOWLOCATION*/, 1L);
    p_opt(curl, 68 /*MAXREDIRS*/, 10L);
    p_opt(curl, 181 /*PROTOCOLS: http|https*/, 3L);
    /* https start: redirects stay https (no downgrade); http start: either */
    p_opt(curl, 182 /*REDIR_PROTOCOLS*/, strncmp(url->data, "https://", 8) == 0 ? 2L : 3L);
    p_opt(curl, 64 /*SSL_VERIFYPEER*/, 1L);
    p_opt(curl, 81 /*SSL_VERIFYHOST*/, 2L);
    { const char* ca = getenv("CURL_CA_BUNDLE"); if (!ca) ca = getenv("SSL_CERT_FILE");
      if (ca) p_opt(curl, 10065 /*CAINFO*/, ca); }
    int64_t rc = p_do(curl);
    int64_t status = 0;
    if (p_info) p_info(curl, 2097154 /*RESPONSE_CODE*/, &status);
    if (p_cleanup) p_cleanup(curl);
    if (rc == 0 && status >= 400) { free(b.data); char buf[300]; snprintf(buf, sizeof buf, "fetch failed — HTTP %" PRId64, status); sagion_raise(line, "E401", buf); }
    if (rc != 0) { free(b.data); char buf[300]; snprintf(buf, sizeof buf, "fetch failed — network error %" PRId64 "", rc); sagion_raise(line, "E401", buf); }
    if (!b.data) { b.data = (char*)malloc(1); b.len = 0; }
    char* text = (char*)malloc(b.len + 1); memcpy(text, b.data, b.len); text[b.len] = 0; free(b.data);
    JsonCur cur = {text, line};
    SagionVal* v = json_value(&cur);
    free(text);
    return v;
}
