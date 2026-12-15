"""ADR-014--020: target regressions. No claim of a passing build."""
from case_common import add, run, reject, main, unit, RESOURCE, COUNTED

# Already normative, independent of new language features.
run('convergence.syntax.contextual-names','syntax','SYNTAX',main(
    'var method=7; out(copy(method));',
    'func copy(value:i32) i32 { value }'),'7\n')
for label,bad,good in [
    ('declaration','func f<>() i32 { 1 }','func f() i32 { 1 }'),
    ('class','class C<> {}','class C {}'),
    ('type','class C {}\nfunc f(x:C<>) void {}','func f(x:C) void {}'),
]:
    if label == 'type':
        reject('convergence.syntax.empty-generics-'+label,'syntax','SYNTAX',
               'class C {}\nfunc f(x:C<>) void {} // BAD',good,
               r'generic|type argument|expected.*(type|identifier)',phase='syntax')
    else:
        reject('convergence.syntax.empty-generics-'+label,'syntax','SYNTAX',
               bad+' // BAD',good,r'generic|type argument|expected.*identifier',phase='syntax')
reject('convergence.syntax.empty-generics-call','syntax','SYNTAX',
       'func id(x:i32) i32 {x}\nfunc f() i32 {id<>(1)} // BAD',
       'func f() i32 {id(1)}',r'generic|expected an expression|type argument',phase='syntax')
for label, bad, good in [
    ('local', 'func f() void {var owned=1;} // BAD', 'func f() void {var value=1;}'),
    ('field', 'class C {var owned:i32;} // BAD', 'class C {var value:i32;}'),
    ('parameter', 'func f(owned:i32) void {} // BAD', 'func f(value:owned i32) void {}'),
    ('function', 'func owned() void {} // BAD', 'func method() void {}'),
]:
    reject('convergence.syntax.reserved-owned-'+label,'syntax','SYNTAX',bad,good,
           'expected an identifier',phase='syntax')
run('convergence.syntax.grouped-equality','syntax','SYNTAX',main(
    'var a=true; var b=false; var c=false; out(if (a==b)==c {1}else{0});'),'1\n')
reject('convergence.syntax.ungrouped-equality','syntax','SYNTAX',
       'func f(a:bool,b:bool,c:bool) bool {a==b==c} // BAD',
       'func f(a:bool,b:bool,c:bool) bool {(a==b)==c}',
       r'operator cannot be chained|non.associative',phase='syntax')
# New target mode: use independent copy/move and source-state oracles.
run('convergence.owned.copy-move-hooks','ownership','M01',main(
    'var x=Counted(4); take(x); take(move x);',
    COUNTED+'\nfunc take(x:owned Counted) void {out(x.id+200);}'),
    '104\n204\n4\n204\n4\n')
run('convergence.owned.fresh-and-generic','generics','G01 M01',main(
    'var x=forward(Resource(5)); out(x.id); var n=forward(7); out(n);',
    RESOURCE+'\nfunc forward<T>(x:owned T) T {move x}'),'5\n7\n')
reject('convergence.owned.no-implicit-move','ownership','M01',
       RESOURCE+'\nfunc take(x:owned Resource) void {}\nfunc f() void {var r=Resource(1); take(r);} // BAD',
       'func f() void {var r=Resource(1); take(move r);}',
       r'copy|ownership|move')
reject('convergence.owned.moved-source','ownership','M01',
       'func take(x:owned i32) void {}\nfunc f() i32 {var x=1; take(move x); x} // BAD',
       'func f() i32 {var x=1; take(move x); x=2; x}',
       r'moved|uninitialized|initializ')
reject('convergence.owned.no-borrow-marker','parameters','CALL.CONTRACT',
       'func take(x:owned i32) void {}\nfunc f() void {var x=1; take(mut x);} // BAD',
       'func f() void {var x=1; take(x);}',r'mode|mut|owned|argument')
run('convergence.binding.nested','syntax','SYNTAX',main(
    'var ((a,b),c)=((1,2),3); const (d,)= (4,); a+=b; out(a+c+d);'),'10\n')
run('convergence.pack.homogeneous','generics','G01',main(
    'out(sum<i32>()); out(sum(1,2,3));',
    'func sum<T:Numeric>(values:in T...) T {var total:T=0; for value in values {total+=value;} total}'),
    '0\n6\n')
run('convergence.pack.heterogeneous','generics','G01',main(
    'var pair=make(7,true); out(pair.0); out(if pair.1 {1}else{0});',
    'func make<Ts...>(values:owned Ts...) core.Tuple<Ts...> {core.Tuple<Ts...>(move values...)}'),
    '7\n1\n',imports=('core',))
run('convergence.constructor.inferred','containers','API',main(
    'var v=coll.Vec(1,2,3)!; out(v[2]);',result='!void'),'3\n',imports=('coll',))
reject('convergence.fstring.no-implicit-extraction','signals','E03',
       'func f() !void {var x=1; fmt.println(f"{x}")!;} // BAD',
       'func f() !void {var x=1; fmt.println(f"{x}"!)!;}',
       r'type|result|overload|argument|format',imports=('fmt',))

# P0 parser/call fixes: independent positive controls and stable behavior.
run('convergence.syntax.trailing-generic-comma','generics','G01',main(
    'out(id<i32,>(7)); var x:C<i32,> = C<i32,>{value:8}; out(x.value);',
    'func id<T,>(x:T) T {x}\nclass C<T,> {pub var value:T;}'),'7\n8\n')
run('convergence.syntax.grouped-equality-rhs','syntax','SYNTAX',main(
    'out(if true==(false==false) {1}else{0}); out(if ((1<2)==true)==true {2}else{0});'),
    '1\n2\n')
run('convergence.syntax.ordered-chain-once','syntax','SYNTAX',main(
    'var n=0; out(if 0<next(mut n)<2 {1}else{0}); out(n);',
    'func next(n:mut i32) i32 {n++; n}'),'1\n1\n')
reject('convergence.syntax.grouped-order-is-not-chain','syntax','SYNTAX',
       'func f(a:i32,b:i32,c:i32) bool {(a<b)<c} // BAD',
       'func f(a:i32,b:i32,c:i32) bool {a<b<c}',
       r'compar|operand|numeric|ordered|type|bool')
reject('convergence.syntax.reserved-let-global','syntax','SYNTAX',
       'func let() i32 {7} // BAD','func value() i32 {7}',
       r'expected an identifier',phase='syntax')
reject('convergence.syntax.reserved-let-field','syntax','SYNTAX',
       'class C {pub var let:i32;} // BAD','class C {pub var value:i32;}',
       r'expected an identifier',phase='syntax')
run('convergence.syntax.let-pattern-loops','control','SYNTAX',main(
    'var x:?i32=some(7); if let some(n)=x {out(n);} '
    'for let some(n)=x {out(n); x=null;}'),'7\n7\n')
run('convergence.syntax.static-special-spellings','methods','CALL.CONTRACT',main(
    'out(Names.init(1)); out(Names.deinit(2)); out(Names.copy(3)); out(Names.clone(4));',
    'class Names {pub static func init(x:i32) i32 {x+1} '
    'pub static func deinit(x:i32) i32 {x+2} '
    'pub static func copy(x:i32) i32 {x+3} '
    'pub static func clone(x:i32) i32 {x+4}}'),'2\n4\n6\n8\n')
reject('convergence.syntax.initializers-only-init','syntax','SYNTAX',
       'func f() i32 : value(1) {7} // BAD',
       'func f() i32 {7}',r'constructor initializers',phase='syntax')
run('convergence.select.recv-marker','control','CALL.CONTRACT',main(
    'tx,rx:=channel.bounded<i32>(1)!; tx.send(7)!; '
    'out((select {item:=rx.recv#()=>item.unwrap()})!);',
    result='!void'),'7\n',imports=('channel',))
reject('convergence.select.missing-recv-marker','control','CALL.CONTRACT',
       'func f(rx:mut channel.Receiver<i32>) !i32 {select {item:=rx.recv()=>item.unwrap()}} // BAD',
       'func f(rx:mut channel.Receiver<i32>) !i32 {select {item:=rx.recv#()=>item.unwrap()}}',
       r'select recv requires writable receiver marker',imports=('channel',))
reject('convergence.select.unexpected-send-marker','control','CALL.CONTRACT',
       'func f(tx:in channel.Sender<i32>) !void {select {tx.send#(1)=>{}}} // BAD',
       'func f(tx:in channel.Sender<i32>) !void {select {tx.send(1)=>{}}}',
       r'select send does not accept a writable receiver marker',imports=('channel',))
reject('convergence.select.unexpected-send-in','control','CALL.CONTRACT',
       'func f(tx:in channel.Sender<i32>) !void {select {tx.send(in 1)=>{}}} // BAD',
       'func f(tx:in channel.Sender<i32>) !void {select {tx.send(1)=>{}}}',
       r'explicit .in. argument requires a matching parameter mode',imports=('channel',))
reject('convergence.select.unexpected-after-marker','control','CALL.CONTRACT',
       'func f() !void {select {after#(time.Duration.zero())=>{}}} // BAD',
       'func f() !void {select {after(time.Duration.zero())=>{}}}',
       r'select after does not accept a writable receiver marker',imports=('time','channel'))

# Core structural Tuple, independently of variadic user-defined generics.
run('convergence.tuple.identity-and-alias','generics','G01',main(
    'var a:c.Tuple<i64,bool> = c.Tuple<i64,bool>(7,true); '
    'var b:(i64,bool)=a; out(i32(b.0)!); out(if b.1 {1}else{0}); '
    'var single:c.Tuple<i32> = c.Tuple(9); out(single.0);',
    '',result='!void'),'7\n1\n9\n',imports=('core as c',))
run('convergence.tuple.copy-and-explicit-move','ownership','M01',main(
    'var c=Counted(3); {var pair=core.Tuple(c,move c); out(pair.0.id+200); out(pair.1.id+300);}',COUNTED),
    '103\n203\n303\n3\n3\n',imports=('core',))
reject('convergence.tuple.empty-call','syntax','SYNTAX',
       'func f() (i32,) {core.Tuple()} // BAD',
       'func f() (i32,) {core.Tuple(1)}',
       r'Tuple.*at least one|tuple.*nonempty',imports=('core',))
reject('convergence.tuple.borrow-markers','parameters','CALL.CONTRACT',
       'func f() (i32,) {var x=1; core.Tuple(mut x)} // BAD',
       'func f() (i32,) {var x=1; core.Tuple(x)}',
       r'explicit .mut. argument requires a matching parameter mode',imports=('core',))
reject('convergence.tuple.no-implicit-copy','ownership','M01',
       RESOURCE+'\nfunc f() (Resource,) {var x=Resource(1); core.Tuple(x)} // BAD',
       'func f() (Resource,) {var x=Resource(1); core.Tuple(move x)}',
       r'cannot copy value',imports=('core',))
run('convergence.binding.independent-uninitialized','syntax','SYNTAX',main(
    'var a,b,c:i32; a=3; b=4; c=5; out(a+b+c);'),'12\n')
reject('convergence.binding.uninitialized-group-member','positions','S01',
       'func f() i32 {var a,b:i32; a=1; b} // BAD',
       'func f() i32 {var a,b:i32; a=1; b=2; b}',
       r'uninitialized|not initialized')
reject('convergence.binding.group-duplicate','syntax','SYNTAX',
       'func f() void {var a,a:i32;} // BAD',
       'func f() void {var a,b:i32;}',r'duplicate local|duplicate binding')
reject('convergence.binding.group-initializer','syntax','SYNTAX',
       'func f() void {var a,b:i32=1;} // BAD',
       'func f() void {var a,b:i32; a=1; b=1;}',
       r'group.*initializer|multiple.*initializer',phase='syntax')
run('convergence.binding.tuple-evaluated-once','syntax','SYNTAX',main(
    'var calls=0; var ((a,b),c)=make(mut calls); a+=b; out(a+c); out(calls);',
    'func make(calls:mut i32) ((i32,i32),i32) {calls++; ((1,2),3)}'),'6\n1\n')
run('convergence.binding.owned-nested-discard','ownership','M01',main(
    'var ((a,_),b) = ((Resource(1),Resource(2)),Resource(3)); out(a.id+100); out(b.id+100);',
    RESOURCE.replace('pub init(n: i32) : id(n) {}','pub init(n: i32) : id(n) {}\n    deinit() {out(id);}')),
    '2\n101\n103\n3\n1\n')
reject('convergence.binding.refutable-declaration','syntax','SYNTAX',
       'func f(x:?i32) void {var (some(y),)= (x,);} // BAD',
       'func f(x:?i32) void {var (y,)=(x,);}',
       r'irrefutable|tuple binding pattern',phase='syntax')
reject('convergence.binding.tuple-arity','syntax','SYNTAX',
       'func f() void {var (a,b)=(1,);} // BAD',
       'func f() void {var (a,b)=(1,2);}',r'tuple pattern.*(arity|type)')
reject('convergence.binding.const-tuple-readonly','positions','S01',
       'func f() void {const (a,b)=(1,2); a=3;} // BAD',
       'func f() void {const (a,b)=(1,2); var c=a+3;}',
       r'assignment requires a writable')
for label, tuple_type, imports in (
    ('structural', '((F,),i32)', ()),
    ('core', 'c.Tuple<c.Tuple<F>,i32>', ('core as c',)),
):
    reject('convergence.binding.generic-callable-'+label,'generics','G06',
           f'func probe<F>(pair:move {tuple_type}) void {{\n'
           'var ((callback,),_) = move pair;\n'
           'callback(); // BAD\n}',
           'var result = 0;',
           r'requires a declared callable constraint', imports=imports,
           diagnostic_code='E230', diagnostic_columns=[0, 8])
    run('convergence.binding.generic-callable-control-'+label,'generics','G06',main(
        'var pair = ((answer,),0); out(probe(move pair));',
        f'func probe<F:func() i32>(pair:move {tuple_type}) i32 {{\n'
        'const ((callback,),_) = move pair;\n'
        'callback()\n}\nfunc answer() i32 { 42 }'),'42\n',imports=imports)
