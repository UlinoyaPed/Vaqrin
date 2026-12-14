"""Focused negative/positive twins for semantic boundaries missed by the first pass."""
from case_common import add, run, reject, main, unit, RESOURCE, TRACED, COUNTED, ERROR

# Test the access path, not just the permission on the outer binding.
for name,decl,setup,operation,control in [
    ('const-array','','const a=[2]i32{1,2};','a[0]=7;','var n=a[0];'),
    ('const-tuple','','const a=(1,2);','a.0=7;','var n=a.0;'),
    ('in-array','','','a[0]=7;','var n=a[0];'),
    ('const-owned-box',RESOURCE,'const a=new Resource(1)! catch {panic("alloc");};','(*a).id=7;','var n=(*a).id;'),
    ('ref-owned-field',RESOURCE,'var x=Resource(1); ref a=x;','a.id=7;','var n=a.id;'),
    ('readonly-slice','','var a0=[2]i32{1,2}; var a:[]const i32=a0[:];','a[0]=7;','var n=a[0];'),
]:
    sig='a: in [2]i32' if name=='in-array' else ''
    prefix=decl+f'\nfunc f({sig}) void {{\n{setup}\n'
    reject('boundary.permission-'+name,'positions','C04 S08 PERMISSION.OWNED',prefix+operation+' // BAD\n}',control,
           'read.only|const|permission|writ')
run('boundary.const-slice-handle-shallow','positions','C04 PERMISSION.VIEW',main('var a=[2]i32{1,2}; const s:[]i32=a[:]; s[0]=9; out(a[0]);'),'9\n')
run('boundary.in-slice-handle-shallow','parameters','C04 PERMISSION.VIEW',main('var a=[2]i32{1,2}; var s=a[:]; change(in s); out(a[0]);','func change(s:in []i32) void {s[0]=9;}'),'9\n')
run('boundary.converted-in-slice-snapshot','parameters','C01 C02 PERMISSION.VIEW',main('var a=[1]i32{10}; var b=[1]i32{20}; var s=a[:]; out(f(in s,mut s,b[:])); out(s[0]);','func f(a:in []const i32,b:mut []i32,c:[]i32) i32 {b=c; a[0]}'),'10\n20\n')
reject('boundary.mut-slice-no-permission-conversion','parameters','C03 PERMISSION.VIEW','func f(x:mut []const i32) void {}\nfunc g() void {var a=[2]i32{1,2}; var s=a[:]; f(mut s);} // BAD','func g() void {var a=[2]i32{1,2}; var s:[]const i32=a[:]; f(mut s);}','type|exact|convert|permission|mut')
run('boundary.for-ref-array-slice','control','CONTROL S08 PERMISSION.VIEW',main('var a=[3]i32{1,2,3}; for ref# x in a {x+=10;} var s=a[1..3]; for ref# x in s {x*=2;} for ref x in a {out(x);}'),'11\n24\n26\n')
reject('boundary.for-ref-readonly','control','CONTROL PERMISSION.VIEW','func f(a:in [2]i32) void {for ref# x in a {x++;}} // BAD','func f(a:in [2]i32) void {for ref x in a {var n=x;}}','read.only|const|write|permission|ref')
reject('boundary.ref-pattern-nonplace','control','CONTROL S07','func make() ?i32 {some(1)}\nfunc f() void {if let some(ref# x)=make() {x++;}} // BAD','func f() void {var a=make(); if let some(ref# x)=a {x++;}}','place|position|temporary|ref|borrow')

# Known dangling addresses in ordinary aggregate paths. Check only; never
# exercise a potentially undefined access. Valid controls retain the owner.
for name,setup,use,good in [
 ('tuple','var a=(raw x,2);','var n=*a.0;','var n=2;'),
 ('array','var a=[1]*i32{raw x};','var n=*a[0];','var n=2;'),
 ('optional','var a:?*i32=some(raw x);','var n=*(a? orelse {return;});','var n=2;'),
 ('pointer-chain','var p=raw x; var a=raw p;','var n=**a;','var n=2;'),
]:
    reject('boundary.escape-through-'+name,'positions','S04 L05 PROVENANCE',
           f'func f() void {{\nvar x=1; {setup}\ndrop x;\n{use} // BAD\n}}',good,
           'dangl|lifetime|invalid|ended|dead|drop|escape')
run('boundary.aggregate-pointer-siblings-keep-distinct-origins','positions','S04 PROVENANCE',main(
    'var n=1; var live=9; var values=([2]*i32{raw n,raw live},0); drop n; out(*values.0[1]);'),'9\n')
run('boundary.pointer-chain-writable-slot-replacement','positions','S04 PROVENANCE',main(
    'var n=1; var live=9; var p=raw n; var slot=raw p; *slot=raw live; drop n; out(**slot);'),'9\n')
run('boundary.scope-guard-writable-callback','callable','G06',main(
    'var n=2; var run=[n]() void => {n++; out(n);}; '
    'var guard=makeGuard(run); guard.runNow#(); guard.runNow#();',
    'func makeGuard<F:func#() void + Copyable + Movable>(f:F) mem.ScopeGuard<F> {mem.ScopeGuard<F>(f)}'),
    '3\n',imports=('mem',))
run('boundary.task-scope-writable-callback','callable','G06',main(
    'var n=4; var run=[n](group:*task.TaskGroup) !void => {n++; out(n);}; task.scope(run)!;',
    result='!void'),'5\n',imports=('task',))
run('boundary.cmp-explicit-comparator-contract','generics','G06',main(
    'out(cmp.minBy(7,3,less)); out(cmp.maxBy(7,3,less));',
    'func less(a:*const i32,b:*const i32) bool {*a < *b}'),
    '3\n7\n',imports=('cmp',))
run('boundary.streaming-normalizer-writable-operations','toolchain','UNICODE',main(
    "var n=unicode.StreamingNormalizer(unicode.NormalForm.NFC,16); "
    "n.push#('a')!; n.push#('b')!; var bytes=[3]u8{0,0,0}; "
    "out(i32(n.readOutput#(bytes[:]))!); out(i32(bytes[0])); "
    "n.finish#()!; out(i32(n.readOutput#(bytes[:]))!); out(i32(bytes[0]));",
    result='!void'),'1\n97\n1\n98\n',imports=('unicode',))
reject('boundary.return-tuple-local-address','positions','S04 PROVENANCE','func f() (*i32,i32) {var n=1; (raw n,2)} // BAD','func f(n:mut i32) (*i32,i32) {(raw n,2)}','local|escape|return|lifetime|dangl')
reject('boundary.return-local-slice','positions','S04 PROVENANCE','func f() []i32 {var a=[2]i32{1,2}; a[:]} // BAD','func f(a:mut [2]i32) []i32 {a[:]}','local|escape|return|lifetime|dangl')
reject('boundary.return-local-subslice','positions','S04 PROVENANCE',
       'func f() []const i32 {const a=[2]i32{1,2}; var s=a[:]; return s[0..1];} // BAD',
       'func f(a: in [2]i32) []const i32 {var s=a[:]; return s[0..1];}',
       'local|escape|return|lifetime|dangl')
reject('boundary.same-array-slice-branches-preserve-origin','positions','S04 PROVENANCE',
       'func f(flag:bool) []const i32 {const a=[2]i32{1,2}; return if flag {a[:]} else {a[1..2]};} // BAD',
       'func f(a:in [2]i32, flag:bool) []const i32 {return if flag {a[:]} else {a[1..2]};}',
       'local|escape|return|lifetime|dangl')
reject('boundary.dead-array-slice','positions','S04 PROVENANCE',
       'func f() i32 {\nvar a=[2]i32{1,2}; var s=a[:]; drop a;\nreturn s[0]; // BAD\n}',
       'return 1;',
       'local|ended|drop|lifetime|dangl')
reject('boundary.replaced-array-slice','positions','S08 PROVENANCE',
       'func f() i32 {\nvar a=[2]i32{1,2}; var s=a[:]; a=[2]i32{3,4};\nreturn s[0]; // BAD\n}',
       'return a[0];',
       'invalid|position|lifetime')
run('boundary.borrowed-array-subslice','positions','S04 PROVENANCE',
    main('var a=[2]i32{1,2}; var s=tail(mut a); s[0]=7; out(a[1]);',
         'func tail(a: mut [2]i32) []i32 {var s=a[:]; s[1..2]}'),'7\n')
run('boundary.self-assignment-preserves-array-slice','positions','A05 S08 PROVENANCE',
    main('var a=[2]i32{1,2}; var s=a[:]; a=a; s[1]=7; out(a[1]);'),'7\n')
run('boundary.return-independent-pointer','positions','S04 C04 PROVENANCE',main('var n=2; var p=identity(raw n); *p=3; out(n);','func identity(x:*i32) *i32 {x}'),'3\n')
# Result payload life has the same rules as Optional payload life.
reject('boundary.result-payload-no-revival','positions','S07 PROVENANCE',ERROR+'''func f() !void {
var r:!i32=ok(1); var p=raw (r!); r=TestError.Bad; r=ok(2);
var n=*p; // BAD
}''','var n=r!;','payload|dangl|lifetime|invalid|ended')
run('boundary.result-self-swap-preserves-payload','swap','SW05 S07',main('var r:!i32=ok(1); var p=raw (r!); core.swap(mut r,mut r); *p=9; out(r!);',result='!void'),'9\n',imports=('core',))
reject('boundary.result-swap-invalidates-payload','swap','SW06 S07','''func f() !void {
var r:!i32=ok(1); var s:!i32=ok(2); var p=raw (r!); core.swap(mut r,mut s);
var n=*p; // BAD
}''','var n=r!;','payload|dangl|lifetime|invalid|ended|projection',imports=('core',))

# Generic/indirect/constructor/method paths must enforce the same modes.
for name,decl,setup,bad,good in [
 ('indirect','func edit(x:mut i32) void {x++;}','var cb:func(mut i32) void=edit; var n=1;','cb(n);','cb(mut n);'),
 ('constructor','class C { pub init(x:mut i32) {x++;} }','var n=1;','var c=C(n);','var c=C(mut n);'),
 ('method','class C {pub init() {} pub method edit(n:mut i32) void {n++;}}','var c=C();var n=1;','c.edit(n);','c.edit(mut n);'),
 ('static','class C {pub static func edit(n:mut i32) void {n++;}}','var n=1;','C.edit(n);','C.edit(mut n);'),
 ('closure','','var cb=(x:mut i32) void=>{x++;}; var n=1;','cb(n);','cb(mut n);'),
 ('generic','func edit<F:func(x:mut i32) void>(f:in F,n:mut i32) void {f(mut n);}\nfunc inc(n:mut i32) void {n++;}','var n=1;','edit(in inc,n);','edit(in inc,mut n);'),
]:
    reject('boundary.call-marker-'+name,'parameters','C03 G06 CALL.CONTRACT',decl+f'\nfunc f() void {{\n{setup}\n{bad} // BAD\n}}',good,'mut|marker|argument|mode|contract')
