"""Target grammar and language semantics; these cases are release gates."""
from case_common import add, run, reject, unit, main, RESOURCE, TRACED, COUNTED, ERROR

# New grammar and removal of historical forms. Removed forms can be rejected
# either by the parser or by a specific migration diagnostic, never by an
# unrelated failing import or unrecognized new syntax in the positive control.
for name,bad,good,reason in [
 ('reference-type','func f() ref i32 { panic("unused") }','func f() *const i32 { panic("unused") }','reference|ref|type|expected'),
 ('reference-parameter','func f(a: ref# i32) void {}','func f(a: mut i32) void {}','reference|ref|type|expected'),
 ('reference-field','class C { var a: ref i32; }','class C { var a: *const i32; pub init(a: *const i32): a(a) {} }','reference|ref|type|expected'),
 ('from-return','func f(a: in i32) *const i32 from a { raw a }','func f(a: in i32) *const i32 { raw a }','from|expected|return|syntax'),
 ('standalone-const','func f(a: const i32) void {}','func f(a: in i32) void {}','const|type|expected'),
 ('instance-func','class C { func f() void {} }','class C { method f() void {} }','method|instance|func|expected'),
 ('old-constructor','class C { func init() {} }','class C { init() {} }','init|constructor|method|expected'),
 ('old-deinit','class C { func deinit() void {} }','class C { deinit() {} }','deinit|destructor|method|expected'),
 ('old-mut-method','class C { mut func f() void {} }','class C { method# f() void {} }','method|mut|expected'),
 ('old-mut-reference','func f() void { var x = 1; ref mut r = x; }','func f() void { var x = 1; ref# r = x; }','ref|mut|expected'),


 ('old-binary-coalesce','func f(x: ?i32) i32 { x ?? 0 }','func f(x: ?i32) i32 { x? orelse 0 }',r'operator|expected|optional|unwrap|orelse|\?'),
 ('unknown-attribute','class C { #nonesuch: 7; init() {} }','class C { init() {} }','attribute|nonesuch|unknown'),
 ('loop-parentheses','func f() void { for (var i = 0; i < 3; i++) {} }','func f() void { for var i = 0; i < 3; i++ {} }','for|loop|expected|parenthes'),
 ('switch-else','func f(x: i32) i32 { switch x { 1 => 2, else => 3 } }','func f(x: i32) i32 { switch x { 1 => 2, _ => 3 } }','switch|pattern|else|expected'),
]:
    reject('syntax.'+name,'syntax','SYNTAX',bad+' // BAD',good,reason,phase='removed')

# ADR-010: target oracles for class aggregates, independent of lowering.
POINT = 'class Point { pub var x: i32; pub var y: i32 = 2; pub method sum() i32 { x+y } }'
run('aggregate.explicit','syntax','AGGREGATE',main(
    'var p=Point{y: 4,x: 3,}; out(p.sum());',POINT),'7\n')
run('aggregate.context-binding','syntax','AGGREGATE',main(
    'var p:Point={x: 3}; const q:Point={x: 4,y: 5}; out(p.sum()); out(q.sum());',POINT),'5\n9\n')
run('aggregate.context-assignment','positions','AGGREGATE',main(
    'var p=Point{x: 1}; p={x: 5,y: 6}; out(p.sum());',POINT),'11\n')
run('aggregate.context-return','syntax','AGGREGATE',main(
    'var a=origin(); var b=tail(); out(a.sum()); out(b.sum());',POINT+
    '\nfunc origin() Point { return {x: 4}; }\nfunc tail() Point { {x: 5} }'),'6\n7\n')
run('aggregate.context-argument','parameters','AGGREGATE',main(
    'out(total({x: 3})); out(total(in {x: 4}));',POINT+
    '\nfunc total(p: in Point) i32 { p.sum() }'),'5\n6\n')
run('aggregate.nested','syntax','AGGREGATE',main(
    'var line=Line{end:{x: 5},start:{x: 1,y: 3}}; out(line.start.sum()+line.end.sum());',POINT+
    '\nclass Line { pub var start: Point; pub var end: Point; }'),'11\n')
run('aggregate.generic-alias','generics','AGGREGATE',main(
    'var a=Cell<i32>{value: 3}; var b:IntCell={value: 4}; out(a.value+b.value);',
    'class Cell<T> { pub var value: T; }\ntype IntCell=Cell<i32>;'),'7\n')
run('aggregate.empty','syntax','AGGREGATE',main(
    'var a=Empty{}; var b:Empty={}; var c=Empty(); var d=Config{}; var e:Config={}; if true {} out(d.n+e.n);',
    'class Empty {}\nclass Config { pub var n:i32=4; }'),'8\n')
run('aggregate.declaration-order','ownership','AGGREGATE',main(
    'var p=Pair{b: trace(2),a: trace(1)}; out(p.a+p.b);',
    'func trace(n:i32) i32 { out(n); n }\nclass Pair { pub var a:i32; pub var b:i32; }'),'1\n2\n3\n')
run('aggregate.default-order','ownership','AGGREGATE',main(
    'var p=Pair{b: trace(2)}; out(p.a+p.b);',
    'func trace(n:i32) i32 { out(n); n }\nclass Pair { pub var a:i32=trace(1); pub var b:i32; }'),'1\n2\n3\n')
run('aggregate.owned-fields-cleanup','cleanup','AGGREGATE',main(
    'var p:Pair={a: Resource(1),b: Resource(2)}; out(p.a.id+100);',
    TRACED+'\nclass Pair { pub var a:Resource; pub var b:Resource; deinit() { out(9); } }'),'101\n9\n2\n1\n')
run('aggregate.pinned-final-position','ownership','AGGREGATE',main(
    'var p:Pinned={n: 7}; out(p.n);',
    'class Pinned { #copy: disabled; #move: disabled; pub var n:i32; }'),'7\n')
run('aggregate.partial-failure','cleanup','AGGREGATE',main(
    'build()! catch { out(9); };',
    TRACED+ERROR+'\nclass Pair { pub var a:Resource; pub var b:Resource; deinit() { out(99); } }\n'
    'func fail() !Resource { return TestError.Bad; }\n'
    'func build() !void { var p:Pair={a: Resource(1),b: fail()!}; return; }'),'1\n9\n')
for name,decl,bad,good,reason in [
    ('no-context',POINT,'var p={x: 1};','var p:Point={x: 1};','context|target|infer|type'),
    ('missing-field',POINT,'var p=Point{y: 2};','var p=Point{x: 1,y: 2};','missing|initializer|field'),
    ('unknown-field',POINT,'var p=Point{x: 1,z: 2};','var p=Point{x: 1,y: 2};','unknown|field'),
    ('duplicate-field',POINT,'var p=Point{x: 1,x: 2};','var p=Point{x: 1,y: 2};','twice|duplicate|field'),
    ('empty-required',POINT,'var p:Point={};','var p:Point={x: 1};','missing|initializer|field'),
    ('private-field','class Secret { var n:i32; pub static func make() Secret { Secret{n: 1} } }',
     'var p=Secret{n: 1};','var p=Secret.make();','private|access|visibility'),
    ('private-default','class Secret { var n:i32=1; pub static func make() Secret { Secret{} } }',
     'var p=Secret{};','var p=Secret.make();','private|access|visibility'),
    ('has-init','class C { pub var n:i32; pub init(n:i32): n(n) {} }',
     'var p:C={n: 1};','var p=C(1);','init|constructor|aggregate|field construction'),
    ('empty-has-init','class C { pub init() {} }',
     'var p=C{};','var p=C();','init|constructor|aggregate|field construction'),
    ('mut-temporary',POINT+'\nfunc edit(p:mut Point) void { p.x=3; }',
     'edit(mut {x: 1});','var p=Point{x: 1}; edit(mut p);','place|position|temporary|mut|writ'),
    ('wrapper-target',POINT,'var p:?Point={x: 1};','var p:?Point=some(Point{x: 1});','context|target|class|type|optional'),
    ('ambiguous-overload',POINT+'\nclass Other { pub var x:i32; }\nfunc use(p:in Point) void {}\nfunc use(p:in Other) void {}',
     'use({x: 1});','use(Point{x: 1});','ambiguous|overload|context|target'),
]:
    reject('aggregate.'+name,'syntax','AGGREGATE',
           decl+'\nfunc f() void {\n'+bad+' // BAD\n}',good,reason)

# ADR-010: initialize an existing empty place without relocating the value.
PINNED_AGGREGATE = """
class Pinned {
    #copy: disabled;
    #move: disabled;
    pub var n:i32;
    deinit() { out(n+100); }
}
class Outer { pub var field:Pinned; }
"""
run('aggregate.assign-empty-pinned','ownership','AGGREGATE',main(
    'var p:Outer; p={field:{n:7}}; out(p.field.n);',PINNED_AGGREGATE),'7\n107\n')
run('aggregate.assign-empty-after-branch','ownership','AGGREGATE',main(
    'build(true); build(false);',PINNED_AGGREGATE+
    'func build(flag:bool) void { var p:Pinned; if flag { out(1); } p=Pinned{n:7}; out(p.n); }'),
    '1\n7\n107\n7\n107\n')
run('aggregate.assign-once-loop-break','ownership','AGGREGATE',main(
    'var p:Pinned; for { p={n:7}; break; } out(p.n);',PINNED_AGGREGATE),'7\n107\n')
run('aggregate.assign-partial-failure','cleanup','AGGREGATE',main(
    'build()! catch { out(9); };',
    TRACED+ERROR+'class Pair { #move: disabled; pub var a:Resource; pub var b:Resource; deinit() { out(99); } }\n'
    'func fail() !Resource { return TestError.Bad; }\n'
    'func build() !void { var p:Pair; p={a: Resource(1),b: fail()!}; return; }'),'1\n9\n')
run('aggregate.assign-live-failure-keeps-target','cleanup','AGGREGATE',main(
    'var p=Pair{a:Resource(1),b:Resource(2)}; { p={a:Resource(3),b:fail()!}; } catch { out(9); }; out(p.a.id+10);',
    TRACED+ERROR+'class Pair { pub var a:Resource; pub var b:Resource; deinit() { out(99); } }\n'
    'func fail() !Resource { return TestError.Bad; }'),'3\n9\n11\n99\n2\n1\n')
run('aggregate.assign-target-once','ownership','AGGREGATE',main(
    'var p=Pair{field:Item{n:1}}; (*choose(raw p)).field={n:rhs()}; out(p.field.n);',
    'class Item { pub var n:i32; } class Pair { pub var field:Item; } '
    'func choose(p:*Pair) *Pair { out(2); p } func rhs() i32 { out(3); 4 }'),'2\n3\n4\n')
run('aggregate.assign-moved-slot-keeps-identity','positions','AGGREGATE',main(
    'var p=Pair{n:1}; var address=raw p; var previous=move p; p={n:2}; out((*address).n); out(previous.n);',
    'class Pair { pub var n:i32; }'),'2\n1\n')
run('aggregate.assign-maybe-live-movable','cleanup','AGGREGATE',main(
    'build(true); build(false);',
    'class Item { pub var n:i32; deinit() { out(n); } } '
    'func build(first:bool) void { var p:Item; if first { p={n:1}; } p={n:2}; out(9); }'),
    '1\n9\n2\n9\n2\n')
for name,bad,good,reason in [
    ('live-pinned', 'var p=Pinned{n:1}; p={n:2};', 'var p:Pinned; p={n:2};',
     'cannot replace an immovable value'),
    ('maybe-live-pinned', 'var p:Pinned; if flag { p={n:1}; } p={n:2};',
     'var p:Pinned; if flag {} p={n:2};', 'may already be initialized'),
    ('repeated-pinned', 'var p:Pinned; for flag { p={n:1}; }',
     'var p:Pinned; for flag { p={n:1}; break; }', 'loop back edge may reinitialize'),
    ('reentrant-pinned', 'var p:Pinned; p={n:{ p={n:1}; 2 }};',
     'var p:Pinned; p={n:{ var n=1; n+1 }};', 'while its aggregate is being initialized'),
]:
    reject('aggregate.assign-'+name,'ownership','AGGREGATE',
           PINNED_AGGREGATE.replace('out(n+100);', '')+
           '\nfunc f(flag:bool) void {\n'+bad+' // BAD\n}',good,reason)

# ADR-010: the address captured by a nested constructor must agree with the
# address in the caller, including while running the destructor.
RETURN_ANCHOR = """
class ReturnAnchor {
    #copy: disabled;
    #move: disabled;
    var n:i32;
    var address:?*const i32;
    pub init(value:i32): n(value), address(null) { address=some(raw n); }
    pub method id() i32 { if address.unwrap() == raw n { n } else { -1 } }
    deinit() { out(self.id()+100); }
}
class ReturnPacket { pub var item:ReturnAnchor; }
"""
run('aggregate.return-final-address','result-location','AGGREGATE',main(
    'var a=make(true); var b:ReturnPacket=forward(); out(a.item.id()); out(b.item.id());',
    RETURN_ANCHOR+
    """
    func make(first:bool) ReturnPacket {
        if first { return {item:ReturnAnchor(7)}; }
        ReturnPacket{item:ReturnAnchor(9)}
    }
    func forward() ReturnPacket { make(false) }
    """),'7\n9\n109\n107\n')
run('aggregate.return-nested-call-destination','result-location','AGGREGATE',main(
    'var p=Envelope{entry:make()}; out(p.entry.item.id());',RETURN_ANCHOR+
    'class Envelope { pub var entry:ReturnPacket; } '
    'func make() ReturnPacket { {item:ReturnAnchor(6)} }'),'6\n106\n')
run('aggregate.return-final-slot-local-error','result-location','AGGREGATE',main(
    'var p=make(); out(p.item.id());',RETURN_ANCHOR+ERROR+
    """
    func attempt() !i32 { return TestError.Bad; }
    func make() ReturnPacket {
        {item:ReturnAnchor(attempt()! catch { out(3); 8 })}
    }
    """),'3\n8\n108\n')
for name,bad,good,reason in [
    ('named-local','func bad() ReturnPacket { var p:ReturnPacket={item:ReturnAnchor(1)}; p }',
     'func bad() ReturnPacket { {item:ReturnAnchor(1)} }','aggregate construction in the final return slot'),
    ('indirect-fallible-requires-propagation',
     'func bad(f:func() !ReturnPacket) !void { var object=f(); return; }',
     'func bad(f:func() !ReturnPacket) !void { var object=f()!; return; }',
     'fallible immovable aggregate calls require postfix'),
    ('call-no-slot','func bad() void { make(); }',
     'func bad() void { var object=make(); }','requires a final construction slot'),
    ('indirect-no-slot','func bad(f:func() ReturnPacket) void { f(); }',
     'func bad(f:func() ReturnPacket) void { var object=f(); }','requires a final construction slot'),
    ('c-abi','extern "C" func bad() ReturnPacket;',
     'func bad() ReturnPacket { {item:ReturnAnchor(1)} }','immovable returns'),
    ('wrapped','func bad() !ReturnPacket { {item:ReturnAnchor(1)} }',
     'func bad() !ReturnPacket { ReturnPacket{item:ReturnAnchor(1)} }','explicit class type for a wrapped return'),
    ('reentrant','func bad() ReturnPacket { {item:ReturnAnchor({ return {item:ReturnAnchor(1)}; })} }',
     'func bad() ReturnPacket { {item:ReturnAnchor(1)} }','during return-slot construction'),
]:
    reject('aggregate.return-'+name,'result-location','AGGREGATE',
           RETURN_ANCHOR+'\nfunc make() ReturnPacket { {item:ReturnAnchor(1)} }\n'+bad+' // BAD',
           good,reason,trace=True)

run('aggregate.return-after-live-address-join','result-location','AGGREGATE',main(
    'var first=make(true); var second=make(false); out(first.item.id()); out(second.item.id());',
    RETURN_ANCHOR+
    """
    func make(first:bool) ReturnPacket {
        var a=(4,1); var b=(8,2);
        var selected=if first { raw a.0 } else { raw b.0 };
        if first { b=(0,0); } else { a=(0,0); }
        return {item:ReturnAnchor(*selected)};
    }
    """),'4\n8\n108\n104\n')