run('convergence.unwrap.result-owned','ownership','M01',main(
    'var x:!Resource=ok(Resource(5)); var r=(move x).unwrap(); out(r.id+100);',
    RESOURCE.replace('pub init(n: i32) : id(n) {}','pub init(n: i32) : id(n) {}\n    deinit() {out(id);}')),
    '105\n5\n')
run('convergence.unwrap.result-void-and-nested','signals','E03',main(
    'var x:!!i32=ok(ok(7)); var y:!i32=x.unwrap(); out(y.unwrap()); '
    'var done:!void=finish(); done.unwrap();','func finish() !void {}'),'7\n')
run('convergence.expect.message-eager','signals','E03',main(
    'var calls=0; var x:?i32=some(4); out(x.expect(message(mut calls))); out(calls);',
    'func message(calls:mut i32) str {calls++; "missing"}'),'4\n1\n')
reject('convergence.expect.wrong-message','parameters','CALL.CONTRACT',
       'func f(x:?i32) i32 {x.expect(7)} // BAD',
       'func f(x:?i32) i32 {x.expect("missing")}',r'expect.*text|expect.*str')
reject('convergence.unwrap.result-typeargs','parameters','CALL.CONTRACT',
       'func f(x:!i32) i32 {x.unwrap<i32>()} // BAD',
       'func f(x:!i32) i32 {x.unwrap()}',r'non-generic intrinsic')
reject('convergence.unwrap.result-not-error-signal','signals','E03',
       'func f(x:!i32) i32 {x.unwrap() catch 0} // BAD',
       'func f(x:!i32) i32 {x! catch 0}',r'catch|error.*signal|propagation')
run('convergence.println.explicit-inferred','programs','IO',main(
    'var x:i64=7; io.println(x)!; io.println<i64>(in x)!; '
    'io.println<i64>(8)!; io.println(true)!; io.println("ok")!;',
    result='!void'),'7\n7\n8\ntrue\nok\n',imports=('io',),trace=False)
reject('convergence.println.unsupported-inferred','programs','IO',
       'class Item {pub var value:i32;}\nfunc f() !void {io.println(Item{value:1})} // BAD',
       'func f() !void {io.println(1)}',r'Display|io.println supports',imports=('io',))
reject('convergence.println.unsupported-explicit','programs','IO',
       'func f() !void {io.println<u128>(1u128)} // BAD',
       'func f() !void {io.println<u64>(1u64)}',r'Display|io.println supports',imports=('io',))
reject('convergence.println.mode','parameters','CALL.CONTRACT',
       'func f() !void {var x=1; io.println(mut x)} // BAD',
       'func f() !void {var x=1; io.println(in x)}',
       r'explicit .mut. argument requires a matching parameter mode',imports=('io',))
reject('convergence.println.arity','parameters','CALL.CONTRACT',
       'func f() !void {io.println<i32,i32>(1)} // BAD',
       'func f() !void {io.println<i32>(1)}',r'println.*one type argument',imports=('io',))

# ADR-016: same mode identity across native functions, lambdas and interface calls.
run('convergence.owned.function-type','callable','M01 L01',main(
    'var call:func(owned Counted) void=consume; var a=Counted(2); call(a); out(a.id+300); call(move a);',
    COUNTED+'\nfunc consume(x:owned Counted) void {out(x.id+200);}'),
    '102\n202\n2\n302\n202\n2\n')
run('convergence.owned.lambda-context','callable','M01 L01',main(
    'var f:func(owned i32) i32=(x)=>x+1; var a=3; out(f(a)); out(a); out(f(move a));'),
    '4\n3\n4\n')
reject('convergence.owned.distinct-function-type','callable','M01 L01',
       'func consume(x:owned i32) void {}\nfunc f() void {var callback:func(move i32) void=consume;} // BAD',
       'func f() void {var callback:func(owned i32) void=consume;}',
       r'expected|signature|mode')
reject('convergence.owned.indirect-no-copy','ownership','M01',
       RESOURCE+'\nfunc consume(x:owned Resource) void {}\nfunc f() void {var callback:func(owned Resource) void=consume; var x=Resource(2); callback(x);} // BAD',
       'func f() void {var callback:func(owned Resource) void=consume; var x=Resource(2); callback(move x);}',
       r'owned.*Copyable|owned.*move')
reject('convergence.owned.const-source-move','ownership','M01',
       'func consume(x:owned i32) void {}\nfunc f() void {const x=1; consume(move x);} // BAD',
       'func f() void {const x=1; consume(x);}',r'move.*writable|move.*owning|const')
reject('convergence.owned.ffi','abi','M01',
       'extern "C" func consume(x:owned i32) void; // BAD',
       'extern "C" func consume(x:i32) void;',r'parameter modes require a native runtime parameter')
reject('convergence.owned.ffi-function-type','abi','M01',
       'type Callback = extern "C" func(owned i32) void; // BAD',
       'type Callback = extern "C" func(i32) void;',r'C ABI')
reject('convergence.owned.immovable','ownership','M01',
       'class Pinned {#move: disabled; pub var id:i32;}\nfunc consume(x:owned Pinned) void {} // BAD',
       'func consume(x:in Pinned) void {}',r'owned parameter requires an owning, movable type')
reject('convergence.owned.unconstrained-body-copy','generics','G01 M01',
       'func bad<T>(x:owned T) T {x} // BAD',
       'func bad<T>(x:owned T) T {move x}',r'Copyable|copy')
reject('convergence.owned.unconstrained-forward-copy','generics','G01 M01',
       'func take<T>(x:owned T) void {}\nfunc bad<T>(x:owned T) void {take(x);} // BAD',
       'func bad<T>(x:owned T) void {take(move x);}',r'Copyable|copy')
run('convergence.owned.defer-copy-move','cleanup','M01 D01',main(
    'var a=Counted(4); {defer consume(a); defer consume(move a); out(9);}',
    COUNTED+'\nfunc consume(x:owned Counted) void {out(x.id+200);}'),
    '104\n9\n204\n4\n204\n4\n')
run('convergence.owned.vec-copy-move','containers','M01',main(
    'var v=coll.Vec<Counted>(); var a=Counted(3); v.push#(a)!; out(a.id+300); '
    'v.insert#(0,move a)!; var first=v.pop#().unwrap(); var second=v.pop#().unwrap(); '
    'out(first.id+200); out(second.id+200);',COUNTED,result='!void'),
    '103\n303\n203\n203\n3\n3\n',imports=('coll',))
# ADR-019: initial concrete numeric trait domains, including nonstandard widths.
run('convergence.numeric.traits','numeric','G01',main(
    'out(add<i32>(2,3)); out(i32(plus<u17>(3u17,4u17))); '
    'out(i32(signed<i16>(-2))); out(i32(truncate(triple(2.0f64)))!);',
    'func add<T:Numeric>(a:T,b:T) T {a+b}\n'
    'func plus<T:UnsignedInteger>(a:T,b:T) T {a+b}\n'
    'func signed<T:SignedInteger>(a:T) T {-a}\n'
    'func triple<T:Float>(a:T) T {a+a+a}\n'
    'func truncate(x:f64) i64 {truncToInt<i64>(x)! catch 0}',result='!void'),'5\n7\n2\n6\n')
reject('convergence.numeric.integer-not-float','numeric','G01',
       'func take<T:Integer>(x:T) T {x}\nfunc f() f64 {take(1.0)} // BAD',
       'func f() f64 {f64(take(1))}',r'constraint|overload')
reject('convergence.numeric.signed-not-unsigned','numeric','G01',
       'func take<T:SignedInteger>(x:T) T {x}\nfunc f() u32 {take(1u32)} // BAD',
       'func f() u32 {u32(take(1))! catch 0}',r'constraint|overload')
reject('convergence.numeric.not-bool','numeric','G01',
       'func take<T:Numeric>(x:T) T {x}\nfunc f() bool {take(true)} // BAD',
       'func f() bool {take(1)==1}',r'constraint|overload')
reject('convergence.numeric.bigint-reject-float','numeric','G01',
       'func f() !num.BigInt {num.BigInt.from(1.0)} // BAD',
       'func f() !num.BigInt {num.BigInt.from(1)}',r'constraint|overload',imports=('num',))

# Unified owned storage preserves independent copies and explicit transfers.
run('convergence.owned.exchange-copy-move','replace-take','M01 SW01',main(
    'var a=Counted(1); var b=Counted(2); {var old=core.Exchange<Counted>.replace(mut a,b); '
    'out(old.id+200); out(b.id+300);} '
    '{var old=core.Exchange<Counted>.replace(mut a,move b); out(old.id+400);}',
    COUNTED),'102\n201\n302\n1\n402\n2\n2\n',imports=('core',))
run('convergence.owned.fixed-capacity-recovery','containers','M01 D01',main(
    'var v=coll.FixedVec<Counted,1>(); var item=Counted(3); '
    'switch v.push#(item) {coll.PushResult.Stored=>{}, _=>panic("push")}; '
    'switch v.push#(move item) {coll.PushResult.Full(recovered)=>{out(recovered.id+200);}, _=>panic("full")}; '
    'out(v.pop#().unwrap().id+300);',
    COUNTED),'103\n203\n3\n303\n3\n',imports=('coll',))
reject('convergence.owned.storage-requires-transfer','ownership','M01',
       RESOURCE+'\nfunc f() void {var slot=mem.MaybeUninit<Resource>.uninit(); var r=Resource(1); unsafe {slot.write#(r);}} // BAD',
       'func f() void {var slot=mem.MaybeUninit<Resource>.uninit(); var r=Resource(1); unsafe {slot.write#(move r); slot.assumeInitDrop#();}}',
       r'owned parameter requires.*non-Copyable',imports=('mem',))


# ADR-017: one concrete class identity, ordinary call checking and ownership.
run('convergence.constructor.scalar-context','generics','G01',main(
    'var a=Cell(7); var b:Cell<i64> = Cell(8); out(a.value); out(i32(b.value)!); '
    'var c=Cell<i32>(9); out(c.value);',
    'class Cell<T:Movable> {pub var value:T; pub init(x:owned T):value(move x){}}',
    result='!void'),'7\n8\n9\n')
run('convergence.constructor.structural-tuple','generics','G01',main(
    'var a=Pair((7,true)); out(a.first); out(if a.second {1}else{0});',
    'class Pair<A:Copyable,B:Copyable> {pub var first:A; pub var second:B; '
    'pub init(x:(A,B)):first(x.0),second(x.1){}}'),'7\n1\n')
run('convergence.constructor.nested-call','generics','G01',main(
    'out(project(Cell(5)));',
    'class Cell<T:Movable> {pub var value:T; pub init(x:owned T):value(move x){}}\n'
    'func project<T:Movable+Copyable>(x:in Cell<T>) T {x.value}'),'5\n')
run('convergence.constructor.copy-move','ownership','M01',main(
    'var x=Counted(2); var a=Cell(x); out(x.id+300); var b=Cell(move x); '
    'out(a.value.id+200); out(b.value.id+200);',
    COUNTED+'\nclass Cell<T:Movable> {#copy:disabled; pub var value:T; pub init(x:owned T):value(move x){}}'),
    '102\n302\n202\n202\n2\n2\n')
run('convergence.constructor.fallible','generics','G01',main(
    'var a=Cell(5)!; out(a.value); var b:Cell<i64> = Cell(6)!; out(i32(b.value)!);',
    'class Cell<T:Movable> {pub var value:T; pub init(x:owned T) !void:value(move x) {}}',
    result='!void'),'5\n6\n')
run('convergence.constructor.context-empty','generics','G01',main(
    'var x:Empty<i32> = Empty(); out(x.value());',
    'class Empty<T> {pub init(){} pub method value() i32 {7}}'),'7\n')
reject('convergence.constructor.unresolved','generics','G01',
       'class Empty<T> {pub init(){}}\nfunc f() void {var x=Empty();} // BAD',
       'func f() void {var x:Empty<i32> = Empty();}',
       r'cannot infer class type arguments')
reject('convergence.constructor.conflict','generics','G01',
       'class Pair<T> {pub init(x:in T,y:in T){}}\nfunc f() void {var x=Pair(1i32,2i64);} // BAD',
       'func f() void {var x=Pair(1i32,2i32);}',
       r'cannot infer class type arguments')
reject('convergence.constructor.ambiguous','generics','G01',
       'class Choice<T> {pub init(x:in T,y:in i32){} pub init(x:in i64,y:in T){}}\n'
       'func f() void {var x=Choice(1i64,2i32);} // BAD',
       'func f() void {var x=Choice<i64>(1i64,2i32);}',
       r'ambiguous class type arguments')
reject('convergence.constructor.no-implicit-move','ownership','M01',
       RESOURCE+'\nclass Cell<T:Movable> {pub var value:T; pub init(x:owned T):value(move x){}}\n'
       'func f() void {var r=Resource(1); var x=Cell(r);} // BAD',
       'func f() void {var r=Resource(1); var x=Cell(move r);}',
       r'owned parameter requires.*non-Copyable')
run('convergence.constructor.vec-single','containers','G01 M01',main(
    'var a=coll.Vec(7)!; out(if a.len()==1 {1}else{0}); out(a.pop#().unwrap()); '
    'var b=coll.Vec<Resource>(Resource(8))!; var item=b.pop#().unwrap(); out(item.id);',
    RESOURCE,result='!void'),'1\n7\n8\n',imports=('coll',))


# ADR-016: preserve the copy boundary and also accept explicit transfer for
# Copyable keys and values. These cases supplement the four legacy mixed-mode
# insertion combinations and allocator failure recovery.
run('convergence.owned.hashmap-copy-then-move','containers','M01 D01',main(
    'var table=coll.i32Map<Counted>(); var item=Counted(5); '
    'table.insert#(1,item)!; out(item.id+200); '
    'var previous=table.insert#(1,move item)!.unwrap(); out(previous.id+300); '
    'out(table.getPtr(1).unwrap().id+400);',
    COUNTED,result='!void'),'105\n205\n305\n405\n5\n5\n',imports=('coll',))