run('boundary.indirect-mut-alias','parameters','C05 CALL.CONTRACT',main('var n=1; var cb:func(mut i32,mut i32) void=edit; cb(mut n,mut n); out(n);','func edit(a:mut i32,b:mut i32) void {a=4;b+=a;}'),'8\n')
reject('boundary.move-borrow-parameter','ownership','M05 G06','''func f(x:mut Resource) void {
var y=move x; // BAD
}'''+RESOURCE,'var n=x.id;','borrow|move|owner|mut')
reject('boundary.move-from-in-parameter','ownership','M05 G06','''func f(x:in Resource) void {
var y=move x; // BAD
}'''+RESOURCE,'var n=x.id;','borrow|move|owner|read.only')
reject('boundary.unsafe-indirect-call','callable','G06 CALL.UNSAFE','''unsafe func danger(x:i32) i32 {x}
func f() void {var g:unsafe func(i32) i32=danger;
var n=g(1); // BAD
}''','var n=unsafe {g(1)};','unsafe|danger|permission')
run('boundary.safe-satisfies-unsafe-contract','callable','G06 CALL.UNSAFE',main('out(unsafe {apply(in safe)});','func safe() i32 {9}\nunsafe func apply<F:unsafe func() i32>(f:in F) i32 {f()}'),'9\n')
run('boundary.widen-safe-function-to-unsafe','callable','G06 CALL.UNSAFE',main(
    'var callback:UnsafeCallback=safe; out(unsafe { callback(12) }); out(use(safe));',
    'type UnsafeCallback=unsafe func(i32) i32; func safe(n:i32) i32 {n} '
    'func use(f:UnsafeCallback) i32 {unsafe {f(13)}}'),
    '12\n13\n')
reject('boundary.unsafe-callable-contract-needs-lexical-permission','callable','G06 CALL.UNSAFE',
       'func use<F:unsafe func() i32>(f:in F) i32 {f()} // BAD',
       'func use<F:unsafe func() i32>(f:in F) i32 {unsafe {f()}}',
       'unsafe|permission')
reject('boundary.unsafe-function-fails-safe-callable-contract','callable','G06 CALL.UNSAFE',
       'unsafe func danger() i32 {1}\nfunc call<F:func() i32>(f:in F) i32 {f()}\n'
       'func f() i32 {unsafe {call(danger)}} // BAD',
       'func f() i32 {unsafe {danger()}}',
       'unsafe|overload|constraint|callable')
reject('boundary.generator-does-not-inherit-unsafe','generator','GENERATOR CALL.UNSAFE','''unsafe func danger() i32 {1}
generator g() i32 {
yield danger(); // BAD
}''','yield unsafe {danger()};','unsafe|danger|permission')
run('boundary.explicit-unsafe-generator-body','generator','GENERATOR CALL.UNSAFE',main(
    'var g=unsafe {sample()}; out(g.next#()? orelse 0);',
    'unsafe func value() i32 {5}\nunsafe generator sample() i32 { yield value(); }'),
    '5\n')

# Drop eligibility is about bindings, not object categories.
for name,decl,bad,good in [
 ('global','var x:i32=1;','func f() void {drop x;}','func f() void {var y=x;drop y;}'),
 ('self','', 'class C {pub init() {} method# f() void {drop self;}}','class C {pub init() {} method# f() void {var n=1;drop n;}}'),
 ('capture','', 'func f() void {var x=1;var c=[ref# x]() void=>{drop x;};}','func f() void {var x=1;var c=[ref# x]() void=>{var y=x;drop y;};}'),
]:
    reject('boundary.drop-'+name,'cleanup','D07 DROP.ELIGIBILITY',decl+'\n'+bad+' // BAD',good,'drop|local|binding|self|capture|global',
           phase='removed' if name == 'self' else 'semantic')
run('boundary.drop-value-and-move-param','cleanup','D07 DROP.ELIGIBILITY',main('var x=Counted(1); takeCopy(x); takeOwner(Resource(2)); out(99);',COUNTED+TRACED+'''
func takeCopy(x:Counted) void {drop x;out(10);}
func takeOwner(x:move Resource) void {drop x;out(20);}
'''),'101\n1\n10\n2\n20\n99\n1\n')
run('boundary.defer-shadow-binding','cleanup','D01 D03',main('var n=1; {defer {out(n);} {var n=2;out(n);} n=3;}'),'2\n3\n')
run('boundary.defer-error-lifo','cleanup','D05 E07',main('f()! catch (reason) {out(if reason==TestError.Bad {1}else{0});};',TRACED+ERROR+'''
func f() !void {var a=Resource(4); defer {out(5);} var b=Resource(6); return TestError.Bad;}
'''),'6\n5\n4\n1\n')
run('boundary.defer-in-replacement','cleanup','D01 S01',main('var x=Resource(1); {defer inspect(in x);x=Resource(2);}',TRACED+'func inspect(x:in Resource) void {out(x.id+100);}'),'1\n102\n2\n')

# Generic constraints checked at declaration time, with no useful instance.
reject('boundary.generic-missing-copy-unused','generics','G04 G06','func f<T>(x:in T) T {x} // BAD','func f<T:Copyable>(x:in T) T {x}','copy|constraint|generic')
reject('boundary.generic-missing-callable-unused','generics','G06','func f<F>(callback:in F) i32 {callback()} // BAD','func f<F:func() i32>(callback:in F) i32 {callback()}','callable|constraint|call|generic')
reject('boundary.generic-unknown-through-alias-chain','generics','G06',
       'func f<F>(callback:in F) i32 { ref first=callback; {ref second=first; second()} } // BAD',
       'func f<F:func() i32>(callback:in F) i32 { ref first=callback; {ref second=first; second()} }',
       'generic call requires a declared callable constraint')
reject('boundary.generic-readonly-callback-alias','generics','G06',
       'func f<F:func#() i32>(callback:mut F) i32 { ref handle=callback; handle#() } // BAD',
       'func f<F:func#() i32>(callback:mut F) i32 { ref# handle=callback; handle#() }',
       'mutable callable requires a writable receiver')
run('boundary.generic-concrete-shadow-not-capability','generics','G06',main(
    'out(f(0));', 'func f<F>(callback:in F) i32 { { var callback=() i32=>7; callback() } }'),'7\n')
run('boundary.generic-mode-via-alias','generics','G03 G06',main('var x=3; out(f(move x));','type Alias<T> = T; func f<T:Copyable>(x:move Alias<T>) T {move x}'),'3\n')
run('boundary.generic-conditional-member','generics','G01 G06',main('var a=Store<i32>(); var b=Store<Resource>(); var r=Resource(3);out(a.put(4));out(b.put(move r));','''
class Store<T> {
    pub init() {}
    comptime if meta.isCopyable<T>() {
        pub method put(value:T) i32 {1}
    } else {
        pub method put(value:move T) i32 {2}
    }
}
'''+RESOURCE),'1\n2\n',imports=('meta',))

# Precedence, syntax compatibility and integer/array bounds.
run('boundary.explicit-value-pattern','control','CONTROL',main('out(f(3));out(f(4));','comptime const LIMIT=3; func f(x:i32) i32 {switch x {=LIMIT=>7, n=>n}}'),'7\n4\n')
run('boundary.value-pattern-ranges','control','CONTROL',main(
    'out(f(2)); out(f(3)); out(f(4)); out(f(7)); out(f(8)); out(f(9));',
    '''comptime const LIMIT=3;
func f(n:i32) i32 { switch n { 0..LIMIT => 10, =(LIMIT+1) => 11, 5..=7 => 12, =(LIMIT+6) => 14, _ => 13 } }'''),
    '10\n13\n11\n12\n13\n14\n')
reject('boundary.ref-pattern-switch-temporary','control','CONTROL S07',
       'func f() i32 { switch some(3) { some(ref x) => x, null => 0 } } // BAD',
       'func f() i32 { var n=some(3); switch n { some(ref x) => x, null => 0 } }',
       'place|position|temporary|ref|borrow')
run('boundary.ordinary-const-runtime','control','CONTROL',main('const n=f(4);out(n);','func f(n:i32) i32 {n+1}'),'5\n')
reject('boundary.comptime-depends-on-runtime','control','CONTROL','func f(x:i32) i32 {comptime const n=x; n} // BAD','func f(x:i32) i32 {const n=x; n}','comptime|constant|compile.time')
reject('boundary.comptime-runtime-local-shadows-global','control','CONTROL',
       'comptime const amount=7;\nfunc f(amount:i32) i32 {comptime const n=amount+1; n} // BAD',
       'func f(other:i32) i32 {comptime const n=amount+1; n}',
       'runtime binding|compile.time')
for name,source,control,reason in [



 ('attribute-target',' #copy: disabled; func f() void {}','func f() void {}','attribute|copy|target'),
 ('attribute-value','class C { #copy: maybe; }','class C { #copy: disabled; }','attribute|copy|value'),
 ('duplicate-attribute','class C { #copy: enable; #copy: disabled; }','class C { #copy: disabled; }','attribute|copy|conflict|duplicate'),
 ('old-addr','func f() void {var n=1; var p=&n;}','func f() void {var n=1; var p=raw n;}','address|operator|expression|expected'),
 ('old-saturating','func f(x:u8) u8 {x+|1}','func f(x:u8) u8 {x+%1}','saturat|operator|expected'),
]:
    reject('boundary.syntax-'+name,'syntax','SYNTAX',source+' // BAD',control,reason,phase='removed')
for name,decl,args in [
 ('array-negative','func f(i:i32) i32 {var a=[2]i32{1,2}; a[i]}','-1'),
 ('array-equal-length','func f(i:usize) i32 {var a=[2]i32{1,2}; a[i]}','2'),
 ('slice-equal-length','func f(i:usize) i32 {var a=[2]i32{1,2};var s=a[:];s[i]}','2'),
 ('empty-array','func f(i:usize) i32 {var a=[0]i32{};a[i]}','0'),
 ('left-shift-overflow','func f(a:u8,b:u8) u8 {a<<b}','128u8,1u8'),
 ('wrap-shift-count-still-checked','func f(a:u8,b:u8) u8 {a<<%b}','1u8,8u8'),
]:
    add('boundary.trap-'+name,'numeric','NUMERIC BOUNDS','trap',unit(main(f'var n=f({args}); if n==0 {{return;}}',decl)),stdout='')
run('boundary.parse-explicit-callback-contract','generics','G06',main(
    'out(parse.parseWith<i32,func(str) !i32>("ignored",parser)!);',
    'func parser(value:str) !i32 {4}',result='!void'),'4\n',imports=('parse',))
run('boundary.sync-explicit-callback-contract','generics','G06',main(
    'var lock=sync.Mutex<i32>.new(5); sync.withLock(raw lock,consume)!;',
    'func consume(value:*i32) !void {out(*value);}',result='!void'),'5\n',imports=('sync',))
run('boundary.checked-narrow-and-truncation','numeric','NUMERIC',main('out(i32(checked(255u16)));out(i32(checked(256u16)));out(i32(convert.truncBits<u8,u16>(511u16)));',
         'func checked(n:u16) u8 {u8(n)! catch 7u8}'),'255\n7\n255\n',imports=('convert',))
reject('boundary.checked-narrow-rejects-static-overflow','numeric','NUMERIC',
       'func f() u8 {u8(256u16)! catch 7u8} // BAD',
       'func f() u8 {u8(255u16)! catch 7u8}', 'statically known conversion is out of range')
run('boundary.range-maximum-no-overflow','numeric','NUMERIC CONTROL',main('var n=0;for i in 254u8..=255u8 {n++;out(i32(i));}out(n);'),'254\n255\n2\n')
run('boundary.generator-error-value-is-item','generator','GENERATOR E06',main('var g=f();out(g.next#()?! orelse -1 catch -2);out(g.next#()?! orelse -1 catch -2);out(g.next#()?! orelse -1 catch -2);',ERROR+'generator f() !i32 {yield TestError.Bad;yield ok(7);}'),'-2\n7\n-1\n')
run('boundary.generator-close-after-final-yield','generator','GENERATOR D07',main('var g=f();out(g.next#()? orelse 0);out(g.next#()? orelse 0);g.close#();out(g.next#()? orelse 0);',TRACED+'generator f() i32 {var r=Resource(1);yield 7;out(99);}'),'7\n99\n1\n0\n0\n')