reject('aggregate.return-local-address','result-location','AGGREGATE',
       'class P { #move: disabled; pub var address:*const i32; }\n'
       'const global:i32=1;\n'
       'func f() P { var n=1; return {address:raw n}; } // BAD',
       'func f() P { return {address:raw global}; }','address of local storage cannot escape')

run('aggregate.return-fallible-final-slot','result-location','AGGREGATE',main(
    'use(true)! catch { out(90); }; use(false)! catch { out(91); };',
    RETURN_ANCHOR+ERROR+
    """
    class FalliblePacket {
        pub var first: ReturnAnchor;
        pub var second: ReturnAnchor;
        deinit() { out(50); }
    }
    func attempt(fail:bool) !i32 {
        if fail { return TestError.Bad; }
        8
    }
    func make(fail:bool) !FalliblePacket {
        FalliblePacket{first:ReturnAnchor(7), second:ReturnAnchor(attempt(fail)!)}
    }
    func forward(fail:bool) !FalliblePacket { return make(fail)!; }
    func use(fail:bool) !void {
        var packet=forward(fail)!;
        out(packet.first.id());
        out(packet.second.id());
        return;
    }
    """),'107\n90\n7\n8\n50\n108\n107\n')
run('aggregate.return-fallible-explicit-error','result-location','AGGREGATE',main(
    'use()! catch { out(92); };',
    RETURN_ANCHOR+ERROR+
    """
    func make() !ReturnPacket { return TestError.Bad; }
    func use() !void {
        var packet=make()!;
        out(packet.item.id());
        return;
    }
    """),'92\n')
reject('aggregate.return-fallible-requires-propagation','result-location','AGGREGATE',
       RETURN_ANCHOR+'\nfunc make() !ReturnPacket { ReturnPacket{item:ReturnAnchor(1)} }\n'
       'func f() !void { var value=make(); return; } // BAD',
       'func f() !void { var value=make()!; return; }','require postfix.*final construction slot',trace=True)

METHOD_RETURN_FACTORY = RETURN_ANCHOR+ERROR+"""
class Maker<T: Copyable> {
    pub var base:T;
    pub var counter:i32=1;
    pub method# make<U: Copyable>(amount:i32, marker:U) !ReturnPacket {
        counter++;
        ReturnPacket{item:ReturnAnchor(counter+amount)}
    }
    pub static func build<U: Copyable>(amount:i32, marker:U) ReturnPacket {
        ReturnPacket{item:ReturnAnchor(amount+4)}
    }
}
func receiver(value:*Maker<i32>) *Maker<i32> { out(1); value }
func argument() i32 { out(2); 5 }
"""
run('aggregate.return-static-method-receiver-order','result-location','AGGREGATE',main(
    'var m=Maker<i32>{base:0}; var a=receiver(raw m).make#<i32>(argument(), 0)!; out(a.item.id());',
    METHOD_RETURN_FACTORY,result='!void'),'1\n2\n7\n107\n')
run('aggregate.return-associated-method','result-location','AGGREGATE',main(
    'var a=Maker<i32>.build<i32>(argument(), 0); out(a.item.id());',
    METHOD_RETURN_FACTORY),'2\n9\n109\n')
reject('aggregate.return-method-requires-writable-marker','result-location','AGGREGATE',
       METHOD_RETURN_FACTORY+'\nfunc f(m:mut Maker<i32>) !void { var p=m.make<i32>(5, 0)!; return; } // BAD',
       'func f(m:mut Maker<i32>) !void { var p=m.make#<i32>(5, 0)!; return; }',
       'writable receiver call must be marked',trace=True)
reject('aggregate.return-dynamic-method','result-location','AGGREGATE',
       RETURN_ANCHOR+'\ninterface Factory { method make() ?ReturnPacket; }\n'
       'func f(m:*const Factory) void { var value=m.make(); } // BAD',
       'func f(m:*const Factory) void {}','dynamic calls cannot return this immovable type',trace=True)

CATCH_RETURN_PACKET = RETURN_ANCHOR+ERROR+"""
class CatchPacket {
    pub var first: ReturnAnchor;
    pub var second: ReturnAnchor;
    deinit() { out(50); }
}
func checkValue(fail:bool) !i32 {
    if fail { return TestError.Bad; }
    8
}
func make(fail:bool) !CatchPacket {
    CatchPacket{first:ReturnAnchor(7), second:ReturnAnchor(checkValue(fail)!)}
}
"""
run('aggregate.return-catch-final-slot','result-location','AGGREGATE',main(
    'use(false); use(true);',CATCH_RETURN_PACKET+
    """
    func recover(fail:bool) CatchPacket {
        make(fail)! catch (err) {
            if err == TestError.Bad { out(90); }
            {first:ReturnAnchor(9),second:ReturnAnchor(10)}
        }
    }
    func use(fail:bool) void {
        var packet=recover(fail);
        out(packet.first.id());
        out(packet.second.id());
    }
    """),'7\n8\n50\n108\n107\n107\n90\n9\n10\n50\n110\n109\n')
run('aggregate.return-catch-fallback-propagates','result-location','AGGREGATE',main(
    'use()! catch { out(92); };',CATCH_RETURN_PACKET+
    """
    func use() !void {
        var packet=make(true)! catch {
            out(91);
            make(true)!
        };
        out(packet.first.id());
        return;
    }
    """),'107\n91\n107\n92\n')

BRANCH_RETURN_PACKET = RETURN_ANCHOR+"""
func selected(flag:bool) bool { out(1); flag }
func create(n:i32) ReturnPacket { ReturnPacket{item:ReturnAnchor(n)} }
"""
run('aggregate.branch-if-final-binding','result-location','AGGREGATE',main(
    'use(true); use(false);',BRANCH_RETURN_PACKET+
    """
    func use(flag:bool) void {
        var p:ReturnPacket=if selected(flag) {
            out(2); {item:ReturnAnchor(7)}
        } else {
            out(3); create(8)
        };
        out(p.item.id());
    }
    """),'1\n2\n7\n107\n1\n3\n8\n108\n')
run('aggregate.branch-switch-final-return','result-location','AGGREGATE',main(
    'var a=pick(true); var b=pick(false); out(a.item.id()); out(b.item.id());',
    BRANCH_RETURN_PACKET+
    """
    func pick(flag:bool) ReturnPacket {
        switch selected(flag) {
            true => { out(2); return {item:ReturnAnchor(9)}; },
            false => create(10),
        }
    }
    """),'1\n2\n1\n9\n10\n110\n109\n')
reject('aggregate.branch-rejects-existing-immovable-value','result-location','AGGREGATE',
       BRANCH_RETURN_PACKET+'\nfunc bad(flag:bool) void { var existing=create(1); var p:ReturnPacket=if flag { create(2) } else { existing }; } // BAD',
       'func bad(flag:bool) void { var existing=create(1); var p:ReturnPacket=if flag { create(2) } else { create(3) }; }',
       'branch must construct.*final slot',trace=True)

run('aggregate.return-fallible-function-value-final-address','result-location','AGGREGATE',main(
    'use(false); use(true);',CATCH_RETURN_PACKET+
    """
    type Factory = func(bool) !CatchPacket;
    func choose() Factory { out(1); make }
    func argument(fail:bool) bool { out(2); fail }
    func forward(factory:Factory, fail:bool) !CatchPacket { return factory(fail)!; }
    func use(fail:bool) void {
        var packet=forward(choose(),argument(fail))! catch (err) {
            if err == TestError.Bad { out(90); }
            {first:ReturnAnchor(9),second:ReturnAnchor(10)}
        };
        out(packet.first.id());
        out(packet.second.id());
    }
    """),'1\n2\n7\n8\n50\n108\n107\n1\n2\n107\n90\n9\n10\n50\n110\n109\n')
run('aggregate.return-fallible-function-value-callee-order','result-location','AGGREGATE',main(
    'var packet=choose()(argument())!; out(packet.first.id());',CATCH_RETURN_PACKET+
    """
    func choose() func(bool) !CatchPacket { out(1); make }
    func argument() bool { out(2); false }
    """,result='!void'),'1\n2\n7\n50\n108\n107\n')

run('aggregate.assign-empty-fallible-function-value','result-location','AGGREGATE',main(
    'use(false)! catch { out(91); }; use(true)! catch { out(90); };',CATCH_RETURN_PACKET+
    """
    func use(fail:bool) !void {
        var factory:func(bool) !CatchPacket = make;
        var packet:CatchPacket;
        packet=factory(fail)!;
        out(packet.first.id());
        out(packet.second.id());
        return;
    }
    """),'7\n8\n50\n108\n107\n107\n90\n')
reject('aggregate.assign-live-fallible-function-value','result-location','AGGREGATE',
       CATCH_RETURN_PACKET+'\nfunc use(factory:func(bool) !CatchPacket) !void { var packet=factory(false)!; packet=factory(false)!; return; } // BAD',
       'func use(factory:func(bool) !CatchPacket) !void { var packet:CatchPacket; packet=factory(false)!; return; }',
       'cannot replace an immovable value',trace=True)

run('aggregate.assign-empty-branch-call','result-location','AGGREGATE',main(
    'use(true); use(false);', BRANCH_RETURN_PACKET+
    """
    func use(flag:bool) void {
        var packet:ReturnPacket;
        packet=if selected(flag) { create(7) } else {
            switch flag { true => create(8), false => create(9) }
        };
        out(packet.item.id());
    }
    """),'1\n7\n107\n1\n9\n109\n')
run('aggregate.assign-empty-catch-call','result-location','AGGREGATE',main(
    'use(false); use(true);',CATCH_RETURN_PACKET+
    """
    func use(fail:bool) void {
        var packet:CatchPacket;
        packet=make(fail)! catch {
            {first:ReturnAnchor(9),second:ReturnAnchor(10)}
        };
        out(packet.first.id());
        out(packet.second.id());
    }
    """),'7\n8\n50\n108\n107\n107\n9\n10\n50\n110\n109\n')
reject('aggregate.assign-dropped-branch-call','result-location','AGGREGATE',
       BRANCH_RETURN_PACKET+'\nfunc use(flag:bool) void { var packet=create(1); drop packet; packet=if flag { create(2) } else { create(3) }; } // BAD',
       'func use(flag:bool) void { var packet=create(1); drop packet; var packet:ReturnPacket; packet=if flag { create(2) } else { create(3) }; }',
       'lifetime has ended after drop',trace=True)

run('aggregate.return-function-value-final-address','result-location','AGGREGATE',main(
    'var first=choose()(argument()); var second=forward(make); out(first.item.id()); out(second.item.id());',
    RETURN_ANCHOR+
    """
    func make(n:i32) ReturnPacket { ReturnPacket{item:ReturnAnchor(n)} }
    func choose() func(i32) ReturnPacket { out(1); make }
    func argument() i32 { out(2); 7 }
    func forward(callback:func(i32) ReturnPacket) ReturnPacket { callback(8) }
    """),'1\n2\n7\n8\n108\n107\n')

# ADR-011 reverses the historical singleton removal. Preserve group semantics,
# verify distinct identity, and reject only the still-invalid cases.
run('tuple.singleton-type-value-pattern','syntax','SYNTAX',main(
    'var a=(7,); out(a.0); out(identity(a).0); out(unpack(a)); out((9));',
    'func identity(x:(i32,)) (i32,) { x }\nfunc unpack(x:(i32,)) i32 { switch x { (a,) => a } }'),
    '7\n7\n7\n9\n')
run('tuple.singleton-nested','generics','SYNTAX',main(
    'var a=((2,),); out((a.0).0); out(pick((3,)));',
    'func pick<T: Copyable>(x:(T,)) T { x.0 }'),'2\n3\n')
reject('tuple.singleton-scalar-distinct','syntax','SYNTAX',
       'func f() (i32,) { 1 } // BAD','func f() (i32,) { (1,) }','type|convert|expected|tuple')
reject('tuple.singleton-pattern-arity','syntax','SYNTAX',
       'func f(x:i32) i32 { switch x { (a,) => a } } // BAD',
       'func f(x:i32) i32 { switch x { (a) => a } }','tuple pattern has the wrong type or arity')
reject('tuple.empty-type','syntax','SYNTAX',
       'func f(x:()) void {} // BAD','func f(x:(i32,)) void {}','empty tuple type',phase='syntax')
reject('tuple.empty-value','syntax','SYNTAX',
       'func f() void { var x=(); } // BAD','func f() void { var x=(1,); }','expected|expression|token',phase='syntax')
# Writable references are fixed aliases, not storable values or types.
for part, bad, good in [
    ('nested-type', 'type Pair = (i32, ?ref# i32);', 'type Pair = (i32, ?*i32);'),
    ('return-type', 'func f(x: mut i32) ref# i32 { panic("unused") }',
                    'func f(x: mut i32) *i32 { raw x }'),
    ('tuple-value', 'func f(x: mut i32) void { var pair = (1, ref# x); }',
                    'func f(x: mut i32) void { var pair = (1, raw x); }'),
    ('branch-value', 'func f(x: mut i32) void { var p = if true { ref# x } else { raw x }; }',
                     'func f(x: mut i32) void { var p = if true { raw x } else { raw x }; }'),
]:
    kind = 'types' if part.endswith('type') else 'expressions'
    reject('syntax.retired-writable-reference-' + part, 'syntax', 'SYNTAX',
           bad + ' // BAD', good, 'writable reference ' + kind + ' have been removed',
           phase='syntax')
run('syntax.grouped-pattern', 'syntax', 'SYNTAX', main(
    'out(f(3)); out(g((4, 5,)));',
    'func f(x: i32) i32 { switch x { (a) => a } }\n'
    'func g(x: (i32, i32,)) i32 { switch x { (a, b,) => a+b } }'), '3\n9\n')

run('syntax.canonical','syntax','SYNTAX',main('''
var n = C(5);
n.add#<i32>(2);
out(n.get());
var x: ?i32 = some(4);
out(x? orelse 0);
const pair = (1, 2);
out(pair.1);
''','''class C {
    var count: i32;
    pub init(n: i32): count(n) {}
    pub method get() i32 { count }
    pub method# add<T>(n: i32) void { count += n; }
}'''),'7\n4\n2\n')

# Position identity: a slot is not the same thing as the object in it.
run('S01.replace-preserves-slot','positions','S01',main('''
var x = Resource(1);
ref# r = x;
var p = raw x;
x = Resource(2);
out(r.id);
out((*p).id);
''',TRACED),'1\n2\n2\n2\n')
for path in ['r.id','(*p).id']:
    reject('S02.moved-'+('alias' if path[0]=='r' else 'pointer'),'positions','S02',main('''
var x = Resource(1); ref# r = x; var p = raw x;
var y = move x;
var n = '''+path+'''; // BAD
''',RESOURCE),'var n = y.id;','moved|uninitial|invalid|alive|lifetime')
run('S03.reinitialize-original','positions','S03',main('''
var x = Resource(1); ref# r = x; var p = raw x;
var y = move x;
x = Resource(3);
out(r.id); out((*p).id); out(y.id);
''',RESOURCE),'3\n3\n1\n')
for expression in ['r.id','(*p).id']:
    reject('S04.no-revival-'+('alias' if expression[0]=='r' else 'pointer'),'positions','S04',main('''
var x = Resource(1); ref# r = x; var p = raw x;
drop x; var x = Resource(4);
var n = '''+expression+'''; // BAD
''',RESOURCE),'var n = x.id;','ended|drop|invalid|lifetime|dangl|dead')
run('S05.pointer-slot-and-target','positions','S05 C09',main('''
var a = 10; var b = 20; var p = raw a;
ref# slot = p; ref# item = *p;
slot = raw b;
item += 1; *p += 2;
out(a); out(b); out(item); out(*p);
'''),'11\n22\n11\n22\n')
run('S05.raw-fixed-alias-uses-target','positions','S05',main(
    'var value=4; ref# write=value; ref read=write; var p=raw write; *p+=3; out(*(raw read));'),
    '7\n')
reject('S05.readonly-alias-cannot-amplify-target-access','positions','S05',
       'func f(x:in i32) void { ref# r=x; } // BAD',
       'func f(x:in i32) void { ref r=x; }','write|writab|permission|read.only')
