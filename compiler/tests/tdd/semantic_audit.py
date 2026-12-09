#!/usr/bin/env python3
"""Independent v0.2.0 semantic audit, based on 10b9bfb (2026-12-06).
No dependencies beyond Python 3.10+ and a matching installed vaqc.
Run --self-test or --list without a compiler. Never runs rejected programs.
The test harness distinguishes signal-only trap evidence from exact trap reasons.
"""
from __future__ import annotations
import argparse
import concurrent.futures
import dataclasses
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from collections import Counter
from textwrap import dedent

BASE = "10b9bfb3034643cd1b266bfc536d2cb74c0e1ca3"
OUT = '''extern "C" func putchar(ch:i32) i32;
func digits(n:i32) void {
    if n>=10 {digits(n/10);}
    unsafe {putchar(48+n%10);}
}
func out(n:i32) void {
    if n<0 {unsafe {putchar(45);} digits(-n);}
    else {digits(n);}
    unsafe {putchar(10);}
}
'''
RESOURCE = '''class Resource {
    #copy: disabled
    pub var id:i32;
    pub init(n:i32):id(n) {}
}'''
TRACED = RESOURCE.replace('pub init(n:i32):id(n) {}','pub init(n:i32):id(n) {}\n    deinit() {out(id);}')
COUNTED = '''class Counted {
    #copy: enable
    pub var id:i32;
    pub init(n:i32):id(n) {}
    pub copy() Self {out(100+id); Self(id)}
    deinit() {out(id);}
}'''

@dataclasses.dataclass(frozen=True)
class Trial:
    stdin: bytes
    stdout: str
    trap: str = ''

@dataclasses.dataclass(frozen=True)
class Case:
    id: str
    group: str
    mode: str
    source: str
    rationale: str
    control: str = ''
    phase: str = ''
    diagnostic: str = ''
    future_id: str = ''
    trials: tuple[Trial, ...] = ()

CASES: list[Case] = []

def unit(source, imports=(), trace=False):
    return ('package main;\n' + (f'import ({", ".join(imports)});\n' if imports else '')
            + (OUT if trace else '') + dedent(source).strip() + '\n')

def main(body, decl='', result='void'):
    return dedent(decl).strip() + f'\nfunc main() {result} {{\n' + dedent(body).strip() + '\n}\n'

def neg(id, group, bad, control, reason, why, future_id, phase='semantic', imports=(), trace=False):
    CASES.append(Case(id, group, 'reject', unit(bad, imports, trace), why,
                      unit(control, imports, trace), phase, reason, future_id))

def runtime(id, group, body, expected, why, decl='', imports=(), result='void', trials=None):
    CASES.append(Case(id, group, 'run', unit(main(body, decl, result), imports, True), why,
                      trials=tuple(trials) if trials is not None else (Trial(b'', expected),)))

# 1. Declare generic capabilities; preserve syntax/semantic separation.
copy_bodies = {
    'binding': 'var y=x; // BAD\n    y',
    'branch': 'if flag {x} else {x} // BAD',
    'alias': 'ref r=x;\n    r // BAD',
    'nested-block': '{ {x} } // BAD',
    'explicit-return': 'return x; // BAD',
    'tuple': 'var pair=(x,7); // BAD\n    pair.0',
}
for name, body in copy_bodies.items():
    extra = ', flag:bool' if name == 'branch' else ''
    src = f'func probe<T>(x:in T{extra}) T {{\n    {body}\n}}'
    neg('generic.copy.'+name,'generic',src,src.replace('<T>','<T:Copyable>').replace(' // BAD',''),
        r'copyable|cannot copy|copy.*constraint|copy.*guarantee',
        'All forms require Copyable(T) at declaration time, even with no instantiation.', 'generic.missing_copyable')
# Alpha renaming must not affect semantic validity.
for name in ('value','input','element'):
    src=f'func probe<X>({name}:in X) X {{\n    var result={name}; // BAD\n    result\n}}'
    neg('generic.rename.'+name,'generic',src,src.replace('<X>','<X:Copyable>').replace(' // BAD',''),
        r'copyable|cannot copy|copy.*constraint|copy.*guarantee','Renaming symbols cannot remove the capability requirement.','generic.missing_copyable')
neg('generic.copy.transitive','generic','''func takeCopy<T:Copyable>(x:in T) T {x}
func probe<T>(x:in T) T {
    takeCopy(x) // BAD
}''','''func takeCopy<T:Copyable>(x:in T) T {x}
func probe<T:Copyable>(x:in T) T {takeCopy(x)}''',r'copyable|copy.*constraint|constraint.*copy','Forwarding into a constrained generic must prove its contract.','generic.missing_copyable')
neg('generic.copy.pointer-not-target','generic','''func probe<T>(p:*T,x:in T) T {
    x // BAD
}''','''func probe<T:Copyable>(p:*T,x:in T) T {x}''',r'copyable|cannot copy|copy.*constraint','Copyable(*T) does not imply Copyable(T).','generic.missing_copyable')
neg('generic.copy.tuple-of-pointer-not-target','generic','''func probe<T>(p:(*T,i32),x:in T) T {
    x // BAD
}''','''func probe<T:Copyable>(p:(*T,i32),x:in T) T {x}''',r'copyable|cannot copy|copy.*constraint','Copyable((*T,i32)) cannot imply Copyable(T).','generic.missing_copyable')
runtime('generic.copy.positive-composition','generic','var n=4; out(through(in n)); out(branch(in n,false));',
        '4\n4\n','Borrowed alias and branch results copy only with a declared proof.', '''
func through<T:Copyable>(x:in T) T {ref alias=x; var y=alias; y}
func branch<T:Copyable>(x:in T,b:bool) T {if b {x} else {x}}''')
for mode, body in [
    ('explicit', 'var p:(i32,i32)=(4,9); out(project<i32>(p));'),
    ('inferred', 'var p:(i32,i32)=(4,9); out(project(p));'),
    ('literal', 'var n=4; out(project((n,9)));'),
]:
    runtime('generic.copy.tuple-'+mode,'generic',body,'4\n',
            'A Value tuple guarantees structural Copyable; each call tests a distinct inference path.',
            'func project<T>(x:(T,i32)) T {x.0}')
