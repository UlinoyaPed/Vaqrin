"""2026-12-08 audit: ratified semantics and separately labeled usability proposals."""
from case_common import run, reject, main, RESOURCE, TRACED, COUNTED

# ADR-011: literal and explicit constructor spellings have one structural type, not wrapper classes.
run('review.tuple.explicit-identity','syntax','SYNTAX',main(
    'var a:(i32,)=c.Tuple<i32>(7); var b:c.Tuple<i32> = (8,); '
    'var d=c.Tuple(9,true); out(a.0); out(b.0); out(d.0); out(if d.1 {1} else {0});'),
    '7\n8\n9\n1\n',imports=('core as c',))
run('review.tuple.explicit-generic-alias','generics','G01',main(
    'var a:Single<i32> = core.Tuple(6); out(a.0);',
    'type Single<T> = core.Tuple<T>;'),'6\n',imports=('core',))
run('review.tuple.explicit-owned-member','ownership','M01',main(
    'var r=Resource(5); var a=core.Tuple(move r); out(a.0.id+100);',TRACED),
    '105\n5\n',imports=('core',))
reject('review.tuple.explicit-arity','syntax','SYNTAX',
       'func f() (i32,) { core.Tuple<i32>(1,2) } // BAD',
       'func f() (i32,) { core.Tuple<i32>(1) }',
       r'arity|number of (arguments|elements)|expected.*(argument|element)',imports=('core',))
reject('review.tuple.explicit-no-scalar-collapse','syntax','SYNTAX',
       'func f() i32 { core.Tuple(7) } // BAD',
       'func f() i32 { core.Tuple(7).0 }',
       r'type|convert|expected.*i32',imports=('core',))

# Existing grammar and semantic contract, not new library design.
for name,bad,good,decl in [
    ('unwrap','x.unwrap<i64>()','x.unwrap()','func f(x:?i32) i32'),
    ('len','x.len<i64>()','x.len()','func f(x:[]const i32) usize'),
    ('byte-len','x.byteLen<i64>()','x.byteLen()','func f(x:str) usize'),
    ('as-bytes','x.asBytes<i64>()','x.asBytes()','func f(x:str) []const u8'),
    ('some','some<i64>(7)','some(7)','func f() ?i32'),
    ('ok','ok<i64>(7)','ok(7)','func f() !i32'),
    ('panic','panic<i64>("stop")','panic("stop")','func f() never'),
]:
    reject('review.intrinsic.generic-'+name,'parameters','CALL.CONTRACT',
           f'{decl} {{ {bad} }} // BAD',f'{decl} {{ {good} }}',
           r'generic|type argument|non.generic|no matching (method|overload)|unexpected.*argument')

run('review.intrinsic.user-overload','parameters','CALL.CONTRACT',main(
    'var x=Object(); out(x.unwrap<i32>(7)); out(x.len<i32>(8));',
    'class Object { pub method unwrap<T:Copyable>(x:T) T {x} '
    'pub method len<T:Copyable>(x:T) T {x} }'),'7\n8\n')
run('review.unwrap.one-layer','signals','E03',main(
    'var x:??i32=some(some(7)); var y:?i32=x.unwrap(); out(y.unwrap()); '
    'var z:??i32=some(null); var w:?i32=z.unwrap(); out(if w==null {1} else {0});'),
    '7\n1\n')
reject('review.unwrap.not-missing-signal','signals','E03',
       'func f(x:?i32) i32 { x.unwrap() orelse 0 } // BAD',
       'func f(x:?i32) i32 { x? orelse 0 }',r'orelse|missing.*signal|propagation')
reject('review.unwrap.no-implicit-owner-transfer','ownership','M01',RESOURCE+
       '\nfunc f(x:in ?Resource) Resource { x.unwrap() } // BAD',
       'func f(x:in ?Resource) i32 { x?.id orelse 0 }',
       r'copy|ownership|borrow|move')

run('review.unwrap.copy-hook','ownership','M01',main(
    'var x=some(Counted(4)); {var y=x.unwrap(); out(y.id+200);} out(x?.id orelse 0);',COUNTED),
    '104\n204\n4\n4\n4\n')