run('S06.box-heap-stable','positions','S06',main('''
var box = new Resource(7)! catch { panic("alloc"); };
var q = raw *box;
var other = move box;
(*q).id += 1; out((*other).id);
''',RESOURCE),'8\n')
reject('S07.optional-payload-no-revival','positions','S07', '''
func f() ?i32 {
    var x: ?i32 = some(1); ref# r = x?;
    x = null; x = some(2);
    return r; // BAD
}
''','return x?;','payload|invalid|ended|dangl|lifetime')
run('S07.payload-projection','positions','S07',main('out(f()? orelse -1);','''func f() ?i32 {
    var x: ?i32 = some(1); ref# r = x?;
    r = 9;
    x?
}'''),'9\n')
run('S07.result-payload-address-survives-payload-write','positions','S07 A06',main(
    'var r:!i32=ok(1); var p=raw (r!); r! = 4; *p+=3; out(r!);',result='!void'),'7\n')
reject('S07.result-payload-address-invalidated-by-wrapper-replacement','positions','S07',
       'func f() !i32 { var r:!i32=ok(1); var p=raw (r!); r=ok(8); *p } // BAD',
       'func f() !i32 { var r:!i32=ok(1); var p=raw (r!); r! = 8; *p }','invalid|position|payload|lifetime')
reject('S07.projected-target-invalidated-during-rhs','positions','S07 A05',
       'func f() !i32 { var r:!i32=ok(1); r! = { r=ok(2); 9 }; r! } // BAD',
       'func f() !i32 { var r:!i32=ok(1); r! = { r! = 2; 9 }; r! }',
       'invalid|position|payload|lifetime')
reject('S07.capture-keeps-projected-identity','positions','S07 L05',
       'func f() !i32 { var r:!i32=ok(1); ref n=r!; var read=[ref n]() i32=>n; r=ok(9); read() } // BAD',
       'func f() !i32 { var r:!i32=ok(1); ref n=r!; var read=[ref n]() i32=>n; r! = 9; read() }',
       'invalid|position|payload|lifetime')
reject('S07.defer-rejects-invalidated-payload','cleanup','S07 D06',
       'func f() !void { var r:!i32=ok(1); ref n=r!; defer { out(n); } r=ok(9); } // BAD',
       'func f() !void { var r:!i32=ok(1); ref n=r!; defer { out(n); } r! = 9; }',
       'invalid|position|payload|lifetime|defer',trace=True)
run('S08.field-slot-stable','positions','S08',main('var x = Resource(1); var p = raw x.id; x.id = 4; out(*p);',RESOURCE),'4\n')
reject('S08.outer-replacement-invalidates-field','positions','S08',main('''
var x = Resource(1); var p = raw x.id;
x = Resource(2);
var n = *p; // BAD
''',RESOURCE),'var n = x.id;','invalid|lifetime|ended|dangl|field|projection')
for dst in ['r','*p']:
    reject('S09.reinit-'+('alias' if dst=='r' else 'pointer'),'positions','S09',main('''
var x = Resource(1); ref# r = x; var p = raw x;
var y = move x;
'''+dst+''' = Resource(2); // BAD
''',RESOURCE),'x = Resource(2);','uninitial|moved|reinitial|owner|borrow|invalid')
reject('S09.reinitialization-does-not-revive-interior-address','positions','S09',
       RESOURCE+'''func f() i32 {
    var x=Resource(1); var before=raw x.id; var old=move x; x=Resource(2);
    return *before; // BAD
}''',
       'return x.id;','invalid|position|lifetime|moved')
reject('positions.ref-temporary','positions','S01','func f() void { ref r = 1+2; } // BAD','func f() void { var x = 1+2; ref r = x; }','place|temporary|lvalue|position|ref')
reject('positions.ref-conditional','positions','S01','func f(a: in i32, b: in i32) void { ref r = if true { a } else { b }; } // BAD','func f(a: in i32, b: in i32) void { var v = if true { raw a } else { raw b }; ref r = *v; }','place|temporary|lvalue|position|ref')
reject('positions.local-address-escape','positions','S04','func f() *i32 { var x = 1; return raw x; } // BAD','func f(x: mut i32) *i32 { raw x }','local|escape|dangl|lifetime|return')
reject('positions.no-implicit-deref','positions','S05','func f(x: **Resource) i32 { x.id } // BAD\n'+RESOURCE,'func f(x: **Resource) i32 { (*x).id }','pointer|derefer|member')
run('positions.single-layer-pointer-member','positions','S05',main('var x=Resource(1); var p=raw x; p.id=2; out(p.id); out((*p).id); ref# r=p.id; r++; out(x.id);',RESOURCE),'2\n2\n3\n')
reject('positions.no-implicit-address','positions','S05','func f(a: i32) void { use(a); } // BAD\nfunc use(p: *const i32) void {}','func f(a: i32) void { use(raw a); }','pointer|convert|type|address|argument')
reject('positions.readonly-box','positions','S06',RESOURCE+'func f(b: in ^Resource) void { (*b).id = 3; } // BAD','func f(b: in ^Resource) void { var id = (*b).id; }','read.only|writ|const|permission')

# Parameter capabilities and address permission matrix (six pointer modes).
run('G01.value-implicit-copy','generics','G01',main('out(identity(6));','func identity<T>(x: T) T { x }'),'6\n')
run('G01.value-aggregate-implies-element-copy','generics','G01',main(
    'var a=[2]i32{4,5}; out(first(a));',
    'type Items<T> = [2]T; func first<T>(a: Items<T>) T { a[0] }'),'4\n')
run('G02.move-implicit-capability','generics','G02',main('var x = Resource(8); var y = forward(move x); out(y.id);',RESOURCE+'func forward<T>(x: move T) T { move x }'),'8\n')
run('G03.copyable-move-instantiation','generics','G03',main('var x=1; var y=forward(move x); out(y); x=2; out(x);','func forward<T>(x: move T) T { move x }'),'1\n2\n')
run('G03.copyable-and-movable','generics','G03',main('var x=1; out(f(move x));','func f<T: Copyable>(x: move T) T { move x }'),'1\n')
run('G03.combined-implicit-capabilities','generics','G03',main('var x=1; out(f(move x,(2,3)));','type Pair<T> = (T,T); func f<T>(x: move T,y: Pair<T>) T { move x }'),'1\n')
run('G03.copyable-aggregate-move','generics','G03',main('var p=(1,2); out(C<i32>.f(move p));','class C<T> { comptime if meta.isCopyable<T>() { pub static func f(x: move (T,i32)) i32 { x.1 } } }'),'2\n',imports=('meta',))
run('G03.invalid-move-candidate-does-not-hide-valid-overload','generics','G03',main(
    'var x=Resource(3); out(route<i32>(move x));',
    RESOURCE+'func route<T>(x: move T) i32 { 0 }\nfunc route<T>(x: move Resource) i32 { x.id }'),
    '3\n')
reject('G04.mut-not-copy','generics','G04','func f<T>(x: mut T) T { x } // BAD','func f<T: Copyable>(x: mut T) T { x }','copyable|copy|constraint')
reject('G04.phantom-field-does-not-imply-copy','generics','G04',
       'class Handle<T> { var p: *const T; } func f<T>(h: Handle<T>, x: in T) T { return x; } // BAD',
       'class Handle<T> { var p: *const T; } func f<T: Copyable>(h: Handle<T>, x: in T) T { return x; }',
       'copyable|copy|constraint')
run('G05.owned-repeatable-closure','generics','G05',main('var x = Resource(4); var f = [move x]() i32 => x.id; out(twice(move f));',RESOURCE+'func twice<F: func() i32>(f: move F) i32 { f() + f() }'),'8\n')
run('G05.copyable-closure-move','generics','G05',main('var c=() i32=>2; out(twice(move c));','func twice<F: func() i32>(f: move F) i32 { f()+f() }'),'4\n')
run('G06.alias-and-aggregate','generics','G06',main('var p: Pair<i32> = (2,3); var q = id(p); out(q.0+q.1);','type Pair<T> = (T,T); func id<T>(x: Pair<T>) Pair<T> { x }'),'5\n')
reject('G06.hidden-noncopy-aggregate','generics','G06',RESOURCE+'type Pair<T> = (T,T); func id<T>(x: Pair<T>) Pair<T> { x }\nfunc f() void { var p = (Resource(1),Resource(2)); var q = id(p); } // BAD','func f() void { var p = (1,2); var q = id(p); }','copyable|copy|constraint')

for readonly,expected in [(True,10),(False,20)]:
    typ='*const i32' if readonly else '*i32'
    tag='C01' if readonly else 'C02'
    run(tag+'.converted-in' if readonly else tag+'.exact-in','parameters',tag,main('''
var x = 10; var y = 20; var p = raw x;
out(observe(in p, mut p, raw y));
''',f'func observe(a: in {typ}, b: mut *i32, replacement: *i32) i32 {{ b = replacement; *a }}'),f'{expected}\n')
run('C01.converted-in-indirect', 'parameters', 'C01 C02', main('''
var x = 10; var y = 20; var p = raw x;
var call: func(a: in *const i32, b: mut *i32, c: *i32) i32 = observe;
out(call(in p, mut p, raw y)); out(*p);
''', 'func observe(a: in *const i32, b: mut *i32, c: *i32) i32 { b = c; *a }'), '10\n20\n')
reject('C01.no-qualifier-widening', 'parameters', 'C01',
       'func f(x: in *i32) void {}\nfunc g() void { var n = 1; var p: *const i32 = raw n; f(in p); } // BAD',
       'func g() void { var n = 1; var p = raw n; f(in p); }',
       'argument|borrow|type|overload|convert')
reject('C01.no-deep-qualifier-conversion', 'parameters', 'C01 C04',
       'func f(x: in *const *const i32) void {}\nfunc g() void { var n = 1; var p = raw n; f(in raw p); } // BAD',
       'func g() void { var n = 1; const p: *const i32 = raw n; var q = raw p; f(in q); }',
       'argument|borrow|type|overload|convert')
reject('C03.mut-no-conversion','parameters','C03','func f(x: mut *const i32) void {}\nfunc g() void { var a=1; var p=raw a; f(mut p); } // BAD','func g() void { var a=1; var p: *const i32=raw a; f(mut p); }','mut|exact|convert|type|permission')
for mode in ['', 'in ', 'mut ']:
    for const in ['', 'const ']:
        typ=mode+'*'+const+'i32'; suffix=(mode.strip() or 'value')+('-const' if const else '-write')
        marker='mut ' if mode=='mut ' else 'in ' if mode=='in ' else ''
        init='var p: *'+const+'i32 = raw a;'
        body='*p = 30;' if not const else 'var n = *p;'
        if mode!='in ':
            body+=' p = q;'
        run('C04.'+suffix,'parameters','C04',main(f'var a=10; var b=20; {init} f({marker}p, raw b); out(a); out(*p);',f'func f(p: {typ}, q: *{const}i32) void {{ {body} }}'),f'{30 if not const else 10}\n{20 if mode=="mut " else (10 if const else 30)}\n')
        if const:
            reject('C04.no-write-target-'+suffix,'parameters','C04',f'func f(p: {typ}) void {{ *p=4; }} // BAD',f'func f(p: {typ}) void {{ var n=*p; }}','read.only|const|writ|permission')
        if mode=='in ':
            reject('C04.no-rebind-'+suffix,'parameters','C04',f'func f(p: {typ}, q: *{const}i32) void {{ p=q; }} // BAD',f'func f(p: {typ}, q: *{const}i32) void {{ var n=*p; }}','read.only|in |writ|permission')
run('C04.shallow-nested-pointer','parameters','C04',main('var n=1; var p=raw n; var q: *const *i32 = raw p; **q = 9; out(n);'),'9\n')
run('C05.alias-observable','parameters','C05',main('var n=0; modify(mut n,mut n); out(n);','func modify(a: mut i32,b: mut i32) void { a=10; b+=a; }'),'20\n')
reject('C06.arg-move-invalidates-first','parameters','C06',RESOURCE+'func f(a: mut Resource,b: move Resource) void {}\nfunc g() void { var x=Resource(1); f(mut x,move x); } // BAD','func g() void { var x=Resource(1); var y=Resource(2); f(mut x,move y); }','invalid|move|uninitial|argument|borrow')
run('C07.borrow-heap-transfer-owner','parameters','C07',main('var box=new Resource(2)! catch { panic("allocation"); }; f(mut *box,move box);',RESOURCE+'func f(a: mut Resource,b: move ^Resource) void { a.id=7; out((*b).id); }'),'7\n')
# Unknown dynamic aliasing is permitted; this is check-only, never executes UB.
run('C07.indirect-call-transfers-borrowed-heap-owner','parameters','C07',main(
    'var box=new Resource(2)!; var callback:func(mut Resource, move ^Resource) void=f; '
    'callback(mut *box,move box);',
    RESOURCE+'func f(a:mut Resource,b:move ^Resource) void { a.id=7; out((*b).id); }',
    result='!void'),'7\n')
reject('C07.earlier-heap-borrow-rejects-destruction-in-later-argument','parameters','C07',RESOURCE+'''func f(a:mut Resource, n:i32) void { a.id=n; }
func g() !void {
    var box=new Resource(1)!;
    f(mut *box, { var consumed=move box; drop consumed; 3 }); // BAD
}''','f(mut *box, 3);','owner|initialized|moved|invalid|lifetime|borrow')
add('C08.unknown-call-provenance','parameters','C08','check',unit('func f(a: mut i32, b: mut i32, effect: func() void) void { effect(); a=b; }\nfunc g(p: *i32, q: *i32, effect: func() void) void { f(mut *p,mut *q,effect); }'))
run('C09.borrow-pointee-before-rebind','parameters','C09',main('var a=1; var b=2; var p=raw a; f(mut *p,mut p,raw b); out(a); out(*p);','func f(x: mut i32,p: mut *i32,q: *i32) void { p=q; x=9; }'),'9\n2\n')
for name,bad,good,reason in [
 ('missing-mut','f(x);','f(mut x);','mut|marker|argument|mode'),('mut-temporary','f(mut (x+1));','f(mut x);','temporary|place|position|mut'),
 ('readonly-mut','ref r=x; f(mut r);','ref# r=x; f(mut r);','read.only|writ|mut|permission'),('wrong-in','f(in x);','f(mut x);','mut|in |argument|mode'),
]:
    reject('parameters.'+name,'parameters','C03','func f(x: mut i32) void {}\nfunc g() void { var x=1; '+bad+' } // BAD','func g() void { var x=1; '+good+' }',reason)
reject('parameters.in-marker-to-value','parameters','G01','func f(x: i32) void {}\nfunc g() void { var x=1; f(in x); } // BAD','func g() void { var x=1; f(x); }','in|mode|argument')
run('parameters.move-pointer','parameters','C04',main('var n=1; var p=raw n; var q=move p; *q=4; out(n); p=raw n; out(*p);'),'4\n4\n')
run('parameters.in-temporary','parameters','C01',main('out(f(1+2)); out(f(in (3+4)));','func f(x: in i32) i32 { x }'),'3\n7\n')

# Owning transfers, receiver consumption, partial construction, cleanup.
HOLDER = '''
class Holder {
    #copy: disabled
    var first: Resource;
    var second: Resource;
    pub init(a: move Resource,b: move Resource): first(move a),second(move b) {}
    pub move method take() Resource { move self.first }
}
'''
CONSUMING_COUNTER = """
class ConsumingCounter {
    #copy: disabled
    var value: i32;
    pub init(n: i32) : value(n) {}
    deinit() { out(value); }
    pub move method finish() i32 { value += 3; self.value }
    pub move method discard(extra: i32) void { value += extra; }
}
"""
run('M01.consume-whole-receiver','ownership','M01',main(
    'var c=ConsumingCounter(7); out((move c).finish());',CONSUMING_COUNTER),'10\n10\n')
run('M01.consume-deferred-receiver','ownership','M01',main(
    'var c=ConsumingCounter(7); defer (move c).discard(3); out(9);',CONSUMING_COUNTER),'9\n10\n')