runtime('generic.copy.pointer-noncopyable','generic',
        'var owner=Resource(8); var p=identity(raw owner); out((*p).id);','8\n',
        'A Copyable pointer does not require a Copyable target.', RESOURCE+'''
func identity<T>(p:*T) *T {p}''')
for name,body in [('direct','callback() // BAD'),('alias','ref call=callback;\n    call() // BAD'),
                  ('nested','{ callback() } // BAD')]:
    src=f'func probe<F>(callback:in F) i32 {{\n    {body}\n}}'
    neg('generic.call.'+name,'generic',src,src.replace('<F>','<F:func() i32>').replace(' // BAD',''),
        r'callable|not callable|call.*constraint','Callable requirements survive aliasing and nested scopes.','generic.missing_callable')
neg('generic.call.transitive','generic','''func invoke<F:func() i32>(callback:in F) i32 {callback()}
func probe<F>(callback:in F) i32 {
    invoke(in callback) // BAD
}''','''func invoke<F:func() i32>(callback:in F) i32 {callback()}
func probe<F:func() i32>(callback:in F) i32 {invoke(in callback)}''',r'callable|constraint.*call|call.*constraint','Generic call forwarding requires a declared callable capability.','generic.missing_callable')
runtime('generic.call.alias-and-shadow','generic','out(probe(in value)); out(shadow(0));','8\n7\n',
        'Generic aliases retain the contract; unrelated shadowing must not cause a false rejection.', '''
func value() i32 {8}
func probe<F:func() i32>(callback:in F) i32 {ref call=callback; call()}
func shadow<F>(callback:in F) i32 {{var callback=() i32=>7; callback()}}''')
# No requirement to call a writable callable through a readonly path.
neg('generic.call.writable-alias-readonly','generic','''func probe<F:func#() i32>(callback:mut F) i32 {
    ref readonly=callback;
    readonly#() // BAD
}''','''func probe<F:func#() i32>(callback:mut F) i32 {
    ref# writable=callback;
    writable#()
}''',r'writ|read.only|permission|receiver','Capability on F does not grant a writable alias.','permission.readonly_call')

# 2. Removed grammar: the parser must reject the construct everywhere.
for name,bad,good in [
 ('explicit-type','func f(x:in i32) void {\nvar r:ref i32=ref x; // BAD\n}','func f(x:in i32) void {ref r=x;}'),
 ('type-alias','type Legacy=ref i32; // BAD','type Legacy=*const i32;'),
 ('tuple-type','type Legacy=(i32,ref i32); // BAD','type Legacy=(i32,*const i32);'),
 ('array-type','type Legacy=[2]ref i32; // BAD','type Legacy=[2]*const i32;'),
 ('field-type','class Holder {\nvar item:ref i32; // BAD\npub init(p:*const i32):item(p) {}\n}','class Holder {var item:*const i32; pub init(p:*const i32):item(p) {}}'),
 ('return-type','func f(x:in i32) ref i32 { // BAD\nref x\n}','func f(x:in i32) *const i32 {raw x}'),
 ('tuple-expression','func f(x:in i32) void {\nvar pair=(ref x,1); // BAD\n}','func f(x:in i32) void {var pair=(raw x,1);}'),
 ('nested-block-expression','func f(x:in i32) void {\nvar a={ref x}; // BAD\n}','func f(x:in i32) void {var a={raw x};}'),
 ('conditional-expression','func f(x:in i32,b:bool) void {\nvar a=if b {ref x} else {ref x}; // BAD\n}','func f(x:in i32,b:bool) void {var a=if b {raw x} else {raw x};}'),
 ('from-function','func f(x:in i32) *const i32 from x { // BAD\nraw x\n}','func f(x:in i32) *const i32 {raw x}'),
 ('from-function-type','type Fn=func(x:in i32) *const i32 from x; // BAD','type Fn=func(x:in i32) *const i32;'),
 ]:
    neg('syntax.removed.'+name,'grammar',bad,good,r'ref|from|removed|expected|unexpected',
        'A removed source-language construct cannot remain legal merely under another AST parent.',
        'syntax.removed_from' if name.startswith('from-') else 'syntax.removed_reference',phase='syntax')
neg('syntax.removed.reference-toraw','grammar','''func f(x:in i32) *const i32 {
    ref r=x;
    r.toRaw() // BAD
}''','''func f(x:in i32) *const i32 {ref r=x; raw r}''',r'toRaw|unknown method|no accessible overload|no member','The builtin conversion is removed; ordinary user methods with that spelling need not be prohibited.','reference.removed_conversion')
runtime('syntax.positive.pattern-and-capture','grammar','''var x=some(3); if let some(ref# r)=x {r+=1;}
var a=[2]i32{5,6}; for ref# item in a {item+=2;}
ref# first=a[0]; var f=[ref# first]() void=>{first++;}; f#();
out(x? orelse 0); out(a[0]); out(a[1]);''','4\n8\n8\n','Deleting old syntax must preserve all legitimate reference grammar contexts.')
runtime('syntax.raw-whitespace','grammar','''var n=3; var p=raw n; var a=raw (*p); var b=raw(*p);
*a=7; out(*b);''','7\n','Grouping and whitespace cannot change raw-address semantics.')