# Explicit package imports, per-declaration visibility and qualified entry.
HELPER='''package helper;
pub func publicValue() i32 {7}
func privateValue() i32 {9}
pub class Counter {pub init() {} pub method value() i32 {8}}
'''
add('boundary.cross-package-public-and-alias','packages','PACKAGE VISIBILITY','project',
    unit(main('out(util.publicValue());var c=util.Counter();out(c.value());'),('helper as util',),trace=True),
    files={'helper/body.vqr':HELPER},entry='main::main',stdout='7\n8\n')
add('boundary.cross-package-private','packages','PACKAGE VISIBILITY','reject',
    unit('func f() i32 {helper.privateValue()} // BAD',('helper',)),
    files={'helper/body.vqr':HELPER},control=unit('func f() i32 {helper.publicValue()}',('helper',)),
    phase='semantic',diagnostic='private|public|visibility|access|not found|unknown')
# NFC names are equivalent; a duplicate declaration may not be accepted just
# because the source byte strings differ. The positive case also verifies
# normalization for references rather than only declarations.
run('boundary.unicode-nfc-use','control','CONTROL UNICODE',main('var caf\u00e9=9;out(cafe\u0301);'),'9\n')
reject('boundary.unicode-nfc-duplicate','control','CONTROL UNICODE','''func f() void {
var caf\u00e9=1;
var cafe\u0301=2; // BAD
}''','var other=2;','duplicate|redecl|binding|already|normaliz')
run('boundary.zero-sized-resource-swap','swap','SW02 SW05 SW12',main('var a=Empty();var b=Empty();core.swap(mut a,mut b);core.swap(mut a,mut a);out(99);','class Empty {#copy: disabled;pub init() {} deinit() {out(1);}}'),'99\n1\n1\n',imports=('core',))

run('boundary.syntax-nested-alias','syntax','SYNTAX',main(
    'var x:T=some(some(some(6))); out(x??? orelse 0);','type T=???i32;'),'6\n')
run('boundary.syntax-nested-function-type','syntax','SYNTAX',main(
    'var f:F=lookup; out(f()!? orelse 0 catch -1);','type F=func() !?i32; func lookup() !?i32 {ok(some(7))}'),'7\n')
run('boundary.syntax-nested-enum-field','syntax','SYNTAX',main(
    'var e=E.V(ok(some(8))); out(switch e {E.V(x)=>x!? orelse 0 catch -1});','enum E {V(!?i32)}'),'8\n')

# Tuple literals contribute typed elements before untyped literals default.
TUPLE_PROJECT = 'func project<T>(value:(T,i32)) T {value.0}'
run('boundary.generic-tuple-literal-and-typed-control','generics','G02',main(
    'var n=4; var pair:(i32,i32)=(n,9); out(project(pair)); out(project((n,9)));',
    TUPLE_PROJECT),'4\n4\n')
run('boundary.generic-tuple-literal-context','generics','G02',main(
    'const n:u16=7; out(i32(second((1,n)))); out(i32(second((n,2))));',
    'func second<T>(pair:(T,T)) T {pair.1}'),'7\n2\n')
run('boundary.generic-tuple-literal-nested-alias','generics','G02',main(
    'const n:u16=7; out(i32(project((true,(n,9))))); out(i32(project((true,(8u16,9)))));',
    'type Pair<A> = (bool,(A,u8)); func project<T>(pair:Pair<T>) T {pair.1.0}'),'7\n8\n')
run('boundary.generic-tuple-literal-default','generics','G02',main(
    'out(project((4,9)));',TUPLE_PROJECT),'4\n')
reject('boundary.generic-tuple-literal-mixed-typed','generics','G02',
       'func second<T>(pair:(T,T)) T {pair.1}\nfunc f(n:u16) u16 {second((1i32,n))} // BAD',
       'func f(n:u16) u16 {second((1u16,n))}',
       'no accessible overload matches the argument types')

CALLABLE_FORWARD = 'func invoke<F:func() i32>(callback:in F) i32 {callback()}'
for name, body, good in [
    ('direct', 'invoke(in callback)', 'invoke(in callback)'),
    ('alias', '{ref target=callback; invoke(in target)}', '{ref target=callback; invoke(in target)}'),
    ('explicit', 'invoke<F>(in callback)', 'invoke<F>(in callback)'),
]:
    reject('boundary.generic-callable-forward-'+name,'generics','G06',
           CALLABLE_FORWARD+f'\nfunc forward<F>(callback:in F) i32 {{{body}}} // BAD',
           f'func forward<F:func() i32>(callback:in F) i32 {{{good}}}',
           'generic call requires a declared callable constraint')
run('boundary.generic-callable-forward-overload','generics','G06',main(
    'out(forward(17));',
    '''func dispatch<F:func() i32>(tag:bool, callback:in F) i32 {callback()}
func dispatch<F>(tag:i32, callback:in F) i32 {tag}
func forward<F>(callback:in F) i32 {dispatch(7i32,in callback)}'''),'7\n')

reject('boundary.generic-callable-forward-owned-copy','generics','G06',
       CALLABLE_FORWARD+'\nfunc forward<F:Copyable>(callback:F) i32 { var local=callback; { ref view=local; invoke(in view) } } // BAD',
       'func forward<F:Copyable + func() i32>(callback:F) i32 { var local=callback; { ref view=local; invoke(in view) } }',
       'generic call requires a declared callable constraint')
WRITABLE_FORWARD = 'func invokeWritable<F:func#() i32>(callback:mut F) i32 {callback#()}'
reject('boundary.generic-callable-forward-owned-move','generics','G06',
       WRITABLE_FORWARD+'\nfunc forward<F>(callback:move F) i32 { var local=move callback; invokeWritable(mut local) } // BAD',
       'func forward<F:func#() i32>(callback:move F) i32 { var local=move callback; invokeWritable(mut local) }',
       'generic call requires a declared callable constraint')
run('boundary.generic-callable-forward-owned-control','generics','G06',main(
    'out(forward(answer)); out(shadow(0));',CALLABLE_FORWARD+
    """
    func answer() i32 { 17 }
    func forward<F:Copyable + func() i32>(callback:F) i32 {
        var local=callback;
        { ref view=local; invoke(in view) }
    }
    func shadow<F:Copyable>(callback:F) i32 {
        var local=callback;
        { var local=answer; invoke(in local) }
    }
    """),'17\n17\n')

reject('boundary.generic-callable-forward-tuple-projection','generics','G06',
       CALLABLE_FORWARD+'\nfunc forward<F>(pair:in ((F,i32),i32)) i32 { { ref local=pair.0.0; invoke(in local) } } // BAD',
       'func forward<F:func() i32>(pair:in ((F,i32),i32)) i32 { { ref local=pair.0.0; invoke(in local) } }',
       'generic call requires a declared callable constraint')
CALLABLE_PROJECTION_MODULE = """package shapes
type CallbackPair<A> = (A,i32);
pub class Holder<A> { pub var callbacks:CallbackPair<A>; }
"""
CALLABLE_PROJECTION = """class Holder<A> { pub var callbacks:(i32,A); }
func forward<F>(value:mut shapes.Holder<F>) i32 {
    { ref# callback=value.callbacks.0; invokeWritable(mut callback) } // BAD
}
"""
add('boundary.generic-callable-forward-field-projection','generics','G06','reject',
    unit(WRITABLE_FORWARD+'\n'+CALLABLE_PROJECTION,('shapes',)),
    files={'shapes/holder.vqr':CALLABLE_PROJECTION_MODULE},
    control=unit(WRITABLE_FORWARD+'\n'+CALLABLE_PROJECTION.replace('forward<F>', 'forward<F:func#() i32>').replace('// BAD',''),('shapes',)),
    diagnostic='generic call requires a declared callable constraint',phase='semantic')
add('boundary.generic-callable-forward-field-control','generics','G06','project',
    unit(main('var item:shapes.Holder<func() i32> = {callbacks:(answer,0)}; out(forward(mut item)); out(shadow(0));',
              WRITABLE_FORWARD+'\n'+CALLABLE_PROJECTION.replace('forward<F>', 'forward<F:func#() i32>').replace('// BAD','')+
              """
              func answer() i32 { 17 }
              func alternate() i32 { 19 }
              func shadow<F>(value:F) i32 {
                  {var value=(alternate,0); ref# callback=value.0; invokeWritable(mut callback)}
              }
              """),('shapes',),trace=True),files={'shapes/holder.vqr':CALLABLE_PROJECTION_MODULE},
    entry='main::main',stdout='17\n19\n')
CALLABLE_CONDITIONAL = """
func choose<F:Copyable>(first:F, second:F, flag:bool) i32 {
    var local=if flag { first } else { second }; invoke(in local) // BAD
}
"""
reject('boundary.generic-callable-forward-conditional','generics','G06',
       CALLABLE_FORWARD+CALLABLE_CONDITIONAL,
       'var local=if flag { first } else { second }; 0',
       'generic call requires a declared callable constraint')
run('boundary.generic-callable-forward-conditional-control','generics','G06',main(
    'out(choose(one,two,true)); out(choose(one,two,false)); out(shadow(0));',
    CALLABLE_FORWARD+CALLABLE_CONDITIONAL.replace('F:Copyable','F:Copyable + func() i32').replace('// BAD','')+
    """
    func one() i32 { 7 }
    func two() i32 { 9 }
    func shadow<F>(first:F) i32 {
        { var first=one; var local=if true { first } else { two }; invoke(in local) }
    }
    """),'7\n9\n7\n')

CALLABLE_SWITCH = """
type Same<A> = A;
func choose<F:Copyable>(first:Same<F>, second:F, flag:bool) i32 {
    var local=switch flag { true => { first }, false => { second } }; invoke(in local) // BAD
}
"""
reject('boundary.generic-callable-forward-switch-alias','generics','G06',
       CALLABLE_FORWARD+CALLABLE_SWITCH,
       'var local=switch flag { true => { first }, false => { second } }; 0',
       'generic call requires a declared callable constraint')
run('boundary.generic-callable-forward-switch-control','generics','G06',main(
    'out(choose(one,two,true)); out(choose(one,two,false)); out(shadow(2));',
    CALLABLE_FORWARD+CALLABLE_SWITCH.replace('F:Copyable','F:Copyable + func() i32').replace('// BAD','')+
    """
    func one() i32 { 7 }
    func two() i32 { 9 }
    func shadow<F>(first:F) i32 {
        var local:func() i32 = switch (one,0) { (first,_) => first }; invoke(in local)
    }
    """),'7\n9\n7\n')
COPY_SWITCH = 'type Same<A> = A;\nfunc read<T>(left:in Same<T>, right:in T, flag:bool) T {\nswitch flag { true => { left }, false => { right } } // BAD\n}'
add('boundary.generic-copy-switch-alias','generics','G04 G06','reject',unit(COPY_SWITCH),
    control=unit(COPY_SWITCH.replace('read<T>', 'read<T:Copyable>').replace('// BAD','')),
    diagnostic='requires a declared Copyable proof',phase='semantic')
CALLABLE_SCOPED = """
func choose<F:Copyable>(first:F, second:F, flag:bool) i32 {
    var local=if flag { var selected=first; selected=second; selected } else {
        var selected=second; selected=first; selected
    };
    invoke(in local) // BAD
}
"""
reject('boundary.generic-callable-forward-scoped-assignment','generics','G06',
       CALLABLE_FORWARD+CALLABLE_SCOPED, '0',
       'generic call requires a declared callable constraint')
run('boundary.generic-callable-forward-scoped-control','generics','G06',main(
    'out(choose(one,two,true)); out(choose(one,two,false));',
    CALLABLE_FORWARD+CALLABLE_SCOPED.replace('F:Copyable','F:Copyable + func() i32').replace('// BAD','')+
    'func one() i32 { 7 } func two() i32 { 9 }'),'9\n7\n')