run('M01.consume-argument-early-exit','ownership','M01',main(
    'stop();',
    CONSUMING_COUNTER+'func stop() void { var c=ConsumingCounter(7); (move c).discard({ return; }); }'),'7\n')
for suffix,bad,pattern in [
    ('without-move', 'out(c.finish());', 'consum|move'),
    ('use-after-move', 'out((move c).finish()); out(c.finish());', 'initializ|moved'),
    ('hash', 'out((move c).finish#());', 'writable|permission|#'),
]:
    reject('M01.consume-'+suffix,'ownership','M01',CONSUMING_COUNTER+
           'func f() void { var c=ConsumingCounter(7); '+bad+' } // BAD',
           'func f() void { var c=ConsumingCounter(7); out((move c).finish()); }',pattern,trace=True)
reject('M01.consume-no-receiver-address-escape','ownership','M01',
       'class C { #copy: disabled; var value:i32; init():value(0) {}\n'
       '    move method handOut() *i32 { raw value } // BAD\n}',
       '    move method handOut(outside:*i32) *i32 { outside }',
       'return|escape|consumed|address')
reject('M01.consume-requires-movable','ownership','M01',
       'class C { #copy: disabled; #move: disabled; move method finish() void {} } // BAD',
       'class C { #copy: disabled; move method finish() void {} }','movable|consum')
run('M01.consume-direct-field','ownership','M01',main('var h=Holder(Resource(1),Resource(2)); var v=(move h).take(); out(v.id+100);',TRACED+HOLDER),'2\n101\n1\n')
reject('M02.no-partial-with-deinit','ownership','M02',RESOURCE+HOLDER.replace('pub move method take() Resource { move self.first }','deinit() {}\n    pub move method take() Resource { move self.first } // BAD'),'    pub move method take() Resource { Resource(0) }','deinit|partial|field|move|destruct')
for name,bad,good in [('self','var p=raw self;','var n=second.id;'),('read','var n=first.id;','var n=second.id;'),('write','first=Resource(3);','second=Resource(3);'),('move','var a=move first;','var a=move second;')]:
    reject('M03.partial-'+name,'ownership','M03',RESOURCE+HOLDER.replace('pub move method take() Resource { move self.first }','pub move method take() Resource {\n        var r=move first;\n        '+bad+' // BAD\n        move r\n    }'),good,'partial|uninitial|moved|self|field|alive')
run('M04.branch-cleanup','ownership','M04',main('var a=Holder(Resource(1),Resource(2)); var r=(move a).choose(true); out(r.id+100); var b=Holder(Resource(3),Resource(4)); var s=(move b).choose(false); out(s.id+100);',TRACED+HOLDER.replace('pub move method take() Resource { move self.first }','pub move method choose(flag: bool) Resource { if flag { move first } else { move second } }')),'2\n101\n3\n104\n4\n1\n')
for name,setup,expr in [('field','var h=Holder(Resource(1),Resource(2));','h.first'),('pointer','var x=Resource(1); var p=raw x;','*p'),('alias','var x=Resource(1); ref# p=x;','p'),('box','var box=new Resource(1)! catch { panic("alloc"); };','*box')]:
    h=HOLDER.replace('var first: Resource;','pub var first: Resource;')
    reject('M05.no-partial-'+name,'ownership','M05',RESOURCE+h+f'func g() void {{ {setup} var y=move {expr}; }} // BAD',f'func g() void {{ {setup} }}','partial|move|owner|borrow|reference|pointer|field')
run('M06.consume-closure','ownership','M06',main('var x=Resource(3); var y=Resource(4); var f=[move x,move y]() Resource => move x; var a=(move f)(); out(a.id+100);',TRACED),'4\n103\n3\n')
run('M06.consume-wrapper','ownership','M06',main('var x: ?Resource=some(Resource(5)); var y=(move x)? orelse { return; }; out(y.id+100);',TRACED),'105\n5\n')
reject('M06.borrow-wrapper-no-partial','ownership','M06',RESOURCE+'func f(x: mut ?Resource) ?Resource { some(move x?) } // BAD','func f(x: mut ?Resource) ?Resource { null }','partial|move|borrow|owner')
run('A01.copy-self-no-hook','ownership','A01',main('var x=Counted(3); ref# r=x; ref# s=x; x=x; r=s; var p=raw x; var q=raw x; *p=*q; out(x.id+200);',COUNTED),'203\n3\n')
run('A02.move-self-no-hook','ownership','A02',main('var x=Resource(3); ref# r=x; r=move x; x=move x; out(x.id+100);',TRACED),'103\n3\n')
run('A02.runtime-assignment-identity','ownership','A02',main('drive(true); drive(false);',
    TRACED+'''func drive(same:bool) void {
        var x=Resource(1); var y=Resource(2);
        var dest=if same {raw x} else {raw y};
        *dest=move x;
        out((*dest).id+100);
    }'''),'101\n2\n1\n2\n101\n1\n')
run('A05.self-copy-evaluates-both-indices','ownership','A05',main(
    'var a=[2]Counted{Counted(3),Counted(4)}; var n=0; '
    'a[index(mut n)]=a[index(mut n)]; out(n);',
    COUNTED+'func index(n:mut i32) usize { n++; 0 }'),'2\n4\n3\n')
for name,body,good in [('noncopy','var x=Resource(1); x=x;','var x=Resource(1); x=move x;'),('readonly','const x=1; x=x;','const x=1; var y=x;'),('uninit','var x: i32; x=x;','var x: i32; x=1;')]:
    reject('A03.self-'+name,'ownership','A03',RESOURCE+f'func f() void {{ {body} }} // BAD',f'func f() void {{ {good} }}','copy|writ|const|uninitial|move|permission')
run('A04.transform-success','ownership','A04',main('var x=Resource(3); x=transform(move x); out(x.id+100);',TRACED+'func transform(x: move Resource) Resource { Resource(x.id+1) }'),'3\n104\n4\n')
run('A04.failed-transform-recovery','ownership','A04',main('var x=Resource(1); x=transform(move x)! catch Resource(9); out(x.id+100);',TRACED+ERROR+'func transform(x:move Resource) !Resource { return TestError.Bad; }'),'1\n109\n9\n')
# A propagation which bypasses the assignment leaves the consumed source uninitialized.
reject('A04.failure-before-commit','ownership','A04',RESOURCE+ERROR+'''func transform(x: move Resource) !Resource { return TestError.Bad; }
func f() void {
    var x=Resource(1);
    { x=transform(move x)!; } catch {};
    var n=x.id; // BAD
}''','x=Resource(2);','moved|uninitial|alive|invalid')
run('A05.copy-before-drop','ownership','A05',main('var x=Counted(1); var y=Counted(2); x=y; out(x.id+200);',COUNTED),'102\n1\n202\n2\n2\n')
run('A05.result-map-relocates-argument-copy','ownership','A05',main(
    'var input: !Counted=ok(Counted(2)); out(result.map<Counted,i32>(input,inspect)!);',
    COUNTED+'func inspect(item:Counted) i32 {item.id+200}',result='!void'),
    '102\n2\n202\n2\n',imports=('result',))
run('A05.exchange-transfers-without-an-extra-copy','ownership','A05',main(
    'var x=Counted(1); var old=core.Exchange<Counted>.replace(mut x,Counted(2)); '
    'out(old.id+100); out(x.id+100);',
    COUNTED),'101\n102\n1\n2\n',imports=('core',))
reject('S07.take-ends-old-payload-position','positions','S07',
       'func f() ?i32 { var x:?i32=some(1); ref r=x?; '
       'var previous=opt.take(mut x); r } // BAD',
       'func f() ?i32 { var x:?i32=some(1); ref r=x?; '
       'var previous=opt.take(mut x); previous? orelse 0 }',
       'invalid|position|payload|lifetime',imports=('opt',))
reject('S08.exchange-invalidates-old-interior-address','positions','S08',
       RESOURCE+'func f() i32 { var x=Resource(1); var p=raw x.id; '
       'var old=core.Exchange<Resource>.replace(mut x,Resource(2)); *p } // BAD',
       'func f() i32 { var x=Resource(1); var p=raw x; '
       'var old=core.Exchange<Resource>.replace(mut x,Resource(2)); (*p).id }',
       'invalid|position|payload|lifetime',imports=('core',))
reject('S08.optional-storage-replace-invalidates-old-payload-address','positions','S08',
       'func f() ?i32 { var x:?i32=some(1); var p=raw x?; '
       'var old=opt.Storage<i32>.replace(mut x,2); *p } // BAD',
       'func f() i32 { var x:?i32=some(1); var p=raw x; '
       'var old=opt.Storage<i32>.replace(mut x,2); (*p)? orelse 0 }',
       'invalid|position|payload|lifetime',imports=('opt',))
run('A05.index-evaluated-once','ownership','A05',main('var a=[2]i32{2,3}; var i=0; a[index(mut i)]+=8; out(i); out(a[0]);','func index(i: mut i32) usize { i++; 0 }'),'1\n10\n')
add('A06.format-token-boundary','tooling','A06 E09','format',unit(main('var r: !i32=ok(1); r! = 7; out(r!); out(if 1!=2 {1}else{0});',result='!void'),trace=True),stdout='7\n1\n',patterns=[r'r!\s+=\s+7',r'1\s*!=\s*2'])
run('D01.alias-drop-defer-capture','cleanup','D01',main('var n=10; { ref# r=n; defer observe(in r); defer { observe(in r); } drop r; n=20; }','func observe(x: in i32) void { out(x); }'),'20\n20\n')
run('D02.deferred-value-vs-block','cleanup','D02',main('var n=10; { defer out(n); defer { out(n); } n=20; }'),'20\n10\n')
run('D03.deferred-projection','cleanup','D03',main('var a=[2]i32{10,20}; var i: usize=0; { defer observe(in a[i]); defer { observe(in a[i]); } i=1; }','func observe(x: in i32) void { out(x); }'),'20\n10\n')
reject('D04.defer-temporary','cleanup','D04',RESOURCE+'func inspect(x: in Resource) void {}\nfunc f() void { defer inspect(in Resource(1)); } // BAD','func f() void { var x=Resource(1); defer inspect(in x); }','defer|temporary|lifetime|borrow')
run('cleanup.defer-raw-position-and-snapshot','cleanup','D04',main('''
    var a=1; var b=2; var p=raw a;
    {
        defer show(in p); defer snapshot(p); defer bump(mut *p);
        p=raw b; a=7;
    }
    out(a);
''','func show(p:in *i32) void {out(*p);}\nfunc snapshot(p:*i32) void {out(*p);}\nfunc bump(n:mut i32) void {n++;}'),'8\n2\n8\n')
reject('cleanup.defer-raw-snapshot-ended-owner','cleanup','D04 D07',
       'func show(p:*i32) void {var n=*p;}\nfunc f() void {\nvar x=1; var p=raw x; defer show(p);\ndrop x; // BAD\n}',
       'x=2;','deferred cleanup|lifetime|target')
reject('D04.defer-converted-in','cleanup','D04','func inspect(p: in *const i32) void {}\nfunc f() void { var x=1; var p=raw x; defer inspect(in p); } // BAD','func f() void { var x=1; var p: *const i32=raw x; defer inspect(in p); }','defer|temporary|lifetime|conversion|borrow')
run('D05.defer-move-at-registration','cleanup','D05',main('var x=Resource(4); defer consume(move x); out(100);','func consume(x: move Resource) void { out(200+x.id); }\n'+TRACED),'100\n204\n4\n')
reject('D06.defer-owner-ended','cleanup','D06',RESOURCE+'''func inspect(x: in Resource) void {}
func f() void {
    var x=Resource(1); defer { inspect(in x); }
    drop x; // BAD
}''','var n=x.id;','defer|drop|lifetime|invalid|dangl|ended')
run('D07.drop-and-redeclare','cleanup','D07',main('var x=Resource(1); defer { out(99); } drop x; var x=Resource(2); out(100);',TRACED),'1\n100\n2\n99\n')
for name,operation in [('read','var y=x;'),('assign','x=2;'),('borrow','ref r=x;'),('drop','drop x;'),('raw','var p=raw x;')]:
    reject('drop.'+name+'-ended','cleanup','D07',f'func f() void {{ var x=1; drop x; {operation} }} // BAD','func f() void { var x=1; drop x; var x=2; }','drop|ended|dead|lifetime|binding|uninitial')
reject('drop.branch-redeclare','cleanup','D07','func f(flag: bool) void { var x=1; if flag { drop x; } var x=2; } // BAD','func f(flag: bool) void { var x=1; if flag { drop x; } else { drop x; } var x=2; }','drop|ended|binding|redecl|already|duplicate|state')
reject('drop.partial','cleanup','D07',RESOURCE+'func f() void { var r=Resource(1); drop r.id; } // BAD','func f() void { var r=Resource(1); drop r; }','drop|identifier|expected|binding|field',phase='removed')
run('drop.const-and-pointer','cleanup','D07',main('const r=Resource(1); var n=5; var p=raw n; drop p; drop r; out(n);',TRACED),'1\n5\n')
run('drop.loop-and-return','cleanup','D07',main('f();','''func f() void { for i in 0..3 { var r=Resource(i+1); if i==1 { drop r; continue; } if i==2 { return; } } }\n'''+TRACED),'1\n2\n3\n')

# Both channels are lexical routing, never implicit unwrap of normal results.
add('E01.format-stacked-propagation','tooling','E01 E09 TOOLING','format',
    unit(main('var x: Nested=some(some(7)); out(x ? ? orelse 2);','type Nested = ??i32;'),trace=True),
    stdout='7\n',patterns=[r'x\?\? orelse 2'])
run('E01.unreachable-lexical-signal','signals','E01',main('var a: ?bool=null; out(if (false && a? orelse true) {1}else{0}); out(if (true || a? orelse false) {1}else{0}); out(some(10)? orelse 0);'),'0\n1\n10\n')
run('E02.short-circuit-order','signals','E02',main('out(if f(null) {1}else{0}); out(if f(some(true)) {1}else{0});','func f(a: ?bool) bool { a? && false orelse true }'),'1\n0\n')
for n,bad,good in [('missing-unwrapping','x orelse 0','x? orelse 0'),('wrong-channel','x? catch 0','x? orelse 0')]:
    reject('E03.'+n,'signals','E03',f'func f(x: ?i32) i32 {{ {bad} }} // BAD',f'func f(x: ?i32) i32 {{ {good} }}','signal|propagat|handler|orelse|catch|missing|optional|error')