# 3. Move vs relocation: Copyable does not prohibit explicit Move.
for name,decl,body,expected in [
 ('copyable-int-grouped','','var x=1; var y=move (x); out(y); x=3; out(x);','1\n3\n'),
 ('copyable-pointer-grouped','','var n=1; var x=raw n; var y=move(x); *y=2; out(n);','2\n'),
 ('copyable-tuple','','var x=(1,2); var y=move x; out(y.0+y.1);','3\n'),
 ('copyable-array','','var x=[2]i32{1,2}; var y=move x; out(y[0]+y[1]);','3\n'),
 ('copyable-optional','','var x:?i32=some(1); var y=move x; out(y? orelse 0);','1\n'),
 ('copyable-custom',COUNTED,'var x=Counted(2); var y=move x; out(y.id+200);','202\n2\n'),
 ('copyable-function','func value() i32 {1}','var x:func() i32=value; var y=move x; out(y());','1\n'),
 ('move-self-copyable',COUNTED,'var x=Counted(2); x=move x; out(x.id+200);','202\n2\n'),
 ]:
    runtime('move.'+name,'ownership',body,expected,
        'Explicit Move requires Movable, independently of Copyable; no copy hooks or duplicate destruction.',decl)
for name,decl,setup,bad,good in [
 ('alias-noncopy',RESOURCE,'var x=Resource(1); ref# r=x;','var y=move r;','var y=move x;'),
 ('pointer-target',RESOURCE,'var x=Resource(1); var p=raw x;','var y=move (*p);','var y=move x;'),
 ]:
    prefix=decl+'\nfunc f() void {\n'+setup+'\n'
    neg('move.'+name,'ownership',prefix+bad+' // BAD\n}',prefix+good+'\n}',
        r'move.*requires.*(local|own)|source cannot be moved',
        'Move still requires an eligible complete owning position.', 'ownership.move_nonowner')
runtime('move.relocation-double-swap','ownership','''var a=Counted(3); var b=Counted(7);
ref# left=a; ref# right=b; core.swap(mut left,mut right);
out(a.id+200); out(b.id+200); core.swap(mut a,mut b);
out(left.id+200); out(right.id+200);''','207\n203\n203\n207\n7\n3\n',
        'Relocation is allowed for Copyable movable objects without copy/destructor hooks.',COUNTED,('core',))
runtime('move.relocation-container-insert','ownership', """var value=Counted(4);
{
    var heap=coll.Vec<Counted>(); heap.push#(value)!;
    var fixed=coll.FixedVec<Counted,2>(); fixed.push#(value);
    out(heap[0].id+200); out((*fixed.getPtr(0).unwrap()).id+300);
}
out(value.id+400);""", '104\n104\n204\n304\n4\n4\n404\n4\n',
        'Value-mode insertion copies once per caller and relocates each argument into its final slot.',
        COUNTED, ('coll',), result='!void')
runtime('move.fixed-vec-full-retains-owner','ownership', """{
    var slots=coll.FixedVec<Resource,1>();
    switch slots.push#(Resource(1)) {coll.PushResult.Stored => {}, _ => panic("first insertion")}
    switch slots.push#(Resource(2)) {
        coll.PushResult.Full(returned) => {out(returned.id+100);},
        _ => panic("full insertion"),
    }
    out(i32(slots.len())!+200); out((*slots.getPtr(0).unwrap()).id+300);
}""",'102\n2\n201\n301\n1\n',
        'A full insertion returns its rejected owner and preserves the initialized slot and length.',
        TRACED, ('coll',), result='!void')
runtime('move.alias-copy-versus-move','ownership','''var x=Counted(4); ref r=x; {var y=r; out(y.id+200);} out(x.id+300);''','104\n204\n4\n304\n4\n',
        'Reading a fixed alias of a Copyable target invokes its actual copy semantics.',COUNTED)
runtime('move.reinitialize-via-owner','ownership','''var x=Resource(1); ref# r=x; var p=raw x;
var old=move x; x=Resource(2); r=move x; out(r.id+100); out((*p).id+200); out(old.id+300); drop old; drop x;''',
        '102\n202\n301\n1\n2\n','Self-move through a fixed alias retains the direct slot and avoids cleanup.',TRACED)

neg('place.tuple-pointer-requires-explicit-deref','place',
    'type Pair=(i32,i32);\nfunc f(p:**const Pair) i32 {p.0} // BAD',
    'type Pair=(i32,i32);\nfunc f(p:**const Pair) i32 {(*p).0}',
    r'pointer|derefer|member|tuple',
    'A dot selector may dereference one layer, not two, including tuple projection.',
    'place.implicit_dereference')

runtime('place.tuple-pointer-btree-projection','place', """var tree=coll.BTreeMap<i32,i32>.withComparator(less);
tree.insert#(3,30)!; tree.insert#(1,10)!;
var first=tree.first().unwrap(); out(*first.0); out(*first.1);
var last=tree.last().unwrap(); out(*last.0); out(*last.1);""",
        '1\n10\n3\n30\n', 'B-tree access projects tuple entries after explicit dereference.',
        'func less(a:*const i32,b:*const i32) bool {*a < *b}', ('coll',), result='!void')

