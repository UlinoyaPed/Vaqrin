"""Failure-point and state-machine coverage for proposed library contracts.

Candidate APIs remain in the proposal suite. Failure injection uses the public
allocator interface, so these cases do not depend on compiler private hooks.
"""
import random
from case_common import add, run, reject, main, unit, RESOURCE, TRACED, COUNTED, ERROR
from proposals import PINNED, ALLOC, DIJKSTRA
from model_cases import lines

P='proposal'

# Direct-result and partial-initialization paths, including first, middle,
# last failure and success. The complete object's destructor must never run
# when the constructor failed before its last field was initialized.
PARTIAL=TRACED+ERROR+'''
func field(id:i32,failAt:i32) !Resource {
    if id==failAt {return TestError.Bad;}
    Resource(id)
}
class Three {
    var a:Resource; var b:Resource; var c:Resource;
    pub init(failAt:i32) !void : a(field(1,failAt)!),b(field(2,failAt)!),c(field(3,failAt)!) {}
    deinit() {out(99);}
}
func test(failAt:i32) void {
    var x=Three(failAt)! catch (reason) {out(if reason==TestError.Bad {80}else{81}); return;};
    out(90);
}
'''
for failure in range(4):
    trace=[90,99,3,2,1] if failure==0 else list(range(failure-1,0,-1))+[80]
    run(f'failure.result-constructor-field-{failure}','result-location','P0.RESULT FAIL.CONSTRUCT',
        main(f'test({failure});',PARTIAL),lines(trace),suite=P)
# Fresh pinned values can be produced by a conditional and both channels.
run('failure.result-pinned-switch','result-location','P0.RESULT',main('var a=make(1);var b=make(2);out(a.n+100);out(b.n+100);',PINNED+'func make(n:i32) Pinned {switch n {1=>Pinned(1),_=>Pinned(2)}}'),'101\n102\n2\n1\n',suite=P)
run('failure.result-pinned-orelse','result-location','P0.RESULT',main('var a=make(true)? orelse Pinned(3);var b=make(false)? orelse Pinned(4);out(a.n+100);out(b.n+100);',PINNED+'func make(flag:bool) ?Pinned {if flag {return some(Pinned(1));} null}'),'101\n104\n4\n1\n',suite=P)
run('failure.result-pinned-catch','result-location','P0.RESULT',main('var a=make(true)! catch Pinned(3);var b=make(false)! catch Pinned(4);out(a.n+100);out(b.n+100);',PINNED+ERROR+'func make(flag:bool) !Pinned {if flag {return Pinned(1);}return TestError.Bad;}'),'101\n104\n4\n1\n',suite=P)
# Address-sensitive Copyable/non-Movable types: copy to final destination,
# not an intermediate object. Explicit copy is only called once.
COPY_PINNED=PINNED.replace('#copy: disabled','#copy: enable').replace('deinit() { out(n); }','pub copy() Self {out(100+n);Self(n)}\n    deinit() { out(n); }')
run('failure.result-copyable-pinned','result-location','P0.RESULT',main('var a=Pinned(1);var b=a;out(b.n+200);',COPY_PINNED),'101\n201\n1\n1\n',suite=P)
run('failure.result-indirect-pinned','result-location','P0.RESULT',main('var f:func() Pinned=make;var a=f();out(a.n+100);',PINNED+'func make() Pinned {Pinned(1)}'),'101\n1\n',suite=P)
# RHS sees the old object's value, and a failing RHS leaves the original
# alive. Contrast an already-transferred owner with an untouched one.
run('failure.assignment-error-old-owner-preserved','result-location','P0.RESULT A04',main('var a=Resource(7);ref r=a; a=read(in a)! catch (reason) {out(if reason==TestError.Bad {1}else{0});return;};',TRACED+ERROR+'func read(a:in Resource) !Resource {out(a.id+100);return TestError.Bad;}'),'107\n1\n7\n',suite=P)
run('failure.assignment-error-handler-observes-old','result-location','P0.RESULT A04',main('var a=Resource(7);ref r=a; a=read(in a)! catch {out(r.id+100);Resource(8)};out(r.id+200);',TRACED+ERROR+'func read(a:in Resource) !Resource {return TestError.Bad;}'),'107\n7\n208\n8\n',suite=P)
run('failure.replace-fresh-value-no-copy','replace-take','P0.REPLACE',main('var a=Counted(1);var old=core.Exchange<Counted>.replace(mut a,Counted(2));out(old.id+200);out(a.id+200);',COUNTED),'201\n202\n1\n2\n',imports=('core',),suite=P)
run('failure.replace-failed-argument','replace-take','P0.REPLACE A04',main('var a=Resource(1);var old=core.Exchange<Resource>.replace(mut a,make()!) catch {out(a.id+100);return;};',TRACED+ERROR+'func make() !Resource {return TestError.Bad;}'),'101\n1\n',imports=('core',),suite=P)
run('failure.take-nested-null-is-value','replace-take','P0.TAKE E06',main('var v:Nested=some(null);var a=opt.take(mut v);out(if v==null {1}else{0});out(if a==null {0}else{1});out(a?? orelse 9);','type Nested=??i32;'),'1\n1\n9\n',imports=('opt',),suite=P)
reject('failure.take-invalidates-payload','replace-take','P0.TAKE S07','''func f() ?i32 {
var x:?i32=some(1);var p=raw (x?);var y=opt.take(mut x);
return *p; // BAD
}''','return y?;','invalid|payload|lifetime|dangl|ended',imports=('opt',),suite=P)