reject('E03.no-error-signal','signals','E03','func f(x: !i32) i32 { x catch 0 } // BAD','func f(x: !i32) i32 { x! catch 0 }','signal|propagat|handler|catch|error|result')
run('E04.handler-right-side-to-outer','signals','E04',main('out(f(some(1),some(2))); out(f(null,some(2))); out(f(null,null));','func f(a: ?i32,b: ?i32) i32 { (a? orelse b?) orelse 3 }'),'1\n2\n3\n')
reject('E05.redundant-outer','signals','E05','func f(x: ?i32) i32 { (x? orelse 1) orelse 2 } // BAD','func f(x: ?i32) i32 { x? orelse 1 }','signal|propagat|handler|orelse|missing')
run('E06.cross-channel','signals','E06',main('out(f(ok(some(7)))); out(f(ok(null))); out(f(TestError.Bad));',ERROR+'type Lookup = !?i32; func f(x: Lookup) i32 { x!? orelse 0 catch -1 }'),'7\n0\n-1\n')
run('E06.normal-inner-null','signals','E06',main('out(f(some(null))? orelse -1); out(f(null)? orelse -1); out(g(some(null)));', '''type Nested = ??i32;
func f(x: Nested) ?i32 { x? orelse some(2) }
func g(x: Nested) i32 { x?? orelse 3 }'''),'-1\n2\n3\n')
run('E06.normal-inner-error','signals','E06',main('out(f(ok(TestError.Bad))! catch -1); out(f(TestError.Bad)! catch -1); out(g(ok(TestError.Bad)));',ERROR+'''type Nested = !!i32;
func f(x: Nested) !i32 { x! catch ok(2) }
func g(x: Nested) i32 { x!! catch 3 }'''),'-1\n2\n3\n')
reject('E07.lambda-boundary','signals','E07','func f(x: ?i32) i32 { { var g=[x]() ?i32 => x?; 1 } orelse 2 } // BAD','func f(x: ?i32) i32 { { var g=[x]() ?i32 => x?; x? } orelse 2 }','signal|handler|orelse|missing|propagat')
reject('E07.defer-boundary','signals','E07','func f(x: ?i32) void { defer { var y=x?; } } // BAD','func f(x: ?i32) void { defer { var y=x? orelse 0; } }','defer|propagat|missing|signal|escape')
reject('E07.generator-boundary','generator','E07','generator f(x: ?i32) i32 { yield x?; } // BAD','generator f(x: ?i32) i32 { yield x? orelse 0; }','generator|propagat|missing|signal|escape')
run('E08.partial-tuple-cleanup','signals','E08',main('f(null); f(some(9));','''func f(opt: ?i32) void { var x=Resource(4); var pair=(move x,opt?) orelse { return; }; out(pair.1); }\n'''+TRACED),'4\n9\n4\n')
run('E09.own-wrapper-prefix','signals','E09 M06',main('var x: ?Resource=some(Resource(1)); var r=(move x)? orelse { return; }; out(r.id+100);',TRACED),'101\n1\n')
reject('E09.no-move-partial-payload','signals','E09 M05',RESOURCE+'func f(x: move ?Resource) Resource { move x? orelse Resource(0) } // BAD','func f(x: move ?Resource) Resource { (move x)? orelse Resource(0) }','partial|move|owner|place|payload')
run('signals.user-chain','signals','E06 E09',main('out(age(some(User(some(8))))); out(age(some(User(null)))); out(age(null));','''class User { pub var age: ?i32; pub init(a: ?i32): age(a) {} }
func age(user: in ?User) i32 { user?.age? orelse 0 }'''),'8\n0\n0\n')
run('signals.handler-lazy','signals','E01 E04',main('out(some(1)? orelse fallback()); var x: ?i32=null; out(x? orelse fallback());','func fallback() i32 { out(99); 7 }'),'1\n99\n7\n')
run('signals.return-break-continue','signals','E04 D07',main('out(f(null)); out(f(some(2))); for i in 0..4 { var x: ?i32=if i==1 {null}else{some(i)}; var n=x? orelse { continue; }; if n==3 { break; } out(n); }','func f(x: ?i32) i32 { x? orelse { return 9; } }'),'9\n2\n0\n2\n')

# Callable contracts, capture access and overload resolution.
run('L01.read-and-write-capture','callable','L01',main('var n=1; var read=[ref# n]() i32 => n; var write=[ref# n]() void => { n++; }; out(read()); write#(); out(read());'),'1\n2\n')
run('L02.raw-capture-permissions','callable','L02',main('var n=1; var w=[ref# n]() => raw n; var r=[ref n]() => raw n; var p=w#(); *p=7; out(*r());'),'7\n')
reject('L03.return-narrowing-not-permission','callable','L03','func f() void { var n=1; var c=[ref# n]() *const i32 => raw n; var p=c(); } // BAD','func f() void { var n=1; var c=[ref# n]() *const i32 => raw n; var p=c#(); }','call|writ|receiver|#|permission')
run('L04.shallow-captured-pointer','callable','L04',main('var n=1; var p=raw n; var a=[p]() => raw p; var b=[p]() => raw *p; var c=[p]() void => { *p+=1; }; var slot=a#(); out(**slot); *b()=8; c(); out(n);'),'1\n9\n')
reject('L02.borrowed-capture-address-cannot-escape','callable','L02 S04',
       'func f() *i32 { var n=1; var access=[ref# n]() => raw n; access#() } // BAD',
       'func f(n: mut i32) *i32 { var access=[ref# n]() => raw n; access#() }',
       'local|escape|lifetime|address')
reject('L02.same-address-capture-branches-preserve-origin','callable','L02 S04',
       'func f(flag:bool) *i32 { var n=1; var access=[ref# n](b:bool) => if b {raw n} else {raw n}; access#(flag) } // BAD',
       'func f(n:mut i32, flag:bool) *i32 { var access=[ref# n](b:bool) => if b {raw n} else {raw n}; access#(flag) }',
       'local|escape|lifetime|address')
reject('L04.owned-capture-slot-cannot-escape','callable','L04 S04',
       'func f() *i32 { var n=1; var access=[n]() => raw n; access#() } // BAD',
       'func f() i32 { var n=1; var access=[n]() => raw n; *access#() }',
       'local|escape|lifetime|address')
reject('L04.owned-capture-slot-ends-with-environment','callable','L04 S04',
       'func f() i32 {\nvar n=1; var access=[n]() => raw n; var p=access#(); drop access;\nreturn *p; // BAD\n}',
       'return n;',
       'ended|drop|lifetime|invalid')
run('L02.borrowed-capture-address-outlives-closure','callable','L02',main(
    'var n=1; var access=[ref# n]() => raw n; var p=access#(); drop access; *p=8; out(n);'),
    '8\n')
reject('L04.consumed-environment-address-cannot-escape','callable','L04 S04',
       RESOURCE+'func f() void {\nvar n=1; var own=Resource(2); var access=[move own,n]() => raw n;\n'
       'var p=(move access)(); // BAD\n}',
       'var p=access#();',
       'consum|escape|environment|lifetime')
run('L05.capture-target-not-alias','callable','L05',main('var n=1; ref# r=n; var c=[ref# r]() void => { r++; }; drop r; c#(); out(n);'),'2\n')
reject('L05.capture-ended-owner','callable','L05','func f() void { var n=1; var c=[ref n]() i32 => n; drop n; var x=c(); } // BAD','func f() void { var n=1; var c=[ref n]() i32 => n; var x=c(); }','drop|dangl|lifetime|invalid|ended|capture')
run('callable.context-dijkstra-signature','callable','G05 R05',main('var edge=Edge(8); out(cost(in edge,in e => e.distance));','''class Edge { pub var distance: i32; pub init(d: i32):distance(d) {} }
func cost<F: func(edge: in Edge) i32>(edge: in Edge, weight: in F) i32 { weight(in edge) }'''),'8\n')
run('callable.write-through-contract','callable','R05',main('var n=0; var c=[ref# n](x: i32) void=>{n+=x;}; repeat(mut c); out(n);','func repeat<F: func#(x: i32) void>(f: mut F) void { f#(10); f#(20); }'),'30\n')
reject('callable.in-cannot-write','callable','R05','func f<F: func#() void>(x: in F) void { x#(); } // BAD','func f<F: func#() void>(x: mut F) void { x#(); }','read.only|receiver|write|permission|in')
reject('callable.unsafe-contract','callable','G06','unsafe func bad(x:i32) i32 { x }\nfunc f() void { var cb: func(i32) i32=bad; } // BAD','func f() void { var cb: unsafe func(i32) i32=bad; }','unsafe|danger|contract|function|type')
reject('callable.unsafe-scope-is-lexical','callable','G06','unsafe func danger() void {}\nfunc f() void { unsafe { var c=() void=>{danger();}; } } // BAD','func f() void { unsafe { var c=() void=>{unsafe {danger();}}; } }','unsafe|danger|permission')

METHODS='''class Counter {
    var n: i32;
    pub init(v:i32):n(v) {}
    pub method get() *const i32 { raw n }
    pub method# get() *i32 { raw n }
    pub method# inc() void { n++; }
    pub static func zero() Counter { Counter(0) }
}'''
run('R01.receiver-overload','methods','R01',main('var c=Counter(1); var p=c.get#(); *p=7; out(*c.get());',METHODS),'7\n')
run('R01.receiver-marker-selects-overload-before-arguments','methods','R01',main(
    'var c=Counter(6); out(c.select(4)); out(c.select#(4)); out(c.value);',
    'class Counter { pub var value:i32; pub init(v:i32):value(v) {} '
    'pub method select(x:i32) i32 { value+x } '
    'pub method# select(x:i32) i32 { value+=x; value+100 } }'),'10\n110\n10\n')
for name,bad,good in [('missing-hash','c.inc();','c.inc#();'),('const-hash','const d=Counter(1); d.get#();','const d=Counter(1); var p=d.get();'),('static-hash','var d=Counter.zero#();','var d=Counter.zero();')]:
    reject('R02.'+name,'methods','R02',METHODS+f'\nfunc f() void {{ var c=Counter(1); {bad} }} // BAD',f'func f() void {{ var c=Counter(1); {good} }}','method|receiver|write|#|permission|overload|call')
reject('R02.no-auto-downgrade','methods','R02','class C { pub init() {} pub method read() i32 {1} }\nfunc f() void { var c=C(); var x=c.read#(); } // BAD','func f() void { var c=C(); var x=c.read(); }','method|receiver|#|overload|call')
reject('R03.mode-only-overload','methods','R03','func f(x: in i32) void {}\nfunc f(x: mut i32) void {} // BAD','func g(x: mut i32) void {}','overload|duplicate|mode|signature')
reject('R03.consume-only-overload','methods','R03','class C { #copy: disabled; method f() void {} move method f() void {} } // BAD','class C { #copy: disabled; method f() void {} move method g() void {} }','overload|duplicate|consume|signature|method')
run('R04.interface-receiver-modes','methods','R04',main('var c=Counter(2); access(mut c); out(*c.get());','''interface Access { method get() *const i32; method# get() *i32; }
'''+METHODS.replace('class Counter {','class Counter {\n    #implements: Access')+'\nfunc access<T: Access>(c: mut T) void { var p=c.get#(); *p=8; }'),'8\n')
run('R05.readonly-adapts-to-write-contract','callable','R05',main('var cb=() i32=>7; out(call(mut cb));','func call<F: func#() i32>(f: mut F) i32 { f#() }'),'7\n')

# Relocation-only swap: exercise both direct storage and independent allocations.
run('SW01.scalar-pointer','swap','SW01 SW07',main('var a=1; var b=2; core.swap(mut a,mut b); out(a); out(b); var p=raw a; var q=raw b; core.swap(mut p,mut q); out(*p); out(*q); core.swap(mut *p,mut *q); out(a); out(b);'),'2\n1\n1\n2\n1\n2\n',imports=('core',))
run('SW02.resource-no-deinit-during-swap','swap','SW02',main('var a=Resource(1); var b=Resource(2); core.swap(mut a,mut b); out(a.id+100); out(b.id+100);',TRACED),'102\n101\n1\n2\n',imports=('core',))
run('SW03.copy-hook-not-called','swap','SW03 SW12',main('var a=Counted(1); var b=Counted(2); core.swap(mut a,mut b); out(a.id+200); out(b.id+200);',COUNTED),'202\n201\n1\n2\n',imports=('core',))
array_a=','.join(str(i) for i in range(1024))
array_b=','.join(str(i+2000) for i in range(1024))
run('SW03.large-inline-array','swap','SW03 SW12',main(f'var a=[1024]i32{{{array_a}}}; var b=[1024]i32{{{array_b}}}; core.swap(mut a,mut b); out(a[0]); out(a[1023]); out(b[0]); out(b[1023]);'),'2000\n3023\n0\n1023\n',imports=('core',))
for copyable in ['enable','disabled']:
    for selfswap in [True,False]:
        decl=f'class Pinned {{\n    #copy: {copyable}\n    #move: disabled\n    pub init() {{}}\n}}\n'
        call='core.swap(mut a,mut a);' if selfswap else 'core.swap(mut a,mut b);'
        reject('SW04.pinned-'+copyable+('-self' if selfswap else '-distinct'),'swap','SW04',decl+f'func f(a: mut Pinned, b: mut Pinned) void {{ {call} }} // BAD','func f(a: mut Pinned, b: mut Pinned) void {}','movable|move|constraint|swap',imports=('core',))
run('SW05.dynamic-self-no-op','swap','SW05',main('var a=[2]Counted{Counted(1),Counted(2)}; var i=0; var p=raw a[0].id; core.swap(mut a[index(mut i)],mut a[index(mut i)]); out(i+100); out(*p+200);',COUNTED+'func index(n: mut i32) usize { n++; 0 }'),'102\n201\n2\n1\n',imports=('core',))
run('SW06.alias-target-not-handle','swap','SW06 SW07',main('var a=Resource(1); var b=Resource(2); ref# r=a; ref# s=b; var p=raw a; core.swap(mut r,mut s); out(r.id); out((*p).id); out(s.id);',RESOURCE),'2\n2\n1\n',imports=('core',))
reject('SW06.embedded-address-invalidated','swap','SW06',RESOURCE+'''func f() void {
    var a=Resource(1); var b=Resource(2); var p=raw a.id;
    core.swap(mut a,mut b);
    var n=*p; // BAD
}''','var n=a.id;','invalid|lifetime|ended|dangl|field|projection',imports=('core',))
run('SW08.box-address-stable','swap','SW08',main('var a=new Resource(1)!; var b=new Resource(2)!; var p=raw *a; core.swap(mut a,mut b); out((*p).id); out((*b).id); out((*a).id);',RESOURCE,result='!void'),'1\n1\n2\n',imports=('core',))
run('SW08.swap-payload-not-box','swap','SW08',main('var a=new Resource(1)!; var b=new Resource(2)!; var p=raw *a; core.swap(mut *a,mut *b); out((*p).id); out((*a).id); out((*b).id);',RESOURCE,result='!void'),'2\n2\n1\n',imports=('core',))
for name,body,good,reason in [('readonly','const a=1; var b=2; core.swap(mut a,mut b);','var a=1; var b=2; core.swap(mut a,mut b);','const|writ|mut|permission'),('temporary','var a=1; core.swap(mut a,mut (1+2));','var a=1; var b=2; core.swap(mut a,mut b);','temporary|position|place|mut'),('different-type','var a:i32=1; var b:i64=2; core.swap(mut a,mut b);','var a:i32=1; var b:i32=2; core.swap(mut a,mut b);','type|mut|match|constraint|deduc'),('uninitialized','var a:i32; var b=2; core.swap(mut a,mut b);','var a:i32=1; var b=2; core.swap(mut a,mut b);','uninitial|alive|initialized')]:
    reject('SW09.'+name,'swap','SW09','func f() void { '+body+' } // BAD','func f() void { '+good+' }',reason,imports=('core',))
add('SW10.unknown-overlap-not-global-exclusion','swap','SW10','check',unit('func f(a: *i32,b: *i32) void { core.swap(mut *a,mut *b); }',('core',)))
reject('SW11.private-intrinsic','swap','SW11','func f() void { var a=1; var b=2; unsafe { __vqr_slot_swap<i32>(raw a,raw b); } } // BAD','func f() void { var a=1; var b=2; core.swap(mut a,mut b); }','intrinsic|internal|private|unknown|undefined|reserved|not declared|not found',imports=('core',))
add('SW12.no-noalias','swap','SW12 C05','ir',unit('pub func alias(a: mut i32,b: mut i32) i32 { a=3; b+=a; b }\nfunc main() void { var x=1; alias(mut x,mut x); }'),patterns=[r'define[^\n]*alias'],forbidden=[r'\bnoalias\b'],ir_select=r'^define\b.*alias')

# Numeric, control, name, construction and tooling rules that are outside the
# original independent-audit IDs but inside the normative target spec.
run('numeric.wrap-and-bit-precedence','numeric','NUMERIC',main('var n:u8=250; n +%= 10; out(i32(n)); var flags=6; out(if flags & 2 == 2 {1}else{0}); var a:i8=7; var b:i8=3; out(i32(a+b));'),'4\n1\n10\n')
run('numeric.shift-bit-range-precedence','numeric','NUMERIC',main(
    'var flags=1 | 7 ^ 6 & 2 << 1; out(flags); '
    'var hits=0; for i in 7 & 3 ..= 1 << 2 { hits+=i; } out(hits); '
    'var calls=0; if 2 < next(mut calls) & 7 < 5 { out(calls); }',
    'func next(n: mut i32) i32 { n++; 3 }'),'3\n7\n1\n')
