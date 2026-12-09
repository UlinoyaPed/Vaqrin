"""Proposed P0/P1 contracts; promote only after design review."""
from case_common import add, run, reject, unit, main, RESOURCE, TRACED, COUNTED, ERROR

# Proposed additions. These are executable design tests but deliberately not
# release requirements until their contract is accepted and promoted.
P='proposal'
PINNED='''class Pinned {
    #copy: disabled
    #move: disabled
    pub var n: i32;
    pub init(x:i32):n(x) {}
    deinit() { out(n); }
}'''
run('proposal.result.direct-return-pinned','result-location','P0.RESULT',main('var x=make(); out(x.n+100);',PINNED+'\nfunc make() Pinned { Pinned(5) }'),'105\n5\n',suite=P)
run('proposal.result.branch-pinned','result-location','P0.RESULT',main('var x=if true {Pinned(1)} else {Pinned(2)}; out(x.n+100);',PINNED),'101\n1\n',suite=P)
reject('proposal.result.named-pinned-not-nrvo','result-location','P0.RESULT',PINNED+'\nfunc make() Pinned { var x=Pinned(5); x } // BAD','func make() Pinned { Pinned(5) }','copy|move|relocat|return',trace=True,suite=P)
run('proposal.result.fallible-payload','result-location','P0.RESULT',main('var x=make(true)!; out(x.n+100);',PINNED+ERROR+'\nfunc make(ok:bool) !Pinned { if ok {return Pinned(5);} return TestError.Bad; }',result='!void'),'105\n5\n',suite=P)
reject('proposal.result.materialized-pinned-payload','result-location','P0.RESULT',PINNED+'\nfunc f() !void { var wrapped: !Pinned=ok(Pinned(1)); var x=wrapped!; } // BAD','func f() !void { var wrapped: !Pinned=ok(Pinned(1)); ref r=wrapped!; }','copy|move|relocat|payload',trace=True,suite=P)
reject('proposal.result.live-pinned-replace','result-location','P0.RESULT',PINNED+'\nfunc f() void { var x=Pinned(1); x=Pinned(2); } // BAD','func f() void { var x=Pinned(1); x.n=2; }','movable|move|replace|assign|relocat',trace=True,suite=P)
run('proposal.result.array-snapshot-assignment','result-location','P0.RESULT',main('var a=[2]i32{1,2}; a=[2]i32{a[1],a[0]}; out(a[0]); out(a[1]);'),'2\n1\n',suite=P)
run('proposal.result.const-field-whole-replace','result-location','P0.RESULT',main('var a=C(1); a=C(2); out(a.id);','class C { pub const id:i32; pub init(x:i32):id(x) {} }'),'2\n',suite=P)
reject('proposal.result.const-field-write','result-location','P0.RESULT','class C { pub const id:i32; pub init(x:i32):id(x) {} }\nfunc f() void { var a=C(1); a.id=2; } // BAD','func f() void { var a=C(1); a=C(2); }','const|read.only|permission|writ',suite=P)
run('proposal.result.partial-init-cleanup','result-location','P0.RESULT',main('var a=make(false)! catch {return;}; out(a.id);',TRACED+ERROR+'''class Pair {
    var a:Resource; var b:Resource;
    pub init(flag:bool) !void : a(Resource(1)), b(second(flag)!) {}
    deinit() { out(99); }
}
func second(flag:bool) !Resource { if flag { return Resource(2); } return TestError.Bad; }
func make(flag:bool) !Resource { var p=Pair(flag)!; Resource(3) }
'''),'1\n',suite=P)
run('proposal.result.dynamic-self-move','result-location','P0.RESULT A02',main('var x=Resource(1); var y=Resource(2); var p=selectSlot(true,mut x,mut y); *p=move x; out((*p).id+100);',TRACED+'func selectSlot(flag:bool,a:mut Resource,b:mut Resource) *Resource { if flag {raw a}else{raw b} }'),'101\n2\n1\n',suite=P)
reject('proposal.result.dynamic-maybe-moved','result-location','P0.RESULT A02',RESOURCE+'''func f(flag:bool) void {
    var x=Resource(1); var y=Resource(2); var p=if flag {raw x}else{raw y};
    *p=move x;
    var n=x.id; // BAD
}''','x=Resource(3);','move|uninitial|state|alive',suite=P)