# 4. Place/permission distinctions and noalias assumptions.
POINTER_HOLDER='''class Holder {
    pub var value:i32;
    pub var ptr:*i32;
    pub init(p:*i32):value(1),ptr(p) {}
    pub method readPtr() *i32 {ptr}
}'''
runtime('place.const-owned-independent','place','''var n=5; const h=Holder(raw n);
*h.ptr=7; var p=h.readPtr(); *p+=2; out(n); out(h.value);''','9\n1\n',
        'Readonly ownership path does not recursively freeze an independent pointer target.',POINTER_HOLDER)
neg('place.const-owned-field','place',POINTER_HOLDER+'''\nfunc f(p:*i32) void {
    const h=Holder(p);
    h.value=9; // BAD
}''',POINTER_HOLDER+'''\nfunc f(p:*i32) void {const h=Holder(p); *h.ptr=9;}''',r'read.only|writ|const|permission','Owning fields remain readonly, unlike independent pointees.','permission.readonly_write')
neg('place.const-pointer-slot','place','''func f(p:*i32,q:*i32) void {
    const slot=p;
    slot=q; // BAD
}''','''func f(p:*i32,q:*i32) void {var slot=p; slot=q;}''',r'read.only|writ|const|permission','The pointer slot and pointer target have separate permissions.','permission.readonly_write')
runtime('place.readonly-handle-alias','place','''var x=2; var y=5; var p=raw x; ref r=p;
*p=3; *r+=2; p=raw y; *r+=4; out(x); out(y);''','5\n9\n',
        'Readonly alias observes the pointer slot rebinding and still permits independent target writes.')
runtime('place.converted-versus-exact-in','place','''var x=3; var y=8; var p=raw x;
out(exact(in p,mut p,raw y)); p=raw x;
out(narrow(in p,mut p,raw y)); out(*p);''','8\n3\n8\n',
        'Exact in borrows the slot; permission-narrowed in materializes a separate handle.', '''
func exact(a:in *i32,b:mut *i32,c:*i32) i32 {b=c; *a}
func narrow(a:in *const i32,b:mut *i32,c:*i32) i32 {b=c; *a}''')
runtime('place.alias-index-single-evaluation','place','''var a=[2]i32{10,20}; var i:usize=0;
ref# r=a[index(mut i)]; r+=1; r+=2; out(i32(i)! catch -1); out(a[0]); out(a[1]);''','1\n13\n20\n',
        'A fixed alias evaluates a dynamic projection once, not once per use.', 'func index(i:mut usize) usize {var old=i; i++; old}')
# Ratified: exactly one dereference per selector, with explicit spelling preserved.
METHOD='''class C {pub var n:i32; pub init():n(1) {} pub method get() i32 {n} pub method# edit() void {n++;}}'''
for name,bad,good in [('field','var n=p.n;','var n=(*p).n;'),('method','var n=p.get();','var n=(*p).get();'),('writable-method','p.edit#();','(*p).edit#();')]:
    prefix=METHOD+'\nfunc f(p:**C) void {\n'
    neg('place.no-implicit-deref.'+name,'place',prefix+bad+' // BAD\n}',prefix+good+'\n}',r'pointer|derefer|member|method','A selector cannot dereference two pointer layers; the positive control explicitly removes one layer.','pointer.implicit_deref')
runtime('place.dot-member-equivalence','place','''var c=C(); var p=raw c; p.edit#(); out(p.n); out((*p).get());
var pair=(3,4); var q=raw pair; out(q.0); out((*q).1);
var box=new C()!; box.edit#(); out(box.get()); out((*box).n);''','2\n2\n3\n4\n2\n2\n',
        'One-layer pointer and Box dot selectors preserve explicit projection behavior.',METHOD,result='!void')
runtime('place.explicit-deref-defer','place','''var n=3; var p=raw n; {defer inc(mut *p); n=7;} out(n);''','8\n',
        'Ordinary valid explicit dereference in deferred registration does not require unsafe.','func inc(n:mut i32) void {n++;}')
runtime('place.multiple-alias-call','place','''var n=1; ref# r=n; var p=raw n; edit(mut r,mut *p,mut n); out(n);''','16\n',
        'Three writable paths can alias, with source order preserved under optimization.', 'func edit(a:mut i32,b:mut i32,c:mut i32) void {a=4; b+=a; c+=b;}')

# 5. Lifetime of locations, values, and independent allocations.
neg('lifetime.definite-branch-origin-set','lifetime','''func f(flag:bool) *i32 {
    var a=1; var b=2;
    var p=if flag {raw a} else {raw b};
    return p; // BAD
}''','''func f(flag:bool,a:mut i32,b:mut i32) *i32 {
    var p=if flag {raw a} else {raw b}; return p;
}''',r'escape|local|lifetime|dangl|invalid','All possible origins are locals, hence the escaping pointer is certainly invalid.','lifetime.local_escape')
runtime('lifetime.external-unknown-not-proof','lifetime','''var x=3; var p=pass(raw x); *p=9; out(x);''','9\n',
        'Returning an independent pointer without a from clause cannot require a complete provenance proof.', 'func pass(p:*i32) *i32 {var pair=(p,7); pair.0}')