for name,decl,expr in [('unsigned-overflow','var n:u8=250;','n += 10;'),('signed-overflow','var n:i8=127;','n++;'),('zero-divide','var n=0;','var a=7/n;'),('wide-shift','var n=32;','var a=1<<n;'),('negative-shift','var n=-1;','var a=1<<n;'),('signed-div-overflow','var n:i32=-2147483648; var d:i32=-1;','var a=n/d;')]:
    # Get the value through a function to avoid accidentally testing only
    # compile-time rejection of a known constant expression.
    # Passing through a runtime function parameter avoids treating a valid
    # compile-time diagnostic as a failed runtime trap test.
    if name == 'unsigned-overflow':
        params, args, body = 'x:u8', '250', 'var n=x; n+=10;'
    elif name == 'signed-overflow':
        params, args, body = 'x:i8', '127', 'var n=x; n++;'
    elif name == 'signed-div-overflow':
        params, args, body = 'n:i32,d:i32', '-2147483648,-1', 'var a=n/d;'
    else:
        params, args, body = 'n:i32', {'zero-divide':'0','wide-shift':'32','negative-shift':'-1'}[name], expr
    add('numeric.trap-'+name,'numeric','NUMERIC','trap',unit(main(f'fail({args});', f'func fail({params}) void {{ {body} }}')),stdout='')
reject('numeric.no-promotion','numeric','NUMERIC','func f(a:i8,b:i32) i32 { a+b } // BAD','func f(a:i8,b:i32) i32 { i32(a)+b }','type|integer|convert|mixed|operand|promotion')
run('numeric.comparison-chain-once','numeric','NUMERIC',main('var n=0; out(if 0 < middle(mut n) < 3 {1}else{0}); out(n);','func middle(n:mut i32) i32 { n++; 2 }'),'1\n1\n')
run('control.match-qualified-and-value-pattern','control','CONTROL',main('out(f(Status.Ready)); out(g(7)); out(g(4));','''enum Status { Ready, Stopped }
comptime const LIMIT=7;
func f(x:Status) i32 { switch x { Status.Ready=>1, Status.Stopped=>2 } }
func g(x:i32) i32 { switch x { =LIMIT=>1, n=>n } }'''),'1\n1\n4\n')
run('control.for-ref-array-and-slice','control','CONTROL',main('var a=[3]i32{1,2,3}; for ref# x in a { x+=1; } var s=a[:]; for ref# x in s { x*=2; } for ref x in a { out(x); }'),'4\n6\n8\n')
run('control.for-ref-slice-parameter-in-place','control','CONTROL',main(
    'var a=[2]i32{8,9}; var target=first(a[:])? orelse { return; }; *target=12; out(a[0]);',
    'func first(s: []i32) ?*i32 { for ref# item in s { return some(raw item); } null }'),
    '12\n')
reject('control.for-ref-readonly-slice-permission','control','CONTROL',
       'func f(s: []const i32) void { for ref# item in s {} } // BAD',
       'func f(s: []const i32) void { for ref item in s { var observed=item; } }',
       'read.only|writable|permission')
reject('control.for-ref-dead-array-slice','control','CONTROL S04',
       'func f() void {\nvar a=[2]i32{1,2}; var s=a[:]; drop a;\nfor ref item in s {} // BAD\n}',
       'var ignored=0;',
       'ended|drop|lifetime|dangl')
run('control.labelled-cleanup','control','CONTROL D07',main('outer: for i in 0..3 { var a=Resource(i+1); for j in 0..2 { var b=Resource(10+j); if i==1 { break outer; } continue outer; } }',TRACED),'10\n1\n10\n2\n')
reject('control.no-break-value','control','CONTROL','func f() i32 { for { break 1; } } // BAD','func f() i32 { for { break; } 1 }','break|value|loop|expected',phase='removed')
reject('control.nonexhaustive-value-match','control','CONTROL','enum E { A,B }\nfunc f(x:E) i32 { switch x { E.A=>1 } } // BAD','func f(x:E) i32 { switch x { E.A=>1,E.B=>2 } }','exhaust|match|switch|missing')
run('control.unicode-and-tuple','control','CONTROL',main('var 数量=3; a,b := (数量,4); out(a+b);'),'7\n')
reject('control.short-binding-existing','control','CONTROL','func f() void { var x=1; x,y := (2,3); } // BAD','func f() void { var x=1; a,y := (2,3); }','binding|new|redecl|duplicate|already')
run('control.static-and-special-members','methods','CONTROL',main('var a=Counted(2); var b=a.copy(); out(b.id+200);',COUNTED),'102\n202\n2\n2\n')
run('methods.fallible-clone-of-noncopyable-owner','methods','CONTROL',main(
    'var a=Item(4); var b=a.clone()!; a.value=8; out(a.value); out(b.value);',
    'class Item { #copy: disabled; pub var value:i32; pub init(x:i32):value(x) {} '
    'pub clone() !Self { Self(value) } }',result='!void'),'8\n4\n')
reject('methods.clone-result-contract','methods','CONTROL',
    'class Item { pub init() {} pub clone() i32 { 1 } } // BAD',
    'class Item { pub init() {} pub clone() Self { Self() } }',
    'clone must return Self')

# Generator factory, optional yields, ownership of paused locals and close.
run('generator.lazy-close-exhaustion','generator','GENERATOR D07',main('var g=gen(); out(100); out(g.next#()? orelse 0); g.close#(); g.close#(); out(g.next#()? orelse 0);','generator gen() i32 { var r=Resource(1); defer {out(9);} yield 7; out(8); }\n'+TRACED),'100\n7\n9\n1\n0\n')
run('generator.optional-yield-not-end','generator','GENERATOR E06',main('var g=gen(); var first=g.next#(); out(if first==null {0}else{1}); out(first?? orelse -1); out(g.next#()?? orelse -1); out(if g.next#()==null {0}else{1});','generator gen() ?i32 { yield null; yield some(7); }'),'1\n-1\n7\n0\n')
run('generator.early-exit-owned-iterator','generator','GENERATOR M06',main('var g=gen(); for x in move g { out(x.id+100); break; }','generator gen() Resource { var guard=Resource(9); yield Resource(1); yield Resource(2); }\n'+TRACED),'101\n1\n9\n')
run('generator.drop-inside-pause','generator','GENERATOR D07',main('var g=gen(); out(g.next#()? orelse 0); drop g;','generator gen() i32 { var r=Resource(1); drop r; yield 8; }\n'+TRACED),'1\n8\n')
reject('generator.borrow-factory','generator','GENERATOR','generator f(x: in i32) i32 { yield x; } // BAD','generator f(x:i32) i32 { yield x; }','generator cannot retain an in or mut parameter',phase='removed')
reject('generator.yield-outside','generator','GENERATOR','func f() void { yield 1; } // BAD','func f() void {}','yield|generator',phase='removed')
add('tooling.alias-is-target-type','tooling','S05 TOOLING','hints',unit('func main() void { var x=1; ref# r=x; var y=r; }'),hints=[{'type':'i32'}],hint_types=['i32','i32','i32'])
add('tooling.hash-before-generic','tooling','R01 E09 TOOLING','format',unit(main('var c=C(); c.f#<i32>(); out(c.get());','class C { var n:i32; pub init():n(1) {} pub method# f<T>() void { n++; } pub method get() i32 {n} }'),trace=True),patterns=[r'f#<i32>\(\)'],stdout='2\n')
add('abi.independent-c-consumer','abi','ABI','cabi',unit('export "C" func vqr_square(x:i32) i32 { x*x }'),c_source='#include <stdint.h>\nextern int32_t vqr_square(int32_t);\nint main(void){return vqr_square(7)==49?0:1;}\n')
add('packages.same-package-multiple-files','packages','PACKAGE','project',unit(main('out(add(2,3));'),trace=True),files={'math.vqr':'package main;\nfunc add(a:i32,b:i32) i32 { a+b }\n'},entry='main::main',stdout='5\n')


# Additional orthogonal cases for ordinary language boundaries and error paths.
reject('syntax.old-reference-expression','syntax','SYNTAX','func f(x: in i32) void { var y=ref x; } // BAD','func f(x: in i32) void { ref y=x; }','reference expressions have been removed',phase='syntax')
reject('syntax.old-reference-short-binding','syntax','SYNTAX',
       'func f(x: mut i32) void { y := (ref# x); } // BAD',
       'func f(x: mut i32) void { ref# y=x; }',
       'writable reference expressions have been removed',phase='syntax')
run('positions.reading-fixed-alias-copies-its-target','positions','S05',main(
    'var x=1; ref# place=x; var copy=place; place=7; out(copy); out(x);'),'1\n7\n')
reject('syntax.old-special-copy','syntax','SYNTAX','class C { #copy: enable; func copy() Self { Self() } } // BAD','class C { #copy: enable; copy() Self { Self() } }','copy|special|method|func|expected',phase='removed')
reject('syntax.hash-after-generic','syntax','R02','class C { pub init() {} pub method# f<T>() void {} }\nfunc g() void { var c=C(); c.f<i32>#(); } // BAD','func g() void { var c=C(); c.f#<i32>(); }','#|generic|call|expected',phase='removed')
reject('syntax.bare-hash','syntax','R02','class C { pub init() {} pub method# f() void {} }\nfunc g() void { var c=C(); c.f#; } // BAD','func g() void { var c=C(); c.f#(); }','#|call|expected',phase='removed')
reject('positions.raw-readonly-owned-field','positions','S08','class C { var x:i32; pub init():x(1) {} method address() *i32 { raw x } } // BAD','class C { var x:i32; pub init():x(1) {} method address() *const i32 { raw x } }','const|readonly|read.only|permission|type|pointer')
run('positions.readonly-independent-pointer','positions','S05 C04',main('var n=1; var x=C(raw n); var p=x.address(); *p=4; out(n);','class C { var p:*i32; pub init(p:*i32):p(p) {} pub method address() *i32 {p} }'),'4\n')
run('parameters.move-copyable-int','parameters','G03',main('var x=1; var y=move x; out(y); x=2; out(x);'),'1\n2\n')
reject('parameters.value-rejects-noncopy-temporary','parameters','G03',RESOURCE+'func sink<T>(x:T) void {}\nfunc f() void {sink(Resource(1));} // BAD','func f() void {sink(1);}','copy|constraint|value|argument')
run('parameters.left-to-right','parameters','C05',main('var n=0; out(f(step(mut n),step(mut n))); out(n);','func step(n:mut i32) i32 { n++; n } func f(a:i32,b:i32) i32 {10*a+b}'),'12\n2\n')
run('parameters.receiver-before-args','parameters','C09',main('var a=C(1); var b=C(2); var p=raw a; (*p).set#(redirect(mut p,raw b)); out(a.n); out(b.n);','class C { pub var n:i32; pub init(v:i32):n(v) {} pub method# set(v:i32) void {n=v;} }\nfunc redirect(p:mut *C,q:*C) i32 {p=q;9}'),'9\n2\n')
reject('drop.parameter-ended','cleanup','D07','func f(x:mut i32) void { drop x; x=4; } // BAD','func f(x:mut i32) void { x=4; drop x; }','drop|ended|dead|lifetime|binding')
run('drop.borrow-parameter-not-target','cleanup','D07',main('var n=1; f(mut n); out(n);','func f(x:mut i32) void { x=3; drop x; }'),'3\n')
run('drop.borrowed-target-alias-survives','cleanup','D07',main(
    'var n=1; update(mut n); out(n);',
    'func update(x:mut i32) void { ref# a=x; var p=raw x; drop x; a+=1; *p+=2; }'),'4\n')
reject('drop.loop-back-cannot-revive-outer-binding','cleanup','D07',
       'func f(flag:bool) void { var x:i32; for flag { x=1; drop x; } } // BAD',
       'func f(flag:bool) void { for flag { var x=1; drop x; } }','drop|ended|loop|binding')
run('drop.all-paths-end','cleanup','D07',main('f(true); f(false);','func f(flag:bool) void { var x=Resource(1); if flag {drop x;} else {drop x;} var x=Resource(2); }\n'+TRACED),'1\n2\n1\n2\n')
reject('signals.discard-error-result','signals','E03','func f() void { failure(); } // BAD\nfunc failure() !i32 {ok(1)}','func f() void { var x=failure()! catch 0; }','discard|unused|error|result|handle')
reject('signals.no-compatible-return-channel','signals','E03','func f(x:?i32) i32 {x?} // BAD','func f(x:?i32) ?i32 {x?}','missing|optional|return|propagat|signal')
reject('signals.error-cannot-be-missing','signals','E03',ERROR+'func f(x:!i32) ?i32 {x!} // BAD','func f(x:!i32) !i32 {x!}','error|result|return|propagat|signal')
run('signals.normal-null-not-outer-missing','signals','E06',main('out(if f(some(User(null)))==null {1}else{0}); out(f(null)? orelse -1);','class User { pub var age:?i32; pub init(x:?i32):age(x) {} } func f(u:in ?User) ?i32 {u?.age orelse some(7)}'),'1\n7\n')
run('signals.error-before-missing-handler','signals','E06',main('out(f(null)); out(f(some(2)));','''func g() !i32 {return TestError.Bad;}
func f(x:?i32) i32 {x? orelse g()! catch -1}
'''+ERROR),'-1\n2\n')
run('signals.dynamic-self-move-other-slot','ownership','A02',main('var x=Resource(1); var y=Resource(2); var p=raw y; *p=move x; out(y.id+100);',TRACED),'2\n101\n1\n')
reject('callable.write-mark-required','callable','L01','func f() void {var n=1; var c=[ref# n]() void=>{n++;}; c();} // BAD','func f() void {var n=1; var c=[ref# n]() void=>{n++;}; c#();}','write|writable|receiver|#|call')
reject('callable.copy-capture-noncopy','callable','G05',RESOURCE+'func f() void {var x=Resource(1); var c=[x]() i32=>x.id;} // BAD','func f() void {var x=Resource(1); var c=[ref x]() i32=>x.id;}','copy|capture|constraint')
run('callable.mutable-owned-capture','callable','L01',main('var n=1; var c=[n]() i32=>{n++;n}; out(c#()); out(c#()); out(n);'),'2\n3\n1\n')
reject('methods.embed-ambiguity','methods','R04','''class A {pub init() {} pub method read() i32 {1}}
class B {pub init() {} pub method read() i32 {2}}
class C {pub embed a:A; pub embed b:B; pub init():a(A()),b(B()) {}}
func f() i32 {var c=C(); c.read()} // BAD''','func f() i32 {var c=C(); c.a.read()}','ambig|candidate|embed|overload')
run('methods.static-func-no-receiver','methods','R01',main('var c=C.zero(); out(c.get());','class C {var n:i32; pub init(n:i32):n(n) {} pub static func zero() C {C(0)} pub method get() i32 {n}}'),'0\n')
run('numeric.unsigned-shift-wrap','numeric','NUMERIC',main('var n:u8=129; n <<%= 1; out(i32(n));'),'2\n')
run('numeric.ordered-range-bounds','control','CONTROL',main('var n=0; for i in 1..3 {n+=i;} out(n); n=0; for i in 1..=3 {n+=i;} out(n);'),'3\n6\n')
reject('control.for-ref-rejects-value-iterator','control','CONTROL','generator items() i32 {yield 1;}\nfunc f() void {for ref x in items() {var n=x;}} // BAD','func f() void {for x in items() {var n=x;}}','ref|iterat|place|position|value')
run('control.optional-borrow-pattern','control','CONTROL S07',main('var x:?i32=some(2); if let some(ref# r)=x {r+=3;} out(x? orelse -1);'),'5\n')
reject('control.switch-alternative-binding-set','control','CONTROL','enum E {A(i32),B(i32)}\nfunc f(x:E) i32 {switch x { E.A(a),E.B(b)=>a }} // BAD','func f(x:E) i32 {switch x { E.A(a),E.B(a)=>a }}','pattern|binding|alternative|name|match')
run('generator.close-before-start','generator','GENERATOR',main('var g=gen(Resource(1)); g.close#(); out(g.next#()? orelse 0);','generator gen(r:move Resource) i32 {out(99);yield r.id;}\n'+TRACED),'1\n0\n')
add('tooling.callable-context-contract','tooling','TOOLING G05 R05','callables',unit('''
class Edge {pub var distance:i32; pub init(d:i32):distance(d) {}}
func cost<F:func(edge:in Edge) i32>(edge:in Edge,weight:in F) i32 {weight(in edge)}
func f() void {var e=Edge(3);var n=cost(in e,in edge=>edge.distance);}
'''),contexts=[{'argument':1,'receiver':'in','passing':'in','result':'i32','parameters':[{'name':'edge','type':'in Edge'}]}])