run('proposal.replace.copy-once','replace-take','P0.REPLACE',main('var x=Counted(1); var y=Counted(2); var old=core.Exchange<Counted>.replace(mut x,y); out(old.id+200); out(x.id+200);',COUNTED),'102\n201\n202\n1\n2\n2\n',imports=('core',),suite=P)
run('proposal.replace.self-copy-real-replacement','replace-take','P0.REPLACE',main('var x=Counted(1); var old=core.Exchange<Counted>.replace(mut x,x); out(old.id+200);',COUNTED),'101\n201\n1\n1\n',imports=('core',),suite=P)
run('proposal.replace.owned','replace-take','P0.REPLACE',main('var x=Resource(1); var y=Resource(2); var old=core.Exchange<Resource>.replace(mut x,move y); out(old.id+100); out(x.id+100);',TRACED),'101\n102\n1\n2\n',imports=('core',),suite=P)
reject('proposal.replace.self-move-forbidden','replace-take','P0.REPLACE C06',RESOURCE+'func f() void { var x=Resource(1); var y=core.Exchange<Resource>.replace(mut x,move x); } // BAD','func f() void { var x=Resource(1); var y=Resource(2); var old=core.Exchange<Resource>.replace(mut x,move y); }','move|uninitial|borrow|argument',imports=('core',),suite=P)
run('proposal.take.optional-owner','replace-take','P0.TAKE',main('var x:?Resource=some(Resource(1)); var old=opt.take(mut x); out(if x==null {1}else{0}); var y=(move old)? orelse {return;}; out(y.id+100); var empty=opt.take(mut x); out(if empty==null {1}else{0});',TRACED),'1\n101\n1\n1\n',imports=('opt',),suite=P)
run('proposal.take.copyable-no-copy-hook','replace-take','P0.TAKE',main('var x:?Counted=some(Counted(3)); var old=opt.take(mut x); out(if x==null {1}else{0}); out(inspect(in old)? orelse -1);',COUNTED+'func inspect(x:in ?Counted) ?i32 { ref r=x?; r.id+200 }'),'1\n203\n3\n',imports=('opt',),suite=P)