run('convergence.owned.btree-copy-then-move','containers','M01 D01',main(
    'var table=coll.BTreeMap<i32,Counted>.withComparator(less); var item=Counted(5); '
    'table.insert#(1,item)!; out(item.id+200); '
    'var previous=table.insert#(1,move item)!.unwrap(); out(previous.id+300); '
    'out(table.getPtr(1).unwrap().id+400);',
    COUNTED+'\nfunc less(a,b:*const i32) bool {unsafe {*a<*b}}',
    result='!void'),'105\n205\n305\n405\n5\n5\n',imports=('coll',))
run('convergence.owned.hashmap-hit-consumes-input','containers','M01 D01',main(
    'var table=coll.i32Map<Counted>(); var item=Counted(4); '
    '{var p=table.getOrInsertPtr#(1,move item)!; out(p.id+200);} '
    'var unused=Counted(6); '
    '{var p=table.getOrInsertPtr#(1,move unused)!; out(p.id+300);}',
    COUNTED,result='!void'),'204\n6\n304\n4\n',imports=('coll',))
reject('convergence.owned.hashmap-key-invalidated','ownership','M01',
       'func f() !void {var table=coll.i32Map<i32>(); var key=3; table.insert#(move key,4)!; var again=key;} // BAD',
       'func f() !void {var table=coll.i32Map<i32>(); var key=3; table.insert#(move key,4)!; key=5; var again=key;}',
       r'not initialized|uninitialized|moved',imports=('coll',))
reject('convergence.owned.btree-value-no-implicit-move','ownership','M01',
       RESOURCE+'\nfunc less(a,b:*const i32) bool {unsafe {*a<*b}}\n'
       'func f() !void {var table=coll.BTreeMap<i32,Resource>.withComparator(less); var item=Resource(3); table.insert#(1,item)!;} // BAD',
       'func f() !void {var table=coll.BTreeMap<i32,Resource>.withComparator(less); var item=Resource(3); table.insert#(1,move item)!;}',
       r'owned parameter requires.*non-Copyable',imports=('coll',))


run('convergence.pack.fixed-zero-one-many','generics','G01',main(
    'out(total()); out(total(4)); out(total(1,2,3));',
    'func total(values:in i32...) i32 {var n=0; for value in values {n+=value;} n}'),
    '0\n4\n6\n')
run('convergence.pack.forward-prefix','generics','G01',main(
    'out(relay(9)); out(relay(9,1,2,3));',
    'func total(first:i32,values:in i32...) i32 {var n=first; for value in values {n+=value;} n}\n'
    'func relay(first:i32,values:in i32...) i32 {total(first,in values...)}'),'9\n15\n')
run('convergence.pack.owned-forward','ownership','M01 D01',main(
    'var a=Counted(3); var b=Counted(4); relay(a,move b); out(a.id+300);',
    COUNTED+'\nfunc take(x:owned Counted) void {out(x.id+200);}\n'
    'func consume(values:owned Counted...) void {comptime for value in values {take(move value);}}\n'
    'func relay(values:owned Counted...) void {consume(move values...);}'),
    '103\n203\n3\n204\n4\n303\n3\n')
run('convergence.pack.mut-forward','ownership','M01',main(
    'var a=1; var b=2; relay(mut a,mut b); out(a); out(b);',
    'func inc(values:mut i32...) void {comptime for value in values {value++;}}\n'
    'func relay(values:mut i32...) void {inc(mut values...);}'),'2\n3\n')
run('convergence.pack.loop-control','control','G01 D01',main(
    'out(total(1,2,3,4,5));',
    'func total(values:in i32...) i32 {var n=0; for value in values {'
    'if value==2 {continue;} if value==4 {break;} n+=value;} n}'),'4\n')
reject('convergence.pack.nonfinal','syntax','SYNTAX',
       'func f(values:i32...,tail:i32) void {} // BAD',
       'func f(tail:i32,values:i32...) void {}',r'pack.*final',phase='syntax')
reject('convergence.pack.grouped','syntax','SYNTAX',
       'func f(a,b:i32...) void {} // BAD',
       'func f(a:i32,b:i32...) void {}',r'pack.*one.*name',phase='syntax')
reject('convergence.pack.ffi','syntax','SYNTAX',
       'extern "C" func f(values:i32...) void; // BAD',
       'extern "C" func f(value:i32) void;',r'pack.*native',phase='syntax')
reject('convergence.pack.not-tuple-spread','generics','G01',
       'func sink(values:i32...) void {}\nfunc f() void {var pair=(1,2); sink(pair...);} // BAD',
       'func f() void {var pair=(1,2); sink(pair.0,pair.1);}',r'pack expansion requires a value pack')
reject('convergence.pack.no-implicit-move','ownership','M01',
       RESOURCE+'\nfunc sink(values:owned Resource...) void {}\n'
       'func f() void {var a=Resource(1); sink(a);} // BAD',
       'func f() void {var a=Resource(1); sink(move a);}',r'owned parameter requires.*non-Copyable')

# ADR-017: concrete signatures are valid even when no element is supplied.
reject('convergence.pack.unused-value-noncopyable','ownership','M01 G01',
       RESOURCE+'\nfunc consume(values:Resource...) void {} // BAD',
       'func consume(values:in Resource...) void {}',
       r'Value parameter requires a Copyable type')
reject('convergence.pack.unused-member-value-noncopyable','ownership','M01 G01',
       RESOURCE+'\nclass Consumer {pub method take(values:Resource...) void {}} // BAD',
       'class Consumer {pub method take(values:in Resource...) void {}}',
       r'Value parameter requires a Copyable type')
reject('convergence.pack.zero-owned-immovable','ownership','M01 G01',
       'class Pinned {#move: disabled; pub var id:i32;}\n'
       'func consume<T>(values:owned T...) void {} // BAD\n'
       'func f() void {consume<Pinned>();}',
       'func consume<T>(values:in T...) void {}',
       r'owned parameter requires an owning, movable type')
reject('convergence.pack.main-parameter','parameters','CALL.CONTRACT',
       'func main(values:in i32...) void {} // BAD',
       'func consume(values:in i32...) void {}\nfunc main() void {consume(1,2);}',
       r'main cannot declare a value pack')
reject('convergence.pack.main-heterogeneous-parameter','parameters','CALL.CONTRACT',
       'func main<Ts...>(values:in Ts...) void {} // BAD',
       'func consume<Ts...>(values:in Ts...) void {}\nfunc main() void {consume(1,true);}',
       r'main cannot declare a value pack')
reject('convergence.main.generic-signature','parameters','CALL.CONTRACT',
       'func main<T>() void {} // BAD',
       'func helper<T>() void {}\nfunc main() void {helper<i32>();}',
       r'main cannot declare generic parameters')
reject('convergence.pack.borrowed-expansion-move','ownership','M01',
       'func sink(values:owned i32...) void {}\n'
       'func relay(values:in i32...) void {sink(move values...);} // BAD\n'
       'func f() void {relay();}',
       'func relay(values:in i32...) void {sink(values...);}',
       r'cannot move from a borrowed value pack')
reject('convergence.pack.readonly-expansion-mut','ownership','M01',
       'func sink(values:mut i32...) void {}\n'
       'func relay(values:in i32...) void {sink(mut values...);} // BAD\n'
       'func f() void {relay();}',
       'func relay(values:mut i32...) void {sink(mut values...);}',
       r'writable expansion requires a writable value pack')

# A writable receiver is executed once, not by the type-only probe.
run('convergence.pack.method-nested-hint','generics','G01',main(
    'var c=Counter(); out(identity(c.add#(2,3))); out(c.calls); '
    'out(identity(c.add#())); out(c.calls);',
    'func identity<T:Copyable>(x:T) T {x}\n'
    'class Counter {pub var calls:i32; pub init():calls(0){} '
    'pub method# add(values:in i32...) i32 {calls++; var n=calls; '
    'for value in values {n+=value;} n}}'),'6\n1\n2\n2\n')
run('convergence.pack.implicit-method-nested-hint','generics','G01',main(
    'var c=Counter(); out(c.total());',
    'func identity<T:Copyable>(x:T) T {x}\n'
    'class Counter {pub init(){} pub method sum<T:Numeric>(values:in T...) T {'
    'var n:T=0; for value in values {n+=value;} n} '
    'pub method total() i32 {identity(sum(2i32,3i32,4i32))}}'),'9\n')
run('convergence.pack.static-method-nested-hint','generics','G01',main(
    'out(identity(Counter<i32>.sum(2,3,4))); out(identity(Counter<i32>.sum()));',
    'func identity<T:Copyable>(x:T) T {x}\n'
    'class Counter<T:Numeric> {pub static func sum(values:in T...) T {'
    'var n:T=0; for value in values {n+=value;} n}}'),'9\n0\n')

# The pack name denotes a compile-time sequence, even in an unused declaration.
reject('convergence.pack.unused-whole-value','generics','G01',
       'func bad<T>(values:in T...) void {var x=values;} // BAD',
       'func bad<T>(values:in T...) void {comptime for item in values {}}',
       r'value pack is not a value')
reject('convergence.pack.unused-shadowed-callee','generics','G01',
       'func values() void {}\nfunc bad(values:in i32...) void {values();} // BAD',
       'func bad(values:in i32...) void {for item in values {}}',
       r'value pack is not a value')
reject('convergence.pack.unused-capture-whole','generics','G01',
       'func bad<T>(values:in T...) void {var f=[values]()=>0;} // BAD',
       'func bad<T>(values:in T...) void {var f=()=>0;}',
       r'value pack cannot be captured')
reject('convergence.pack.unused-comptime-array','generics','G01',
       'func bad<T>(items:in [2]T) void {comptime for item in items {}} // BAD',
       'func bad<T>(items:in [2]T) void {}',
       r'comptime for requires a value pack')
reject('convergence.pack.unused-generic-copy-iteration','generics','G01 M01',
       'func bad<T>(values:owned T...) void {for item in values {}} // BAD',
       'func bad<T:Copyable>(values:owned T...) void {for item in values {}}',
       r'iterating a value pack by value requires a Copyable element')
reject('convergence.pack.unused-concrete-copy-iteration','ownership','M01',
       RESOURCE+'\nfunc bad(values:in Resource...) void {for item in values {}} // BAD',
       'func bad(values:in Resource...) void {for ref item in values {}}',
       r'iterating a value pack by value requires a Copyable element')
reject('convergence.pack.unused-readonly-iteration','ownership','M01',
       'func bad(values:in i32...) void {for ref# item in values {}} // BAD',
       'func bad(values:mut i32...) void {for ref# item in values {}}',
       r'writable iteration requires a writable value pack')
reject('convergence.pack.unused-borrowed-element-move','ownership','M01',
       'func take(x:owned i32) void {}\n'
       'func bad(values:in i32...) void {comptime for item in values {take(move item);}} // BAD',
       'func bad(values:owned i32...) void {comptime for item in values {take(move item);}}',
       r'cannot move from a borrowed pack element')
reject('convergence.pack.deferred-whole-pack','cleanup','D01',
       'func bad(values:in i32...) void {defer {for item in values {}}} // BAD',
       'func bad(values:in i32...) void {for item in values {defer {var x=item;}}}',
       r'value pack cannot be captured',diagnostic_code='E290')
run('convergence.pack.lexical-shadow','generics','G01',main(
    'inspect(4,5);',
    'func inspect(values:in i32...) void {{var values=9; out(values);} '
    'for item in values {out(item);} '
    'for values in values {out(values+10);}}'),'9\n4\n5\n14\n15\n')
run('convergence.pack.defer-element-alias','cleanup','D01',main(
    'inspect(1,2,3);',
    'func inspect(values:owned i32...) void {comptime for value in values {'
    'defer {out(value);} out(value+10);}}'),'11\n1\n12\n2\n13\n3\n')
run('convergence.pack.heap-constructor-forward','ownership','M01 G01',main(
    'var box=make(2,3)!; out(box.total);',
    'class Pair {pub var total:i32; pub init(a,b:i32):total(a+b){}} '
    'func make(values:in i32...) !^Pair {new Pair(values...)}',
    result='!void'),'5\n')


# ADR-018. The trace distinguishes the selected receiver and orders evaluation.
GRID = '''
class Grid {
    #implements: access.MutableIndexable<(i32,i32),i32>
    pub var values:[4]i32;
    pub init():values([4]i32{1,2,3,4}) {}
    pub method atPtr(key:(i32,i32)) *const i32 {
        out(70); raw values[key.0*2+key.1]
    }
    pub method# atPtr(key:(i32,i32)) *i32 {
        out(80); raw values[key.0*2+key.1]
    }
}
func mark(i:i32) i32 {out(i); i}
func bump(x:mut i32) void {x++;}
func read(x:in i32) i32 {x}
'''
run('convergence.index.multi-place','positions','S01',main(
    'var g=Grid(); g[mark(1),mark(0)]+=mark(5); out(g[(1,0)]); '
    'ref# item=g[1,0]; item++; bump(mut g[1,0]); out(read(in g[1,0])); '
    'var address=raw g[1,0]; *address=11; out(g.values[2]);',GRID),
    '1\n0\n80\n5\n70\n8\n80\n80\n70\n10\n80\n11\n',imports=('core as access',))
reject('convergence.index.readonly','positions','S01',
       GRID+'func use(g:in Grid) void {\ng[0,1]=9; // BAD\n}',
       'out(g[0,1]);','assignment requires a writable location',imports=('core as access',),trace=True)
reject('convergence.index.no-duck-typing','positions','S01',
       'class Plain {pub var x:i32; pub method atPtr(i:i32) *const i32 {raw x}}\n'
       'func use(g:in Plain) i32 {g[0]} // BAD',
       'func use(g:in Plain) i32 {*g.atPtr(0)}','class indexing requires core.Indexable')
