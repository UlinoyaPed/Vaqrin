"""ADR-014--020: target regressions. No claim of a passing build."""
from case_common import run, reject, main, RESOURCE, COUNTED

# Already normative, independent of new language features.
run('convergence.syntax.contextual-names','syntax','SYNTAX',main(
    'var method=7; out(copy(method));',
    'func copy(value:i32) i32 { value }'),'7\n')
for label,bad,good in [
    ('declaration','func f<>() i32 { 1 }','func f() i32 { 1 }'),
    ('class','class C<> {}','class C {}'),
    ('type','class C {}\\nfunc f(x:C<>) void {}','func f(x:C) void {}'),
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