# Containers: the names in this section are candidate final APIs, not a silent
# breaking change to the released stdlib. Keep failure cases executable.
run('proposal.vec.read-write-get','containers','P1.CONTAINERS',main('var v=coll.Vec<i32>(); v.push#(1)!; v.push#(2)!; var p=v.getPtr#(0)? orelse {panic("missing");}; *p=9; out(*v.getPtr(0)? orelse -1); out(v.get(1)? orelse -1); out(if v.get(2)==null {1}else{0}); out(*v.atPtr(0));',result='!void'),'9\n2\n1\n9\n',imports=('coll',),suite=P)
reject('proposal.vec.get-readonly','containers','P1.CONTAINERS','func f(v: in coll.Vec<i32>) void { var p=v.getPtr(0)? orelse {return;}; *p=7; } // BAD','func f(v: in coll.Vec<i32>) void { var p=v.getPtr(0)? orelse {return;}; var n=*p; }','readonly|read.only|const|permission|write',imports=('coll',),suite=P)
reject('proposal.vec.noncopy-getCopy','containers','P1.CONTAINERS',RESOURCE+'func f(v: in coll.Vec<Resource>) void { var n=v.get(0); } // BAD','func f(v: in coll.Vec<Resource>) void { var n=v.getPtr(0); }','copy|constraint|member|method|not found',imports=('coll',),suite=P)
add('proposal.vec.at-missing-trap','containers','P1.CONTAINERS','trap',unit(main('var v=coll.Vec<i32>(); var n=*v.atPtr(0);'),('coll',)),P,stdout='')
run('proposal.vec.iteration-modes','containers','P1.CONTAINERS',main('var v=coll.Vec<i32>(); v.push#(1)!; v.push#(2)!; for p in v.iter#() { *p+=1; } for p in v.iter() { out(*p); } for x in v.iterCopy() { out(x+10); } var iter=v.iter(); out(*iter.next#()? orelse -1); out(*iter.next#()? orelse -1); out(if iter.next#()==null && iter.next#()==null {1}else{0});',result='!void'),'2\n3\n12\n13\n2\n3\n1\n',imports=('coll',),suite=P)
run('proposal.vec.consume-early-exit','containers','P1.CONTAINERS M06',main('var v=coll.Vec<Resource>(); v.push#(Resource(1))!; v.push#(Resource(2))!; for item in (move v).intoIter() { out(item.id+100); break; }',TRACED,result='!void'),'101\n1\n2\n',imports=('coll',),suite=P)
run('proposal.vec.reserve-then-push-address-stable','containers','P1.CONTAINERS',main('var v=coll.Vec<i32>.withCapacity(8)!; v.push#(1)!; var p=v.atPtr#(0); v.push#(2)!; *p=9; out(*v.atPtr(0));',result='!void'),'9\n',imports=('coll',),suite=P)
run('proposal.vec.swap-buffer-iterator','containers','P1.CONTAINERS SW08',main('var a=coll.Vec<i32>(); var b=coll.Vec<i32>(); a.push#(1)!; b.push#(2)!; var i=a.iter(); core.swap(mut a,mut b); out(i.next#()? orelse -1); out(*a.atPtr(0)); out(*b.atPtr(0));',result='!void'),'1\n2\n1\n',imports=('coll','core'),suite=P)
add('proposal.vec.append-self-trap','containers','P1.CONTAINERS','trap',unit(main('var a=coll.Vec<i32>(); a.push#(1)!; a.append#(mut a)!;',result='!void'),('coll',)),P,stdout='')
run('proposal.vec.preserving-allocation-failure','containers','P1.CONTAINERS',main('''
var bytes=[0]u8{}; var alloc=mem.FixedBufferAllocator(bytes[:]);
var handle=unsafe { mem.AllocatorRef.fromRaw(raw alloc) };
var v=coll.Vec<Resource>.withAllocator(handle);
var x=Resource(5);
var result=v.pushPreserving#(move x);
switch move result {
    coll.PushResult<Resource>.Failed(reason,item) => { out(if reason==mem.AllocationError.OutOfMemory {1}else{0}); out(item.id+100); },
    _ => {panic("not preserving failure");},
};
out(if v.isEmpty() {1}else{0});
''',TRACED),'1\n105\n5\n1\n',imports=('coll','mem'),suite=P)
run('proposal.vec.ordinary-move-failure-cleans-input','containers','P1.CONTAINERS',main('''
var bytes=[0]u8{}; var alloc=mem.FixedBufferAllocator(bytes[:]);
var handle=unsafe { mem.AllocatorRef.fromRaw(raw alloc) };
var v=coll.Vec<Resource>.withAllocator(handle); var x=Resource(5);
v.push#(move x)! catch (reason) { out(if reason==mem.AllocationError.OutOfMemory {1}else{0}); };
out(if v.isEmpty() {1}else{0});
''',TRACED),'5\n1\n1\n',imports=('coll','mem'),suite=P)
run('proposal.map.default-key-protocol','containers','P1.CONTAINERS P1.HASH',main('var m=coll.HashMap<i32,i32>(); var first=m.insert#(1,10)!; out(if first==null {1}else{0}); var old=m.insert#(1,20)!; out(old? orelse -1); var p=m.getPtr#(1)? orelse {panic("absent");}; *p=30; out(*m.getPtr(1)? orelse -1); out(m.remove#(1)? orelse -1); out(if m.get(1)==null {1}else{0});',result='!void'),'1\n10\n30\n30\n1\n',imports=('coll',),suite=P)
reject('proposal.map.iterator-key-readonly','containers','P1.CONTAINERS P1.HASH','func f(m: mut coll.HashMap<i32,i32>) void { for pair in m.iter#() { *pair.0=8; } } // BAD','func f(m: mut coll.HashMap<i32,i32>) void { for pair in m.iter#() { *pair.1=8; } }','read.only|const|writ|permission',imports=('coll',),suite=P)
run('proposal.map.mutable-values','containers','P1.CONTAINERS',main('var m=coll.HashMap<i32,i32>(); var old=m.insert#(1,4)!; for pair in m.iter#() { *pair.1=8; } out(*m.getPtr(1)? orelse -1);',result='!void'),'8\n',imports=('coll',),suite=P)
run('proposal.btree.sorted-keys','containers','P1.CONTAINERS P1.COMPARE',main('var m=coll.BTreeMap<i32,i32>(); var a=m.insert#(3,30)!; var b=m.insert#(1,10)!; var c=m.insert#(2,20)!; for pair in m.iter() { out(*pair.0); out(*pair.1); }',result='!void'),'1\n10\n2\n20\n3\n30\n',imports=('coll',),suite=P)
# Pointer-returning access is part of the target spec, but the detailed per-
# container invalidation policies and method names still require API sign-off.
add('proposal.container.unknown-argument-invalidation','containers','P1.CONTAINERS C08','check',unit('func use(a:mut i32,b:i32) void { a=b; }\nfunc caller(v:mut coll.Vec<i32>, effect:func(mut coll.Vec<i32>) i32) void { var p=v.getPtr#(0)? orelse {return;}; use(mut *p,effect(mut v)); }',('coll',)),P)