reject('convergence.index.builtin-single','positions','S01',
       'func use(g:in [3]i32) i32 {g[0,1]} // BAD',
       'func use(g:in [3]i32) i32 {g[1]}','array index must be an integer')
run('convergence.index.vec-places','containers','S01',main(
    'var v=coll.Vec(1,2,3)!; v[1]+=5; ref# x=v[1]; x++; out(v[1]);',
    result='!void'),'8\n',imports=('coll',))
run('convergence.index.read-bound-from-write','generics','G01',main(
    'var g=Grid(); put(mut g); out(get(in g));',GRID+'''
    func get<C:access.Indexable<(i32,i32),i32>>(g:in C) i32 {g[0,1]}
    func put<C:access.MutableIndexable<(i32,i32),i32>>(g:mut C) void {g[0,1]=19;}
    '''),'80\n70\n19\n',imports=('core as access',))
reject('convergence.index.generic-copy','generics','G01',
       'func get<T,C:core.Indexable<i32,T>>(g:in C) void {var x=g[1];} // BAD',
       'func get<T:Copyable,C:core.Indexable<i32,T>>(g:in C) void {var x=g[1];}',
       'reading this generic place by value requires a declared Copyable proof',imports=('core',))
reject('convergence.index.generic-call','generics','G05',
       'func run<F,C:core.Indexable<i32,F>>(g:in C) void {g[1]();} // BAD',
       'func run<F:func() void,C:core.Indexable<i32,F>>(g:in C) void {g[1]();}',
       'generic call requires a declared callable constraint',imports=('core',))
reject('convergence.index.slice-readonly-callback','generics','G05',
       'func run<F:func#() void>(g:[]const F) void {g[1]#();} // BAD',
       'func run<F:func#() void>(g:[]F) void {g[1]#();}',
       'a mutable callable requires a writable receiver')
run('convergence.index.sequences','containers','S01',main('''
    var fixed=coll.FixedVec<i32,2>(); fixed.push#(1); fixed[0]+=10; out(fixed[0]);
    var queue=coll.VecDeque<i32>(); queue.pushBack#(2)!; queue[0]+=10; out(queue[0]);
    var ring=coll.FixedDeque<i32,2>(); ring.pushBack#(3); ring[0]+=10; out(ring[0]);
    var list=coll.LinkedList<i32>(); list.pushBack#(4)!; list[0]+=10; out(list[0]);
    ''',result='!void'),'11\n12\n13\n14\n',imports=('coll',))
reject('convergence.index.known-replacement','positions','S04 PROVENANCE',
       '''class Cell {
           #implements: core.Indexable<i32,i32>
           pub var x:i32;
           pub method atPtr(i:i32) *const i32 {raw x}
       }
       func use() i32 {var cell=Cell{x:1}; var old=raw cell[0]; cell=Cell{x:2};
       *old // BAD
       }''','cell[0]','projected storage position was invalidated',imports=('core',))

for name,decl,projection in [
    ('direct','','raw a[i]'),
    ('forwarded','func selectItem(a:in [2]i32,i:usize) *const i32 {raw a[i]}','selectItem(in a,i)'),
]:
    reject('convergence.index.dynamic-replacement-'+name,'positions','S04 PROVENANCE',
           decl+'\nfunc f(i:usize) i32 {var a=[2]i32{1,2}; var old='+projection+'; a=[2]i32{3,4};\n'
           '*old // BAD\n}', 'a[i]', 'projected storage position was invalidated')
reject('convergence.index.grid-replacement','positions','S04 PROVENANCE',
       GRID+'func f(i:i32) i32 {var grid=Grid(); var old=raw grid[i,0]; grid=Grid();\n*old // BAD\n}',
       'grid[i,0]', 'projected storage position was invalidated',imports=('core as access',),trace=True)
run('convergence.index.dynamic-sibling-stays-live','positions','S04 PROVENANCE',main(
    'out(get(1));','''
    class Rows {pub var first:[2]i32; pub var second:[2]i32;}
    func get(i:usize) i32 {
        var rows=Rows{first:[2]i32{1,2},second:[2]i32{3,4}};
        var selected=raw rows.first[i];
        rows.second=[2]i32{5,6};
        rows.first[0]=7;
        *selected
    }
    '''),'2\n')

run('convergence.pack.heterogeneous-relay','generics','G01',main(
    'relay(); relay(4,true,9); relay<bool,i32>(false,7);',
    '''func show(n:i32) void {out(n);}
    func show(flag:bool) void {out(if flag {1}else{0});}
    func each<Ts...:Copyable>(items:in Ts...) void {
        comptime for item in items {show(item);}
    }
    func relay<Us...:Copyable>(values:in Us...) void {each<Us...>(in values...);}
    '''),'4\n1\n9\n0\n7\n')
run('convergence.pack.heterogeneous-owners','ownership','M01 D01',main(
    'var x=Counted(4); {var p=make(x,true,move x); out(p.0.id); out(p.2.id);}',
    COUNTED+'func make<Ts...>(items:owned Ts...) core.Tuple<Ts...> {core.Tuple<Ts...>(move items...)}'),
    '104\n4\n4\n4\n4\n',imports=('core',))
reject('convergence.pack.heterogeneous-constraint','generics','G01',
       RESOURCE+'func sink<Ts...:Copyable>(items:in Ts...) void {}\n'
       'func f() void {var r=Resource(1); sink(1,r);} // BAD',
       'func f() void {var r=Resource(1); sink(1,r.id);}', 'no accessible overload')
reject('convergence.pack.heterogeneous-runtime-loop','generics','G01',
       'func f<Ts...>(items:in Ts...) void {for item in items {}} // BAD',
       'func f<Ts...>(items:in Ts...) void {comptime for item in items {}}',
       'heterogeneous pack iteration requires comptime for')
reject('convergence.pack.heterogeneous-bare-type','generics','G01',
       'func f<Ts...>(items:in Ts...) void {var x:Ts;} // BAD',
       'func f<Ts...>(items:in Ts...) void {}','a type pack requires explicit expansion')
run('convergence.pack.heterogeneous-prefix','generics','G01',main(
    'var pair=(true,7); var p=build(2,pair.0,pair.1); out(p.0); out(if p.1 {1}else{0}); out(p.2);',
    '''func build<A,Ts...>(head:owned A,tail:owned Ts...) core.Tuple<A,Ts...> {
        core.Tuple<A,Ts...>(move head,move tail...)
    }'''),'2\n1\n7\n',imports=('core',))
reject('convergence.pack.heterogeneous-wrong-name','generics','G01',
       'func f<T,Ts...>(items:in Ts...) void {var x:core.Tuple<T...>;} // BAD',
       'func f<T,Ts...>(items:in Ts...) void {var x:core.Tuple<T,Ts...>;}',
       'type expansion requires a declared type pack',imports=('core',))
run('convergence.pack.types-relay','generics','G01',main(
    'var x=(7,true); var a=relay<i32,bool>(x); var b=relay(x); out(a.0); out(if b.1 {1}else{0});',
    '''func pass<Ts...:Copyable>(x:core.Tuple<Ts...>) core.Tuple<Ts...> {x}
    func relay<Us...:Copyable>(x:core.Tuple<Us...>) core.Tuple<Us...> {pass<Us...>(x)}'''),
    '7\n1\n',imports=('core',))
run('convergence.pack.types-prefix','generics','G01',main(
    'var a=(2,); var b=(3,true,4); out(first(a)); out(first(b)); out(first((5,false)));',
    'func first<Ts...>(x:in core.Tuple<i32,Ts...>) i32 {x.0}'),
    '2\n3\n5\n',imports=('core',))
run('convergence.pack.types-no-values','generics','G01',main(
    'out(if bytes<i32,bool>() > bytes<i32>() {1}else{0});',
    'func bytes<Ts...>() usize {meta.sizeOf<core.Tuple<Ts...>>()}'),
    '1\n',imports=('core','meta'))
reject('convergence.pack.types-constraint','generics','G01',
       RESOURCE+'func sink<Ts...:Copyable>() void {}\n'
       'func f() void {sink<i32,Resource>();} // BAD',
       'func f() void {sink<i32,bool>();}', 'no accessible overload')
run('convergence.pack.types-nested-alias','generics','G01',main(
    'var x:?((i32,bool),i32)=some(((7,true),8)); out(tag(x));',
    '''type Tagged<T> = ?(T,i32);
    func tag<Ts...>(x:in Tagged<core.Tuple<Ts...>>) i32 {42}'''),
    '42\n',imports=('core',))
run('convergence.pack.types-repeated','generics','G01',main(
    'var a=(1,2,true); var b=(3,true); out(head(a,b));',
    '''func head<Ts...>(x:in core.Tuple<i32,Ts...>,y:in core.Tuple<Ts...>) i32 {x.0}'''),
    '1\n',imports=('core',))
reject('convergence.pack.types-inconsistent-arity','generics','G01',
       'func join<Ts...>(x:in core.Tuple<Ts...>,y:in core.Tuple<Ts...>) void {}\n'
       'func f() void {join((1,true),(2,));} // BAD',
       'func f() void {join((1,true),(2,false));}', 'no accessible overload',imports=('core',))
run('convergence.output.typed-pack','generics','G01',main(
    '''fmt.print("{} + {} = ", 2, 3)!;
    fmt.println("{0:04X} {{ok}} {0}", 5)!;
    fmt.println("{} {}", true, "text")!;
    fmt.println("raw {}")!;''',result='!void'),
    '2 + 3 = 0005 {ok} 5\ntrue text\nraw {}\n',imports=('fmt',))
run('convergence.output.order','generics','G01',main(
    'var x=0; fmt.println("{1} {0} {1}",next(mut x),next(mut x))!; out(x);',
    'func next(x:mut i32) i32 {x+=1; x}', result='!void'),
    '2 1 2\n2\n',imports=('fmt',))
for name,pattern,why in [
    ('count','{} {}','format field has no corresponding argument'),
    ('spec','{:x}','integer format requires an integer argument'),
    ('unused','{{}}','unused static format argument'),
    ('mixed','{0} {}','cannot mix indexed and sequential format fields'),
]:
    reject('convergence.output.'+name,'generics','G01',
           'func f() !void {fmt.println("'+pattern+'",true)!;} // BAD',
           'func f() !void {fmt.println("{}",true)!;}',why,imports=('fmt',))
run('convergence.output.destinations','generics','G01',main(
    '''var buffer=io.MemoryWriter();
    fmt.writeTo(raw buffer,"{} {}",12,true)!;
    fmt.writeTo(raw buffer,"/{:04X}",15)!;
    io.println(text.fromBytes(buffer.asSlice())!)!;
    var label=fmt.format("{}:{}", "port", 80)!;
    io.println(label)!;
    var args=[1]fmt.FormatArg{fmt.arg(9)};
    var dynamic="value {}";
    io.println(fmt.format(dynamic,args[:])!)!;''',result='!void'),
    '12 true/000F\nport:80\nvalue 9\n',imports=('fmt','io','text'))
reject('convergence.output.writer-spec','generics','G01',
       'func f(w:*io.Writer) !void {fmt.writeTo(w,"{:f}",1)!;} // BAD',
       'func f(w:*io.Writer) !void {fmt.writeTo(w,"{:f}",1.0)!;}',
       'floating format requires a floating argument',imports=('fmt','io'))
reject('convergence.output.dynamic-pattern','generics','G01',
       'func f(pattern:str) !string {fmt.format(pattern,2)} // BAD',
       'func f(pattern:str) !string {fmt.format("{}",2)}',
       'static output requires a literal format pattern',imports=('fmt',))
run('convergence.output.float-overload','generics','G01',main(
    'out(pick(1.25)); out(pick(-2.5));',
    '''func pick(x:[]const u8) i32 {0}
    func pick(x:in f64) i32 {1}'''),'1\n1\n')
run('convergence.overload.nested-return-evidence','generics','G01',main(
    'emit(choose(u8(3))); emit(choose(5));',
    '''func choose(x:u8) u8 {out(2); x}
       func choose(x:i32) i32 {out(1); x}
       func emit(x:u8) void {out(i32(x)+1000);}
       func emit(x:i32) void {out(x);}'''), '2\n1003\n1\n5\n')
OVERLOAD_RECEIVER = '''
func emit(x:u8) void {out(i32(x)+1000);}
func emit(x:i32) void {out(x);}
class Picker {
    pub var calls:i32;
    pub init():calls(0) {}
    pub method choose(x:u8) u8 {out(2); x}
    pub method choose(x:i32) i32 {out(1); x}
    pub method implicitChoice() void {emit(choose(u8(4)));}
    pub method# step<T:Copyable>(x:T) T {calls++; x}
    pub static func named<T:Copyable>(x:T) T {x}
}
type PickerAlias = Picker;
'''
run('convergence.overload.member-return-evidence','methods','G01 R02',main(
    '''var p=Picker(); var indirect=raw p; var boxed=new Picker()!;
    var separate=p.choose(u8(3)); emit(separate);
    emit(p.choose(u8(3))); emit(p.choose(5));
    emit(indirect.choose(u8(6))); emit(boxed.choose(u8(7)));
    p.implicitChoice(); emit(PickerAlias.named(u8(9)));''',
    OVERLOAD_RECEIVER,result='!void'),
    '2\n1003\n2\n1003\n1\n5\n2\n1006\n2\n1007\n2\n1004\n1009\n')
run('convergence.overload.mutable-member-evidence','methods','G01 R02',main(
    '''var p=Picker(); emit(p.step#(u8(3))); out(p.calls);
    var boxed=some(new Picker()!);
    (emitStep(mut boxed)? orelse -1); out(boxed?.calls orelse -1);
    var absent:?^Picker=null; out(emitStep(mut absent)? orelse -1);''',
    OVERLOAD_RECEIVER+'''
    func emitStep(owner:mut ?^Picker) ?i32 {
        emit(owner?.step#(u8(7)));
        some(1)
    }''',result='!void'), '1003\n1\n1007\n1\n-1\n')