COPY_ASSIGNMENT = 'func put<T>(left:mut T, right:in T, flag:bool) void {\nif flag { ref alias=right; left=alias; } else { left=right; } // BAD\n}'
add('boundary.generic-copy-branch-assignment','generics','G04 G06','reject',unit(COPY_ASSIGNMENT),
    control=unit(COPY_ASSIGNMENT.replace('put<T>', 'put<T:Copyable>').replace('// BAD','')),
    diagnostic='requires a declared Copyable proof',phase='semantic')

copy_alias_tuple = """func project<T>(input:in T, flag:bool) (T,i32) {
    ref alias=input;
    if flag {(alias,1)} else {(input,2)} // BAD
}"""
add('boundary.generic-copy-fixed-alias-tuple','generics','G04 G06','reject',
    unit(copy_alias_tuple), control=unit(copy_alias_tuple.replace('<T>', '<T:Copyable>').replace('// BAD','')),
    phase='semantic', diagnostic='requires a declared Copyable')
run('boundary.generic-borrow-and-concrete-shadow','generics','G04 G06',main(
    'var n=2; out(observe(in n)); out(shadow(in n));',
    '''func observe<T>(input:in T) i32 {ref alias=input; var pointer=raw alias; 4}
func shadow<T>(input:in T) i32 {ref alias=input; {var alias=3; var local=alias; local}}'''),'4\n3\n')

COPY_FORWARD = 'func takeCopy<U:Copyable>(value:in U) U {value}'
for name, expression in [
    ('inferred', 'takeCopy(in value)'),
    ('explicit', 'takeCopy<T>(in value)'),
    ('alias', '{ref forwarded=value; takeCopy(in forwarded)}'),
]:
    source = COPY_FORWARD+f'\nfunc forward<T>(value:in T) T {{{expression}}} // BAD'
    add('boundary.generic-copy-forward-'+name,'generics','G04 G06','reject',unit(source),
        control=unit(source.replace('func forward<T>', 'func forward<T:Copyable>').replace('// BAD','')),
        phase='semantic',diagnostic='declared Copyable proof')
run('boundary.generic-copy-forward-overload','generics','G04 G06',main(
    'out(pick(7));',
    '''func dispatch<C:Copyable>(tag:bool, value:in C) C {value}
func dispatch<C>(tag:i32, value:in C) i32 {tag}
func pick<T>(value:in T) i32 {dispatch(9i32,in value)}'''),'9\n')
run('boundary.generic-copy-forward-pointer-handle','generics','G04 G06',main(
    'var owner=Resource(5); out(inspect(in owner));',
    COPY_FORWARD+'\nfunc inspect<T>(value:in T) i32 {var address=raw value; var p=takeCopy<*const T>(in address); 5}\n'+RESOURCE),'5\n')

COPY_TUPLE_FORWARD = """
func inspect<U: Copyable>(value: in (U,i32)) i32 { value.1 }
"""
reject('boundary.generic-copy-forward-structural-alias','generics','G04 G06',
       COPY_TUPLE_FORWARD+
       'func forward<T>(pair:in (T,i32)) i32 { {ref local=pair; inspect(in local)} } // BAD',
       'func forward<T:Copyable>(pair:in (T,i32)) i32 { {ref local=pair; inspect(in local)} }',
       'generic call requires a declared Copyable proof')
run('boundary.generic-copy-forward-structural-control','generics','G04 G06',main(
    'var pair=(7,11); out(forward(in pair)); out(shadow(in pair));',
    COPY_TUPLE_FORWARD+
    """
    func forward<T:Copyable>(pair:in (T,i32)) i32 { {ref local=pair; inspect(in local)} }
    func shadow<T>(pair:in (T,i32)) i32 {
        ref local=pair;
        { var local=(4,13); inspect(in local) }
    }
    """),'11\n13\n')

ALIAS_FORWARD_MODULE = """package shapes
type Inner<A> = (?A,i32);
pub type Wrapped<A> = Inner<A>;
pub func inspect<U: Copyable>(value:in Wrapped<U>) i32 { value.1 }
"""
ALIAS_FORWARD = """type Inner<A> = (*const A,i32);
func forward<T>(pair:in shapes.Wrapped<T>) i32 {
    { ref local=pair; shapes.inspect(in local) } // BAD
}
"""
add('boundary.generic-copy-forward-transparent-alias','generics','G04 G06','reject',
    unit(ALIAS_FORWARD,('shapes',)),files={'shapes/types.vqr':ALIAS_FORWARD_MODULE},
    control=unit(ALIAS_FORWARD.replace('forward<T>', 'forward<T:Copyable>').replace('// BAD',''),('shapes',)),
    diagnostic='generic call requires a declared Copyable proof',phase='semantic')
add('boundary.generic-copy-forward-transparent-alias-runtime','generics','G04 G06','project',
    unit(main('var pair:shapes.Wrapped<i32> = (some(7),14); out(forward(in pair));',
              ALIAS_FORWARD.replace('forward<T>', 'forward<T:Copyable>').replace('// BAD','')),
         ('shapes',),trace=True), files={'shapes/types.vqr':ALIAS_FORWARD_MODULE},
    entry='main::main',stdout='14\n')

for name, branch in [
    ('if', 'if flag { p=raw a; } else { p=raw b; }'),
    ('switch', 'switch flag { true => { p=raw a; }, false => { p=raw b; } }'),
]:
    reject('boundary.pointer-slot-join-'+name+'-all-ended','lifetime','PROVENANCE',
           'func use(flag:bool) i32 {\n'
           'var a=7; var b=11; var p:*i32=raw a;\n'+branch+'\n'
           'drop a; drop b;\n*p // BAD\n}', 'p==p; 0',
           'all possible address targets have ended')
run('boundary.pointer-slot-join-live-or-unknown','lifetime','PROVENANCE',main(
    'var outside=19; out(oneLive(true)); out(withUnknown(true,raw outside)); out(unwritten(false));',
    """
    func oneLive(flag:bool) i32 {
        var a=7; var b=11; var p:*i32=raw a;
        if flag { p=raw a; } else { p=raw b; }
        drop b;
        *p
    }
    func withUnknown(flag:bool, outside:*i32) i32 {
        var a=7; var b=11; var p:*i32=raw a;
        switch flag { true => { p=outside; }, false => { p=raw b; } }
        drop a; drop b;
        *p
    }
    func unwritten(flag:bool) i32 {
        var a=23; var b=29; var p:*i32=raw a;
        if flag { p=raw b; }
        drop b;
        *p
    }
    """),'7\n19\n23\n')

reject('boundary.reference-to-raw-builtin-removed','positions','S04',
       'func f(x:in i32) *const i32 {ref alias=x; alias.toRaw()} // BAD',
       'func f(x:in i32) *const i32 {ref alias=x; raw alias}', 'toRaw|no member|unknown method')
run('boundary.reference-to-raw-user-method','positions','S04',main(
    'var cell=Cell(8); ref alias=cell; out(alias.toRaw());',
    'class Cell { var value:i32; pub init(n:i32) : value(n) {} pub method toRaw() i32 {value} }'),'8\n')
run('boundary.reference-to-raw-pattern-places','positions','S04',main(
    'var value=some(3); switch value { some(ref# item)=> {var p:*i32=raw item; *p=8;}, null=>{} } '
    'switch value { some(ref item)=> {var p:*const i32=raw item; out(*p);}, null=>{} }'),'8\n')

run('boundary.raw-fresh-projection-after-loop','positions','S04 S06',main(
    'var first=1; var pair=(8,9); var p=raw first; '
    'for i in 0..1 {p=raw pair.0;} out(*p);'),'8\n')
reject('boundary.raw-replaced-projection-after-loop','positions','S04 S06',
       'func f() i32 {var first=1; var pair=(8,9); var p=raw first;\n'
       'for i in 0..1 {p=raw pair.0;}\n'
       'pair=(11,12);\n*p // BAD\n}',
       'pair.0','projected storage position was invalidated')
run('boundary.raw-pattern-does-not-own-untracked-target','positions','S04 S06',main(
    'var box=some(6); var p=target(raw box); *p=8; out(box.unwrap());',
    '''func target(p:*?i32) *i32 {
        switch *p {some(ref# item)=>raw item, null=>panic("expected a value")}
    }'''),'8\n')

reject('boundary.tail-diagnostic-in-scoped-block','ownership','M01 S06',
       'func f() i32 {\n{\nvar n=1; var kept=move n;\nn // BAD\n}\n}',
       'kept','uninitialized or moved')

# Losing the identity of an individual slot must not erase the proof
# that every possible address refers to local storage.
reject('boundary.pointer-join-of-local-origins','positions','L05 PROVENANCE',
       '''func f(flag:bool, external:*i32) *i32 {
    var a=1; var b=2;
    var p=if flag {raw a} else {raw b};
    return p; // BAD
}''','    return external;','address of local storage cannot escape')
reject('boundary.pointer-join-from-switch-and-if','positions','L05 PROVENANCE',
       '''func f(mode:i32, external:*i32) (*i32,i32) {
    var a=1; var b=2; var c=(3,4);
    var p=switch mode {0=>if mode==0 {raw a} else {raw b}, _=>raw c.1};
    return (p,5); // BAD
}''','    return (external,5);','address of local storage cannot escape')
reject('boundary.pointer-join-from-orelse','positions','L05 PROVENANCE',
       '''func f(flag:bool, external:*i32) *i32 {
    var a=1; var b=2; var opt:?*i32=if flag {some(raw a)} else {null};
    var p=opt? orelse raw b;
    return p; // BAD
}''','    return external;','address of local storage cannot escape')
run('boundary.pointer-join-distinct-local-use','positions','L05 PROVENANCE',main(
    'out(selectLocal(true)); out(selectLocal(false));',
    '''func selectLocal(flag:bool) i32 {
        var a=3; var b=7; var p=if flag {raw a} else {raw b};
        *p
    }'''),'3\n7\n')
run('boundary.pointer-join-keeps-external-choices','positions','L05 PROVENANCE',main(
    'var a=2; var b=5; out(*choose(true,mut a,mut b)); out(*choose(false,mut a,mut b)); out(*mixed(false,raw a));',
    '''func choose(flag:bool,a:mut i32,b:mut i32) *i32 {if flag {raw a} else {raw b}}
       func mixed(flag:bool, external:*i32) *i32 {var local=4; if flag {raw local} else {external}}'''),'2\n5\n2\n')

MARKED_SELECTOR = 'class Editor {pub var n:i32; pub init():n(1) {} pub method# edit() void {n++;}}\n'
for name, sig in [('pointer','**Editor'), ('boxed-pointer','mut ^*Editor')]:
    reject('boundary.marked-selector-one-layer-'+name,'positions','S04 S08',
           MARKED_SELECTOR+f'func f(p:{sig}) void {{\np.edit#(); // BAD\n}}',
           '(*p).edit#();','only one layer is dereferenced')
reject('boundary.marked-selector-readonly-pointee','positions','S04 S08',
       MARKED_SELECTOR+'func f(p:*const Editor) void {\np.edit#(); // BAD\n}',
       'var n=p.n;','requires a writable receiver')

reject('boundary.box-allocation-ends-with-nested-owner','ownership','L05 PROVENANCE',
       '''func f() !i32 {
    var b=new i32(4)!; var p=raw *b;
    var inner=(move b,9); var outer=(0,move inner);
    drop outer;
    return *p; // BAD
}''','    return 4;','Box allocation lifetime has ended')
reject('boundary.box-allocation-ends-at-aggregate-scope-exit','ownership','L05 PROVENANCE',
       '''func f() !i32 {
    var b=new i32(4)!; var p=raw *b;
    {var archive=(move b,9);}
    return *p; // BAD
}''','    return 4;','Box allocation lifetime has ended')
run('boundary.box-allocation-survives-aggregate-transfer','ownership','L05 PROVENANCE',main(
    'var a=new i32(4)!; var b=new i32(7)!; var p=raw *a; var q=raw *b; '
    'var one=(move a,9); var two=(move b,0); var nested=(1,move one); '
    'drop two; *p=5; out((*nested.1.0));',result='!void'),'5\n')