run('review.unwrap.owned-temporary','ownership','M01',main(
    'var y=some(Resource(5)).unwrap(); out(y.id+100);',TRACED),'105\n5\n')
run('review.unwrap.temporary-field-cleanup','ownership','M01',main(
    'out(some(Resource(5)).unwrap().id+100); out(200);',TRACED),
    '105\n5\n200\n')
reject('review.unwrap.temporary-field-address-escape','ownership','M01',
       TRACED+'\nfunc f() *const i32 { raw some(Resource(5)).unwrap().id } // BAD',
       'func f() i32 { some(Resource(5)).unwrap().id }',
       r'temporary|outlive|escape|lifetime',trace=True)

run('review.place.ref-array-field','positions','S08',main(
    'var h=Holder{data:[2]i32{2,3}}; for ref# item in h.data {item+=10;} '
    'out(h.data[0]); out(h.data[1]);',
    'class Holder {pub var data:[2]i32;}'),'12\n13\n')
run('review.place.ref-array-pointer','positions','S08',main(
    'var a=[2]i32{2,3}; edit(raw a); out(a[0]); out(a[1]);',
    'func edit(p:*[2]i32) void {for ref# item in *p {item+=10;}}'),'12\n13\n')
reject('review.place.ref-readonly-field','positions','S08',
       'class Holder {pub var data:[2]i32;}\nfunc f(h:in Holder) void {for ref# item in h.data {item++;}} // BAD',
       'func f(h:in Holder) void {for ref item in h.data {var n=item;}}',
       r'read.only|permission|not writable|writable')
for word in ('raw','ref','mut','let'):
    reject('review.syntax.reserved-local-'+word,'syntax','SYNTAX',
           f'func f() i32 {{var {word}=7; 7}} // BAD',
           'func f() i32 {var value=7; 7}',
           r'expected an identifier|reserved|keyword',phase='syntax')
    reject('review.syntax.reserved-param-'+word,'syntax','SYNTAX',
           f'func f({word}:i32) i32 {{7}} // BAD',
           'func f(value:i32) i32 {7}',
           r'expected an identifier|reserved|keyword',phase='syntax')

run('review.place.ref-tuple-array','positions','S08',main(
    'var pair=([2]i32{2,3},4); for ref# item in pair.0 {item+=5;} '
    'out(pair.0[0]); out(pair.0[1]); out(pair.1);'),'7\n8\n4\n')
run('review.place.ref-array-pointer-once','positions','S08',main(
    'var a=[2]i32{2,3}; var calls=0; '
    'for ref# item in *target(raw a,mut calls) {item+=1;} '
    'out(calls); out(a[0]); out(a[1]);',
    'func target(p:*[2]i32,calls:mut i32) *[2]i32 {calls++; p}'),'1\n3\n4\n')
reject('review.place.ref-readonly-pointer-array','positions','S08',
       'func f(p:*const [2]i32) void {for ref# item in *p {item++;}} // BAD',
       'func f(p:*const [2]i32) void {for ref item in *p {var n=item;}}',
       r'read.only|permission|not writable|writable')
reject('review.place.ref-temporary-array','positions','S08',
       'func f() void {for ref item in [2]i32{1,2} {var n=item;}} // BAD',
       'func f() void {var a=[2]i32{1,2}; for ref item in a {var n=item;}}',
       r'existing.*array|storage position|temporary')

reject('review.place.ref-array-parent-replaced','positions','S04 S08',
       'class Holder {pub var data:[2]i32;}\nfunc f() void {'
       'var h=Holder{data:[2]i32{1,2}}; for ref item in h.data {'
       'h=Holder{data:[2]i32{3,4}};\nvar n=item; // BAD\n break;}}',
       'var n=h.data[0];',r'projected storage position was invalidated')

# Existing Vec indexing is a compiler-specialized asSlice path, not a new proposal.
run('review.vec.index-place','containers','S08',main(
    'var a=coll.Vec<i32>(); a.push#(3)!; a.push#(5)!; '
    'a[0]++; core.swap(mut a[0],mut a[1]); out(a[0]); out(a[1]);',result='!void'),
    '5\n4\n',imports=('coll','core'))