reject('convergence.overload.member-still-needs-writable-receiver','methods','G01 R02',
       OVERLOAD_RECEIVER + 'func f(p:in Picker) void {p.step#(u8(3));} // BAD',
       'func f(p:mut Picker) void {emit(p.step#(u8(3)));}',
       r"requires a writable receiver",trace=True,diagnostic_code='E230',
       diagnostic_columns=[33,34])
run('convergence.overload.allocated-receiver-evidence','methods','G01 R02',main(
    '''emit((new Allocated(3)!).value());
    emit((new Allocated(0)!).value() catch u8(8));''',
    '''error BuildError { Bad }
    class Allocated {
        var n:u8;
        pub init(input:u8) !void:n(input) {
            out(1); if input == 0 {return BuildError.Bad;}
        }
        pub method value() u8 {out(2); n}
        deinit() {out(9);}
    }
    func emit(n:u8) void {out(1000+i32(n));}
    func emit(n:i32) void {out(n);}''', result='!void'),
    '1\n2\n1003\n9\n1\n1008\n')
run('convergence.overload.box-inner-return-evidence','methods','G01 R02',main(
    '''var separate=(new i32(5)!).intoInner(); emit(separate);
    emit((new i32(6)!).intoInner());
    var b=new u8(7)!; emit((move b).intoInner());''',
    OVERLOAD_RECEIVER,result='!void'),'5\n6\n1007\n')
reject('convergence.overload.box-inner-still-requires-move','methods','G01 R02',
       OVERLOAD_RECEIVER + 'func bad() !void {var b=new u8(7)!; emit(b.intoInner());} // BAD',
       'func bad() !void {var b=new u8(7)!; emit((move b).intoInner());}',
       r"intoInner consumes its receiver",trace=True,diagnostic_code='E230')
add('convergence.overload.qualified-value-evidence','packages','G01 PACKAGE','project',
    unit(main('''
        var separate=remote.value; emit(separate);
        emit(remote.value);
        emit(remote.Tag.Ready);
        emit(TagAlias.Ready);
        { var remote=Shadow(); emit(remote.value); }
    ''','''
        type TagAlias = remote.Tag;
        class Shadow {pub var value:i32; pub init():value(6) {}}
        func emit(n:u8) void {out(i32(n)+1000);}
        func emit(n:i32) void {out(n);}
        func emit(n:remote.Tag) void {out(2000);}
    '''),imports=('values as remote',),trace=True),
    files={'values/value.vqr':'package values;\npub const value:u8=7;\npub enum Tag { Ready }\n'},
    entry='main::main',stdout='1007\n1007\n2000\n2000\n6\n')
run('convergence.output.first-field-domain','generics','G01',main(
    '''var buffer=io.MemoryWriter();
    fmt.writeTo(raw buffer,"{} {}",'A',42i128)!;
    io.println(text.fromBytes(buffer.asSlice())!)!;
    io.println(fmt.format("{:X} {}",18446744073709551616u128,'Z')!)!;
    io.println(fmt.format("{}",-42i128)!)!;''',result='!void'),
    'A 42\n10000000000000000 Z\n-42\n',imports=('fmt','io','text'))
run('convergence.output.module-shadow','generics','G01',main(
    '''var pattern="{} {}"; out(format(pattern,1));''',
    '''func format<Ts...>(pattern:str, values:in Ts...) i32 {7}'''),'7\n',imports=('fmt',))
# The builder must use the same compiled representation as ordinary
# static output; its ready guard and lexical propagation still apply.
add('convergence.fstring.plan-ir','format','API','ir',unit("""
    func main() !void {
        var n: i32 = 13;
        var word = text.fromBytes("雨".asBytes())!;
        io.println(f"{{{n:04X}}} {word}"!)!;
    }
    """, ('io','text')), opt=['-O0'], patterns=[r'@fmt[.]output[.]plan.*private .*constant',
                                                  r'call .*fmt[.]Interpolation[.]fieldPrepared'],
    forbidden=[r'call .*fmt[.](writePacked|parseSpec)'])
run('convergence.fstring.operand-null','signals','E03',main("""
    var n=0; var value=render(null, mut n);
    io.println(value? orelse "fallback")!;
    io.println(n)!;
    n=0;
    io.println(render(some(3), mut n)? orelse "bad")!;
    io.println(n)!;
    """, """
    func step(n:mut i32) i32 {n++; n}
    func render(value: ?i32, n:mut i32) ?string {
        some(f"{step(mut n)} {value?} {step(mut n)}"! catch {"unexpected formatting error"})
    }
    """, result='!void'), 'fallback\n1\n1 3 2\n2\n', imports=('io',))
run('convergence.fstring.order','signals','E03',main(
    '''var n=0;
    var message:!string=f"{{{step(mut n):04X}}} {step(mut n)}";
    io.println(message!)!;
    io.println(n)!;
    io.println(f"no {{fields}}"!)!;''',
    'func step(n:mut i32) i32 {n++; n}',result='!void'),
    '{0001} 2\n2\nno {fields}\n',imports=('io',))
run('convergence.fstring.nested','signals','E03',main(
    '''var x=3;
    io.println(f"你好 {if x>0 { "yes" } else { "no" }} {f"inner {x}"!}"!)!;''',
    result='!void'),'你好 yes inner 3\n',imports=('io',))
run('convergence.fstring.operand-error','signals','E03',main(
    '''var n=0;
    var text=render(mut n)! catch {"fallback"};
    io.println(text)!;
    io.println(n)!;''',
    '''error Oops { Bad }
    func failNow() !i32 { Oops.Bad }
    func step(n:mut i32) i32 {n++; n}
    func render(n:mut i32) !string { f"{step(mut n)} {failNow()!} {step(mut n)}" }''',
    result='!void'),'fallback\n1\n',imports=('io',))
reject('convergence.fstring.spec','generics','G01',
       'func f() !string {f"{true:x}"} // BAD',
       'func f() !string {f"{42:x}"}','integer format requires an integer argument')
reject('convergence.fstring.unmatched','syntax','SYNTAX',
       'func f() !string {f"text }"} // BAD',
       'func f() !string {f"text }}"}','unmatched closing interpolation brace',phase='syntax')
# Declaration-only calls must use the same owner and expanded formals
# even when no concrete use of the enclosing function exists.
reject('convergence.proof.owner-callable','generics','G01',
       'class Task<F> {pub method run(f:in F) i32 {f()}} // BAD',
       'class Task<F:func() i32> {pub method run(f:in F) i32 {f()}}',
       'generic call requires a declared callable constraint')
reject('convergence.proof.owner-shadow','generics','G01',
       'class Task<F:func() i32> {pub method run<F>(f:in F) i32 {f()}} // BAD',
       'class Task<F> {pub method run<F:func() i32>(f:in F) i32 {f()}}',
       'generic call requires a declared callable constraint')
reject('convergence.proof.owner-copy','generics','G01',
       'class Task<T> {pub method get(x:in T) T {x}} // BAD',
       'class Task<T:Copyable> {pub method get(x:in T) T {x}}',
       'reading this generic place by value requires a declared Copyable proof')
reject('convergence.proof.factory-tail','generics','G01',
       'func verify<Us...:Copyable>() void {}\n'
       'func relay<T>() void {verify<i32,T>();} // BAD',
       'func relay<T:Copyable>() void {verify<i32,T>();}',
       'generic call requires a declared Copyable proof')
reject('convergence.proof.factory-callable','generics','G01',
       'func verify<F:func() i32>() void {}\n'
       'func relay<T>() void {verify<T>();} // BAD',
       'func relay<T:func() i32>() void {verify<T>();}',
       'generic call requires a declared callable constraint')
reject('convergence.proof.owned-tail','generics','G01',
       'func consume<Ts...>(values:owned Ts...) void {}\n'
       'func relay<T>(x:in T) void {consume(1,true,x);} // BAD',
       'func relay<T:Copyable>(x:in T) void {consume(1,true,x);}',
       'generic call requires a declared Copyable proof')
reject('convergence.proof.callable-tail','generics','G01',
       'func apply<Fs...:func() i32>(values:in Fs...) void {}\n'
       'func relay<F,G:func() i32>(x:in F,y:in G) void {apply(y,x);} // BAD',
       'func relay<F:func() i32,G:func() i32>(x:in F,y:in G) void {apply(y,x);}',
       'generic call requires a declared callable constraint')

# ADR-020: a checked static template must use an executable plan, not
# simply pass the original text to the runtime dynamic-template parser.
add('convergence.format.plan-static-ir','format','API','ir',unit("""
    func main() !void {
        fmt.println("值{{{0:+05d}}}/{1}/{0}", 12, 7)!;
    }
    """, ('fmt',)), opt=['-O0'], patterns=[r'@fmt[.]output[.]plan.*private .*constant',
                                           r'call .*fmt[.]writePrepared'],
    forbidden=[r'call .*fmt[.](writePacked|parseSpec)', r'coll[.]Vec<fmt[.]FormatArg'])
add('convergence.format.plan-dynamic-control-ir','format','API','ir',unit("""
    func main() !void {
        var values = [1]fmt.FormatArg{fmt.arg(12)};
        var result = fmt.formatDynamic("{}", values[:])!;
        io.println(result)!;
    }
    """, ('fmt', 'io')), opt=['-O0'], patterns=[r'call .*fmt[.]parseSpec'])
run('convergence.format.plan-evaluation','format','API',main(
    'var n=5; var result=fmt.format("值{{{0:+05d}}}/{1}/{0}", in n, bump(mut n))!; '
    'io.println(result)!; io.println(n)!;',
    'func bump(n:mut i32) i32 {n=12; 7}', result='!void'),
    '值{+0012}/7/12\n12\n', imports=('fmt','io'))
run('convergence.format.plan-writer','format','API',main(
    'var writer=io.MemoryWriter(); fmt.writeTo(raw writer, template, 31, 1.25, "λ")!; '
    'io.println(text.fromBytes(writer.asSlice())!)!;',
    'comptime const template="{0:X}/{2:^3}/{1:.2f}";', result='!void'),
    '1F/ λ /1.25\n', imports=('fmt','io','text'))

run('convergence.format.plan-writer-error','format','API',main("""
    var sink = Sink();
    var stopped = fmt.writeTo(raw sink, "pre{}post", 98);
    io.println(result.errorOf(stopped).unwrap() == io.IoError.Cancelled)!;
    io.println(sink.attempts)!;
    io.println(text.fromBytes(sink.output.asSlice())!)!;
    """, """
    class Sink {
        #implements: io.Writer
        pub var output: io.MemoryWriter;
        pub var attempts: i32;
        pub init() : output(io.MemoryWriter()), attempts(0) {}
        pub method# write(data: []const u8) !usize {
            attempts++;
            if attempts > 1 { return io.IoError.Cancelled; }
            output.write#(data)
        }
        pub method# flush() !void {}
    }
    """, result='!void'), 'true\n2\npre\n', imports=('fmt','io','result','text'))

run('convergence.parameters.exact-forwarded-text','parameters','CALL.CONTRACT',main("""
    var owner = text.fromBytes("abc".asBytes())!;
    var view: str = "abc";
    out(choose(in owner)); out(forward(in owner));
    out(choose(in view)); out(forwardView(in view));
    """, """
    func choose(x: in string) i32 { 1 }
    func choose(x: in str) i32 { 2 }
    func forward(x: in string) i32 { choose(in x) }
    func forwardView(x: in str) i32 { choose(in x) }
    """, result='!void'), '1\n1\n2\n2\n', imports=('text',))

run('convergence.format.comptime-pattern','format','API',main(
    'comptime const pattern="{}:{}"; io.println(fmt.format(pattern, 7, true)!)!;',
    result='!void'), '7:true\n', imports=('fmt','io'))
reject('convergence.format.runtime-const-pattern','format','API',
       'func f() !string {const pattern="{}"; fmt.format(pattern,7)} // BAD',
       'func f() !string {comptime const pattern="{}"; fmt.format(pattern,7)}',
       'static output requires a literal format pattern', imports=('fmt',))
reject('convergence.format.comptime-invalid-pattern','format','API',
       'func f() !string {comptime const pattern="{1}"; fmt.format(pattern,7)} // BAD',
       'func f() !string {comptime const pattern="{0}"; fmt.format(pattern,7)}',
       'format field has no corresponding argument', imports=('fmt',))
add('convergence.scan.plan-ir','format','API','ir',unit("""
    func main() !void {
        a,b := fmt.parse<i32,u16>("12{:FF}", "{}{{:{:X}}}")!;
        c := fmt.scan<i32>("{:3d}")!;
        io.println(a + i32(b) + c)!;
    }
    """, ('fmt','io')), opt=['-O0'],
    patterns=[r'@fmt[.]scan[.]plan.*private .*constant', r'call .*fmt[.]scanOnePrepared',
              r'call .*fmt[.]parseTuplePrepared'],
    forbidden=[r'call .*fmt[.]ScanCursor.*[.](runtimeLiterals|runtimeDelimiter)'])
run('convergence.scan.plan-literals','format','API',main("""
    a,b := fmt.parse<string,u16>("ababa{界}\\tFF", "{:s}ba{{界}} {:X}")!;
    io.println(a)!;
    io.println(b)!;
    """, result='!void'), 'aba\n255\n', imports=('fmt','io'))
run('convergence.scan.from-shared-cursor','format','API',main("""
    var source = io.MemoryReader("alpha界42;7:8?03~".asBytes());
    var cursor = bufio.BufferedReader(raw source, 2)!;
    name,number := fmt.scanFrom<string,i32>(mut cursor, "{:s}界{}")!;
    io.println(name)!;
    io.println(number)!;
    io.println(cursor.readByte#()!.unwrap() == 59u8)!;
    var a=11; var b=12;
    var failed=fmt.scanFrom(mut cursor, "{}:{}!", mut a, mut b);
    io.println(result.errorOf(failed).unwrap() == fmt.ScanError.LiteralMismatch)!;
    io.println(a == 11 && b == 12)!;
    fmt.scanFrom(mut cursor, "?{:2d}", mut a)!;
    io.println(a)!;
    io.println(fmt.scanFrom<char>(mut cursor, "{}")! == '~')!;
    io.println(cursor.readByte#()! == null)!;
    """, result='!void'), 'alpha\n42\ntrue\ntrue\ntrue\n3\ntrue\ntrue\n',
    imports=('fmt','io','bufio','result'))