# Ratified member-selector and unified for syntax. These target tests are
# deliberately independent of the current implementation and preserve old
# ownership, permission and cleanup oracles.
DOT_CLASS = '''class DotCounter {
    pub var n:i32;
    pub init(n:i32):n(n) {}
    pub method get() i32 { n }
    pub method# edit() void { n++; }
    pub method asPtr(extra:i32) i32 { n+extra }
}'''
run('positions.dot-pointer-methods','positions','S05 C04',main(
    'var x=DotCounter(3); const p=raw x; p.edit#(); out(p.get()); out((*p).get()); var q=raw p.n; *q+=2; out(x.n);',DOT_CLASS),'4\n4\n6\n')
run('positions.dot-pointer-evaluation-once','positions','S05',main(
    'var x=DotCounter(3); var calls=0; once(mut calls,raw x).n+=2; out(calls); out(x.n);',
    DOT_CLASS+'func once(c:mut i32,p:*DotCounter) *DotCounter { c++; p }'),'1\n5\n')
run('positions.dot-box-own-member-and-payload','positions','S06 C04',main(
    'var b=new DotCounter(3)!; b.edit#(); out(b.get()); out((*b).get()); out((*b).asPtr(2)); var p=b.asPtr(); out(p.get());',
    DOT_CLASS,result='!void'),'4\n4\n6\n4\n')
reject('positions.dot-box-shadow-no-fallback','positions','S06',
       DOT_CLASS+'\nfunc f(b: in ^DotCounter) i32 { b.asPtr(2) } // BAD',
       'func f(b: in ^DotCounter) i32 { (*b).asPtr(2) }','argument|overload|method|parameter|match')
reject('positions.dot-readonly-pointer','positions','C04',
       DOT_CLASS+'\nfunc f(p:*const DotCounter) void { p.n=3; } // BAD',
       'func f(p:*const DotCounter) void { var n=p.n; }','read.only|writ|const|permission')
reject('positions.dot-readonly-box','positions','C04',
       DOT_CLASS+'\nfunc f(b:in ^DotCounter) void { b.edit#(); } // BAD',
       'func f(b:in ^DotCounter) void { var n=b.get(); }','read.only|writ|const|permission')
reject('positions.dot-no-whole-value-conversion','positions','S05',
       DOT_CLASS+'\nfunc take(c:in DotCounter) void {}\nfunc f(p:*DotCounter) void { take(p); } // BAD',
       'func f(p:*DotCounter) void { take(*p); }','type|convert|argument|pointer')
run('positions.dot-field-borrow','positions','S05',main(
    'var x=DotCounter(2); var p=raw x; inc(mut p.n); ref# r=p.n; r++; out(x.n);',
    DOT_CLASS+'func inc(n:mut i32) void { n++; }'),'4\n')
run('positions.dot-chain-and-tuple','positions','S05',main(
    'var pair=(3,4); var p=raw pair; var pp=raw p; (*pp).0++; out(p.0); var x=DotCounter(8); var link=Link(raw x); var pl=raw link; pl.next.edit#(); out(pl.next.n);',
    DOT_CLASS+'class Link { pub var next:*DotCounter; pub init(p:*DotCounter):next(p) {} }'),'4\n9\n')
run('positions.dot-pointer-offset-name','positions','S05',main(
    'var x=Offset(8); var p=raw x; out(p.offset); var y=Method(9); var q=raw y; out(q.offset());',
    'class Offset {pub var offset:i32; pub init(x:i32):offset(x) {}} '
    'class Method {var n:i32; pub init(x:i32):n(x) {} pub method offset() i32 {n}}'),'8\n9\n')
run('positions.dot-optional-raw','positions','S05',main(
    'var x=DotCounter(7); var opt=some(raw x); out(opt?.n orelse 0); out(opt?.get() orelse 0);',
    DOT_CLASS),'7\n7\n')
reject('positions.dot-box-two-layers','positions','S06',
       DOT_CLASS+'\nfunc f(b:in ^^DotCounter) i32 { b.get() } // BAD',
       'func f(b:in ^^DotCounter) i32 { (*b).get() }','pointer|derefer|member|method')
reject('positions.dot-box-shadow-field','positions','S06',
       'class Fields {pub var asPtr:i32; pub init():asPtr(3) {}}\nfunc f(b:in ^Fields) i32 { b.asPtr } // BAD',
       'func f(b:in ^Fields) i32 { (*b).asPtr }','member|method|asPtr')
run('control.for-condition','control','SYNTAX',main(
    'var n=0; for n<3 { n++; } for (n<5) { n++; } out(n);'),'5\n')
run('control.for-block-condition','control','SYNTAX',main(
    'var n=0; var checks=0; for ({ checks++; n<3 }) { n++; } out(n); out(checks);'),'3\n4\n')
run('control.for-step-on-continue','control','SYNTAX',main(
    'var n=0; for var i=0; i<5; i++ { if i<3 { continue; } n+=i; } out(n);'),'7\n')
run('control.for-omitted-header','control','SYNTAX',main(
    'var n=0; for ;; { n++; if n==3 {break;} } for ;n<5; {n++;} for var i=0;;i++ {if i==2 {break;} n++;} out(n);'),'7\n')
run('control.for-labelled-cleanup','control','SYNTAX',main(
    'var n=0; outer: for n<3 { n++; defer out(n); for { continue outer; } } out(n);'),'1\n2\n3\n3\n')
reject('syntax.removed-while-loop','syntax','SYNTAX',
       'func f(flag:bool) void {\n    while flag {} // BAD\n}',
       '    for flag {}',"expected ';' after expression",phase='syntax')
reject('control.for-nonbool','control','SYNTAX',
       'func f() void { for 1 {} } // BAD',
       'func f() void { for true {break;} }','bool|condition|type')
run('syntax.while-ordinary-identifier','syntax','SYNTAX',main('var while=5; out(while);'),'5\n')


# Approved A-E decisions: real moves of Copyable values, unrestricted finite
# wrapper nesting, consuming Box receivers, pattern loops, binding catch-alls.
run('move.copyable-custom-no-copy','ownership','G03 A02',main(
    'var x=Counted(2); var y=move x; out(y.id+200);',COUNTED),'202\n2\n')
run('move.copyable-self-no-copy','ownership','A02',main(
    'var x=Counted(2); x=move x; out(x.id+200);',COUNTED),'202\n2\n')
reject('move.copyable-source-invalid','ownership','G03',
       'func f() i32 { var x=1; var y=move x; x } // BAD',
       'func f() i32 { var x=1; var y=move x; y }','moved|uninitial|invalid|alive|ownership')
reject('move.pointer-source-invalid','ownership','C04',
       'func f() i32 { var x=1; var p=raw x; var q=move p; *p } // BAD',
       'func f() i32 { var x=1; var p=raw x; var q=move p; *q }','moved|uninitial|invalid|alive|ownership')
PINNED_COPYABLE = 'class P { #copy: enable; #move: disabled; pub init() {} }\n'
# Do not construct P on the stack: the current fixed-address constructor
# requires new, which would mask the Move eligibility diagnostic.
reject('move.pinned-copyable','ownership','G03 SW04',
       PINNED_COPYABLE+'func f(p: move P) void {} // BAD',
       'func f(p: in P) void {}','move parameter requires an owning, movable type')
reject('move.pinned-copyable-instantiation','generics','G03',
       PINNED_COPYABLE+'func take<T>(p: move T) void {}\nfunc f(p: in P) void { take<P>(move p); } // BAD',
       'func f(p: in i32) void { var n=p; take<i32>(move n); }',
       'move parameter requires an owning, movable type')
run('move.copyable-consume-field','ownership','G03 M01',main(
    'var h=Holder(7); out((move h).take()); h=Holder(9); out((move h).take());',
    'class Holder { var n: i32; pub init(x: i32):n(x) {} pub move method take() i32 { move self.n } }'),
    '7\n9\n')
run('syntax.direct-wrapper-signature','syntax','SYNTAX',main(
    'out(f()!? orelse 0 catch -1); var x:???i32=some(some(some(4))); out(x??? orelse 0);',
    'func f() !?i32 { ok(some(3)) }'),'3\n4\n')
run('syntax.direct-wrapper-field','syntax','SYNTAX',main(
    'var c=C(); out(c.value!? orelse 0 catch -1);',
    'class C { pub var value: !?i32; pub init():value(ok(some(5))) {} }'),'5\n')
run('ownership.box-consume-explicit','ownership','S06 M01',main(
    'var box=new Resource(3)!; var x=(move box).intoInner(); out(x.id+100);',TRACED,result='!void'),'103\n3\n')
run('ownership.box-consume-fresh-temporary','ownership','S06 M01',main(
    'var x=(new Resource(8)!).intoInner(); out(x.id+100);',TRACED,result='!void'),'108\n8\n')
reject('ownership.box-consume-borrowed-inner','ownership','S06 M01',
       'func f(b:mut ^^i32) i32 { b.intoInner().intoInner() } // BAD',
       'func f(b:move ^^i32) i32 { (move b).intoInner().intoInner() }','move|consum|owner|receiver')
reject('ownership.box-consume-implicit','ownership','S06 M01',
       'func f() !i32 { var box=new i32(3)!; box.intoInner() } // BAD',
       'func f() !i32 { var box=new i32(3)!; (move box).intoInner() }','move|consum|owner|receiver')
run('control.for-let-continue-cleanup','control','SYNTAX',main(
    'var n=0; for let some(i)=next(mut n) { defer out(i); if i==2 {continue;} out(i+10); } out(n);',
    'func next(n:mut i32) ?i32 {if n==3 {return null;} n++; some(n)}'),'11\n1\n2\n13\n3\n3\n')
run('control.for-let-failed-match','control','SYNTAX',main(
    'var n=0; for let some(x)=next(mut n) { out(x); } out(n);',
    'func next(n:mut i32) ?i32 {n++; null}'),'1\n')
run('control.for-let-label-and-owned-mismatch','control','SYNTAX D07',main('''
    var attempts=0;
    outer: for let Step.More(item)=next(mut attempts) {
        defer out(item.id+200);
        for { out(item.id+100); continue outer; }
    }
    out(attempts+300);
''',TRACED+'''
enum Step { More(Resource), End(Resource) }
func next(attempts:mut i32) Step {
    attempts++;
    if attempts<=3 { return Step.More(Resource(attempts)); }
    Step.End(Resource(90+attempts))
}
'''),'101\n201\n1\n102\n202\n2\n103\n203\n3\n94\n304\n')
run('control.for-let-irrefutable','control','SYNTAX',main(
    'var n=0; for let value={ n++; n } { out(value); if value==2 { break; } } out(n);'),
    '1\n2\n2\n')
run('control.for-let-reference-permission','control','SYNTAX',main('''
    var item:?i32=some(2);
    for let some(ref# value)=item { value++; break; }
    for let some(ref value)=item { out(value); break; }
'''),'3\n')
reject('control.for-let-binding-scope','control','SYNTAX',
       'func f(x:?i32) i32 { for let some(v)=x {break;} v } // BAD',
       'func f(x:?i32) i32 { for let some(v)=x {return v;} 0 }','unknown|undefined|scope|name|binding')
run('control.switch-binding-exhaustive','control','SYNTAX',main(
    'out(f(0)); out(f(7));','func f(x:i32) i32 { switch x {0=>1, value=>value+2} }'),'1\n9\n')
run('syntax.raw-grouping-equivalent','syntax','SYNTAX',main(
    'var n=3; var p=raw n; var tight=raw(*p); var spaced=raw (*p); '
    '*tight=7; out(*spaced); *spaced=9; out(*tight);'),'7\n9\n')
reject('syntax.raw-grouped-temporary','syntax','SYNTAX',
       'func f() *const i32 { raw(1) } // BAD',
       'func f(n: in i32) *const i32 { raw(n) }','existing storage location')
reject('syntax.comptime-var-global','syntax','SYNTAX',
       'comptime var n=1; // BAD\nfunc f() i32 {n}',
       'comptime const n=1;','compile-time bindings require',phase='syntax')
reject('syntax.comptime-var-local','syntax','SYNTAX',
       'func f() i32 {comptime var n=1; n} // BAD',
       'func f() i32 {comptime const n=1; n}','comptime|const|var|expected',phase='removed')

VALUE_ANCHOR = '''
class ValueAnchor {
    #copy: enable;
    #move: disabled;
    pub var n:i32;
    var address:?*const i32;
    pub init(value:i32): n(value), address(null) { address=some(raw n); }
    copy() Self { out(n+200); Self(n) }
    pub method id() i32 { if address.unwrap() == raw n { n } else { -1 } }
    deinit() { out(self.id()+100); }
}
func observe(value:ValueAnchor, marker:i32) void {
    out(value.id());
    value.n++;
    out(marker);
}
func nextMarker() i32 { out(50); 9 }
class ValueCalls {
    pub static func observe(value:ValueAnchor, marker:i32) void {
        out(value.id());
        value.n++;
        out(marker);
    }
}
'''
run('aggregate.value-parameter-final-slot','ownership','G02 AGGREGATE',main(
    'var source=ValueAnchor(7); observe(source,nextMarker()); out(source.id()); '
    'ValueCalls.observe(ValueAnchor(5),nextMarker());',
    VALUE_ANCHOR),'207\n50\n7\n9\n108\n7\n50\n5\n9\n106\n107\n')
run('aggregate.value-parameter-native-function-value','ownership','G02 AGGREGATE',main(
    'var source=ValueAnchor(7); var f:func(ValueAnchor,i32) void=observe; '
    'f(source,nextMarker()); f(ValueAnchor(5),nextMarker());',
    VALUE_ANCHOR),'207\n50\n7\n9\n108\n50\n5\n9\n106\n107\n')
run('aggregate.value-parameter-failure-cleanup','ownership','G02 AGGREGATE',main(
    'call()! catch {out(90);};',
    VALUE_ANCHOR+ERROR+'''
    func fail() !i32 { out(50); TestError.Bad }
    func call() !void {
        var source=ValueAnchor(7);
        observe(source,fail()!);
        observe(ValueAnchor(5),nextMarker());
        return;
    }
    '''),'207\n50\n107\n107\n90\n')
run('aggregate.value-parameter-nested-copy-final-slot','ownership','G02 AGGREGATE',main(
    'var source=ValueBundle{item:ValueAnchor(7)}; consume(source); out(source.item.id());',
    VALUE_ANCHOR+'''
    class ValueBundle { pub var item:ValueAnchor; }
    func consume(value:ValueBundle) void {out(value.item.id()); value.item.n++;}
    '''),'207\n7\n108\n7\n107\n')
reject('aggregate.value-parameter-noncopyable','ownership','G02 AGGREGATE',
       RETURN_ANCHOR+'func consume(value:ReturnAnchor) void {} // BAD',
       'func consume(value:in ReturnAnchor) void {}',
       'Value parameter requires a Copyable type',trace=True)

run('aggregate.value-parameter-constructor-and-receiver','ownership','G02 AGGREGATE',main(
    'var source=ValueAnchor(7); var receiver=Holder(source,nextMarker()); '
    'selectReceiver(raw receiver).show(ValueAnchor(5),nextMarker()); out(source.id());',
    VALUE_ANCHOR+'''
    class Holder {
        var saved:i32;
        pub init(position:ValueAnchor, marker:i32):saved(position.id()) {out(marker);}
        pub method show(position:ValueAnchor, marker:i32) i32 {
            out(saved); out(position.id()); out(marker); 0
        }
    }
    func selectReceiver(p:*Holder) *Holder { out(60); p }
    '''),'207\n50\n9\n107\n60\n50\n7\n5\n9\n105\n7\n107\n')