# Sequence-container differential oracle. Test every slot and size after
# every operation, including repeated removal from empty vectors, out-of-
# range queries, and index shifting. Keep all indexes bounded.
for seed in range(3):
    rng=random.Random(601+seed); state=[]; body=['var v=coll.Vec<i32>();']; expected=[]
    for step in range(36):
        op=rng.choice(('push','pop','insert','remove','replace','clear'))
        value=rng.randrange(1,100)
        index=rng.randrange(len(state)+1)
        if op=='push': body.append(f'v.push#({value})!;');state.append(value)
        elif op=='pop': body.append('out(v.pop#()? orelse -1);');expected.append(state.pop() if state else -1)
        elif op=='insert': body.append(f'v.insert#({index},{value})!;');state.insert(index,value)
        elif op=='remove': body.append(f'out(v.remove#({index})? orelse -1);');expected.append(state.pop(index) if index<len(state) else -1)
        elif op=='replace':
            body.append(f'out(v.replace#({index},{value})? orelse -1);')
            expected.append(state[index] if index<len(state) else -1)
            if index<len(state):state[index]=value
        else: body.append('v.clear#();');state.clear()
        body.append('out(i32(v.len())!);');expected.append(len(state))
        for i,n in enumerate(state):body.append(f'out(*v.getPtr({i})? orelse -1);');expected.append(n)
        body.append(f'out(if v.getPtr({len(state)})==null {{1}}else{{0}});');expected.append(1)
    run(f'failure.model-vec-{seed}','containers','P1.CONTAINERS MODEL.CONTAINERS',main('\n'.join(body),result='!void'),lines(expected),imports=('coll',),suite=P,timeout=90)