neg('lifetime.dangling-in-selected-aggregate-slot','lifetime','''func f() i32 {
    var a=1; var b=2; var slots=[2]*i32{raw a,raw b};
    drop a;
    return *slots[0]; // BAD
}''','''func f() i32 {var a=1; var b=2; var slots=[2]*i32{raw a,raw b}; drop a; return *slots[1];}''',r'dangl|lifetime|invalid|ended|dead|drop','Known dead field must not poison its live sibling, nor escape detection.','lifetime.invalid_address')
runtime('lifetime.aggregate-overwrite-one-slot','lifetime','''var a=1; var b=2; var c=3; var p=[2]*i32{raw a,raw b};
p[0]=raw c; drop a; *p[0]+=10; *p[1]+=20; out(c); out(b);''','13\n22\n',
        'Replacing one pointer element replaces only its origin.')
neg('lifetime.captured-field-after-replacement','lifetime',RESOURCE+'''\nfunc f() i32 {
    var x=Resource(1); ref member=x.id;
    var callback=[ref member]() i32=>member;
    x=Resource(2);
    return callback(); // BAD
}''',RESOURCE+'''\nfunc f() i32 {var x=Resource(1); ref member=x.id; var callback=[ref member]() i32=>member; x.id=2; return callback();}''',r'invalid|lifetime|ended|dangl|position|capture','A captured interior position does not survive replacement of its owner.','lifetime.invalid_address')
runtime('lifetime.box-in-aggregate-move','lifetime','''var box=new Resource(4)!; var p=raw *box;
var pair=(move box,9); (*p).id+=3; out((*pair.0).id);''','7\n',
        'Moving a Box into an aggregate transfers the allocation rather than relocating the payload.',RESOURCE,result='!void')
neg('lifetime.box-drop-after-aggregate-move','lifetime',RESOURCE+'''\nfunc f() !i32 {
    var box=new Resource(4)!; var p=raw *box;
    var pair=(move box,9); drop pair;
    return (*p).id; // BAD
}''',RESOURCE+'''\nfunc f() !i32 {var box=new Resource(4)!; var p=raw *box; var pair=(move box,9); return (*p).id;}''',r'invalid|lifetime|ended|dangl|drop','Once the aggregate owner is dropped, its unique allocation is no longer valid.','lifetime.invalid_address')
runtime('lifetime.same-swap-projection','lifetime','''var a=Resource(4); ref# r=a; var p=raw a.id;
core.swap(mut r,mut a); *p+=2; out(a.id+100);''','106\n6\n',
        'Self-swap preserves interior position identity and invokes no cleanup.',TRACED,('core',))

# Zero-size owned objects still have distinct source-level storage identities.
EMPTY = """class Empty {#copy: disabled; pub init() {} pub method value() i32 {7} deinit() {out(1);}}"""
runtime('lifetime.zero-sized-distinct-slots','lifetime',"""var a=Empty(); var b=Empty(); var p=raw b;
core.swap(mut a,mut b); drop a; out((*p).value());""",'1\n7\n1\n',
        'Storage identity cannot rely exclusively on numerical address equality for zero-size values.',EMPTY,('core',))
neg('lifetime.zero-sized-dead-slot','lifetime',EMPTY+"""\nfunc f() i32 {
    var a=Empty(); var b=Empty(); var p=raw a;
    drop a;
    return (*p).value(); // BAD
}""",EMPTY+"""\nfunc f() i32 {var a=Empty(); var b=Empty(); var p=raw b; drop a; return (*p).value();}""",
    r'invalid|lifetime|ended|dangl|drop','Zero-size storage has a lifetime even if it has no data bytes.','lifetime.invalid_address',trace=True)
# Use an already-owned Copyable parameter, not a stack constructor requiring
# a relocation. The negative then reaches the explicit move in the unsafe block.
neg('move.unsafe-pinned','ownership',"""class P { #copy: enable; #move: disabled; pub init() {} }
func f(n:P) void {
    var q=unsafe {move n}; // BAD
}""","""class P { #copy: enable; #move: disabled; pub init() {} }
func f(n:P) void {var q=unsafe {raw n};}""",r'movable|move|pinned|relocat','Unsafe cannot waive non-Movable eligibility.','ownership.move_nonmovable')
neg('lifetime.unsafe-local-escape','lifetime',"""func f() *i32 {
    var n=1;
    return unsafe {raw n}; // BAD
}""","""func f(n:mut i32) *i32 {return unsafe {raw n};}""",r'local|escape|lifetime|dangl','Unsafe cannot waive statically definite address escape errors.','lifetime.local_escape')
neg('place.unsafe-readonly-write','place',"""func f(p:*const i32) void {
    unsafe {*p=1;} // BAD
}""","""func f(p:*const i32) void {unsafe {var n=*p;}}""",r'read.only|writ|const|permission','Unsafe does not implicitly cast away target readonly permissions.','permission.readonly_write')

# 6. Cleanup after value calculation and strict evaluation order.
runtime('cleanup.mixed-registration','cleanup','''var a=Resource(1);
{defer out(10); var b=Resource(2); defer {out(b.id+20);} var c=Resource(3); out(99);}
out(100);''','99\n3\n22\n2\n10\n100\n1\n',
        'Interleave defers and destructors in reverse registration order.',TRACED)
runtime('cleanup.return-value-before-defer','cleanup','out(f());','9\n4\n',
        'Cleanup can mutate local storage but cannot retroactively change the already computed return value.',
        'func f() i32 {var n=4; defer {n=9; out(n);} return n;}')
runtime('cleanup.deferred-pointer-snapshot-versus-slot','cleanup','''var a=1; var b=2; var p=raw a;
{defer show(in p); defer showValue(p); p=raw b;}''','1\n2\n',
        'Value argument snapshots the handle; exact in observes the current slot on cleanup.',
        'func show(p:in *i32) void {out(*p);}\nfunc showValue(p:*i32) void {out(*p);}')