run('review.vec.index-generic-type','containers','S08 G01',main(
    'var values=coll.Vec<u8>(); values.push#(7u8)!; '
    'ref alias = values; var element:u8=copyElement(in alias[0]); out(i32(element));',
    'func copyElement<T:Copyable>(item:in T) T {item}',result='!void'),
    '7\n',imports=('coll',))
reject('review.vec.index-readonly','containers','S08',
       'func f(a:in coll.Vec<i32>) void {a[0]++;} // BAD',
       'func f(a:in coll.Vec<i32>) void {var n=a[0];}',
       r'read.only|permission|writ|const',imports=('coll',))

# Library call sites must obey the same receiver marker and type contracts.
run('review.io.println-specialization-equivalence','programs','IO',main(
    'io.println(7)!; io.println<i32>(7)!;',result='!void'),
    '7\n7\n',imports=('io',),trace=False)
run('review.io.flush-stdout','programs','IO',main(
    'io.print("x")!; io.flushStdout()!;',result='!void'),'x',imports=('io',),trace=False)
run('review.fmt.print-flush','programs','IO',main(
    'fmt.print("x")!; fmt.println(fmt.arg(7))!;',result='!void'),
    'x7\n',imports=('fmt',),trace=False)
run('review.bufio.read-string-marker','programs','IO',main(
    'var source=io.MemoryReader("abc,def".asBytes()); var reader=bufio.BufferedReader(raw source,4)!; '
    'var a=reader.readString#(44u8,16)!? orelse panic("missing a"); '
    'var b=reader.readString#(44u8,16)!? orelse panic("missing b"); '
    'out(i32(a.byteLen())!); out(i32(b.byteLen())!);',result='!void'),
    '3\n3\n',imports=('io','bufio'))

# ADR-019/020 ratified the following specific target oracles; remaining proposals stay separate.
P='proposal'
run('target.review.result-unwrap','signals','E03',main(
    'var x:!i32=ok(9); out(x.unwrap());'),'9\n')
run('target.review.pattern-bindings','syntax','SYNTAX',main(
    'var (a,b)=(1,2); const (c,)=(3,); a+=b; out(a+c);'),'6\n')
run('target.review.same-type-declaration','syntax','SYNTAX',main(
    'var a,b:i32; a=1; b=2; out(a+b);'),'3\n')
run('proposal.review.core-replace','replace-take','SW01',main(
    'var x=3; out(core.replace(mut x,7)); out(x);'),'3\n7\n',imports=('core',),suite=P)
run('target.review.typed-read','programs','IO',main(
    'a,b:=io.read<i32,i32>()!; out(a+b);',result='!void'),
    '7\n',imports=('io',),stdin='3 4\n')
run('target.review.static-format','programs','IO',main(
    'fmt.println("{} + {} = {}",3,4,7)!;',result='!void'),
    '3 + 4 = 7\n',imports=('fmt',),trace=False)
run('target.review.f-string','programs','IO',main(
    'var a=3; var b=4; fmt.println(f"{a} + {b} = {a+b}"!)!;',result='!void'),
    '3 + 4 = 7\n',imports=('fmt',),trace=False)
run('target.review.scan','programs','IO',main(
    'a,b:=fmt.scan<i32,i32>("{}:{}")!; out(a+b);',result='!void'),
    '7\n',imports=('fmt',),stdin='3:4')
reject('target.review.static-format-type','programs','IO',
       'func f() !void {fmt.println("{:x}","text")!;} // BAD',
       'func f() !void {fmt.println("{:x}",15)!;}',
       r'format.*(type|integer|specifier)|hexadecimal.*integer',imports=('fmt',))
reject('target.review.scan-ambiguous','programs','IO',
       'func f() !void {a,b:=fmt.scan<i32,i32>("{}{}")!;} // BAD',
       'func f() !void {a,b:=fmt.scan<i32,i32>("{}:{}")!;}',
       r'^adjacent variable-width scan fields E202$',imports=('fmt',),
       diagnostic_code='E202',diagnostic_columns=[39,45])