# All keys collide intentionally. Oracle is a host dictionary, independent
# of the hash table's probing, tombstone and rehash algorithm. A separate
# BTree run verifies sorted iteration through splits and merges.
for seed in range(2):
    rng=random.Random(701+seed); state={}; body=['var m=coll.HashMap<i32,i32>.withHasher(hashAll,eq);']; expected=[]
    for step in range(44):
        key=rng.randrange(11); value=rng.randrange(1,100)
        op=rng.choice(('insert','insert','remove','get'))
        if op=='insert':
            body.append(f'out(m.insert#({key},{value})!? orelse -1);');expected.append(state.get(key,-1));state[key]=value
        elif op=='remove':
            body.append(f'out(m.remove#({key})? orelse -1);');expected.append(state.pop(key,-1))
        else:
            body.append(f'out(*m.getPtr({key})? orelse -1);');expected.append(state.get(key,-1))
        body.append('out(i32(m.len())!);');expected.append(len(state))
        for k in range(11):body.append(f'out(*m.getPtr({k})? orelse -1);');expected.append(state.get(k,-1))
    run(f'failure.model-collision-map-{seed}','containers','P1.CONTAINERS P1.HASH MODEL.CONTAINERS',main('\n'.join(body),'func hashAll(x:in i32,seed:u32) usize {0}\nfunc eq(a:in i32,b:in i32) bool {a==b}',result='!void'),lines(expected),imports=('coll',),suite=P,timeout=120)
body=['var m=coll.BTreeMap<i32,i32>();']; expected=[]
keys=list(range(24)); random.Random(2026).shuffle(keys)
for k in keys:body.append(f'var old{k}=m.insert#({k},{k+100})!;')
for k in range(0,24,2):body.append(f'out(m.remove#({k})? orelse -1);');expected.append(k+100)
body.append('for entry in m.iter() {out(*entry.0);out(*entry.1);}')
for k in range(1,24,2):expected.extend([k,k+100])
run('failure.model-btree-split-merge','containers','P1.CONTAINERS P1.COMPARE MODEL.CONTAINERS',main('\n'.join(body),result='!void'),lines(expected),imports=('coll',),suite=P,timeout=120)

# Failure injection at each allocation in a sequence of guaranteed reserve
# calls; preserve every previous element/address on failure. The allocator
# counts successful allocation attempts and corresponding frees. The
# assertion does not hard-code a growth factor.
ALLOCATOR=ALLOC.split('class MiniVec')[0]
for failAt in (1,2,3,4):
    run(f'failure.vec-reserve-point-{failAt}','containers','P1.CONTAINERS FAIL.ALLOCATION',main(f'''
var a=FailingAllocator({failAt});var h=unsafe {{mem.AllocatorRef.fromRaw(raw a)}};
{{
    var v=coll.Vec<Resource>.withAllocator(h);
    for n in 1..=4 {{
        var before=v.capacity();var old=v.getPtr(0);
        var target=before+1;
        v.reserve#(target)! catch (reason) {{
            out(if reason==mem.AllocationError.OutOfMemory {{1}}else{{0}});
            out(if v.capacity()==before {{1}}else{{0}});
            out(if v.getPtr(0)==old {{1}}else{{0}});
            if let some(p)=old {{out((*p).id+100);}}
            continue;
        }};
        v.push#(Resource(n))!;
        out(i32(v.len())!+10);
    }}
    out(i32(v.len())!+20);
}}
out(if a.calls==a.frees+1 {{1}}else{{0}});
''',TRACED+ALLOCATOR,result='!void'),lines(
        [q for n in range(1,5) for q in (([1,1,1]+([101] if failAt!=1 else [])) if n==failAt else [10+n-int(n>failAt)])]
        +[23]+[n for n in range(4,0,-1) if n!=failAt]+[1]),imports=('coll','mem','core'),suite=P)

# Forced allocator refusal must return *both* owners of a failed insertion.
# Use a custom borrowed comparator/hash; neither callback copies a key.
run('failure.map-preserving-both-owners','containers','P1.CONTAINERS P1.HASH FAIL.ALLOCATION',main('''
var a=FailingAllocator(1);var h=unsafe {mem.AllocatorRef.fromRaw(raw a)};
var m=coll.HashMap<Resource,Resource>.withAllocator(hashAll,eq,h);
var k=Resource(1);var v=Resource(2);
var r=m.insertPreserving#(move k,move v);
switch move r {
    coll.InsertResult<Resource,Resource>.Failed(reason,key,value)=>{
        out(if reason==mem.AllocationError.OutOfMemory {1}else{0});
        out(key.id+100);out(value.id+100);
    },
    _=>{panic("not preserving failure");},
};
out(if m.len()==0 {1}else{0});
''',TRACED+ALLOCATOR+'func hashAll(x:in Resource,seed:u32) usize {0}\nfunc eq(a:in Resource,b:in Resource) bool {a.id==b.id}',result='!void'),'1\n101\n102\n2\n1\n1\n',imports=('coll','mem','core'),suite=P)