run('convergence.scan.from-reader-error','format','API',main("""
    var source = Source();
    var cursor = bufio.BufferedReader(raw source, 1)!;
    var failure = fmt.scanFrom<i32>(mut cursor, "{}");
    io.println(result.errorOf(failure).unwrap() == bufio.BufferError.BufferFull)!;
    io.println(fmt.scanFrom<i32>(mut cursor, "{}")!)!;
    var eof = fmt.scanFrom<i32>(mut cursor, "{}");
    io.println(result.errorOf(eof).unwrap() == io.IoError.UnexpectedEof)!;
    """, """
    class Source {
        #implements: io.Reader
        var failed: bool;
        var data: io.MemoryReader;
        pub init() : failed(false), data(io.MemoryReader("9".asBytes())) {}
        pub method# read(dst: []u8) !usize {
            if !failed { failed=true; return bufio.BufferError.BufferFull; }
            data.read#(dst)
        }
    }
    """, result='!void'), 'true\n9\ntrue\n', imports=('fmt','io','bufio','result'))
reject('convergence.scan.from-runtime-pattern','format','API',
       'func f(cursor:mut bufio.BufferedReader, pattern:str) !i32 {fmt.scanFrom<i32>(mut cursor,pattern)} // BAD',
       'func f(cursor:mut bufio.BufferedReader, pattern:str) !i32 {fmt.scanFrom<i32>(mut cursor,"{}")}',
       '^scan requires a literal pattern E202$', imports=('fmt','bufio'),
       diagnostic_code='E202', diagnostic_columns=[88,95])
reject('convergence.scan.runtime-const-pattern','format','API',
       'func f() !i32 {const pattern="{}"; fmt.scan<i32>(pattern)} // BAD',
       'func f() !i32 {comptime const pattern="{}"; fmt.scan<i32>(pattern)}',
       'scan requires a literal pattern', imports=('fmt',))

run('convergence.format.global-comptime-pattern','format','API',main(
    'io.println(fmt.format(template, 7)!)!;',
    'comptime const template="value={}";', result='!void'),
    'value=7\n', imports=('fmt','io'))
reject('convergence.format.global-shadowed-pattern','format','API',
       'comptime const template="{}"; func f() !string {const template="{}"; fmt.format(template,7)} // BAD',
       'comptime const template="{}"; func f() !string {fmt.format(template,7)}',
       'static output requires a literal format pattern', imports=('fmt',))
reject('convergence.format.global-runtime-pattern','format','API',
       'const template="{}"; func f() !string {fmt.format(template,7)} // BAD',
       'comptime const template="{}"; func f() !string {fmt.format(template,7)}',
       'static output requires a literal format pattern', imports=('fmt',))

run('convergence.format.comptime-call-pattern','format','API',main(
    'io.println(fmt.format(template(), 8)!)!;',
    'comptime func template() str {"number={}"}', result='!void'),
    'number=8\n', imports=('fmt','io'))
reject('convergence.format.runtime-call-pattern','format','API',
       'func template() str {"{}"} func f() !string {fmt.format(template(),7)} // BAD',
       'comptime func template() str {"{}"} func f() !string {fmt.format(template(),7)}',
       'static output requires a literal format pattern', imports=('fmt',))
run('convergence.format.comptime-call-argument','format','API',main(
    'comptime const flag=true; io.println(fmt.format(template(flag), 8)!)!;',
    'comptime func template(flag:bool) str {if flag {"yes={}"} else {"no={}"}}',
    result='!void'), 'yes=8\n', imports=('fmt','io'))
reject('convergence.format.comptime-call-runtime-argument','format','API',
       'comptime func template(flag:bool) str {if flag {"{}"} else {"{}"}} func f(flag:bool) !string {fmt.format(template(flag),7)} // BAD',
       'comptime func template(flag:bool) str {if flag {"{}"} else {"{}"}} func f() !string {fmt.format(template(true),7)}',
       'static output requires a literal format pattern', imports=('fmt',))

run('convergence.format.comptime-call-expressions','format','API',main(
    'io.println(fmt.format(template(base + 1 == 3), 8)!)!;',
    'comptime const base=2; comptime func template(flag:bool) str {if flag {"yes={}"} else {"no={}"}}',
    result='!void'), 'yes=8\n', imports=('fmt','io'))
reject('convergence.format.runtime-expression','format','API',
       'const base=2; comptime func template(flag:bool) str {if flag {"{}"} else {"{}"}} func f() !string {fmt.format(template(base == 2),7)} // BAD',
       'comptime const base=2; comptime func template(flag:bool) str {if flag {"{}"} else {"{}"}} func f() !string {fmt.format(template(base == 2),7)}',
       'static output requires a literal format pattern', imports=('fmt',))
run('convergence.comptime.scalar-expression','generics','G01',main(
    'comptime const base=4; out(add(base + 1));',
    'comptime func add(value:i32) i32 {value + 3}'), '8\n')

run('convergence.comptime.nested-scalar-call','generics','G01',main(
    'out(twice(plus(2) + 1));',
    'comptime func plus(x:i32) i32 {x + 1} comptime func twice(x:i32) i32 {x * 2}'), '8\n')
run('convergence.format.nested-comptime-call','format','API',main(
    'io.println(fmt.format(template(positive(1)), 8)!)!;',
    'comptime func positive(x:i32) bool {x > 0} comptime func template(flag:bool) str {if flag {"yes={}"} else {"no={}"}}',
    result='!void'), 'yes=8\n', imports=('fmt','io'))
reject('convergence.format.nested-runtime-call','format','API',
       'func positive() bool {true} comptime func template(flag:bool) str {if flag {"{}"} else {"{}"}} func f() !string {fmt.format(template(positive()),7)} // BAD',
       'comptime func positive() bool {true} comptime func template(flag:bool) str {if flag {"{}"} else {"{}"}} func f() !string {fmt.format(template(positive()),7)}',
       'static output requires a literal format pattern', imports=('fmt',))

run('convergence.format.generic-comptime-call','format','API',main(
    'io.println(fmt.format(template<i32>(7), 8)!)!;',
    'comptime func template<T:Copyable>(x:T) str {"number={}"}',
    result='!void'), 'number=8\n', imports=('fmt','io'))
run('convergence.comptime.nested-generic-call','generics','G01',main(
    'out(twice(identity<i32>(3) + 1));',
    'comptime func identity<T:Copyable>(x:T) T {x} comptime func twice(x:i32) i32 {x * 2}'), '8\n')

run('convergence.format.comptime-if-pattern','format','API',main(
    'comptime const flag=true; io.println(fmt.format(if flag {"yes={}"} else {"no={}"}, 8)!)!;',
    result='!void'), 'yes=8\n', imports=('fmt','io'))
reject('convergence.format.runtime-if-pattern','format','API',
       'func f(flag:bool) !string {fmt.format(if flag {"{}"} else {"{}"},7)} // BAD',
       'func f() !string {comptime const flag=true; fmt.format(if flag {"{}"} else {"{}"},7)}',
       'static output requires a literal format pattern', imports=('fmt',))
run('convergence.comptime.if-argument','generics','G01',main(
    'comptime const flag=true; out(twice(if flag {4} else {5}));',
    'comptime func twice(x:i32) i32 {x * 2}'), '8\n')

run('convergence.format.comptime-switch-pattern','format','API',main(
    'comptime const flag=true; io.println(fmt.format(switch flag {true => "yes={}", false => "no={}"}, 8)!)!;',
    result='!void'), 'yes=8\n', imports=('fmt','io'))
reject('convergence.format.runtime-switch-pattern','format','API',
       'func f(flag:bool) !string {fmt.format(switch flag {true => "{}", false => "{}"},7)} // BAD',
       'func f() !string {comptime const flag=true; fmt.format(switch flag {true => "{}", false => "{}"},7)}',
       'static output requires a literal format pattern', imports=('fmt',))
run('convergence.comptime.switch-argument','generics','G01',main(
    'comptime const flag=true; out(twice(switch flag {true => 4, false => 5}));',
    'comptime func twice(x:i32) i32 {x * 2}'), '8\n')

run('convergence.format.comptime-scoped-pattern','format','API',main(
    'comptime const flag=true; io.println(fmt.format(if flag {comptime const choice="yes={}"; choice} else {comptime const choice="no={}"; choice}, 8)!)!;',
    result='!void'), 'yes=8\n', imports=('fmt','io'))
reject('convergence.format.runtime-scoped-pattern','format','API',
       'func f(flag:bool) !string {fmt.format(if flag {const choice="{}"; choice} else {"{}"},7)} // BAD',
       'func f() !string {comptime const flag=true; fmt.format(if flag {comptime const choice="{}"; choice} else {"{}"},7)}',
       'static output requires a literal format pattern', imports=('fmt',))
run('convergence.comptime.scoped-argument','generics','G01',main(
    'comptime const flag=true; out(twice(if flag {comptime const x=3; x+1} else {comptime const x=9; x}));',
    'comptime func twice(x:i32) i32 {x * 2}'), '8\n')

run('convergence.format.comptime-tuple-pattern','format','API',main(
    'comptime const pair=("value={}",true); io.println(fmt.format(pair.0, 8)!)!;',
    result='!void'), 'value=8\n', imports=('fmt','io'))
reject('convergence.format.runtime-tuple-pattern','format','API',
       'func f() !string {const pair=("{}",true); fmt.format(pair.0,7)} // BAD',
       'func f() !string {comptime const pair=("{}",true); fmt.format(pair.0,7)}',
       'static output requires a literal format pattern', imports=('fmt',))
run('convergence.comptime.tuple-argument','generics','G01',main(
    'comptime const pair=(4,true); out(twice(pair.0));',
    'comptime func twice(x:i32) i32 {x * 2}'), '8\n')

run('convergence.format.global-tuple-pattern','format','API',main(
    'io.println(fmt.format(pair.0, 8)!)!;',
    'comptime const pair:(str,bool)=("global={}",true);', result='!void'), 'global=8\n', imports=('fmt','io'))
reject('convergence.format.global-runtime-tuple-pattern','format','API',
       'const pair:(str,bool)=("{}",true); func f() !string {fmt.format(pair.0,7)} // BAD',
       'comptime const pair:(str,bool)=("{}",true); func f() !string {fmt.format(pair.0,7)}',
       'static output requires a literal format pattern', imports=('fmt',))
run('convergence.comptime.global-tuple-argument','generics','G01',main(
    'out(twice(pair.0));',
    'comptime const pair=(4,true); comptime func twice(x:i32) i32 {x * 2}'), '8\n')

run('convergence.format.comptime-array-pattern','format','API',main(
    'comptime const patterns=[2]str{"{}","value={}"}; io.println(fmt.format(patterns[1],8)!)!;',
    result='!void'), 'value=8\n', imports=('fmt','io'))
reject('convergence.format.runtime-array-index','format','API',
       'func f(i:usize) !string {comptime const patterns=[2]str{"{}","{}"}; fmt.format(patterns[i],7)} // BAD',
       'func f() !string {comptime const patterns=[2]str{"{}","{}"}; fmt.format(patterns[1],7)}',
       'static output requires a literal format pattern', imports=('fmt',))
run('convergence.comptime.array-argument','generics','G01',main(
    'comptime const values=[2]i32{3,4}; out(twice(values[1]));',
    'comptime func twice(x:i32) i32 {x * 2}'), '8\n')

run('convergence.defer.indirect-c-scalar','cleanup','D01 ABI',main(
    'var callback:extern "C" func(i8) void = record; var value:i8=-3; unsafe {defer callback(value); value=9; out(1);} out(i32(value));',
    'export "C" func record(value:i8) void {out(i32(value));}'), '1\n-3\n9\n')
run('convergence.defer.indirect-c-aggregate','abi','ABI D01',main(
    'var callback:extern "C" func(Quad,i8) void=record; var value=Quad{a:1,b:2,c:3,d:4}; unsafe {defer callback(value,-2i8); value.a=40; out(1);} out(if value.a==40 {40} else {99});',
    'class Quad {#repr: C; pub var a:i64; pub var b:i64; pub var c:i64; pub var d:i64;} export "C" func record(value:Quad, n:i8) void {out(if value.a==1 && value.b==2 && value.c==3 && value.d==4 && n == -2 {8} else {99});}'),
    '1\n8\n40\n')
run('convergence.defer.indirect-c-aggregate-generator','abi','ABI D01',main(
    '{var g=f(); out(g.next#().unwrap()); var moved=move(g); moved.close#(); out(3);} {var g=f(); out(g.next#().unwrap()); out(g.next#().unwrap()); if g.next#()==null {out(4);}}',
    'class Quad {#repr: C; pub var a:i64; pub var b:i64; pub var c:i64; pub var d:i64;} export "C" func record(value:Quad,n:i8) void {out(if value.a==1 && value.b==2 && value.c==3 && value.d==4 && n == -2 {8} else {99});} generator f() i32 {var cb:extern "C" func(Quad,i8) void=record; var value=Quad{a:1,b:2,c:3,d:4}; unsafe {defer cb(value,-2i8); value.a=40; yield 1;} yield 2;}'),
    '1\n8\n3\n1\n8\n2\n4\n')

# D01: a Value view snapshots a descriptor; a proven static payload survives cleanup.
STATIC_VIEW_REPORT = ('func report(value:str) void {out(if value=="hi" {2} else if value=="world" {5} '
                      'else if value=="orange" {6} else if value=="hello" {5} else {99});}')