# Comparison/hash/format proposals, including non-Copyable arguments.
run('proposal.cmp.partial-vs-total','protocols','P1.COMPARE',main('var zero=0.0; var nan=zero/zero; out(if cmp.partialCmp(nan,1.0)==null {1}else{0}); out(if cmp.totalCmp(nan,nan)==cmp.Ordering.Equal {1}else{0}); out(if cmp.partialCmp(1,2)==some(cmp.Ordering.Less) {1}else{0});'),'1\n1\n1\n',imports=('cmp',),suite=P)
KEY='''class Key {
    #copy: disabled
    #implements: cmp.Equal<Key>
    #implements: cmp.Compare<Key>
    pub var id:i32;
    pub init(x:i32):id(x) {}
    pub method equals(other:in Key) bool { id==other.id }
    pub method compare(other:in Key) ?cmp.Ordering { cmp.partialCmp(id,other.id) }
}'''
run('proposal.cmp.borrow-noncopy','protocols','P1.COMPARE',main('var a=Key(1); var b=Key(2); out(if a.equals(in b) {1}else{0}); out(if a.compare(in b)==some(cmp.Ordering.Less) {1}else{0}); out(a.id); out(b.id);',KEY),'0\n1\n1\n2\n',imports=('cmp',),suite=P)
run('proposal.hash.equal-keys','protocols','P1.HASH',main('var a=123; var b=123; out(if hash.hashKey(in a,17)==hash.hashKey(in b,17) {1}else{0});'),'1\n',imports=('hash',),suite=P)
# Do not require a particular random seed or numeric hash value; only the
# relation between equality and hash, and stable lookup with custom policy.
run('proposal.hash.custom-equality-paired','protocols','P1.HASH',main('var m=coll.HashMap<i32,i32>.withHasher(hashModulo,equalModulo); var a=m.insert#(12,7)!; out(*m.getPtr(22)? orelse -1);', '''func hashModulo(x:in i32,seed:u32) usize { usize(x%10)! catch 0 }
func equalModulo(a:in i32,b:in i32) bool { a%10==b%10 }''',result='!void'),'7\n',imports=('coll',),suite=P)
DISPLAY='''class Printable {
    #copy: disabled
    #implements: fmt.Display
    #implements: fmt.Debug
    pub init() {}
    pub method format(out:mut fmt.Formatter) !void { out.write#("display")!; }
    pub method debug(out:mut fmt.Formatter) !void { out.write#("debug")!; }
}'''
run('proposal.fmt.custom-stream-display-debug','protocols','P1.FORMAT',main('var p=Printable(); var a=fmt.formatValue(in p)!; var b=fmt.debugValue(in p)!; io.println(a)!; io.println(b)!;',DISPLAY,result='!void'),'display\ndebug\n',imports=('fmt','io'),trace=False,suite=P)
reject('proposal.fmt.display-cannot-copy-borrow','protocols','P1.FORMAT',DISPLAY.replace('pub method format(out:mut fmt.Formatter) !void { out.write#("display")!; }','pub method format(out:mut fmt.Formatter) !void { var x=move self; } // BAD'),'    pub method format(out:mut fmt.Formatter) !void { out.write#("display")!; }','move|owner|self|borrow|read.only',imports=('fmt',),suite=P)