run('boundary.box-allocation-unknown-mutation-keeps-program-legal','ownership','L05 PROVENANCE',main(
    'var a=new i32(4)!; var p=raw *a; var b=new i32(7)!; '
    'core.swap(mut a,mut b); drop a; out(*p);',result='!void'),'4\n',imports=('core',))

run('boundary.box-propagation-failure-does-not-kill-success-owner','ownership','L05 PROVENANCE',main(
    'var b=new i32(4)!; var p=raw *b; succeed()!; out(*p);',
    'func succeed() !void {}',result='!void'),'4\n')

run('boundary.box-lexical-handler-keeps-success-owner','ownership','L05 PROVENANCE',main(
    'use(false); use(true);',TRACED+ERROR+
    """
    func check(fail:bool) !void { if fail { return TestError.Bad; } }
    func use(fail:bool) void {
        {
            var b=new Resource(4)! catch { panic("allocation"); };
            var p=raw *b;
            check(fail)!;
            out(p.id+100);
        } catch { out(9); };
    }
    """),'104\n4\n4\n9\n')
reject('boundary.box-lexical-handler-ends-failed-owner','ownership','L05 PROVENANCE',
       ERROR+"""
func check() !void { return TestError.Bad; }
func f() void {
    var outside=1; var p=raw outside;
    {
        var b=new i32(4)! catch { panic("allocation"); };
        p=raw *b;
        check()!;
    } catch {
        var dead=*p; // BAD
    };
}
""", 'var alive=outside;', 'Box allocation lifetime has ended')

run('boundary.box-allocation-liveness-is-not-loop-binding-state','ownership','L05 PROVENANCE',main(
    'var b=new [2]i32([2]i32{3,4})!; var p=raw *b; '
    'for x in *b {out(x);} out((*p)[1]);',result='!void'),'3\n4\n4\n')
reject('boundary.box-loop-still-checks-owner-binding','ownership','L05 PROVENANCE',
       'func f() !void {\nvar b=new i32(4)!;\nfor i in 0..2 {drop b;} // BAD\n}',
       'for i in 0..2 {var value=*b;}','loop back edge may reach a binding ended by drop')

# A plain slice return can preserve a proven owner without public `from`.
ARRAY_VIEW = '''
class Buffer {
    var data:[2]i32;
    pub init() : data([2]i32{4,9}) {}
    pub method tail() []const i32 {data[1..2]}
}
func view(data:in [2]i32) []const i32 {data[:]}
func stable(data:[]const i32) []const i32 {data}
'''
run('boundary.plain-slice-return-live-owner','lifetime','PROVENANCE',main(
    'var b=Buffer(); var v=b.tail(); var data=[2]i32{2,7}; var a=view(data); out(v[0]); out(a[1]);',
    ARRAY_VIEW),'9\n7\n')
reject('boundary.plain-slice-return-dead-receiver','lifetime','PROVENANCE',ARRAY_VIEW+
       'func f() i32 {var b=Buffer(); var v=b.tail(); drop b;\nv[0] // BAD\n}',
       '1','dangl|lifetime|invalid|ended|dead|drop')
reject('boundary.plain-slice-return-dead-argument','lifetime','PROVENANCE',ARRAY_VIEW+
       'func f() i32 {var data=[2]i32{2,7}; var v=view(data); drop data;\nv[0] // BAD\n}',
       '1','dangl|lifetime|invalid|ended|dead|drop')
reject('boundary.plain-slice-return-propagates-local-escape','lifetime','PROVENANCE',ARRAY_VIEW+
       'func f(external:[]const i32) []const i32 {var b=Buffer();\nb.tail() // BAD\n}',
       'stable(external)','address of local storage cannot escape')

OPTIONAL_ADDRESS = '''
class Pair {
    var item:i32;
    pub init() : item(4) {}
    pub method# address(present:bool) ?*i32 {
        if !present {return null;}
        some(raw item)
    }
}
'''
run('boundary.optional-pointer-result-live-receiver','lifetime','PROVENANCE',main(
    'var b=Pair(); out(if b.address#(false)==null {1} else {0}); var p=b.address#(true).unwrap(); *p=8; drop p; out(*b.address#(true).unwrap());',
    OPTIONAL_ADDRESS),'1\n8\n')
reject('boundary.optional-pointer-result-dead-receiver','lifetime','PROVENANCE',OPTIONAL_ADDRESS+
       'func f() i32 {var b=Pair(); var p=b.address#(true).unwrap(); drop b;\n*p // BAD\n}',
       '1','dangl|lifetime|invalid|ended|dead|drop')
reject('boundary.optional-pointer-result-propagates-local-escape','lifetime','PROVENANCE',OPTIONAL_ADDRESS+
       'func f() ?*i32 {var b=Pair();\nb.address#(true) // BAD\n}',
       'null','address of local storage cannot escape')
run('boundary.optional-pointer-mixed-return-does-not-invent-owner','lifetime','PROVENANCE',main(
    'var a=4; var b=Buffer(); var p=b.select(true,raw a).unwrap(); drop b; out(*p);',
    '''
    class Buffer {
        var item:i32;
        pub init() : item(3) {}
        pub method select(external:bool,p:*i32) ?*const i32 {
            if external {return some(p);}
            some(raw item)
        }
    }'''),'4\n')

run('boundary.opt-insert-pointer-writes-active-payload','positions','PROVENANCE',main(
    'var s:?i32=null; var p:*i32=opt.insert(mut s,4); *p=9; out(s.unwrap());'),'9\n',imports=('opt',))
reject('boundary.opt-insert-pointer-invalidated-by-new-payload','lifetime','PROVENANCE',
       'import (opt)\nfunc f() i32 {var s:?i32=null; var p=opt.insert(mut s,4);\n'
       's=null; s=some(7);\n*p // BAD\n}',
       's.unwrap()','projected storage position was invalidated')
reject('boundary.opt-insert-pointer-detects-source-on-return','lifetime','PROVENANCE',
       'import (opt)\nfunc f(external:*i32) *i32 {var s:?i32=null;\n'
       'opt.getOrInsert(mut s,4) // BAD\n}',
       'external','address of local storage cannot escape')

# Reference bindings remain available on the actual slot, but opt no longer
# reifies them as independently returned values.
reject('boundary.opt-removed-reference-accessors','positions','PROVENANCE',
       'import (opt)\nfunc f(slot:mut ?i32) void {\n'
       'var legacy=opt.asMutRef(mut slot); // BAD\n}',
       'if let some(ref# item)=slot { item++; }','asMutRef|cannot resolve|unknown')
reject('boundary.opt-removed-readonly-reference-accessor','positions','PROVENANCE',
       'import (opt)\nfunc f(slot:in ?i32) void {\n'
       'var legacy=opt.asRef(slot); // BAD\n}',
       'if let some(ref item)=slot { var copy=item; }','asRef|cannot resolve|unknown')

run('boundary.pointer-wrapper-live-payload','lifetime','PROVENANCE',main(
    'var x:?i32=some(2); var p=opt.asMutPtr(mut x).unwrap(); *p=8; out(x.unwrap());'),
    '8\n',imports=('opt',))
reject('boundary.pointer-wrapper-invalidated-payload','lifetime','PROVENANCE',
       'import (opt)\nfunc f() i32 {var x:?i32=some(2); var p=opt.asMutPtr(mut x).unwrap(); x=null;\n'
       '*p // BAD\n}', '1','projected storage position was invalidated')
reject('boundary.pointer-wrapper-local-payload-escape','lifetime','PROVENANCE',
       'import (opt)\nfunc f() ?*i32 {var x:?i32=some(4);\n'
       'opt.asMutPtr(mut x) // BAD\n}', 'null','address of local storage cannot escape')
run('boundary.pointer-forwarding-parameter-slot-is-separate','lifetime','PROVENANCE',main(
    'var x=3; out(*identity(raw x));',
    'func identity(p:*i32) *i32 {var q=p; drop p; q}'),'3\n')
reject('boundary.pointer-forwarding-preserves-outer-local','lifetime','PROVENANCE',
       'func identity(p:*i32) *i32 {p}\nfunc f(external:*i32) *i32 {var x=3;\n'
       'identity(raw x) // BAD\n}', 'identity(external)','address of local storage cannot escape')

run('boundary.linalg-element-pointers-are-ordinary-aliases','positions','PROVENANCE',main(
    'var m=linalg.Matrix<i32>.zeros(2,2)! catch {panic("allocation");}; '
    'var a:*const i32=m.getPtr(1,1).unwrap(); var b:*i32=m.getPtr#(1,1).unwrap(); '
    '*b=7; out(*a); m.set#(1,1,8); out(*a);',
    ''),'7\n8\n',imports=('linalg',))
reject('boundary.linalg-element-pointer-owner-replacement','lifetime','PROVENANCE',
       'import (linalg)\nfunc f() i32 {var v=linalg.Vector<i32>.zeros(2)! catch {panic("allocation");};\n'
       'var p=v.getPtr(0).unwrap(); v=linalg.Vector<i32>.zeros(2)! catch {panic("allocation");};\n'
       '*p // BAD\n}', '*v.getPtr(0).unwrap()','projected storage position was invalidated')
reject('boundary.linalg-element-pointer-owner-return','lifetime','PROVENANCE',
       'import (linalg)\nfunc f(owner:in linalg.Matrix<i32>) ?*const i32 {\n'
       'var m=linalg.Matrix<i32>.zeros(1,1)! catch {panic("allocation");};\n'
       'm.getPtr(0,0) // BAD\n}', 'owner.getPtr(0,0)','address of local storage cannot escape')

run('boundary.btree-get-marked-and-unmarked','positions','PROVENANCE',main(
    'var tree=coll.BTreeMap<i32,i32>.withComparator(less); tree.insert#(3,30)!; '
    'var p:*const i32=tree.getPtr(3).unwrap(); var q:*i32=tree.getPtr#(3).unwrap(); '
    '*q=41; out(*p); if tree.getPtr#(0)==null && tree.getPtr(0)==null {out(1);}',
    'func less(a:*const i32,b:*const i32) bool {*a < *b}',result='!void'),
    '41\n1\n',imports=('coll',))
reject('boundary.btree-get-rejects-address-after-owner-drop','lifetime','PROVENANCE',
       'import (coll)\nfunc f() !i32 {var tree=coll.BTreeMap<i32,i32>.withComparator(less);\n'
       'tree.insert#(3,30)!; var p=tree.getPtr(3).unwrap();\n'
       'drop tree; *p // BAD\n}\nfunc less(a:*const i32,b:*const i32) bool {*a < *b}',
       '*p','target lifetime has ended after drop')

run('boundary.hash-map-get-marked-and-unmarked','positions','PROVENANCE',main(
    'var m=coll.i32Map<i32>(); m.insert#(2,3)!; var a:*const i32=m.getPtr(2).unwrap(); '
    'var b:*i32=m.getPtr#(2).unwrap(); *b=4; out(*a); '
    'if m.getPtr(7)==null && m.getPtr#(7)==null {out(1);}', '',result='!void'),
    '4\n1\n',imports=('coll',))
reject('boundary.hash-map-get-rejects-address-after-owner-drop','lifetime','PROVENANCE',
       'import (coll)\nfunc f() !i32 {var m=coll.i32Map<i32>();\n'
       'm.insert#(2,3)!; var p=m.getPtr(2).unwrap();\n'
       'drop m; *p // BAD\n}', '*p','target lifetime has ended after drop')