DEFER_VALUE_ANCHOR = '''
class DeferredValue {
    #copy: enable;
    #move: disabled;
    pub var n:i32;
    var address:usize;
    pub init(value:i32): n(value),address(0) {address=mmio.addressOf<i32>(raw n);}
    copy() Self {out(n+200); Self(n)}
    pub method# id() i32 {if address == mmio.addressOf<i32>(raw n) {n} else {-1}}
    deinit() {out(self.id#()+100);}
}
func show(value:DeferredValue, marker:i32) void {out(value.id#()); out(marker); value.n++;}
func laterMarker() i32 {out(50); 9}
'''
run('aggregate.value-parameter-deferred-direct-and-indirect','cleanup','G02 D02 D07',main(
    'var source=DeferredValue(7); var action:func(DeferredValue,i32) void=show; '
    '{ defer show(source,laterMarker()); defer action(DeferredValue(5),laterMarker()); source.n=8; out(60); } '
    'out(source.id#());', DEFER_VALUE_ANCHOR),
    '207\n50\n50\n60\n5\n9\n106\n7\n9\n108\n8\n108\n',imports=('mmio',))

run('aggregate.value-parameter-defer-failed-registration','cleanup','G02 D07',main(
    'attempt()! catch {out(90);};', DEFER_VALUE_ANCHOR+ERROR+'''
    func fail() !i32 {out(50); TestError.Bad}
    func attempt() !void {
        defer out(70);
        defer show(DeferredValue(5),fail()!);
        return;
    }
    '''), '50\n105\n70\n90\n',imports=('mmio',))

reject('aggregate.value-parameter-defer-generator-frame','cleanup','G02 D07',
       'class PinnedValue { #move: disabled; pub var n:i32; }\n'
       'func consume(value:PinnedValue) void {}\n'
       'generator producer() i32 {\ndefer consume(PinnedValue{n:1});\nyield 9; // BAD\n}',
       'return;', 'immovable deferred Value argument cannot remain active across yield')

run('aggregate.value-parameter-defer-loop-exits','cleanup','G02 D07',main(
    'outer: for i in 1..=2 { { defer show(DeferredValue(i),i); '
    'if i==1 {continue outer;} break outer; } } out(60);',
    DEFER_VALUE_ANCHOR),'1\n1\n102\n2\n2\n103\n60\n',imports=('mmio',))

run('aggregate.value-parameter-generator-scoped-defer','cleanup','G02 D07 GENERATOR',main(
    'var g=produce(); out(g.next#()? orelse 0); var resumed=move g; '
    'out(resumed.next#()? orelse 0); resumed.close#(); '
    'var closed=produce(); out(closed.next#()? orelse 0); closed.close#();',
    DEFER_VALUE_ANCHOR+'''
    generator produce() i32 {
        { defer show(DeferredValue(5),8); out(40); }
        yield 60;
        { defer show(DeferredValue(7),9); out(70); }
    }
    '''),'40\n5\n8\n106\n60\n70\n7\n9\n108\n0\n40\n5\n8\n106\n60\n',imports=('mmio',))

run('aggregate.value-parameter-closure-final-slot','ownership','G02 AGGREGATE',main(
    'var source=ValueAnchor(7); var base=40; '
    'var action=[base](value:ValueAnchor, marker:i32) void => {out(base+value.id()); value.n++; out(marker);}; '
    'action(source,nextMarker()); action(ValueAnchor(5),nextMarker()); '
    'var plain:func(ValueAnchor,i32) void=(value,marker)=>{out(value.id()); out(marker);}; '
    'plain(ValueAnchor(3),nextMarker());',
    VALUE_ANCHOR),'207\n50\n47\n9\n108\n50\n45\n9\n106\n50\n3\n9\n103\n107\n')

VALUE_INTERFACE = '''
interface ValueObserver {
    method observe(item:ValueAnchor, marker:i32) void;
}
class ValueReceiver {
    #implements: ValueObserver
    pub var base:i32;
    pub method observe(item:ValueAnchor, marker:i32) void {out(base+item.id()); item.n++; out(marker);}
}
func callDynamic(receiver:*const ValueObserver, item:in ValueAnchor) void {
    receiver.observe(item,nextMarker());
    receiver.observe(ValueAnchor(5),nextMarker());
}
'''
run('aggregate.value-parameter-dynamic-final-slot','ownership','G02 AGGREGATE',main(
    'var source=ValueAnchor(7); var receiver=ValueReceiver{base:40}; '
    'var erased:*const ValueObserver=raw receiver; callDynamic(erased,in source); out(source.id());',
    VALUE_ANCHOR+VALUE_INTERFACE),'207\n50\n47\n9\n108\n50\n45\n9\n106\n7\n107\n')

run('aggregate.value-parameter-dynamic-failed-argument','cleanup','G02 D07',main(
    'var receiver=ValueReceiver{base:40}; var erased:*const ValueObserver=raw receiver; attempt(erased)! catch {out(90);};',
    VALUE_ANCHOR+VALUE_INTERFACE+ERROR+'''
    func fail() !i32 {out(50); TestError.Bad}
    func attempt(receiver:*const ValueObserver) !void {
        receiver.observe(ValueAnchor(5),fail()!);
        return;
    }
    '''),'50\n105\n90\n')

reject('aggregate.value-parameter-lambda-rejects-noncopyable','ownership','G02 AGGREGATE',
       RETURN_ANCHOR+'func f() void {\nvar action=(item:ReturnAnchor) void => {}; // BAD\n}',
       'var action=(item:in ReturnAnchor) void => {};',
       'Value parameter requires a Copyable type',trace=True)

run('aggregate.value-parameter-generator-defer-failed-registration','cleanup','G02 D07 GENERATOR',main(
    'var g=produce(); out(g.next#()? orelse 0); var moved=move g; moved.close#();',
    DEFER_VALUE_ANCHOR+ERROR+'''
    func fail() !i32 {out(50); TestError.Bad}
    func missing() ?i32 {out(55); null}
    generator produce() i32 {
        { defer show(DeferredValue(5),fail()!); } catch {out(90);};
        { defer show(DeferredValue(missing()?),9); } orelse {out(95);};
        yield 60;
    }
    '''),'50\n105\n90\n55\n95\n60\n',imports=('mmio',))

DYNAMIC_RETURN_FACTORY = CATCH_RETURN_PACKET+'''
interface PacketFactory {
    method single(marker:i32) ReturnPacket;
    method build(fail:bool) !CatchPacket;
}
class PacketMaker {
    pub var base:i32;
    pub method single(marker:i32) ReturnPacket { ReturnPacket{item:ReturnAnchor(base+marker)} }
    pub method build(fail:bool) !CatchPacket {
        CatchPacket{first:ReturnAnchor(base), second:ReturnAnchor(checkValue(fail)!)}
    }
}
class EmbeddedFactory {
    #implements: PacketFactory
    pub var padding:i32;
    pub embed maker:PacketMaker;
}
func factory(p:*const PacketFactory) *const PacketFactory { out(1); p }
func marker() i32 { out(2); 3 }
'''
run('aggregate.return-dynamic-embedded-slot-and-catch','result-location','AGGREGATE',main(
    'var maker=EmbeddedFactory{padding:99,maker:{base:7}}; var p:*const PacketFactory=raw maker; '
    '{ var single=factory(p).single(marker()); out(single.item.id()); } '
    'recover(p,false); recover(p,true);',
    DYNAMIC_RETURN_FACTORY+'''
    func recover(p:*const PacketFactory, fail:bool) void {
        var packet=p.build(fail)! catch {
            out(90);
            CatchPacket{first:ReturnAnchor(9),second:ReturnAnchor(10)}
        };
        out(packet.first.id()); out(packet.second.id());
    }
    '''),'1\n2\n10\n110\n7\n8\n50\n108\n107\n107\n90\n9\n10\n50\n110\n109\n')
reject('aggregate.return-dynamic-requires-placement','result-location','AGGREGATE',
       DYNAMIC_RETURN_FACTORY+'func bad(p:*const PacketFactory) void { p.single(7); } // BAD',
       'func bad(p:*const PacketFactory) void { var item=p.single(7); }',
       'requires a final construction slot',trace=True)

run('aggregate.return-closure-slot-and-catch','result-location','AGGREGATE',main(
    'var base=7; var make=[base](fails:bool) !CatchPacket => { '
    'if fails { return CatchPacket{first:ReturnAnchor(base),second:ReturnAnchor(checkValue(true)!)}; } '
    'CatchPacket{first:ReturnAnchor(base),second:ReturnAnchor(checkValue(false)!)} }; '
    '{ var packet=make(false)!; out(packet.first.id()); out(packet.second.id()); } '
    '{ var packet=make(true)! catch {out(90); CatchPacket{first:ReturnAnchor(9),second:ReturnAnchor(10)}}; '
    'out(packet.first.id()); out(packet.second.id()); }',
    CATCH_RETURN_PACKET,result='!void'),'7\n8\n50\n108\n107\n107\n90\n9\n10\n50\n110\n109\n')
run('aggregate.return-contextual-lambda-final-slot','result-location','AGGREGATE',main(
    'var build:func(i32) ReturnPacket=(n)=> {item:ReturnAnchor(n)}; '
    'var packet=build(7); out(packet.item.id());',RETURN_ANCHOR),'7\n107\n')
reject('aggregate.return-closure-failure-requires-propagation','result-location','AGGREGATE',
       CATCH_RETURN_PACKET+'func bad(base:i32) !void {\n'
       'var build=[base]() !CatchPacket => CatchPacket{first:ReturnAnchor(base),second:ReturnAnchor(8)};\n'
       'var packet=build(); // BAD\nreturn;\n}',
       'var packet=build()!;', 'fallible immovable aggregate calls require postfix',trace=True)

run('aggregate.return-pinned-constructor-and-copy','result-location','AGGREGATE',main(
    'var source=make(); var copy=source; var returned=copyOf(in source); '
    'var wrapper=Wrapper{item:source}; var initialized=Initialized(in source); '
    'out(copy.id()); out(returned.id()); out(wrapper.item.id()); out(initialized.item.id()); out(source.id());',
    VALUE_ANCHOR+'''
    class Wrapper { pub var item:ValueAnchor; }
    class Initialized { pub var item:ValueAnchor; pub init(source:in ValueAnchor):item(source) {} }
    func make() ValueAnchor { ValueAnchor(7) }
    func copyOf(source:in ValueAnchor) ValueAnchor { source }
    '''),'207\n207\n207\n207\n7\n7\n7\n7\n7\n107\n107\n107\n107\n107\n')

FALLIBLE_PINNED_INIT = RETURN_ANCHOR+ERROR+'''
func checked(fail:bool) !i32 { if fail {return TestError.Bad;} 8 }
class FromInit {
    pub var first:ReturnAnchor;
    pub var second:ReturnAnchor;
    pub init(fail:bool) !void : first(ReturnAnchor(7)), second(ReturnAnchor(checked(fail)!)) { return; }
    pub init(x:i32,y:i32) : first(ReturnAnchor(x)),second(ReturnAnchor(y)) {}
    deinit() {out(50);}
}
func recover(fail:bool) FromInit {
    FromInit(fail)! catch (err) {
        if err==TestError.Bad {out(90);}
        FromInit(9,10)
    }
}
'''
run('aggregate.return-fallible-pinned-constructor-final-slot','result-location','AGGREGATE',main(
    'use(false); use(true);',
    FALLIBLE_PINNED_INIT+'''
    func use(fail:bool) void {
        var object=recover(fail);
        out(object.first.id()); out(object.second.id());
    }
    '''),'7\n8\n50\n108\n107\n107\n90\n9\n10\n50\n110\n109\n')
run('aggregate.return-pinned-constructor-error-propagates','result-location','AGGREGATE',main(
    'use()! catch {out(90);};',
    FALLIBLE_PINNED_INIT+'''
    func use() !void { var object=FromInit(true)!; out(object.first.id()); return; }
    '''),'107\n90\n')
reject('aggregate.return-pinned-constructor-requires-postfix','result-location','AGGREGATE',
       FALLIBLE_PINNED_INIT+'func bad() !void {\nvar object=FromInit(false); // BAD\nreturn;\n}',
       'var object=FromInit(false)!;', "fallible immovable constructors require postfix",trace=True)
reject('aggregate.assign-pinned-copy-replacement-still-rejected','ownership','AGGREGATE',
       VALUE_ANCHOR+'func bad() void { var source=ValueAnchor(1); var target=ValueAnchor(2);\n'
       'target=source; // BAD\n}',
       'target.n=source.n;', 'copying this immovable value requires a final construction slot',trace=True)
run('aggregate.return-pinned-constructor-partial-fields-unwind-in-reverse','result-location','AGGREGATE',main(
    'use()! catch {out(90);};',
    FALLIBLE_PINNED_INIT+'''
    class Envelope {
        pub var first:ReturnAnchor;
        pub var middle:ReturnAnchor;
        pub var last:FromInit;
        pub init() !void : first(ReturnAnchor(1)), middle(ReturnAnchor(2)), last(FromInit(true)!) { return; }
        deinit() {out(99);}
    }
    func use() !void {var object=Envelope()!; return;}
    '''),'107\n102\n101\n90\n')

run('tuple.final-nested-array-return','result-location','AGGREGATE',main(
    'var packet=make(); out(packet.0.id()); out(packet.1[0].id()); out(packet.1[1].id());',
    RETURN_ANCHOR+'''
    func make() core.Tuple<ReturnAnchor,[2]ReturnAnchor> {
        core.Tuple(ReturnAnchor(1),[2]ReturnAnchor{ReturnAnchor(2),ReturnAnchor(3)})
    }
    '''),'1\n2\n3\n103\n102\n101\n',imports=('core',))
run('tuple.final-partial-unwind','result-location','AGGREGATE',main(
    'use(null); use(some(8));',RETURN_ANCHOR+'''
    func use(item:?i32) void {
        var packet: (ReturnAnchor,ReturnAnchor,i32) = (ReturnAnchor(4),ReturnAnchor(5),item?) orelse {return;};
        out(packet.2);
    }
    '''),'105\n104\n8\n105\n104\n')
run('tuple.final-custom-copy','result-location','AGGREGATE',main(
    'var source=ValueAnchor(6); var packet=core.Tuple<ValueAnchor>(source); '
    'out(source.id()); out(packet.0.id());',VALUE_ANCHOR),'206\n6\n6\n106\n106\n',imports=('core',))
run('tuple.final-inferred-nested','result-location','AGGREGATE',main(
    'var value=core.Tuple((ReturnAnchor(7),),8); out(value.0.0.id()); out(value.1);',
    RETURN_ANCHOR),'7\n8\n107\n',imports=('core',))
run('tuple.final-branch-assignment','result-location','AGGREGATE',main(
    'use(true); use(false);',RETURN_ANCHOR+'''
    func use(flag:bool) void {
        var result:(ReturnAnchor,);
        result=if flag {(ReturnAnchor(3),)} else {(ReturnAnchor(4),)};
        out(result.0.id());
    }
    '''),'3\n103\n4\n104\n')
reject('tuple.final-no-replace','ownership','AGGREGATE',
       RETURN_ANCHOR+'func use() void {var value=(ReturnAnchor(3),);\nvalue=(ReturnAnchor(4),); // BAD\n}',
       'out(value.0.id());','cannot replace an immovable value',trace=True)

for spelling, expression in [('literal','(move f,move g)'),('explicit','core.Tuple<F,F>(move f,move g)'),
                             ('inferred','core.Tuple(move f,move g)')]:
    reject('tuple.generic-projected-call-'+spelling,'generics','G05',
           'func use<F>(f:move F,g:move F) void {var pair='+expression+'; pair.0();} // BAD',
           'func use<F:func() void>(f:move F,g:move F) void {var pair='+expression+'; pair.0();}',
           'generic call requires a declared callable constraint',imports=('core',))
reject('tuple.generic-destructure-copy','generics','G01',
       'func use<T>(source:in (T,i32)) void {var (left,_)=source;} // BAD',
       'func use<T:Copyable>(source:in (T,i32)) void {var (left,_)=source;}',
       'binding this generic payload by value requires a declared Copyable proof')
reject('tuple.generic-destructure-call','generics','G05',
       'func use<F>(pair:move (F,F)) void {var (left,_)=move pair; left();} // BAD',
       'func use<F:func() void>(pair:move (F,F)) void {var (left,_)=move pair; left();}',
       'generic call requires a declared callable constraint')