# Rich errors are deliberately distinct from ErrorId-based !T. Concrete
# candidate spellings for the extra report operations are listed in README.
run('proposal.errors.original-code-and-context','errors','P1.ERRORS',main('var r=errors.Report.fromError(TestError.Bad); r.addContext#("outer")!; out(if r.matches(TestError.Bad) {1}else{0}); out(if r.rootError()==some(TestError.Bad) {1}else{0}); out(if r.frameCount()==1 {1}else{0});',ERROR,result='!void'),'1\n1\n1\n',imports=('errors',),suite=P)
run('proposal.errors.outcome-is-explicit','errors','P1.ERRORS',main('var result=compute(false); switch move result { errors.Outcome<i32,errors.Report>.Success(n)=>out(n), errors.Outcome<i32,errors.Report>.Failure(r)=>out(if r.matches(TestError.Bad) {1}else{0}) };',ERROR+'''func compute(flag:bool) errors.Outcome<i32,errors.Report> {
    if flag { return errors.Outcome<i32,errors.Report>.Success(7); }
    errors.Outcome<i32,errors.Report>.Failure(errors.Report.fromError(TestError.Bad))
}'''),'1\n',imports=('errors',),suite=P)
reject('proposal.errors.outcome-no-implicit-bang','errors','P1.ERRORS','func f(x:in errors.Outcome<i32,errors.Report>) i32 { x! catch 0 } // BAD','func f(x:in errors.Outcome<i32,errors.Report>) i32 { switch x { errors.Outcome<i32,errors.Report>.Success(n)=>n, errors.Outcome<i32,errors.Report>.Failure(ref report)=>0 } }','result|error|unwrap|signal|operator|type',imports=('errors',),suite=P)
run('proposal.errors.format-identity','errors','P1.ERRORS',main('var r=errors.Report.fromError(TestError.Bad); r.addContext#("configuration")!; var text=r.formatString()!; io.println(text)!;',ERROR,result='!void'), '',imports=('errors','io'),trace=False,suite=P,stdout_patterns=[r'TestError\.Bad',r'configuration'])
run('proposal.errors.best-effort-under-oom','errors','P1.ERRORS',main('''
var bytes=[0]u8{}; var alloc=mem.FixedBufferAllocator(bytes[:]);
var h=unsafe { mem.AllocatorRef.fromRaw(raw alloc) };
var r=errors.Report.fromErrorWithAllocator(TestError.Bad,h);
r.addContextBestEffort#("more information");
out(if r.matches(TestError.Bad) {1}else{0}); out(if r.contextTruncated() {1}else{0});
''',ERROR),'1\n1\n',imports=('errors','mem'),suite=P)