run('boundary.map-insertion-pointer-keeps-lazy-and-hit-behavior','positions','PROVENANCE',main(
    'var m=coll.i32Map<i32>(); var first:*i32=m.getOrInsertPtr#(2,3)!; *first=4; '
    'var hit:*i32=m.getOrInsertWithPtr#(2,() i32 => 7)!; out(*hit); '
    'var miss:*i32=m.getOrInsertWithPtr#(5,() i32 => 6)!; out(*miss);',
    '',result='!void'),'4\n6\n',imports=('coll',))
reject('boundary.map-insertion-pointer-owner-return','lifetime','PROVENANCE',
       'import (coll)\nfunc f(owner:mut coll.HashMap<i32,i32>) !*i32 {var m=coll.i32Map<i32>();\n'
       'm.getOrInsertPtr#(1,2) // BAD\n}', 'owner.getOrInsertPtr#(1,2)','address of local storage cannot escape')
reject('boundary.map-insertion-pointer-owner-drop','lifetime','PROVENANCE',
       'import (coll)\nfunc f() !i32 {var m=coll.i32Map<i32>(); var p=m.getOrInsertPtr#(1,2)!;\n'
       'drop m; *p // BAD\n}', '*p','target lifetime has ended after drop')

reject('boundary.json-object-value-address-follows-owner','lifetime','PROVENANCE',
       'import (json)\nfunc f() !void {var obj=json.JsonObject(); obj.insert#("a",json.Value.Bool(true))!;\n'
       'var p=obj.valueAt(0).unwrap();\n'
       'drop obj; json.stringify(*p)!; // BAD\n}',
       'json.stringify(*p)!;', 'target lifetime has ended after drop')
reject('boundary.json-array-value-address-follows-owner','lifetime','PROVENANCE',
       'import (json)\nfunc f() !void {var arr=json.JsonArray(); arr.push#(json.Value.Bool(true))!;\n'
       'var p=arr.get(0).unwrap();\n'
       'drop arr; json.stringify(*p)!; // BAD\n}',
       'json.stringify(*p)!;', 'target lifetime has ended after drop')

reject('boundary.toml-document-key-address-follows-owner','lifetime','PROVENANCE',
       'import (toml)\nfunc f() !void {var table=toml.Document(); table.insertUnique#("a",toml.Value.Bool(true))!;\n'
       'var p=table.get("a").unwrap();\n'
       'drop table; switch *p {toml.Value.Bool(v)=>{if !v {panic("wrong bool");}},_=>{panic("wrong type");}} // BAD\n}',
       'switch *p {toml.Value.Bool(v)=>{if !v {panic("wrong bool");}},_=>{panic("wrong type");}}', 'target lifetime has ended after drop')
reject('boundary.toml-document-index-address-follows-owner','lifetime','PROVENANCE',
       'import (toml)\nfunc f() !void {var table=toml.Document(); table.insertUnique#("a",toml.Value.Bool(true))!;\n'
       'var p=table.valueAt(0).unwrap();\n'
       'table=toml.Document(); switch *p {toml.Value.Bool(v)=>{if !v {panic("wrong bool");}},_=>{panic("wrong type");}} // BAD\n}',
       'switch *p {toml.Value.Bool(v)=>{if !v {panic("wrong bool");}},_=>{panic("wrong type");}}','projected storage position was invalidated')

run('boundary.vec-get-marked-and-unmarked','positions','PROVENANCE',main(
    'var v=coll.Vec<i32>.withCapacity(4)!; v.push#(2)!; '
    'var p:*const i32=v.getPtr(0).unwrap(); var q:*i32=v.getPtr#(0).unwrap(); '
    '*q=7; v.push#(9)!; out(*p); out(*v.getPtr(1).unwrap()); '
    'if v.getPtr(2)==null && v.getPtr#(2)==null {out(1);}',
    '',result='!void'), '7\n9\n1\n',imports=('coll',))
reject('boundary.vec-get-known-owner-drop','lifetime','PROVENANCE',
       'import (coll)\nfunc f() !i32 {var v=coll.Vec<i32>(); v.push#(1)!;\n'
       'var p=v.getPtr(0).unwrap();\n'
       'drop v; *p // BAD\n}', '*p','target lifetime has ended after drop')
reject('boundary.vec-get-readonly-when-unmarked','positions','PROVENANCE',
       'import (coll)\nfunc f(v:in coll.Vec<i32>) void { var p=v.getPtr(0)? orelse {return;};\n'
       '*p=7; // BAD\n}', 'var value=*p;', 'assignment requires a writable location')

run('boundary.vec-slice-forwarded-live-owner','positions','PERMISSION.VIEW PROVENANCE',main(
    'var v=coll.Vec<i32>(); v.push#(3)!; v.push#(5)!; '
    'var s=tail(v); out(s[0]); out(i32(s.len())!);',
    'func tail(v:in coll.Vec<i32>) []const i32 {v.asSlice()[1..2]}',result='!void'),
    '5\n1\n',imports=('coll',))
reject('boundary.vec-slice-return-local-owner','lifetime','PROVENANCE',
       'import (coll)\nfunc f(input:in coll.Vec<i32>) []const i32 {var local=coll.Vec<i32>();\n'
       'return local.asSlice(); // BAD\n}', 'return input.asSlice();',
       'address of local storage cannot escape')
reject('boundary.vec-slice-use-after-owner-drop','lifetime','PROVENANCE',
       'import (coll)\nfunc f() !i32 {var v=coll.Vec<i32>(); v.push#(1)!; var s=v.asSlice();\n'
       'drop v; s[0] // BAD\n}', 's[0]', 'target lifetime has ended after drop')
reject('boundary.vec-slice-use-after-owner-replacement','lifetime','PROVENANCE',
       'import (coll)\nfunc tail(v:in coll.Vec<i32>) []const i32 {v.asSlice()[:]}\n'
       'func f() !i32 {var v=coll.Vec<i32>(); v.push#(1)!; var s=tail(v);\n'
       'v=coll.Vec<i32>(); s[0] // BAD\n}', 's[0]', 'projected storage position was invalidated')

reject('boundary.slice-return-keeps-owner-field-path','lifetime','PROVENANCE',
       'import (coll)\nclass Holder {pub var left:coll.Vec<i32>; pub var right:coll.Vec<i32>;\n'
       ' pub init():left(coll.Vec<i32>()),right(coll.Vec<i32>()) {}\n'
       ' pub method view() []const i32 {left.asSlice()} }\n'
       'func f() !i32 {var h=Holder(); h.left.push#(10)!; var s=h.view();\n'
       'h.left=coll.Vec<i32>(); s[0] // BAD\n}',
       'h.right=coll.Vec<i32>(); s[0]', 'projected storage position was invalidated')
run('boundary.header-secret-value-slices','containers','PROVENANCE',main(
    'var header=http2.HeaderBlock(); header.add#("a","b")!; '
    'var bytes:[]const u8=header.encoded(); out(i32(bytes.len())!); '
    'var secret=crypto.SecretBytes.new(bytes)!; '
    'var view:[]const u8=secret.asSlice(); out(i32(view[8]));',
    result='!void'), '10\n97\n',imports=('http2','crypto'))
reject('boundary.header-encoded-owner-drop','lifetime','PROVENANCE',
       'import (http2)\nfunc f() !u8 {var h=http2.HeaderBlock(); h.add#("a","b")!; var v=h.encoded();\n'
       'drop h; v[8] // BAD\n}', 'v[8]', 'target lifetime has ended after drop')
reject('boundary.secret-slice-owner-drop','lifetime','PROVENANCE',
       'import (crypto)\nfunc f() !u8 {var key=crypto.SecretBytes.new("x".asBytes())!; var v=key.asSlice();\n'
       'drop key; v[0] // BAD\n}', 'v[0]', 'target lifetime has ended after drop')

run('boundary.wrapped-slice-optional-and-result', 'positions', 'PROVENANCE', main(
    'var v=coll.Vec<i32>(); v.push#(7)!; '
    'out(pick(v,true).unwrap()[0]); out(check(v,true)![0]); '
    'if pick(v,false)==null {out(0);} '
    'check(v,false)! catch (reason) {if reason!=TestError.Bad {return reason;} out(1); return;};',
    ERROR + 'func pick(v:in coll.Vec<i32>, exists:bool) ?[]const i32 {'
    'if exists {some(v.asSlice())} else {null}}\n'
    'func check(v:in coll.Vec<i32>, valid:bool) ![]const i32 {'
    'if !valid {return TestError.Bad;} v.asSlice()}', result='!void'),
    '7\n7\n0\n1\n', imports=('coll',))
reject('boundary.wrapped-slice-optional-after-drop','lifetime','PROVENANCE',
       'import (coll)\nfunc pick(v:in coll.Vec<i32>, exists:bool) ?[]const i32 {'
       'if !exists {return null;} some(v.asSlice())}\n'
       'func f() !i32 {var v=coll.Vec<i32>(); v.push#(7)!; var s=pick(v,true).unwrap();\n'
       'drop v; s[0] // BAD\n}', 's[0]', 'target lifetime has ended after drop')
reject('boundary.wrapped-slice-result-after-replacement','lifetime','PROVENANCE',
       'import (coll)\nerror TestError {Bad}\n'
       'func check(v:in coll.Vec<i32>, valid:bool) ![]const i32 {'
       'if !valid {return TestError.Bad;} v.asSlice()}\n'
       'func f() !i32 {var v=coll.Vec<i32>(); v.push#(7)!; var s=check(v,true)!;\n'
       'v=coll.Vec<i32>(); s[0] // BAD\n}', 's[0]', 'projected storage position was invalidated')

reject('boundary.wrapped-slice-null-join-keeps-source','lifetime','PROVENANCE',
       'import (coll)\nfunc pick(v:in coll.Vec<i32>, exists:bool) ?[]const i32 {'
       'if exists {some(v.asSlice())} else {null}}\n'
       'func f() !i32 {var v=coll.Vec<i32>(); v.push#(7)!; var s=pick(v,true).unwrap();\n'
       'drop v; s[0] // BAD\n}', 's[0]', 'target lifetime has ended after drop')

run('boundary.raw-projection-empty-range-keeps-entry-address','positions','S04 S06',main(
    'var first=7; var pair=(8,9); var p=raw first; '
    'for i in 0..0 {p=raw pair.0;} pair=(11,12); out(*p);'),'7\n')
reject('boundary.raw-projection-empty-range-does-not-refresh-address','positions','S04 S06',
       'func f() i32 {var pair=(8,9); var p=raw pair.0; pair=(11,12);\n'
       'for i in 0..0 {p=raw pair.0;}\nreturn *p; // BAD\n}',
       'return pair.0;','projected storage position was invalidated')

GENERIC_ARRAY_FORWARD = '''
type Shelf<A> = ([2](A,i32),i32);
func forward<F>(shelf:in Shelf<F>, index:usize) i32 {
    ref callback=shelf.0[index].0;
    callback() // BAD
}
'''
reject('boundary.generic-callable-array-projection','generics','G06',
       GENERIC_ARRAY_FORWARD, '0',
       'generic call requires a declared callable constraint')
run('boundary.generic-callable-array-projection-control','generics','G06',main(
    'var shelf: Shelf<func() i32> = ([2](func() i32,i32){(one,0),(two,0)},0); '
    'out(forward(in shelf,1));',
    GENERIC_ARRAY_FORWARD.replace('forward<F>', 'forward<F:func() i32>').replace('// BAD','')+
    'func one() i32 {7}\nfunc two() i32 {9}'),'9\n')

GENERIC_STRUCTURAL_CALL = '''
type Wrapped<A> = ([2](A,i32),i32);
func require<F:func() i32>(value:in Wrapped<F>) i32 { value.0[0].0() }
func relay<G>(value:in (Wrapped<G>,i32)) i32 {
    require(in value.0) // BAD
}
'''
add('boundary.generic-callable-nested-aggregate-forward','generics','G06','reject',
    unit(GENERIC_STRUCTURAL_CALL),
    control=unit(GENERIC_STRUCTURAL_CALL.replace('relay<G>', 'relay<G:func() i32>').replace('// BAD','')),
    diagnostic='declared callable constraint on the forwarded type',phase='semantic')