runtime('cleanup.assignment-projection-before-rhs','cleanup','''var a=[2]i32{10,20}; var i:usize=0;
a[index(mut i)]=rhs(mut i); out(i32(i)! catch -1); out(a[0]); out(a[1]);''','12\n1\n99\n20\n',
        'Evaluate target once before RHS, even when RHS changes the index.', '''
func index(i:mut usize) usize {out(12); var old=i; i++; old}
func rhs(i:mut usize) i32 {i=1; 99}''')

# 7. Numeric behavior: one binary per optimization, same runtime input path.
GET='extern "C" func getchar() i32;'
for name,expr,inputs,trap in [
 ('addition','x+1u8',[(0,'1\n'),(127,'128\n'),(254,'255\n'),(255,None)],'IntegerOverflow'),
 ('division','12u8/x',[(1,'12\n'),(2,'6\n'),(3,'4\n'),(0,None)],'DivisionByZero'),
 ('shift','1u8<<x',[(0,'1\n'),(3,'8\n'),(7,'128\n'),(8,None)],'InvalidShift'),
 ]:
    runtime('trap.'+name,'numeric','var x=u8(unsafe {getchar()})!; out(i32(compute(x)));','',
            'Adjacent valid inputs and the failing input exercise the same compiled runtime path.',
            GET+f'\nfunc compute(x:u8) u8 {{{expr}}}',result='!void',
            trials=[Trial(bytes([v]), s or '', trap if s is None else '') for v,s in inputs])

for name,expr,trials in [
 ('signed-division','(-127i8 - 1i8)/(x-1i8)',[(0,'','IntegerOverflow'),(1,'','DivisionByZero'),(2,'-128\n','')]),
 ('signed-remainder','(-127i8 - 1i8)%(x-1i8)',[(0,'0\n',''),(1,'','DivisionByZero'),(2,'0\n','')]),
 ('shift-overflow','2i8<<x',[(5,'64\n',''),(6,'','IntegerOverflow'),(8,'','InvalidShift')]),
]:
    runtime('trap.'+name,'numeric','var x=i8(unsafe {getchar()})!; out(i32(compute(x)));','',
            'Distinguish invalid operands from unrepresentable results at the same runtime entry.',
            GET+f'\nfunc compute(x:i8) i8 {{{expr}}}',result='!void',
            trials=[Trial(bytes([v]), s, trap) for v,s,trap in trials])

# Runner: reject cases use only compiler check; never execute invalid or dangling inputs.
class AuditError(Exception): pass

def require(ok, msg):
    if not ok: raise AuditError(msg)

def invoke(argv, cwd, timeout, stdin=b''):
    return subprocess.run([str(x) for x in argv],cwd=cwd,input=stdin,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,timeout=timeout)

def diagnostics(stderr):
    result=[]
    for line in stderr.decode('utf-8','replace').splitlines():
        try: item=json.loads(line)
        except ValueError: continue
        if isinstance(item,dict) and str(item.get('code','')).startswith('E'): result.append(item)
    return result

def reject_oracle(result,path,line,case,strict):
    require(result.returncode>0,f'expected diagnosed rejection, exit={result.returncode}')
    ds=diagnostics(result.stderr)
    require(bool(ds),'no structured error diagnostic')
    # First diagnostic must be the intended error, not merely some later error.
    d=ds[0]
    require(Path(d.get('path','')).resolve()==path.resolve(),f'wrong diagnostic path: {d}')
    span=d.get('range',{}); start=span.get('start',{}).get('line',-1); end=span.get('end',{}).get('line',start)
    require(start<=line-1<=end,f'wrong diagnostic location, expected line {line}: {d}')
    if strict:
        require(d.get('id')==case.future_id,f'wrong/missing stable diagnostic ID, expected {case.future_id}: {d}')
        require(d.get('phase')==case.phase,f'wrong/missing explicit phase: {d}')
    else:
        require(re.search(case.diagnostic,str(d.get('message','')),re.I),f'wrong diagnostic reason: {d}')

