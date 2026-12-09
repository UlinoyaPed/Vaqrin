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