GENERIC_PROJECTED_COPY = '''
type Wrapped<A> = ((A,i32),i32);
func relay<T>(destination:mut (T,i32), source:in Wrapped<T>) void {
    destination.0=if true { source.0.0 } else { source.0.0 }; // BAD
}
'''
# Both sides are projections of the same abstract type, including after alias expansion.
add('boundary.generic-copy-nested-projection-assignment','generics','G04 G06','reject',
    unit(GENERIC_PROJECTED_COPY),
    control=unit(GENERIC_PROJECTED_COPY.replace('relay<T>', 'relay<T:Copyable>').replace('// BAD','')),
    diagnostic='requires a declared Copyable proof',phase='semantic')

reject('boundary.generic-move-fixed-projection-alias','generics','G06',
       'func relay<T:Movable>(source:mut ((T,i32),i32)) void {\n'
       'ref# alias=source.0.0; var value=move alias; // BAD\n}',
       'ref# alias=source.0.0;',
       'move requires a complete writable owning binding')

reject('boundary.generic-copy-switch-different-result-arms','generics','G04 G06',
       'func choose<T>(input:in T, fallback:move T, flag:bool) T {\n'
       'switch flag { true => input, false => move fallback } // BAD\n}',
       'switch flag { true => move fallback, false => move fallback }',
       'requires a declared Copyable proof')
add('boundary.generic-copy-catch-bound-fallback','generics','G04 G06','reject',
    unit(ERROR+'''func failed() !void { TestError.Bad }
    func choose<T>(input:in T, alternate:move T, flag:bool) T {
        { if flag { failed()!; } move alternate } catch (reason) { input } // BAD
    }'''),
    control=unit(ERROR+'''func failed() !void { TestError.Bad }
    func choose<T:Copyable>(input:in T, alternate:move T, flag:bool) T {
        { if flag { failed()!; } move alternate } catch (reason) { input }
    }'''),
    diagnostic='requires a declared Copyable proof',phase='semantic')
reject('boundary.generic-copy-orelse-fallback','generics','G04 G06',
       'func missing() ?void { null }\n'
       'func choose<T>(input:in T, alternate:move T, flag:bool) T {\n'
       '{ if flag { missing()?; } move alternate } orelse input // BAD\n}',
       '{ if flag { missing()?; } move alternate } orelse { panic("missing"); }',
       'requires a declared Copyable proof')

reject('boundary.generic-lambda-captured-callable-constraint','generics','G06',
       'func unused<F>(cb:in F) void {\nvar action=[ref cb]() i32 => cb(); // BAD\n}',
       'var action=[ref cb]() i32 => 0;', 'requires a declared callable constraint')
reject('boundary.generic-lambda-typed-forwarding','generics','G06',
       CALLABLE_FORWARD+'\nfunc unused<F>(marker:i32) void {\n'
       'var action=(cb:in F) i32 => invoke(in cb); // BAD\n}',
       'var action=(cb:in F) i32 => 0;', 'declared callable constraint on the forwarded type')
reject('boundary.generic-lambda-capture-copy','generics','G04 G06',
       'func unused<T>(value:in T) void {\nvar action=[value]() i32 => 0; // BAD\n}',
       'var action=[ref value]() i32 => 0;', 'requires a declared Copyable proof')
reject('boundary.generic-lambda-capture-borrowed-move','generics','G06',
       'func unused<T:Movable>(value:mut T) void {\nvar action=[move value]() i32 => 0; // BAD\n}',
       'var action=[ref# value]() i32 => 0;', 'move requires a complete writable owning binding')
run('boundary.generic-lambda-capture-forward-and-shadow','generics','G06',main(
    'out(use(answer)); out(shadow(0));',CALLABLE_FORWARD+'''
    func answer() i32 { 17 }
    func use<F:func() i32>(cb:in F) i32 {
        var local=[ref cb]() i32 => invoke(in cb);
        local()
    }
    func shadow<F>(cb:in F) i32 {
        var local=(cb:func() i32) i32 => invoke(in cb);
        local(answer)
    }
    '''),'17\n17\n')

PAYLOAD_FORWARD = '''
type Reply<A> = !??*A;
func locate<T>(value: mut !T) Reply<T> { some(result.asMutPtr(mut value)) }
func readOptional(value:in ?i32) ?*const i32 { opt.asPtr(in value) }
'''
run('boundary.payload-parameter-wrapped-forwarding','lifetime','S04 S06',main(
    'var resultValue:!i32=ok(7); var p=locate(mut resultValue)!?? orelse {panic("missing");}; '
    '*p=8; out(resultValue!); '
    'out(*readOptional(in some(9)).unwrap()); '
    'var failed:!i32=TestError.Bad; '
    'switch result.asPtr(in failed) {null=>out(10),some(value)=>out(0)}',
    PAYLOAD_FORWARD+ERROR,result='!void'),'8\n9\n10\n',imports=('opt','result'))
reject('boundary.payload-parameter-wrapped-result-invalidated','lifetime','S04 S06',
       PAYLOAD_FORWARD+ERROR+'''
       func stale() !i32 {
           var value:!i32=ok(7);
           var p=locate(mut value)!?? orelse {panic("missing");};
           value=TestError.Bad;
           return *p; // BAD
       }
       ''','return 8;','projected storage position was invalidated',imports=('opt','result'))
reject('boundary.payload-parameter-optional-take-invalidated','lifetime','S04 S06',
       'func stale() i32 {var value:?i32=some(7); var p=opt.asMutPtr(mut value).unwrap(); '
       'var removed=opt.take(mut value);\nreturn *p; // BAD\n}',
       'return removed.unwrap();','projected storage position was invalidated',imports=('opt',))
reject('boundary.payload-parameter-temporary-does-not-escape','lifetime','S04 S06',
       PAYLOAD_FORWARD+'func escape() void {\nvar saved=readOptional(in some(9)); // BAD\n}',
       'var scalar=*readOptional(in some(9)).unwrap();','temporary',imports=('opt','result'))

run('boundary.payload-parameter-opaque-pointer-is-existing-storage','lifetime','S04 S06',main(
    'var data=Pair{left:some(7),right:some(9)}; out(*throughMember(raw data)); '
    'out(*throughDeref(raw data.right));',
    '''
    class Pair { pub var left:?i32; pub var right:?i32; }
    func throughMember(p:*const Pair) *const i32 { opt.asPtr<i32>(in p.left).unwrap() }
    func throughDeref(p:*const ?i32) *const i32 { opt.asPtr<i32>(in *p).unwrap() }
    '''),'7\n9\n',imports=('opt',))

reject('boundary.raw-single-iteration-keeps-all-invalid-projections','lifetime','S04 S06',
       'func f(flag:bool) i32 {var a=(1,2); var b=(3,4);\n'
       'var p=if flag {raw a.0} else {raw b.0};\n'
       'for i in 0..1 {a=(5,6); b=(7,8);}\nreturn *p; // BAD\n}',
       'return a.0;', 'all possible address targets have ended')
run('boundary.raw-single-iteration-allows-live-projection','lifetime','S04 S06',main(
    'out(f(false));',
    '''
    func f(flag:bool) i32 {
        var a=(1,2); var b=(3,4);
        var p=if flag {raw a.0} else {raw b.0};
        for i in 0..1 {a=(5,6);}
        return *p;
    }
    '''),'3\n')

reject('boundary.generic-pattern-optional-parameter-contract','generics','G06',
       CALLABLE_FORWARD+'\ntype Wrapped<T> = ?(T,i32);\n'
       'func probe<T>(subject:in Wrapped<T>) i32 {\n'
       'if let some((ref cb,_)) = subject { invoke(in cb) } else { 0 } // BAD\n}',
       'if let some((ref cb,_)) = subject { 1 } else { 0 }',
       'declared callable constraint on the forwarded type')
reject('boundary.generic-pattern-readonly-callable','generics','G06',
       'func probe<F:func#() i32>(subject:in ?F) i32 {\n'
       'switch subject {some(ref cb)=>cb#(),null=>0} // BAD\n}',
       'switch subject {some(ref cb)=>1,null=>0}',
       'mutable callable requires a writable receiver')
reject('boundary.generic-pattern-enum-alternative-contract','generics','G06',
       'enum Choice<T> { First(T), Second(T) }\n'
       'func probe<T>(subject:in Choice<T>) i32 {\n'
       'switch subject {Choice.First(ref cb),Choice.Second(ref cb)=>cb()} // BAD\n}',
       'switch subject {Choice.First(ref cb),Choice.Second(ref cb)=>1}',
       'requires a declared callable constraint')
reject('boundary.generic-pattern-result-payload-move','generics','G06',
       'func probe<T:Movable>(subject:mut !T) !void {\n'
       'switch subject! {ref# item=>{var detached=move item;}} // BAD\n}',
       'switch subject! {ref# item=>{}}',
       'move requires a complete writable owning binding')
reject('boundary.generic-iteration-array-callable','generics','G06',
       'type Items<F> = [2]F;\nfunc probe<F>(items:in Items<F>) void {\n'
       'for ref callback in items {callback();} // BAD\n}',
       'for ref callback in items {}',
       'requires a declared callable constraint')
reject('boundary.generic-loop-initializer-callable','generics','G06',
       'func probe<F:Copyable>(callback:F, flag:bool) void {\n'
       'for var callback=callback; flag; {callback(); break;} // BAD\n}',
       'for var callback=callback; flag; {break;}',
       'requires a declared callable constraint')
run('boundary.generic-pattern-and-iteration-shadow-control','generics','G06',main(
    'var items=[2](func() i32){one,two}; var pair=some((one,0)); '
    'out(pick(in pair)); enumerate(in items); out(shadow(0));',
    '''
    func one() i32 {7}
    func two() i32 {9}
    func pick<F:func() i32>(item:in ?(F,i32)) i32 {
        if let some((ref f,_)) = item { f() } else { 0 }
    }
    func enumerate<F:func() i32>(items:in [2]F) void {
        for ref f in items {out(f());}
    }
    func shadow<F>(f:in F) i32 {switch some(one) {some(f)=>f(),null=>0}}
    '''),'7\n7\n9\n7\n')
add('boundary.generic-iteration-slice-value-copy','generics','G04 G06','reject',
    unit('func probe<T>(items:in []const T) void {\nfor item in items {} // BAD\n}'),
    control=unit('func probe<T:Copyable>(items:in []const T) void {\nfor item in items {}\n}'),
    diagnostic='iterating this generic element by value requires a declared Copyable proof',phase='semantic')

for form, select in [
    ('assignment','var p=raw a.0; if flag { p=raw a.0; a=(5,6); } else { p=raw b.0; b=(7,8); }'),
    ('if-value','var p=if flag { var q=raw a.0; a=(5,6); q } else { var q=raw b.0; b=(7,8); q };'),
    ('switch-value','var p=switch flag { true=>{ var q=raw a.0; a=(5,6); q }, false=>{ var q=raw b.0; b=(7,8); q } };'),
]:
    reject('boundary.correlated-address-join-'+form,'lifetime','S04 S06',
           'func stale(flag:bool) i32 {var a=(1,2); var b=(3,4);\n'+select+'\nreturn *p; // BAD\n}',
           'return a.0+b.0;', 'all possible address targets have ended')

run('boundary.correlated-address-join-live-and-unknown','lifetime','S04 S06',main(
    'var live=9; out(mixed(false,raw live)); out(same(false));',
    '''
    func mixed(flag:bool, external:*i32) i32 {
        var a=(1,2);
        var p=if flag { var q=raw a.0; a=(5,6); q } else { external };
        return *p;
    }
    func same(flag:bool) i32 {
        var a=(7,8); var p=raw a.0;
        var q=if flag { a=(1,2); p } else { p };
        return *q;
    }
    '''),'9\n7\n')