def execute(case,compiler,timeout,strict,output):
    root=output/case.id; root.mkdir(parents=True,exist_ok=True)
    src=root/'main.vqr'; src.write_text(case.source,encoding='utf-8')
    def call(*args): return invoke([compiler,*args],root,timeout)
    def check(syntax=False): return call('check',*(['--syntax-only'] if syntax else []),'--diagnostics=json',src)
    def good(res,desc):
        require(res.returncode==0,f'{desc}: exit={res.returncode}\n{res.stderr.decode("utf-8","replace")}')
    try:
        if case.mode=='reject':
            (root/'control.vqr.txt').write_text(case.control,encoding='utf-8')
            src.write_text(case.control,encoding='utf-8')
            try: good(check(),'positive control')
            except AuditError as e: return 'BLOCKED',str(e)
            finally: src.write_text(case.source,encoding='utf-8')
            if case.phase=='semantic':
                try: good(check(True),'negative syntax prerequisite')
                except AuditError as e: return 'BLOCKED',str(e)
            line=next(i for i,l in enumerate(case.source.splitlines(),1) if '// BAD' in l)
            res=check(case.phase=='syntax')
            (root/'diagnostic.jsonl').write_bytes(res.stderr)
            reject_oracle(res,src,line,case,strict)
            return 'PASS',''
        good(check(),'type check')
        incomplete=[]
        for opt in ('-O0','-O2'):
            work=root/opt[1:]; work.mkdir(); local=work/'main.vqr'; local.write_text(case.source,encoding='utf-8'); exe=work/'program'
            good(invoke([compiler,opt,local,'-o',exe],work,timeout),'build '+opt)
            require(exe.is_file(),'executable missing')
            for i,trial in enumerate(case.trials):
                res=invoke([exe],work,timeout,trial.stdin)
                (work/f'{i}.stdout').write_bytes(res.stdout); (work/f'{i}.stderr').write_bytes(res.stderr)
                detail=f'{opt} input={trial.stdin.hex()}'
                if trial.trap:
                    require(res.stdout==trial.stdout.encode(),f'{detail}: unexpected pre-trap stdout {res.stdout!r}')
                    require(res.returncode in {-4,-5,-6,-8},f'{detail}: expected trap, got {res.returncode}')
                    # Reserved structured reason protocol; current compiler may not emit it.
                    marker=f'VAQRIN_TRAP:{trial.trap}'
                    observed=[l for l in res.stderr.decode('utf-8','replace').splitlines() if l.startswith('VAQRIN_TRAP:')]
                    if observed: require(observed==[marker],f'{detail}: wrong trap reason {observed}')
                    else: incomplete.append(f'{detail}: signal {res.returncode}, reason unverified')
                else:
                    require(res.returncode==0,f'{detail}: unexpected exit {res.returncode}')
                    require(res.stdout==trial.stdout.encode(),f'{detail}: expected {trial.stdout!r}, got {res.stdout!r}')
        return ('TRAP_SIGNAL_ONLY','; '.join(incomplete)) if incomplete else ('PASS','')
    except AuditError as e: return 'FAIL',str(e)
    except (OSError,subprocess.TimeoutExpired) as e: return 'ERROR',str(e)

# Independent coverage for the newly ratified contracts.
runtime('move.box-consume-explicit','ownership','var b=new Resource(3)!; var x=(move b).intoInner(); out(x.id+100);',
    '103\n3\n','Box consumes an explicitly moved named owner, without duplicate destruction.',TRACED,result='!void')
runtime('syntax.direct-nested-wrappers','grammar','var x:???i32=some(some(some(4))); out(x??? orelse 0); out(f()!? orelse 0 catch -1);',
    '4\n3\n','No type-position alias or wrapper-depth restriction.', 'func f() !?i32 {ok(some(3))}')
runtime('syntax.for-let','grammar','var n=0; for let some(x)=next(mut n) {defer out(x); if x==2 {continue;} out(x+10);} out(n);',
    '11\n1\n2\n13\n3\n3\n','Each iteration evaluates the scrutinee once and cleans up before continuing.',
    'func next(n:mut i32) ?i32 {if n==3 {return null;} n++; some(n)}')
runtime('syntax.switch-binding-exhaustive','grammar','out(f(0)); out(f(7));','1\n9\n',
    'A bare binding is irrefutable and supplies exhaustiveness.','func f(x:i32) i32 {switch x {0=>1, value=>value+2}}')
neg('move.copyable-source-invalid','ownership','func f() i32 {\n var x=1; var y=move x;\n x // BAD\n}',
    'func f() i32 {var x=1; var y=move x; y}',r'moved|uninitial|invalid|alive|ownership',
    'Copyable Move invalidates the source, rather than silently copying.','ownership.use_after_move')
neg('move.box-implicit-consumption','ownership','func f() !i32 {\n var b=new i32(3)!;\n b.intoInner() // BAD\n}',
    'func f() !i32 {var b=new i32(3)!; (move b).intoInner()}',r'move|consum|receiver|owner',
    'Box obeys the same explicit consuming receiver contract.','ownership.consume_receiver')


# 2026-12-08 independent probes: use existing syntax and contract, not proposal APIs.
neg('review.generic.unwrap-arity','generic',
    'func f(x:?i32) i32 {\n x.unwrap<i64>() // BAD\n}',
    'func f(x:?i32) i32 {x.unwrap()}',
    r'generic|type argument|non.generic|no matching (method|overload)',
    'A non-generic builtin must not silently ignore explicit type arguments.',
    'call.unexpected_generic_arguments')
neg('review.generic.some-arity','generic',
    'func f() ?i32 {\n some<i64>(7) // BAD\n}',
    'func f() ?i32 {some(7)}',r'generic|type argument|non.generic',
    'Inferred wrapper construction must not silently ignore explicit type arguments.',
    'call.unexpected_generic_arguments')
neg('review.grammar.reserved-let','grammar',
    'func f() i32 {\n var let=7; // BAD\n 7\n}',
    'func f() i32 {var item=7; 7}',r'expected an identifier|reserved|keyword',
    'The normative reserved-word list must be honored outside contextual syntax.',
    'syntax.reserved_word',phase='syntax')
runtime('review.place.projected-array','place',
    'var h=Holder{data:[2]i32{1,2}}; for ref# item in h.data {item+=10;} out(h.data[0]); out(h.data[1]);',
    '11\n12\n','Array fields are stable element places; a named whole owner is not required.',
    'class Holder {pub var data:[2]i32;}')
runtime('review.place.pointer-array','place',
    'var a=[2]i32{3,4}; modify(raw a); out(a[0]); out(a[1]);',
    '6\n8\n','The programmer may supply an actual array place through a valid pointer.',
    'func modify(p:*[2]i32) void {for ref# item in *p {item*=2;}}')