# End-to-end program fixtures are intentionally small but have real algorithms
# and input/output or resource-event oracles. They are not just compile stubs.
DIJKSTRA='''
class Edge {
    pub var fromNode:usize; pub var toNode:usize; pub var weight:i32;
    pub init(a:usize,b:usize,w:i32):fromNode(a),toNode(b),weight(w) {}
}
class QueueEntry {
    pub var node:usize; pub var distance:i32;
    pub init(n:usize,d:i32):node(n),distance(d) {}
}
error RouteError { Negative, Overflow, InvalidNode }
type Distance = !?i32;
func less(a:in QueueEntry,b:in QueueEntry) bool { a.distance<b.distance }
func route<F:func(edge:in Edge) i32>(edges:in coll.Vec<Edge>,start:usize,dest:usize,weight:in F) Distance {
    if start>=4 || dest>=4 {return RouteError.InvalidNode;}
    for e in edges.iter() {
        if (*e).fromNode>=4 || (*e).toNode>=4 {return RouteError.InvalidNode;}
        if weight(in *e)<0 {return RouteError.Negative;}
    }
    var dist=[4]?i32{null,null,null,null}; dist[start]=some(0);
    var heap=coll.BinaryHeap<QueueEntry>.withMinComparator(less);
    heap.push#(QueueEntry(start,0))!;
    for {
        var item=heap.pop#()? orelse {break;};
        var d=dist[item.node]? orelse {continue;};
        if d!=item.distance {continue;}
        if item.node==dest {return some(d);}
        for ep in edges.iter() {
            ref e=*ep;
            if e.fromNode!=item.node {continue;}
            var w=weight(in e);
            if d>2147483647-w {return RouteError.Overflow;}
            var nd=d+w;
            var old=dist[e.toNode]? orelse 2147483647;
            if dist[e.toNode]==null || nd<old {
                dist[e.toNode]=some(nd);
                heap.push#(QueueEntry(e.toNode,nd))!;
            }
        }
    }
    null
}
'''
run('program.dijkstra','programs','P1.PROGRAM DIJKSTRA',main('''
var e=coll.Vec<Edge>(); e.push#(Edge(0,1,9))!; e.push#(Edge(0,1,3))!; e.push#(Edge(1,2,0))!;
out(route(in e,0,2,in edge=>edge.weight)!? orelse -1);
out(route(in e,0,3,in edge=>edge.weight)!? orelse -1);
e.push#(Edge(2,3,-1))!;
out(route(in e,0,3,in edge=>edge.weight)!? orelse -1 catch -2);
var big=coll.Vec<Edge>(); big.push#(Edge(0,1,2147483647))!; big.push#(Edge(1,2,1))!;
out(route(in big,0,2,in edge=>edge.weight)!? orelse -1 catch -3);
''',DIJKSTRA,result='!void'),'3\n-1\n-2\n-3\n',imports=('coll',),suite=P)
TEXT_PROGRAM=main('''
var input=fs.readText("input.txt",4096)!;
var bytes=input.asBytes(); var counts=coll.HashMap<u8,i32>(); var lines=0;
for b in bytes {
    if b==10 {lines++;}
    if let some(ref p)=counts.getPtr(b) { var n=**p+1; var old=counts.insert#(b,n)!; }
    else {var old=counts.insert#(b,1)!;}
}
out(i32(bytes.len())!); out(i32(text.scalarCount(input))!); out(lines);
out(*counts.getPtr(97)? orelse 0);
fs.writeFile("output.txt","done\\n".asBytes())!;
''',result='!void')
# Use the pointer value directly rather than a reference type.
TEXT_PROGRAM=TEXT_PROGRAM.replace('if let some(ref p)=counts.getPtr(b) { var n=**p+1;', 'if let some(p)=counts.getPtr(b) { var n=*p+1;')
for name,content,expected in [('utf8','a水a\né\n','9\n6\n2\n2\n'),('empty','','0\n0\n0\n0\n'),('combining','a\u0301\n','4\n3\n1\n1\n')]:
    run('program.text-'+name,'programs','P1.PROGRAM TEXT',TEXT_PROGRAM,expected,imports=('fs','text','coll'),suite=P,files={'input.txt':content},checks={'output.txt':'done\n'})