run('convergence.defer.static-view-literal','cleanup','D01',main(
    'defer report("hi"); out(1);',STATIC_VIEW_REPORT),'1\n2\n')
run('convergence.defer.static-view-global-indirect','cleanup','D01',main(
    'var callback:func(str) void=report; defer callback((message)); out(1);',
    'const message:str="world"; '+STATIC_VIEW_REPORT),'1\n5\n')
run('convergence.defer.static-view-local-and-block','cleanup','D01',main(
    'const message:str="orange"; defer report(message); defer {report(message); out(3);} out(1);',
    STATIC_VIEW_REPORT),'1\n6\n3\n6\n')
run('convergence.defer.static-view-generator','cleanup','D01 GENERATOR',main(
    '{var g=produce(); out(g.next#().unwrap()); var moved=move g; moved.close#(); out(3);}'
    ' {var g=produce(); out(g.next#().unwrap()); if g.next#()==null {out(4);}}',
    'const greeting:str="hello"; '+STATIC_VIEW_REPORT+
    ' generator produce() i32 {const text:str=greeting; defer report(text); yield 1;}'),
    '1\n5\n3\n1\n5\n4\n')
reject('convergence.defer.static-view-mutable-descriptor','cleanup','D01',
       STATIC_VIEW_REPORT+'\nvar message:str="world";\nfunc f() void {defer report(message);} // BAD',
       'func f() void {report(message);}',
       r'deferred calls cannot save pointers, views or other untracked borrows',trace=True,diagnostic_code='E230',
       diagnostic_columns=[28,35])
reject('convergence.defer.static-view-unknown-descriptor','cleanup','D01',
       STATIC_VIEW_REPORT+'\nfunc f(value:str) void {const local:str=value; defer report(local);} // BAD',
       'func f(value:str) void {const local:str=value; report(local);}',
       r'deferred calls cannot save pointers, views or other untracked borrows',trace=True,diagnostic_code='E230',
       diagnostic_columns=[60,65])
reject('convergence.defer.static-view-in-temporary','cleanup','D01',
       'func report(value:in str) void {}\nfunc f() void {defer report(in "temporary");} // BAD',
       'func f() void {report(in "temporary");}',
       r'scoped view input cannot be saved for deferred calls',diagnostic_code='E230')

run('convergence.defer.static-view-readonly-bytes','cleanup','D01',main(
    'defer report("AB".asBytes()); defer report(byteView); out(1);',
    'comptime const byteView="CD".asBytes(); func report(bytes:[]const u8) void {out(i32(bytes[1]));}'),
    '1\n68\n66\n')

# A deferred exact borrow retains the slot, not the registration-time value.
run('convergence.defer.static-slot-in-mut','cleanup','D01',main(
    '{defer report(in counter); defer increment(mut counter); counter=4; out(counter);} out(counter);',
    'var counter:i32=3; func report(value:in i32) void {out(value);} '
    'func increment(value:mut i32) void {value+=10;}'),'4\n14\n14\n')
run('convergence.defer.static-slot-in-view','cleanup','D01',main(
    'var callback:func(in str) void=show; const local:str="orange";'
    ' defer callback(in local); defer show(in greeting); out(1);',
    'const greeting:str="hello"; func show(value:in str) void {'
    'out(if value=="hello" {5} else if value=="orange" {6} else {99});}'),
    '1\n5\n6\n')
run('convergence.defer.static-slot-generator','cleanup','D01 GENERATOR',main(
    '{var g=produce(); out(g.next#().unwrap()); var moved=move g; '
    'counter=4; moved.close#(); out(counter);} '
    '{var g=produce(); out(g.next#().unwrap()); if g.next#()==null {out(counter);}}',
    'var counter:i32=2; const prompt:str="hello"; '
    'func report(value:in str,n:mut i32) void {if value=="hello" {n+=10;} out(n);} '
    'generator produce() i32 {const text:str=prompt; defer report(in text,mut counter); yield 1;}'),
    '1\n14\n14\n1\n24\n24\n')
reject('convergence.defer.static-slot-in-view-unknown','cleanup','D01',
       'func inspect(value:in str) void {}\nfunc f(value:str) void {const text:str=value; defer inspect(in text);} // BAD',
       'func f(value:str) void {const text:str=value; inspect(in text);}',
       r'scoped view input cannot be saved for deferred calls',diagnostic_code='E230')
reject('convergence.defer.static-slot-mut-readonly','cleanup','D01',
       'const counter:i32=2; func inc(value:mut i32) void {value++;}\nfunc f() void {defer inc(mut counter);} // BAD',
       'func f() void {var local=2; defer inc(mut local);}',
       r'cannot borrow a read-only object mutably',diagnostic_code='E230')

run('convergence.float.contextual-expression','numeric','API',main(
    '''var a:f32 = (16777216.0 + 1.0) - 16777216.0;
    var b:f32 = -(1.25 + 2.5);
    var c = b + (0.25 * 3.0);
    var d = (1.25 * 2.0) + c;
    out(if a == 0.0 && b == -3.75 && c == -3.0 && d == -0.5 {1} else {0});'''),
    '1\n')
run('convergence.float.contextual-comparison','numeric','API',main(
    '''var calls=0;
    out(if -4.0 < 0.25 + 0.25 < middle(mut calls) <= 2.0 {1} else {0});
    out(if -1.0 > middle(mut calls) < middle(mut calls) {1} else {0});
    out(calls);''', 'func middle(calls:mut i32) f32 {calls++; 1.5}'),
    '1\n0\n2\n')
run('convergence.float.contextual-call','numeric','API',main(
    '''var a = identity(1.25 + 2.5);
    var b = same(-1.25 * 2.0, 2.5f32);
    out(if precision(a) == 64 && precision(b) == 32 && take(-(1.0 + 1.5)) == 1 {1} else {0});''',
    '''func identity<T>(x: T) T {x}
    func same<T>(a: T, b: T) T {a}
    func precision(x:f64) i32 {64}
    func precision(x:f32) i32 {32}
    func take(x:f32) i32 {if x == -2.5 {1} else {0}}
    func take(x:[]const u8) i32 {0}'''), '1\n')
run('convergence.float.contextual-comptime','numeric','API',main(
    '''comptime const delta:f32 = (16777216.0 + 1.0) - 16777216.0;
    comptime const inside = -(1.0 + 0.5) < delta < 1.0;
    out(if delta == 0.0 && inside {1} else {0});'''),'1\n')
reject('convergence.float.explicit-width-mismatch','numeric','API',
       'func f(n:f32) f32 { n + (1.0f64 * -2.0) } // BAD',
       'func f(n:f32) f32 { n + (1.0f32 * -2.0f32) }',
       r"incompatible operands 'f32' and 'f64'", diagnostic_code='E200', diagnostic_columns=[22,23])
reject('convergence.float.explicit-chain-width-mismatch','numeric','API',
       'func f(n:f32) bool { -1.0 < n < 2.0f64 } // BAD',
       'func f(n:f32) bool { -1.0f32 < n < 2.0f32 }',
       r"incompatible operands 'f32' and 'f64'", diagnostic_code='E200', diagnostic_columns=[30,31])

run('convergence.operator.ordered-class','numeric','API',main(
    '''var low=Rank(1); var high=Rank(3);
    out(if low < high && high > low && low <= low && high >= high && low != high {1} else {0});
    out(if low > high || high < low || high <= low || low >= high {0} else {1});''',
    '''class Rank {
        #copy: disabled
        var value: i32;
        pub init(n: i32) : value(n) {}
        pub operator <(other: in Rank) bool {value < other.value}
        pub operator <=(other: in Rank) bool {value <= other.value}
        pub operator >(other: in Rank) bool {value > other.value}
        pub operator >=(other: in Rank) bool {value >= other.value}
        pub operator !=(other: in Rank) bool {value != other.value}
    }'''),'1\n1\n')
run('convergence.operator.temporary-receiver','cleanup','D01',main(
    '''out(next(1) + next(2));
    var order = next(3) < next(4);
    out(if order {100} else {0});''',
    '''class Rank {
        #copy: disabled
        var value: i32;
        pub init(n:i32) : value(n) {}
        deinit() { out(value + 10); }
        pub operator +(other: in Rank) i32 { out(20); value + other.value }
        pub operator <(other: in Rank) bool { out(30); value < other.value }
    }
    func next(n:i32) Rank {out(n); Rank(n)}'''),
    '1\n2\n20\n3\n12\n11\n3\n4\n30\n14\n13\n100\n')
run('convergence.operator.order-through-interface','numeric','API',main(
    '''var low=Rank(1); var high=Rank(3);
    var left: *const Less = raw low; var right: *const Less = raw high;
    out(if ordered(left, high) {1} else {0});
    out(if ordered(right, low) {0} else {1});''',
    '''interface Less {
        pub operator <(key: i32) bool;
    }
    class Rank {
        #implements: Less
        pub var value: i32;
        pub init(n:i32) : value(n) {}
        pub operator <(key:i32) bool {value < key}
    }
    func ordered(low: *const Less, high: in Rank) bool {(*low) < high.value}'''),
    '1\n1\n')
for label, symbol in [('logical','&&'),('assignment','+='),('bitwise','&'),('shift','<<%'),('range','..')]:
    bad=f'class Rank {{ pub operator {symbol}(right:i32) bool {{ true }} }} // BAD'
    column=bad.index(symbol)
    reject('convergence.operator.nonoverloadable-'+label,'syntax','SYNTAX',
           bad,'class Rank { pub operator <(right:i32) bool { true } }',
           r'operator is not overloadable',phase='syntax',diagnostic_code='E110',
           diagnostic_columns=[column, column+len(symbol)])
reject('convergence.operator.binary-arity','syntax','SYNTAX',
       'class Rank { pub operator +(a:i32,b:i32) i32 { a+b } } // BAD',
       'class Rank { pub operator +(a:i32) i32 { a } }',
       r'binary operator requires exactly one argument',phase='syntax',diagnostic_code='E110',
       diagnostic_columns=[26,27])
reject('convergence.operator.invalid-comparison-result','numeric','API',
       'class Rank { pub operator ==(rhs:in Rank) i32 { 1 } }\n'
       'func f(lhs:in Rank, rhs:in Rank) i32 {lhs == rhs} // BAD',
       'func f(lhs:in Rank, rhs:in Rank) i32 { 1 }',
       r'comparison operator must return bool',diagnostic_code='E201',diagnostic_columns=[42,44])

run('convergence.operator.left-cleans-on-right-propagation','cleanup','D01',main(
    'var got = compare()! catch false; out(if got {1} else {0});',
    '''error Failure { Missing }
    class Rank {
        #copy: disabled
        var value: i32;
        pub init(n:i32) : value(n) {}
        deinit() { out(value + 10); }
        pub operator <(other: in Rank) bool {out(99); value < other.value}
    }
    func unavailable() !Rank {Failure.Missing}
    func compare() !bool { Rank(5) < unavailable()! }'''),'15\n0\n')

for mode in ('mut', 'move', 'owned'):
    bad=f'class Rank {{ pub operator +(right:{mode} i32) i32 {{ 1 }} }} // BAD'
    column=bad.index(mode)
    reject('convergence.operator.argument-mode-'+mode,'syntax','SYNTAX',
           bad,'class Rank { pub operator +(right:in i32) i32 { right } }',
           r'operator argument must be by value or read-only in',phase='syntax',diagnostic_code='E110',
           diagnostic_columns=[column,column+len(mode)])

CHAIN_RANK = '''
class Rank {
    #copy: disabled
    var value:i32;
    pub init(n:i32) : value(n) {}
    deinit() {out(20 + value);}
    pub operator <(other:in Rank) bool {out(10 + value); value < other.value}
    pub operator <=(other:in Rank) bool {out(30 + value); value <= other.value}
}
func next(n:i32) Rank {out(n); Rank(n)}
'''
run('convergence.operator.chain-short-circuit-and-cleanup','cleanup','D01',main(
    '''var yes = next(1) < next(2) <= next(3);
    out(if yes {100} else {0});
    var no = next(3) < next(2) < next(1);
    out(if no {0} else {200});''', CHAIN_RANK),
    '1\n2\n11\n3\n32\n23\n22\n21\n100\n3\n2\n13\n22\n23\n200\n')
run('convergence.operator.chain-right-propagation','cleanup','D01',main(
    '''var outcome = compare()! catch false;
    out(if outcome {1} else {0});''',
    CHAIN_RANK + '''
    error ChainError { Unavailable }
    func unavailable() !Rank {out(99); ChainError.Unavailable}
    func compare() !bool {next(4) < next(5) < unavailable()!}'''),
    '4\n5\n14\n99\n25\n24\n0\n')
run('convergence.operator.chain-contextual-scalar','numeric','API',main(
    '''const low=Rank(2);
    out(if low <= 3 + 1 < 5u8 {1} else {0});
    out(if low <= 3 + 1 < 4u8 {0} else {1});''',
    '''class Rank {
        var value:u8;
        pub init(n:u8) : value(n) {}
        pub operator <=(key:u8) bool {value <= key}
    }'''),'1\n1\n')
run('convergence.operator.chain-shared-value-copies-once','ownership','M01',main(
    'var low=Rank(1); var high=Rank(3); var yes = low < Rank(2) <= high; out(if yes {100} else {0});',
    '''class Rank {
        #copy: enable
        var value:i32;
        pub init(n:i32) : value(n) {}
        pub copy() Self {out(10 + value); Self(value)}
        deinit() {out(20 + value);}
        pub operator <(other:Rank) bool {value < other.value}
        pub operator <=(other:in Rank) bool {value <= other.value}
    }'''),'12\n22\n22\n100\n23\n21\n')