runtime('review.trap.optional-unwrap','signals',
    'var value=unsafe {getchar()}; out(extract(value));','',
    'One executable has a valid extraction and a null trap; exact reason is required, not signal-only.',
    GET+'\nfunc extract(n:i32) i32 {var x:?i32=if n==0 {null} else {some(n)}; x.unwrap()}',
    trials=[Trial(b'\x07','7\n'),Trial(b'\x00','','InvalidUnwrap')])
runtime('review.tuple.explicit-constructors','grammar',
    'var x:(i32,)=c.Tuple<i32>(4); var y:c.Tuple<i32> = c.Tuple(5); out(x.0); out(y.0);',
    '4\n5\n','ADR-011: qualified constructors use the same structural type, including import aliases.',
    imports=('core as c',))

def validate():
    ids=set()
    for c in CASES:
        require(c.id not in ids,f'duplicate ID {c.id}'); ids.add(c.id)
        require(re.fullmatch(r'[a-z0-9.-]+',c.id),f'bad ID {c.id}')
        require(c.source.startswith('package main;\n') and c.rationale,c.id)
        if c.mode=='reject':
            require(c.source.count('// BAD')==1 and c.control and c.control!=c.source,c.id)
            require('// BAD' not in c.control,c.id+' control marker')
            require(c.phase in ('syntax','semantic') and c.future_id,c.id)
            re.compile(c.diagnostic)
        else:
            require(c.mode=='run' and c.trials,c.id)
            if any(t.trap for t in c.trials): require(any(not t.trap for t in c.trials),c.id+' missing valid control input')
    return Counter(c.group for c in CASES)

class HarnessTests(unittest.TestCase):
    def test_manifest(self):
        self.assertEqual(sum(validate().values()),102)
        self.assertEqual(Counter(c.mode for c in CASES),{'reject':50,'run':52})
    def test_reject_oracle(self):
        c=next(c for c in CASES if c.id=='generic.copy.binding')
        p=Path('/tmp/main.vqr'); msg={'code':'E230','id':c.future_id,'phase':'semantic','path':str(p),'range':{'start':{'line':2},'end':{'line':2}},'message':'missing Copyable constraint'}
        def fake(code=1,**changes): return subprocess.CompletedProcess([],code,b'',json.dumps(dict(msg,**changes)).encode())
        reject_oracle(fake(),p,3,c,True); reject_oracle(fake(),p,3,c,False)
        for result in (fake(0),fake(-6),fake(path='/tmp/other.vqr'),fake(message='undefined name'),fake(range={'start':{'line':1},'end':{'line':1}})):
            with self.assertRaises(AuditError): reject_oracle(result,p,3,c,False)
        for result in (fake(id='other'),fake(phase='syntax')):
            with self.assertRaises(AuditError): reject_oracle(result,p,3,c,True)
    def test_first_error_not_later_match(self):
        c=next(c for c in CASES if c.id=='generic.copy.binding'); p=Path('/tmp/main.vqr')
        d={'code':'E230','path':str(p),'range':{'start':{'line':2}},'message':'missing Copyable'}
        first=dict(d,message='undefined name')
        res=subprocess.CompletedProcess([],1,b'',('\n'.join(map(json.dumps,[first,d]))).encode())
        with self.assertRaises(AuditError): reject_oracle(res,p,3,c,False)

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--self-test',action='store_true'); ap.add_argument('--list',action='store_true')
    ap.add_argument('--compiler',type=Path); ap.add_argument('--filter',default='.')
    ap.add_argument('--output',type=Path,default=Path('vaqrin-audit-results')); ap.add_argument('--jobs',type=int,default=2)
    ap.add_argument('--timeout',type=int,default=60); ap.add_argument('--strict-ids',action='store_true')
    args=ap.parse_args(); counts=validate(); selected=[c for c in CASES if re.search(args.filter,c.id)]
    print(f'Baseline {BASE}; {len(CASES)} cases: {dict(counts)}')
    if args.self_test:
        if not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(HarnessTests)).wasSuccessful(): raise SystemExit(2)
    if args.list:
        for c in selected: print(c.id,c.mode,c.phase,c.rationale,sep='\t')
    if args.compiler is None:
        if not (args.list or args.self_test): ap.error('provide --compiler /path/to/vaqc, or --list / --self-test')
        raise SystemExit(0)
    require(args.jobs>0 and args.timeout>0 and selected,'invalid jobs, timeout or empty case selection')
    compiler=args.compiler.resolve(strict=True); args.output.mkdir(parents=True,exist_ok=True)
    output=Path(tempfile.mkdtemp(prefix='run-',dir=args.output.resolve()))
    version=invoke([compiler,'--version'],output,args.timeout); require(version.returncode==0,'cannot obtain compiler version')
    results=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures={pool.submit(execute,c,compiler,args.timeout,args.strict_ids,output):c for c in selected}
        for f in concurrent.futures.as_completed(futures):
            c=futures[f]; status,detail=f.result(); results.append({'id':c.id,'group':c.group,'status':status,'detail':detail})
            print(f'{status:17} {c.id} {detail[:180]}',flush=True)
    summary=dict(Counter(x['status'] for x in results))
    (output/'results.json').write_text(json.dumps({'reference_commit':BASE,'tested_commit':os.environ.get('GITHUB_SHA','local/unrecorded'),'compiler':str(compiler),'compiler_version':version.stdout.decode('utf-8','replace'),'strict_ids':args.strict_ids,'results':sorted(results,key=lambda x:x['id']),'summary':summary},indent=2)+'\n')
    print(f'{summary}; results: {output}')
    raise SystemExit(0 if summary=={'PASS':len(selected)} else 1)