run('boundary.correlated-address-join-reinitialized-slot-and-box','lifetime','S04 S06',main(
    'var a=3; var b=4; var p=if true {var saved=raw a; var moved=move a; a=7; saved} else {raw b}; '
    'out(*p); var first=new i32(8)!; var second=new i32(9)!; '
    'var heap=if true {raw *first} else {raw *second}; var owner=move first; out(*heap);',
    result='!void'),'7\n8\n')

reject('boundary.correlated-address-join-orelse','lifetime','S04 S06',
       'func missing() ?i32 {null}\nfunc stale(flag:bool) i32 {var a=(1,2); var b=(3,4);\n'
       'var p={ if flag { var signal=missing()?; } var q=raw a.0; a=(5,6); q } '
       'orelse { var q=raw b.0; b=(7,8); q };\nreturn *p; // BAD\n}',
       'return a.0+b.0;', 'all possible address targets have ended')

for form, join, dead, live in [
    ('if-tuple', 'if flag {(raw a,raw z)} else {(raw b,raw z)}', 'pair.0', 'pair.1'),
    ('switch-array', 'switch flag {true=>[2]*i32{raw a,raw z},false=>[2]*i32{raw b,raw z}}',
     'pair[0]', 'pair[1]'),
    ('orelse-nested', '{if flag {var signal=missing()?;} ([2]*i32{raw a,raw z},0)} '
     'orelse {([2]*i32{raw b,raw z},0)}', 'pair.0[0]', 'pair.0[1]'),
]:
    reject('boundary.aggregate-address-join-'+form,'lifetime','S04 S06',
           'func missing() ?i32 {null}\nfunc stale(flag:bool) i32 {var a=1; var b=2; var z=3;\n'
           f'var pair={join};\ndrop a; drop b;\nreturn *{dead}; // BAD\n}}',
           f'return *{live};', 'all possible address targets have ended')

reject('boundary.aggregate-address-join-local-escape','lifetime','S04 S06',
       'func stale(flag:bool,external:*i32) (*i32,*i32) {var a=1; var b=2;\n'
       'if flag {(raw a,external)} else {(raw b,external)} // BAD\n}',
       'if flag {(external,external)} else {(external,external)}',
       'address of local storage cannot escape through a return')

reject('boundary.aggregate-address-join-correlated-projections','lifetime','S04 S06',
       'func stale(flag:bool) i32 {var a=(1,2); var b=(3,4); var live=9;\n'
       'var pair=if flag {var p=raw a.0; a=(5,6); (p,raw live)} '
       'else {var p=raw b.0; b=(7,8); (p,raw live)};\n'
       'return *pair.0; // BAD\n}', 'return *pair.1;', 'all possible address targets have ended')

run('boundary.aggregate-address-join-keeps-unknown-and-siblings','lifetime','S04 S06',main(
    'var live=7; out(f(false,raw live)); out(f(true,raw live));',
    '''
    func f(flag:bool, external:*i32) i32 {
        var a=1; var b=2;
        var pair=if flag {([2]*i32{raw a,external},raw a)} else {([2]*i32{raw b,external},external)};
        drop a; drop b;
        if flag {*pair.0[1]} else {*pair.1}
    }
    '''),'7\n7\n')

reject('boundary.aggregate-address-store-join','lifetime','S04 S06',
       'func f(flag:bool) i32 {var a=1; var b=2; var initial=3; var live=4;\n'
       'var pair=(raw initial,raw live);\n'
       'if flag {pair=(raw a,raw live);} else {pair=(raw b,raw live);}\n'
       'drop a; drop b;\nreturn *pair.0; // BAD\n}',
       'return *pair.1;', 'all possible address targets have ended')

for field, dropped, other in [(0, 'c', 1), (1, 'b', 0)]:
    reject('boundary.aggregate-address-store-field-'+str(field),'lifetime','S04 S06',
           'func f() i32 {var a=1; var b=2; var c=3;\n'
           'var pair=([2]*i32{raw a,raw b},0); pair.0[0]=raw c;\n'
           f'drop {dropped};\nreturn *pair.0[{field}]; // BAD\n}}',
           f'return *pair.0[{other}];', 'target lifetime has ended after drop')

reject('boundary.aggregate-address-store-unknown-index-keeps-sibling','lifetime','S04 S06',
       'func f(index:usize) i32 {var a=1; var b=2; var c=3;\n'
       'var pair=([2]*i32{raw a,raw b},raw c); pair.0[index]=raw a;\n'
       'drop c;\nreturn *pair.1; // BAD\n}',
       'return *pair.0[index];', 'target lifetime has ended after drop')

run('boundary.aggregate-address-store-live-and-opaque','lifetime','S04 S06',main(
    'var z=9; out(join(false,raw z)); out(opaque(raw z)); out(indexed(0));',
    '''
    func join(flag:bool, external:*i32) i32 {
        var a=1; var b=2; var pair=(raw a,raw b);
        if flag {pair.0=raw b;} else {pair=(external,raw a);}
        drop b; return *pair.0;
    }
    func overwrite(target:mut (*i32,i32), external:*i32) void {target.0=external;}
    func opaque(external:*i32) i32 {
        var local=1; var pair=(raw local,0);
        overwrite(mut pair,external);
        drop local; return *pair.0;
    }
    func indexed(i:usize) i32 {
        var a=1; var b=2; var c=3;
        var pair=([2]*i32{raw a,raw b},raw a);
        pair.0[i]=raw c;
        return *pair.0[i]+*pair.1;
    }
    '''),'9\n9\n4\n')

# Narrow integers use their real value range, not the range of an i8.
run('boundary.num-width-signed-division','numeric','NUMERIC',main('''
    var zero:i1=0;
    var negative=num.minValue<i1>();
    out(i32(negative));
    out(i32(num.divEuclid<i1>(zero,negative)!));
    out(i32(num.remEuclid<i1>(zero,negative)!));
    out(i32(num.signum<i1>(negative)));
    out(i32(num.signum<i1>(zero)));
    var overflow=num.divEuclid<i1>(negative,negative);
    var remOverflow=num.remEuclid<i1>(negative,negative);
    var zeroDivisor=num.divEuclid<i1>(negative,zero);
    out(if result.errorOf(overflow).unwrap()==num.NumError.Overflow {1} else {0});
    out(if result.errorOf(remOverflow).unwrap()==num.NumError.Overflow {1} else {0});
    out(if result.errorOf(zeroDivisor).unwrap()==num.NumError.DivisionByZero {1} else {0});
    ''',result='!void'),'-1\n0\n0\n-1\n0\n1\n1\n1\n',imports=('num','result'))

run('boundary.num-width-division-control','numeric','NUMERIC',main('''
    out(i32(num.divEuclid<i8>(-7,3)!));
    out(i32(num.divEuclid<i8>(-7,-3)!));
    out(i32(num.remEuclid<i8>(-7,3)!));
    out(i32(num.remEuclid<i8>(-7,-3)!));
    out(i32(num.signum<i8>(7)));
    out(i32(num.signum<u1>(1)));
    out(i32(num.divEuclid<u1>(1,1)!));
    ''',result='!void'),'-3\n3\n2\n2\n1\n1\n1\n',imports=('num',))

run('boundary.num-width-signed-powers-and-products','numeric','NUMERIC',main('''
    var negative=num.minValue<i1>();
    out(i32(num.powInt<i1>(negative,1)!));
    out(i32(num.powInt<i1>(negative,17)!));
    out(i32(num.powInt<i1>(0,2)!));
    var even=num.powInt<i1>(negative,2);
    var exponentZero=num.powInt<i1>(0,0);
    out(if result.errorOf(even).unwrap()==num.NumError.Overflow {1} else {0});
    out(if result.errorOf(exponentZero).unwrap()==num.NumError.Overflow {1} else {0});
    var values=[3]i1{negative,0,negative};
    out(i32(num.product<i1>(values[0..1])!));
    out(i32(num.product<i1>(values[:])!));
    var empty=num.product<i1>(values[0..0]);
    var overflowPair=[2]i1{negative,negative};
    var overflow=num.product<i1>(overflowPair[:]);
    out(if result.errorOf(empty).unwrap()==num.NumError.Overflow {1} else {0});
    out(if result.errorOf(overflow).unwrap()==num.NumError.Overflow {1} else {0});
    ''',result='!void'),'-1\n-1\n0\n1\n1\n-1\n0\n1\n1\n',imports=('num','result'))

run('boundary.num-width-powers-and-products-control','numeric','NUMERIC',main('''
    out(i32(num.powInt<i8>(-2,7)!));
    out(i32(num.powInt<u1>(1,0)!));
    var overflow=num.powInt<i8>(2,7);
    out(if result.errorOf(overflow).unwrap()==num.NumError.Overflow {1} else {0});
    var values=[3]i8{-2,4,-3};
    out(i32(num.product<i8>(values[:])!));
    out(i32(num.product<i8>(values[0..0])!));
    ''',result='!void'),'-128\n1\n1\n24\n1\n',imports=('num','result'))

for prefix, lo, hi in [
    ('i1',-1,0), ('u1',0,1), ('i2',-2,1), ('u2',0,3),
    ('i3',-4,3), ('u3',0,7),
]:
    # Independent mathematical oracle: truncate nonnegative distance from first.
    pairs=[(a,b) for a in range(lo,hi+1) for b in range(lo,hi+1)]
    run('boundary.num-width-midpoint-'+prefix,'numeric','NUMERIC',main(
        '\n'.join(f'out(i32(num.midpoint<{prefix}>({a},{b})));' for a,b in pairs)),
        ''.join(f'{a + (abs(a-b)//2 if a <= b else -(abs(a-b)//2))}\n'
                for a,b in pairs),imports=('num',))

run('boundary.num-width-midpoint-extremes','numeric','NUMERIC',main('''
    var first=num.minValue<i128>();
    var last=num.maxValue<i128>();
    out(if num.midpoint<i128>(first,last)==-1 {1} else {0});
    out(if num.midpoint<i128>(last,first)==0 {1} else {0});
    out(if num.midpoint<i128>(first,first)==first {1} else {0});
    out(if num.midpoint<i128>(last,last)==last {1} else {0});
    var end=num.maxValue<u128>();
    out(if num.midpoint<u128>(0,end)==end/2 {1} else {0});
    out(if num.midpoint<u128>(end,0)==end/2+1 {1} else {0});
    ''') ,'1\n1\n1\n1\n1\n1\n',imports=('num',))

run('boundary.bare-enum-through-generic-alias','control','S06',main('''
    var alias: Final = Alias<i32>.Empty;
    var found: Original<i32> = Final.Found(41);
    out(if switch alias { Final.Empty => true, _ => false } {1} else {0});
    out(switch found { Original.Found(n) => n, _ => 0 });
    ''','''
    enum Original<T> { Empty, Found(T) }
    type Alias<T> = Original<T>;
    type Final = Alias<i32>;
    '''),'1\n41\n')

reject('boundary.bare-enum-alias-keeps-payload-check','control','S06','''
    enum Maybe<T> { Empty, Found(T) }
    type Alias = Maybe<i32>;
    func f() Alias {
        return Alias.Found; // BAD
    }
    ''','        return Alias.Found(3);','expected an enum member without a payload')

reject('boundary.bare-enum-alias-pattern-checks-instantiation','control','S06',
       """
       enum Value<T> { Item(T) }
       type A = Value<i32>;
       type B = Value<i64>;
       func f(value: A) i32 {
           return switch value { B.Item(n) => n }; // BAD
       }
       """,'           return switch value { A.Item(n) => n };',
       "pattern does not match subject type")