run('convergence.operator.chain-interface','numeric','API',main(
    '''var low=Rank(1); var high=Rank(3);
    var left:*const Less = raw low; var right:*const Less = raw high;
    out(if (*left) < 2 < 3u8 {1} else {0});
    out(if (*right) < 2 < 3u8 {0} else {1});''',
    '''interface Less {pub operator <(key:u8) bool;}
    class Rank {
        #implements: Less
        var value:u8;
        pub init(n:u8) : value(n) {}
        pub operator <(key:u8) bool {value < key}
    }'''),'1\n1\n')
chain_bad='func f(a:in Rank,b:in Rank,c:in Rank) bool {a < b <= c} // BAD'
chain_column=chain_bad.index('<=')
reject('convergence.operator.chain-second-comparison-must-return-bool','numeric','API',
       '''class Rank {
          pub operator <(rhs:in Rank) bool {true}
          pub operator <=(rhs:in Rank) i32 {1}
       }
       '''.strip()+'\n'+chain_bad,
       'func f(a:in Rank,b:in Rank,c:in Rank) bool {a < b && b < c}',
       r'comparison operator must return bool',diagnostic_code='E201',
       diagnostic_columns=[chain_column,chain_column+2])

run('convergence.operator.chain-borrowed-parameters','parameters','CALL.CONTRACT',main(
    '''const a=Rank(1); const b=Rank(2); const c=Rank(3);
    out(if between(in a,in b,in c) {100} else {0});''',
    CHAIN_RANK + 'func between(a:in Rank, b:in Rank, c:in Rank) bool {a < b <= c}'),
    '11\n32\n100\n23\n22\n21\n')

INTERFACE_POINTER_CALL = '''
interface Reader {pub method get() i32;}
class Number {
    #implements: Reader
    pub var value:i32;
    pub init(n:i32) : value(n) {}
    pub method get() i32 {value}
}
func read(value:in *const Reader) i32 {(*value).get()}
func byValue(value:*const Reader) i32 {(*value).get()}
'''
run('convergence.in-interface-pointer.explicit-control','parameters','CALL.CONTRACT',main(
    '''var number=Number(40); var p=raw number;
    var view:*const Reader=p; var callback:func(in *const Reader) i32=read;
    out(byValue(p)); out(read(in view)); out(callback(view));''',INTERFACE_POINTER_CALL),
    '40\n40\n40\n')
run('convergence.in-interface-pointer.direct-and-forwarded','parameters','CALL.CONTRACT',main(
    '''var number=Number(41); var p=raw number;
    var converted:*const Reader=p;
    out(byValue(p)); out(read(converted));
    out(read(p)); out(read(in p)); out(forward(in p));''',INTERFACE_POINTER_CALL+
    'func forward(value:in *Number) i32 {read(in value)}'),
    '41\n41\n41\n41\n41\n')
run('convergence.in-interface-pointer.indirect-and-permission','parameters','CALL.CONTRACT',main(
    '''const number=Number(42); var p=raw number;
    var callback:func(in *const Reader) i32=read;
    out(callback(in p));
    out(callback(raw number));''',INTERFACE_POINTER_CALL),
    '42\n42\n')
run('convergence.in-interface-pointer.snapshot','parameters','CALL.CONTRACT',main(
    '''var a=Number(11); var b=Number(22); var p=raw a;
    out(replace(in p,mut p,raw b));
    out(p.get());''',INTERFACE_POINTER_CALL+'''
    func replace(view:in *const Reader, slot:mut *Number, next:*Number) i32 {
        slot=next;
        (*view).get()
    }'''),'11\n22\n')
run('convergence.in-interface-pointer.exact-overload-first','parameters','CALL.CONTRACT',main(
    '''var number=Number(3); var p=raw number;
    var view:*const Reader=p;
    out(pick(in p)); out(pick(in view));''',INTERFACE_POINTER_CALL+'''
    func pick(value:in *const Reader) i32 {100+read(in value)}
    func pick(value:in *Number) i32 {value.get()}'''),'3\n103\n')
reject('convergence.in-interface-pointer.no-readonly-upgrade','positions','C04',
       INTERFACE_POINTER_CALL+'''
       func expect(value:in *Reader) void {}
       func f(p:*const Number) void {expect(in p);} // BAD
       ''',
       'func f(p:*Number) void {var view:*Reader=p; expect(in view);}',
       r'no accessible overload matches',diagnostic_code='E202',diagnostic_columns=[43,44])
reject('convergence.in-interface-pointer.no-mut-conversion','positions','C04',
       INTERFACE_POINTER_CALL+'''
       func expect(value:mut *const Reader) void {}
       func f(p:*Number) void {expect(mut p);} // BAD
       ''',
       'func f(p:*Number) void {var view:*const Reader=p; expect(mut view);}',
       r'no accessible overload matches',diagnostic_code='E202',diagnostic_columns=[37,38])
reject('convergence.in-interface-pointer.requires-declared-conformance','parameters','CALL.CONTRACT',
       INTERFACE_POINTER_CALL+'''
       class Other {pub method get() i32 {0}}
       func f(p:*Other) i32 {read(in p)} // BAD
       ''',
       'func f(p:*Number) i32 {var view:*const Reader=p; read(in view)}',
       r'no accessible overload matches',diagnostic_code='E202',diagnostic_columns=[33,34])

run('convergence.in-interface-pointer.writable-target','parameters','CALL.CONTRACT',main(
    '''var value=Counter(9); var p=raw value;
    out(bump(in p)); out(value.get());''',
    '''interface MutableCounter {pub method# inc() void; pub method get() i32;}
    class Counter {
        #implements: MutableCounter
        var n:i32;
        pub init(value:i32) : n(value) {}
        pub method# inc() void {n++;}
        pub method get() i32 {n}
    }
    func bump(p:in *MutableCounter) i32 {(*p).inc#(); (*p).get()}'''),'10\n10\n')

run('convergence.utf8.scalar-at-matches-iteration','programs','API',main(
    r'''const sample="AРꀀ🚀\u{100021}";
    var cursor=text.chars(sample);
    var checks:i32=0;
    for i in usize(0)..usize(5) {
        var actual=text.scalarAt(sample,i);
        var expected=cursor.next#();
        if actual.unwrap()==expected.unwrap() {checks++;}
    }
    out(checks);
    out(if text.scalarAt(sample,5)==null && cursor.next#()==null {1} else {0});
    out(if text.scalarAt(sample,1).unwrap()=='Р' &&
           text.scalarAt(sample,2).unwrap()=='ꀀ' &&
           text.scalarAt(sample,4).unwrap()=='\u{100021}' {1} else {0});'''),
    '5\n1\n1\n',imports=('text',))
run('convergence.utf8.whitespace-does-not-match-truncated-scalars','programs','API',main(
    r'''const value="\u{3000}Р\u{b000}\u{100020}\u{2003}";
    out(if text.trim(value)=="Р\u{b000}\u{100020}" {1} else {0});
    out(if text.trimStart(value)=="Р\u{b000}\u{100020}\u{2003}" {1} else {0});
    out(if text.trimEnd(value)=="\u{3000}Р\u{b000}\u{100020}" {1} else {0});
    var words=text.words(" \u{3000}Р\u{b000}\u{100020}\u{2003}end\t");
    out(if words.next#().unwrap()=="Р\u{b000}\u{100020}" &&
           words.next#().unwrap()=="end" && words.next#()==null {1} else {0});
    out(if text.trim(" \t\u{3000}\u{85}") == "" {1} else {0});'''),
    '1\n1\n1\n1\n1\n',imports=('text',))
run('convergence.utf8.decode-prefix-small-scalars','programs','API',main(
    '''const ascii="A!";
    const latin="é!";
    const yi="ꀀ!";
    var (a,aw)=unicode.decodeUtf8(ascii.asBytes())!;
    var (e,ew)=unicode.decodeUtf8(latin.asBytes())!;
    var (y,yw)=unicode.decodeUtf8(yi.asBytes())!;
    out(if a=='A' && aw==1 {1} else {0});
    out(if e=='é' && ew==2 {1} else {0});
    out(if y=='ꀀ' && yw==3 {1} else {0});''',result='!void'),
    '1\n1\n1\n',imports=('unicode',))
run('convergence.utf8.encode-decode-supplementary','programs','API',main(
    r'''var buffer=[5]u8{65, 65, 65, 65, 33};
    var encoded=unicode.encodeUtf8('🚀',buffer[:])!;
    var (glyph,consumed)=unicode.decodeUtf8(buffer[:])!;
    out(if glyph=='🚀' && encoded==4 && consumed==4 && buffer[4]==33 {1} else {0});
    var upper="\u{10ffff}";
    var (last,n)=unicode.decodeUtf8(upper.asBytes())!;
    out(if last=='\u{10ffff}' && n==4 {1} else {0});''',result='!void'),
    '1\n1\n',imports=('unicode',))
run('convergence.utf8.text-parse-and-format-roundtrip','programs','API',main(
    r'''const value="Рꀀ🚀\u{100021}";
    var decodedText=text.fromBytes(value.asBytes())!;
    var cursor=text.chars(decodedText);
    var builder=text.StringBuilder();
    for let some(ch)=cursor.next#() {builder.appendChar#(ch)!;}
    out(if text.equal(builder.asStr(),value) {1} else {0});
    out(if fmt.parse<char>("ꀀ","{:c}")! == 'ꀀ' && parse.parseChar("🚀")! == '🚀' {1} else {0});''',
    result='!void'),'1\n1\n',imports=('fmt','parse','text'))

run('convergence.utf8.validation-retains-error-categories','programs','API',main(
    r"""var shortBytes=[1]u8{0xc2};
    var surrogate=[3]u8{0xed,0xa0,0x80};
    var aboveLimit=[4]u8{0xf4,0x90,0x80,0x80};
    var good=[4]u8{0xf4,0x8f,0xbf,0xbf};
    var a=text.fromBytes(shortBytes[:]);
    var b=text.fromBytes(surrogate[:]);
    var c=text.fromBytes(aboveLimit[:]);
    out(if result.errorOf(a).unwrap()==text.Utf8Error.InvalidUtf8 &&
           result.errorOf(b).unwrap()==text.Utf8Error.InvalidUtf8 &&
           result.errorOf(c).unwrap()==text.Utf8Error.InvalidUtf8 {1} else {0});
    out(if text.fromBytes(good[:])! == "\u{10ffff}" {1} else {0});""",
    result='!void'),'1\n1\n',imports=('result','text'))

run('convergence.builder.snapshot-and-consume','ownership','M01',main(
    '''var builder=text.StringBuilder.withCapacity(64)!;
    builder.append#("Р")!;
    var snapshot=builder.build()!;
    builder.appendChar#('🚀')!;
    var result=(move builder).intoString()!;
    builder=text.StringBuilder();
    builder.append#("new")!;
    out(if snapshot=="Р" && result=="Р🚀" && builder.asStr()=="new" {1} else {0});''',
    result='!void'),'1\n',imports=('text',))
run('convergence.builder.final-string-outlives-local','ownership','M01',main(
    '''var result=finish("ꀀ🚀")!;
    var empty=finish("")!;
    out(if result=="ꀀ🚀" && empty=="" {1} else {0});''',
    '''func finish(value:str) !string {
        var builder=text.StringBuilder();
        builder.append#(value)!;
        (move builder).intoString()
    }''',result='!void'),'1\n',imports=('text',))
run('convergence.builder.text-helper-results','programs','API',main(
    '''var parts=[3]str{"","Р","🚀"};
    out(if text.concat("Р","🚀")! == "Р🚀" && text.join(parts[:],":")! == ":Р:🚀" {1} else {0});
    out(if text.repeat("界",3)! == "界界界" && text.repeat("界",0)! == "" {1} else {0});
    out(if text.replace("Р界","",":")! == ":Р:界:" && text.replaceFirst("Р界","",":")! == ":Р界" &&
           text.replace("Р界Р","Р","🚀")! == "🚀界🚀" {1} else {0});''',
    result='!void'),'1\n1\n1\n',imports=('text',))
reject('convergence.builder.requires-explicit-move','ownership','M01',
       'func f() !string {var builder=text.StringBuilder(); builder.intoString()} // BAD',
       'func f() !string {var builder=text.StringBuilder(); builder.build()}',
       r'consuming calls require a move method on an explicitly moved owning receiver',
       imports=('text',),diagnostic_code='E230',diagnostic_columns=[70,71])
reject('convergence.builder.no-use-after-consuming','ownership','M01',
       '''func f() !string {
          var builder=text.StringBuilder();
          var result=(move builder).intoString()!;
          builder.build() // BAD
       }''',
       'builder=text.StringBuilder(); builder.build()',
       r"builder.*is not initialized on every incoming path",imports=('text',),diagnostic_code='E230')

run('convergence.intrinsic-conversion-context','generics','G01',main('''
    var calls=0;
    out(relay(bitCast<i32>(once(mut calls))));
    out(i32(relay(truncToInt<u8>(12.75f32)!)));
    out(i32(relay(roundToInt<u8>(3.5f64)!)));
    out(calls);
    var slot=17;
    unsafe { out(*relay(ptrCast<*const i32>(raw slot))); }
    ''','''
    func relay<T: Copyable>(value: T) T {value}
    func once(calls: mut i32) u32 {calls++; 42}
    ''',result='!void'),'42\n12\n4\n1\n17\n')

run('convergence.intrinsic-conversion-shadowing','generics','G01',main('''
    out(relay(bitCast<u64>(2)));
    var bitCast:func(i32) i32=(v:i32) i32 => v+5;
    out(relay(bitCast(2)));
    ''','''
    func relay<T: Copyable>(value: T) T {value}
    func bitCast<T>(value:i32) i32 {value+1}
    '''),'3\n7\n')

reject('convergence.intrinsic-conversion-width','generics','G01','''
    func relay<T: Copyable>(value: T) T {value}
    func f() void {
     relay(bitCast<i32>(1u64)); // BAD
    }
    ''',' relay(bitCast<i32>(1u32));',
    'bitCast requires padding-free integer or float types with equal widths',
    diagnostic_code='E200',
    diagnostic_columns=[len(' relay(bitCast<i32>'),len(' relay(bitCast<i32>')+1])