run('program.text-invalid-utf8','programs','P1.PROGRAM TEXT',main('var input=fs.readText("input.txt",4096)! catch {out(1); return;}; out(0);'),'1\n',imports=('fs',),suite=P,files={'input.txt':{'hex':'ff'}})
# JSON business validation with an explicit rich result. The library uses
# ErrorId for syntax failures; business validation adds an owned context.
CONFIG='''
error ConfigError { BadType, MissingPort, Range }
func parseConfig(source:str) errors.Outcome<i32,errors.Report> {
    var value=json.parse(source)! catch (reason) {
        return errors.Outcome<i32,errors.Report>.Failure(errors.Report.fromError(reason));
    };
    var object=json.asObject(raw value)? orelse {
        return errors.Outcome<i32,errors.Report>.Failure(errors.Report.fromError(ConfigError.BadType));
    };
    var field=(*object).get("port")? orelse {
        return errors.Outcome<i32,errors.Report>.Failure(errors.Report.fromError(ConfigError.MissingPort));
    };
    var number=json.asNumber(field)? orelse {
        return errors.Outcome<i32,errors.Report>.Failure(errors.Report.fromError(ConfigError.BadType));
    };
    var n=(*number).asI64()! catch {
        return errors.Outcome<i32,errors.Report>.Failure(errors.Report.fromError(ConfigError.BadType));
    };
    if n<1 || n>65535 {return errors.Outcome<i32,errors.Report>.Failure(errors.Report.fromError(ConfigError.Range));}
    errors.Outcome<i32,errors.Report>.Success(i32(n)! catch {panic("range invariant");})
}
'''
run('program.json-config','programs','P1.PROGRAM CONFIG',main('''
var input=fs.readText("config.json",4096)!;
var r=parseConfig(input);
switch move r {
    errors.Outcome<i32,errors.Report>.Success(port)=> {out(port); fs.writeFile("validated.txt","valid\\n".asBytes())!;},
    errors.Outcome<i32,errors.Report>.Failure(report)=> {out(if report.matches(ConfigError.MissingPort) {1}else{0});},
};
''',CONFIG,result='!void'),'8080\n',imports=('json','fs','errors'),suite=P,files={'config.json':'{"port":8080}'},checks={'validated.txt':'valid\n'})
run('program.json-missing-field','programs','P1.PROGRAM CONFIG',main('var r=parseConfig("{}"); switch move r { errors.Outcome<i32,errors.Report>.Success(n)=>out(n),errors.Outcome<i32,errors.Report>.Failure(e)=>out(if e.matches(ConfigError.MissingPort) {1}else{0}) };',CONFIG),'1\n',imports=('json','errors'),suite=P)

# A small custom dynamic array built only from public allocation and raw-slot
# APIs. Deliberately inject a failure before relocation starts.
ALLOC='''
class FailingAllocator {
    #copy: disabled
    #implements: mem.Allocator
    var backing:mem.GlobalAllocator;
    pub var calls:usize; pub var frees:usize; pub var failAt:usize;
    pub init(n:usize):backing(mem.GlobalAllocator()),calls(0),frees(0),failAt(n) {}
    pub method# alloc(layout:mem.Layout) core.ResultOptional<*u8> {
        calls++;
        if calls==failAt {return mem.AllocationError.OutOfMemory;}
        backing.alloc#(layout)
    }
    pub unsafe method# free(p:*u8,layout:mem.Layout) void {
        unsafe { backing.free#(p,layout); }
        frees++;
    }
}
class MiniVec {
    #copy: disabled
    var data:?*Resource; pub var len:usize; var cap:usize; var alloc:mem.AllocatorRef;
    pub init(a:mem.AllocatorRef):data(null),len(0),cap(0),alloc(a) {}
    pub method# reserve(n:usize) !void {
        if n<=cap {return;}
        var layout=mem.Layout.array<Resource>(n)!;
        var bytes=alloc.alloc(layout)!? orelse {return mem.AllocationError.OutOfMemory;};
        var next=unsafe {ptrCast<*Resource>(bytes)};
        if let some(p)=data {
            unsafe {
                for i in usize(0)..len { mem.writeOwned(next.offset(i),mem.take(p.offset(i))); }
                alloc.free(ptrCast<*u8>(p),mem.Layout.array<Resource>(cap)! catch {panic("layout");});
            }
        }
        data=some(next); cap=n;
    }
    pub method# push(x:move Resource) !void {
        if len==cap {reserve#(cap+1)!;}
        var p=data? orelse {panic("storage");};
        unsafe {mem.writeOwned(p.offset(len),move x);}
        len++;
    }
    pub method get(i:usize) ?*const Resource {
        if i>=len {return null;}
        var p=data?;
        some(unsafe {p.offset(i)})
    }
    deinit() {
        if let some(p)=data {
            unsafe {
                for len>0 {len--;mem.dropInPlace(p.offset(len));}
                alloc.free(ptrCast<*u8>(p),mem.Layout.array<Resource>(cap)! catch {panic("layout");});
            }
        }
    }
}
'''
run('program.custom-dynamic-array-failure','programs','P1.PROGRAM ALLOC',main('''
var a=FailingAllocator(2); var h=unsafe {mem.AllocatorRef.fromRaw(raw a)};
{
    var v=MiniVec(h); v.reserve#(1)!; v.push#(Resource(7))!;
    v.reserve#(3)! catch {out(99);};
    var p=v.getPtr(0)? orelse {panic("lost value");}; out((*p).id+100);
    a.failAt=0; v.reserve#(3)!; v.push#(Resource(8))!;
    out(i32(v.len)!);
}
out(i32(a.frees)!);
''',TRACED+ALLOC,result='!void'),'99\n107\n2\n8\n7\n2\n',imports=('mem','core'),suite=P)