run('failure.vec-zero-sized-ownership','containers','P1.CONTAINERS FAIL.LAYOUT',main('var v=coll.Vec<Empty>();v.push#(Empty())!;v.push#(Empty())!;v.reserve#(16)!;out(i32(v.len())!);{var x=v.pop#()? orelse {panic("missing");};out(100);} v.clear#();out(i32(v.len())!);','class Empty {#copy: disabled;pub init() {} deinit() {out(9);}}',result='!void'),'2\n100\n9\n9\n0\n',imports=('coll',),suite=P)

# More real application branches: Dijkstra input checking and graph cycles;
# malformed JSON and business validation remain separate test oracles.
run('failure.program-route-cycle-and-start','programs','P1.PROGRAM DIJKSTRA',main('var e=coll.Vec<Edge>(); e.push#(Edge(0,1,0))!;e.push#(Edge(1,0,0))!;e.push#(Edge(1,2,4))!;out(route(in e,0,0,in edge=>edge.weight)!? orelse -1);out(route(in e,0,2,in edge=>edge.weight)!? orelse -1);out(route(in e,4,0,in edge=>edge.weight)!? orelse -1 catch -2);e.push#(Edge(0,4,1))!;out(route(in e,0,2,in edge=>edge.weight)!? orelse -1 catch -3);',DIJKSTRA,result='!void'),'0\n4\n-2\n-3\n',imports=('coll',),suite=P)

# Failure inside a user-defined formatter must be observed through the
# explicit Result channel. No promise about partial bytes is needed for the
# owned-string convenience function, which must not return a partial success.
run('failure.format-user-error-propagates','protocols','P1.FORMAT FAIL.FORMAT',main('var p=Printable();var s=fmt.formatValue(in p)! catch (reason) {out(if reason==TestError.Bad {1}else{0});return;};out(99);',ERROR+'''
class Printable {
    #copy: disabled
    #implements: fmt.Display
    pub init() {}
    pub method format(out:mut fmt.Formatter) !void {
        out.write#("partial")!;
        return TestError.Bad;
    }
}
'''),'1\n',imports=('fmt',),suite=P)
# A successful context followed by an allocation failure must not erase the
# already established frame. Derive the refusal point from the actual calls
# after the first context, instead of hard-coding the allocator's growth.
run('failure.report-existing-context-survives','errors','P1.ERRORS FAIL.ALLOCATION',main('''
var a=FailingAllocator(0);var h=unsafe {mem.AllocatorRef.fromRaw(raw a)};
var r=errors.Report.fromErrorWithAllocator(TestError.Bad,h);
r.addContext#("first")!;
var old=r.frameCount();a.failAt=a.calls+1;
r.addContext#("second context requiring allocation")! catch (reason) {
    out(if r.matches(TestError.Bad) {1}else{0});
    out(if r.frameCount()==old {1}else{0});
    return;
};
// If adding the second frame is allocation-free, this is also legitimate.
out(if r.matches(TestError.Bad) {1}else{0});
out(if r.frameCount()==old+1 {1}else{0});
''',ERROR+ALLOCATOR,result='!void'),'1\n1\n',imports=('errors','mem','core'),suite=P)
run('failure.report-context-preserves-root','errors','P1.ERRORS',main('var r=errors.Report.fromError(TestError.Bad);r.addContext#("first")!;r.addContext#("second")!;out(if r.rootError()==some(TestError.Bad) {1}else{0});out(i32(r.frameCount())!);',ERROR,result='!void'),'1\n2\n',imports=('errors',),suite=P)