# Existing Sender uses interior mutability and a read-only receiver. Preserve
# that contract; the mutable Receiver, Task and TaskGroup use # calls.
run('program.channel-producer-consumer','programs','P1.PROGRAM CHANNEL',main('''
tx,rx := channel.Channel<i32>.bounded(2)!;
var group=task.TaskGroup.withWorkers(2)!;
var produce=[move tx]() !void => { for n in 0..5 {tx.send(n)!;} };
var consume=[move rx]() !void => { for {var n=rx.recv#()!? orelse {break;};out(n*n);} };
var p=group.spawnOwned#<void>(move produce)!;
var c=group.spawnOwned#<void>(move consume)!;
p.join#()!; c.join#()!;
''',result='!void'),'0\n1\n4\n9\n16\n',imports=('channel','task'),suite=P,timeout=90)
run('program.channel-full-preserves-owner','programs','P1.PROGRAM CHANNEL',main('''
tx,rx := channel.Channel<^i32>.bounded(1)!;
var a=new i32(1)!; tx.send(move a)!;
var b=new i32(2)!; var result=tx.trySend(move b);
switch move result { channel.TrySendResult<^i32>.Full(item)=>out(*item), _=>{panic("expected full");} };
var value=rx.recv#()!? orelse {panic("expected value");}; out(*value);
''',result='!void'),'2\n1\n',imports=('channel',),suite=P)
add('program.cabi-layout-callback','programs','P1.PROGRAM ABI','cabi',unit('''
class Point { #repr: C; pub var x:i32; pub var y:i32; pub init(a:i32,b:i32):x(a),y(b) {} }
export "C" func vqr_apply(point:Point,callback:extern "C" func(i32) i32) i32 {callback(point.x+point.y)}
'''),P,c_source='''#include <stdint.h>
typedef struct { int32_t x,y; } Point;
extern int32_t vqr_apply(Point, int32_t(*)(int32_t));
static int32_t twice(int32_t x){return 2*x;}
int main(void){Point p={3,4}; return vqr_apply(p,twice)==14?0:1;}
''')


run('proposal.errors.strict-add-preserves-original','errors','P1.ERRORS',main('var b=[0]u8{}; var a=mem.FixedBufferAllocator(b[:]); var h=unsafe {mem.AllocatorRef.fromRaw(raw a)}; var r=errors.Report.fromErrorWithAllocator(TestError.Bad,h); r.addContext#("x")! catch {out(1);}; out(if r.matches(TestError.Bad) {1}else{0}); out(if r.frameCount()==0 {1}else{0});',ERROR),'1\n1\n1\n',imports=('errors','mem'),suite=P)
run('proposal.container.clear-drop-once','containers','P1.CONTAINERS',main('var v=coll.Vec<Resource>(); v.push#(Resource(1))!; v.push#(Resource(2))!; var item=v.remove#(0)? orelse {panic("remove");}; out(item.id+100); v.clear#(); out(if v.isEmpty() {1}else{0});',TRACED,result='!void'),'101\n2\n1\n1\n',imports=('coll',),suite=P)
run('proposal.channel.closed-preserves-owner','programs','P1.PROGRAM CHANNEL',main('tx,rx := channel.Channel<^i32>.bounded(1)!; rx.close#(); var b=new i32(3)!; var r=tx.trySend(move b); switch move r {channel.TrySendResult<^i32>.Closed(item)=>out(*item), _=>{panic("closed");}};',result='!void'),'3\n',imports=('channel',),suite=P)
