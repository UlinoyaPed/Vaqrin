"""Exercise native generator state, ABI, ownership, and tooling."""
import json
import os
import re
import shutil
import signal
import textwrap
import unittest
from unittest.mock import patch

from acceptance import CompilerCase, VAQC


PRINTER = """
    func out(n: i64) void {
        io.println(n)! catch { panic("cannot print test trace"); };
    }
"""

RESOURCE = PRINTER + """
    class Resource {
        pub var id: i64;
        pub init(id: i64) : id(id) { out(id + 100); }
        pub deinit() { out(id); }
        pub method show() void { out(id + 200); }
    }
"""


class Generators(CompilerCase):
    def both(self, program, output, imports="io"):
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                source = self.source("main.vqr", f"package main\nimport ({imports})\n" + textwrap.dedent(program))
                self.process(VAQC, optimization, source, "-o", "program")
                self.assertEqual(self.process("./program").stdout.decode(), output)

    def test_lazy_state_and_last_yield(self):
        self.both(RESOURCE + """
            func make() i64 { out(501); 9 }
            generator gen(input: i64, resource: move Resource) i64 {
                out(input);
                var local = Resource(5);
                defer { out(90); }
                yield 11;
                out(40);
                yield 22;
                out(60);
            }
            generator empty() i64 { out(80); }
            generator stops() i64 { out(70); return; }
            func main() void {
                { var g = gen(make(), Resource(1)); var moved = move(g); }
                {
                    var g = gen(make(), Resource(2));
                    out(g.next#().unwrap());
                    var moved = move(g);
                    out(moved.next#().unwrap());
                    moved.close#();
                    moved.close#();
                    var completed = move(moved);
                    if completed.next#() == null && completed.next#() == null { out(0); }
                }
                {
                    var g = gen(7, Resource(3));
                    out(g.next#().unwrap());
                    out(g.next#().unwrap());
                    if g.next#() == null && g.next#() == null { out(0); }
                }
                var a = empty();
                if a.next#() == null && a.next#() == null { out(0); }
                var b = stops();
                if b.next#() == null && b.next#() == null { out(0); }
            }
        """, "501\n101\n1\n501\n102\n9\n105\n11\n40\n22\n90\n5\n2\n0\n"
             "103\n7\n105\n11\n40\n22\n60\n90\n5\n3\n0\n80\n0\n70\n0\n")

    def test_tuples_and_nested_owning_iteration(self):
        self.both(PRINTER + """
            type Pair = (i64, i64);
            type Triple = (i64, Pair, i64);
            func makePair() Pair { (5, 6) }
            generator pairs() Pair {
                yield (1, 10);
                yield (2, 20);
            }
            generator modifiedPairs() Pair {
                for a, b in pairs() {
                    a += 1;
                    b *= 2;
                    yield (a, b);
                }
            }
            generator triples() Triple {
                var pair = makePair();
                yield (3, move(pair), 4);
            }
            generator other() Pair {
                yield makePair();
                var pair = (101i64, 201i64);
                yield move(pair);
            }
            func main() void {
                var g = modifiedPairs();
                for a, b in move(g) { out(a); out(b); }
                for pair in other() { out(pair.0); out(pair.1); }
                for a, pair, c in triples() { out(a); out(pair.1); out(c); }
            }
        """, "2\n20\n3\n40\n5\n6\n101\n201\n3\n6\n4\n")

    def test_owned_tuples_discard_prefix_exit_and_delivered_lifetime(self):
        self.both(RESOURCE + """
            error Problem { Failed }
            func second() !Resource { out(80); Problem.Failed }
            generator partial() (Resource, Resource) {
                var a = Resource(1);
                defer { out(90); }
                yield (move(a), second()! catch { return; });
                out(500);
            }
            generator ownedPairs() (Resource, Resource) {
                var a = Resource(2);
                var b = Resource(3);
                yield (move(a), move(b));
            }
            generator mixed() (i64, Resource) {
                var pair = (8i64, Resource(4));
                yield move(pair);
            }
            func main() void {
                var p = partial();
                switch p.next#() {
                    null => { out(0); },
                    some(_) => { panic("partial tuple escaped"); },
                }
                for first, _ in ownedPairs() { out(first.id + 200); }
                {
                    var g = mixed();
                    var item = g.next#().unwrap();
                    g.close#();
                    out(item.0);
                    out(item.1.id + 200);
                }
            }
        """, "101\n80\n1\n90\n0\n102\n103\n3\n202\n2\n104\n8\n204\n4\n")

    def test_nested_optional_and_result_items(self):
        self.both(PRINTER + """
            type Maybe = ?i64;
            type ErrorItem = !i64;
            error Problem { Failed }
            generator maybes() Maybe { yield null; yield 3; }
            generator pair() (?i64, ?i64) { yield (null, null); }
            generator direct() !i64 { yield Problem.Failed; yield 4; }
            generator aliased() ErrorItem { yield Problem.Failed; yield 5; }
            func main() void {
                var g = maybes();
                if g.next#().unwrap() == null { out(1); }
                out(g.next#().unwrap().unwrap());
                if g.next#() == null { out(0); }
                for a,b in pair() { if a == null && b == null { out(2); } }
                for item in direct() { out(item! catch 9); }
                for item in aliased() { out(item! catch 8); }
            }
        """, "1\n3\n0\n2\n9\n4\n8\n5\n")

    def test_branches_switch_labelled_loops_and_evaluated_range_limit(self):
        self.both(PRINTER + """
            func limit() i64 { out(99); 4 }
            func index() usize { out(88); 1 }
            generator items() i64 {
                var array = [3]i64{5, 6, 7};
                for value in array { yield value; }
                var grid = [2][2]i64{[2]i64{1, 2}, [2]i64{8, 9}};
                for value in grid[index()] { yield value; }
                outer: for i in 0..limit() {
                    for {
                        if i == 1 { continue outer; }
                        switch i {
                            0 => { yield 10; },
                            2 => { yield 20; yield 21; break outer; },
                            _ => {},
                        }
                        break;
                    }
                }
                yield 30;
            }
            func main() void { for value in items() { out(value); } }
        """, "5\n6\n7\n88\n8\n9\n99\n10\n20\n21\n30\n")

    def test_cleanup_of_suspensions_paths_and_nested_owners(self):
        self.both(RESOURCE + """
            func printBorrow(n: in i64) void { out(n); }
            func index() usize { out(55); 1 }
            generator upstream(tag: i64) Resource {
                var closer = Resource(tag);
                defer { out(tag + 200); }
                yield Resource(tag + 1);
                out(800);
            }
            generator downstream() i64 {
                for item in upstream(10) {
                    var a = [2]i64{41, 42};
                    defer printBorrow(a[index()]);
                    defer item.show();
                    defer { out(88); }
                    yield item.id;
                }
            }
            generator branch(flag: bool) i64 {
                var local: Resource;
                if flag { local = Resource(20); }
                yield 1;
            }
            generator reused() i64 {
                var local = Resource(31);
                var moved = move(local);
                defer { out(89); }
                local = Resource(32);
                yield 1;
            }
            func returnEarly() void { for v in downstream() { out(v); return; } }
            func main() void {
                {
                    var before = downstream();
                    out(before.next#().unwrap());
                    var after = move(before);
                    after.close#();
                }
                for value in downstream() { out(value); break; }
                returnEarly();
                { var g = branch(false); g.next#(); }
                { var g = branch(true); g.next#(); }
                { var g = reused(); g.next#(); }
            }
        """, "110\n111\n55\n11\n88\n211\n42\n11\n210\n10\n" * 3 +
             "120\n20\n131\n132\n32\n89\n31\n")

    def test_short_borrow_and_ordinary_recursive_calls(self):
        self.both(PRINTER + """
            func sum(n: i64) i64 {
                var g = recursive(n);
                g.next#().unwrap()
            }
            generator recursive(n: i64) i64 {
                var result = n;
                {
                    ref# alias = result;
                    if n > 0 { alias += sum(n - 1); }
                }
                yield result;
            }
            generator direct(n: i64) i64 {
                if n > 0 {
                    var temporary = direct(n - 1);
                    out(temporary.next#().unwrap());
                }
                yield n;
            }
            func main() void {
                out(sum(4));
                var g = direct(2);
                out(g.next#().unwrap());
            }
        """, "10\n0\n1\n2\n")

    def test_loop_defers_write_the_relocated_binding(self):
        self.both(RESOURCE + """
            type Callback = func(i64) void;
            func choose() Callback { out(500); out }
            generator repeated() i64 {
                for i in 0i64..2 {
                    var resource = Resource(i + 50);
                    var callback = choose();
                    defer callback(i + 300);
                    defer { resource.id += 1; }
                    yield i;
                }
            }
            func main() void {
                var g = repeated();
                out(g.next#().unwrap());
                var moved = move(g);
                out(moved.next#().unwrap());
                moved.close#();
            }
        """, "150\n500\n0\n300\n51\n151\n500\n1\n301\n52\n")

    def test_owned_switch_remainder_survives_frame_move(self):
        self.both(RESOURCE + """
            generator matched() i64 {
                switch (Resource(1), Resource(2)) {
                    (a, _) => { yield a.id + 300; },
                }
            }
            func main() void {
                var g = matched();
                out(g.next#().unwrap());
                var relocated = move(g);
                relocated.close#();
            }
        """, "101\n102\n301\n1\n2\n")

    def test_static_literal_view_and_traits(self):
        self.both(PRINTER + """
            generator names() str {
                const word: str = "vaq";
                yield word;
                yield "rin";
            }
            func checkTraits<T: Movable>(g: move T) void {
                if meta.isCopyable<T>() || meta.isSendable<T>() { panic("unexpected generator trait"); }
            }
            func main() !void {
                checkTraits(names());
                for name in names() { io.println(name)!; }
            }
        """, "vaq\nrin\n", "io, meta")

    def test_reentrancy_traps_when_running_or_closing(self):
        source = self.source("reenter.vqr", """
            extern "C" func remember(frame: *u8, operation: i32) void;
            extern "C" func bounce() void;
            generator running(closeFirst: bool) i64 {
                defer { if closeFirst { unsafe { bounce(); } } }
                if !closeFirst { unsafe { bounce(); } }
                yield 17;
            }
            export "C" func start(operation: i32) void {
                var g = running(operation >= 2);
                unsafe { remember(ptrCast<*u8>(raw g), operation); }
                g.next#();
                if operation >= 2 { g.close#(); }
            }
        """)
        harness = self.source("harness.c", """
            #include <stdlib.h>
            static void *active;
            static int op;
            void interrupt_generator(void *, int);
            void remember(void *frame, int operation) { active = frame; op = operation; }
            void bounce(void) { interrupt_generator(active, op & 1); }
            void start(int);
            int main(int argc, char **argv) { if (argc == 2) start(atoi(argv[1])); return 0; }
        """)
        for opt in ("-O0", "-O2"):
            with self.subTest(optimization=opt):
                self.process(VAQC, source, "-O0", "--emit=llvm-ir", "-o", "reenter.ll")
                path = self.root / "reenter.ll"
                ir = path.read_text()
                resume = re.search(r'define internal (\{ i1, i64 \}) (@[^\n]+?)\(ptr', ir)
                self.assertIsNotNone(resume)
                ret, target = resume.groups()
                # Expose the existing private resumption entry solely to the
                # test's native callback, which intentionally aliases its owner.
                path.write_text(ir + f"""
                    define void @interrupt_generator(ptr %frame, i32 %closing) {{
                      %close = icmp ne i32 %closing, 0
                      call {ret} {target}(ptr %frame, i1 %close)
                      ret void
                    }}
                """)
                self.process("clang", opt, path, harness, "-o", "reenter")
                for operation in range(4):
                    result = self.process("./reenter", operation, good=False)
                    if os.name == "posix":
                        self.assertIn(result.returncode, {-signal.SIGILL, -signal.SIGTRAP})

    def test_fibonacci_overflow_is_not_end_of_iteration(self):
        code = """
            generator fibonacci() i64 {
                var a: i64 = 0;
                var b: i64 = 1;
                for { yield a; var c = a + b; a = b; b = c; }
            }
            func main() i32 {
                var g = fibonacci();
                var last: i64 = 0;
                for i in 0..92 { last = g.next#().unwrap(); }
                if last != 4660046610375530309 { return 3; }
                %s
                return 0;
            }
        """
        for opt in ("-O0", "-O2"):
            for statement in ("g.close#();", "g.next#();"):
                entry = self.source("fib.vqr", code % statement)
                self.process(VAQC, entry, opt, "-o", "fib")
                result = self.process("./fib", good=statement == "g.close#();")
                if statement == "g.next#();":
                    if os.name == "posix":
                        self.assertIn(result.returncode, {-signal.SIGILL, -signal.SIGTRAP})

    def test_adapters_preserve_nested_items_and_vec_owns_source(self):
        self.both(RESOURCE + """
            generator pairs() (i64, i64) {
                defer { out(90); }
                yield (1, 10);
                yield (2, 20);
            }
            generator owners() (Resource, Resource) {
                yield (Resource(7), Resource(8));
            }
            func add(pair: (i64, i64)) i64 { pair.0 + pair.1 }
            func total(pair: move (Resource, Resource)) i64 { pair.0.id + pair.1.id }
            func main() !void {
                {
                    var m = iter.mapOwned<(i64, i64), i64>(pairs(), add);
                    var t = iter.takeOwned<i64>(move(m), 1);
                    out(t.next#().unwrap());
                    if t.next#() == null { out(12); }
                    out(13);
                }
                var e = iter.enumerateOwned<(i64, i64)>(pairs());
                var z = iter.zipOwned<(usize, (i64, i64)), (i64, i64)>(move(e), pairs());
                var v = coll.Vec<((usize, (i64, i64)), (i64, i64))>.fromIterOwned(move(z))!;
                out(i64(v.len())!);
                var m = iter.mapOwned<(Resource, Resource), i64>(owners(), total);
                var values = coll.Vec<i64>();
                values.extendOwned#(move(m))!;
                out(i64(values.len())!);
            }
        """, "11\n12\n13\n90\n90\n90\n2\n107\n108\n8\n7\n1\n", "io, iter, coll")

    def test_owned_transform_pipeline_and_callback_lifetime(self):
        self.both(RESOURCE + """
            generator source() i64 {
                defer { out(90); }
                yield 1;
                yield 2;
                yield 3;
            }
            func odd(item: in i64) bool { item % 2 == 1 }
            func double(item: i64) ?i64 { some(item * 2) }
            func observe(item: in i64) void { out(item + 1000); }
            func until(item: i64) ?i64 { if item > 3 { return null; } some(item) }
            func main() void {
                var resource = Resource(7);
                var callback = [move resource](value: i64) i64 => value + resource.id;
                var mapped = iter.mapWithOwnedCallback<i64, i64>(source(), move(callback));
                out(mapped.next#().unwrap());
                {
                    var filtered = iter.filterOwned<i64>(source(), odd);
                    var transformed = iter.filterMapOwned<i64, i64>(move(filtered), double);
                    var observed = iter.inspectOwned<i64>(move(transformed), observe);
                    for value in move(observed) { out(value); }
                }
                var limited = iter.mapWhileOwned<i64, i64>(source(), until);
                for value in move(limited) { out(value); }
            }
        """, "107\n8\n1002\n2\n1006\n6\n90\n1\n2\n3\n90\n7\n90\n", "io, iter")

    def test_owned_skip_chain_fuse_and_error_adapters(self):
        self.both(PRINTER + """
            error Failed { Item }
            generator source() i64 { yield 1; yield 2; yield 3; }
            generator last() i64 { yield 8; }
            func checked(item: i64) !i64 { if item == 2 { return Failed.Item; } item * 10 }
            func accepted(item: in i64) !bool {
                if item == 2 { return Failed.Item; }
                item == 3
            }
            func main() void {
                var skipped = iter.skipOwned<i64>(source(), 2);
                var joined = iter.chainOwned<i64>(move(skipped), last());
                var fused = iter.fuseOwned<i64>(move(joined));
                for item in move(fused) { out(item); }
                var mapped = iter.tryMapOwned<i64, i64>(source(), checked);
                out((mapped.next#()! catch { panic("unexpected error"); }).unwrap());
                var failure = mapped.next#()! catch { out(99); var empty: ?i64 = null; empty };
                if failure == null { out(0); }
                out((mapped.next#()! catch { panic("unexpected error"); }).unwrap());
                var filtered = iter.tryFilterOwned<i64>(source(), accepted);
                var result = filtered.next#()! catch { out(77); var empty: ?i64 = null; empty };
                out((filtered.next#()! catch { panic("unexpected error"); }).unwrap());
            }
        """, "3\n8\n10\n99\n0\n30\n77\n3\n", "io, iter")

    def test_iterator_filter_requires_a_readonly_element_parameter(self):
        source = self.source("raw-predicate.vqr", """
            import (iter)
            generator values() i32 { yield 1; }
            func predicate(item: *const i32) bool { true }
            func check() void { var filtered = iter.filterOwned<i32>(values(), predicate); }
        """)
        diagnostic = self.process(VAQC, "check", source, good=False).stderr
        self.assertIn(b"no accessible overload matches the argument types and receiver", diagnostic)
        self.assertIn(b"candidate filterOwned", diagnostic)

    def test_collect_owned_releases_partial_results_on_error(self):
        self.both(RESOURCE + """
            error Failure { Rejected }
            generator good() !Resource {
                yield Resource(1);
                yield Resource(2);
            }
            generator bad() !Resource {
                defer { out(90); }
                yield Resource(3);
                yield Failure.Rejected;
                out(999);
            }
            func main() !void {
                {
                    var source = good();
                    var items = result.collectOwned<Resource>(move(source))!;
                    if items.len() != 2 { panic("collection lost an element"); }
                    out(80);
                }
                var rejected = result.collectOwned<Resource>(bad());
                if result.errorOf(rejected).unwrap() != Failure.Rejected {
                    panic("collection lost the iterator error");
                }
            }
        """, "101\n102\n80\n2\n1\n103\n90\n3\n", "io, result")

    def test_owned_from_fn_and_zip_mixed_source(self):
        self.both(RESOURCE + """
            generator values() i64 { yield 5; yield 6; }
            func mixed<I: Movable>(source: move I) iter.ZipIter<I, iter.OnceIter<i64>, i64, i64> {
                iter.ZipIter<I, iter.OnceIter<i64>, i64, i64>(move(source), iter.OnceIter<i64>(8))
            }
            func main() void {
                var resource = Resource(7);
                var callback = [move resource]() ?i64 => some(resource.id);
                var functions = iter.fromFnOwned<i64>(move(callback));
                var zipped = mixed(values());
                for a, b in move(zipped) { out(a + b); }
                var taken = iter.takeOwned<i64>(move(functions), 1);
                for item in move(taken) { out(item); }
            }
        """, "107\n13\n7\n7\n", "io, iter")

    def test_iterator_adapter_copy_and_move_preserve_source_contract(self):
        self.both(RESOURCE + """
            class Counted {
                #copy: enable
                var item: ?i64;
                pub init(n: i64) : item(some(n)) {}
                pub copy() Self { out(80); Self(item.unwrap()) }
                pub method# next() ?i64 { var n=item; item=null; n }
            }
            func main() void {
                var original=Counted(10);
                var copied=iter.TakeIter<Counted,i64>(original,1);
                out(copied.next#().unwrap());
                out(original.next#().unwrap());
                var source=Counted(11);
                var moved=iter.TakeIter<Counted,i64>(move(source),1);
                out(moved.next#().unwrap());
            }
        """, "80\n10\n10\n11\n", "io, iter")

    def test_owned_reverse_and_map_while_stay_ended(self):
        self.both(RESOURCE + """
            class Backwards {
                var resource: Resource;
                var count: i64;
                pub init() : resource(Resource(7)), count(2) {}
                pub method# nextBack() ?i64 {
                    if count == 0 { return null; }
                    var current = count;
                    count--;
                    some(current)
                }
            }
            generator values() i64 {
                yield 1;
                yield 2;
                out(500);
                yield 3;
            }
            func stop(item: i64) ?i64 { if item == 2 { return null; } some(item) }
            func main() void {
                var reversed = iter.revOwned<i64>(Backwards());
                for item in move(reversed) { out(item); }
                var mapped = iter.mapWhileOwned<i64, i64>(values(), stop);
                out(mapped.next#().unwrap());
                if mapped.next#() == null && mapped.next#() == null { out(0); }
            }
        """, "107\n2\n1\n7\n1\n0\n", "io, iter")

    def test_generic_instances_and_cross_package_call(self):
        self.source("src/upstream/generator.vqr", """
            package upstream
            pub generator repeated<T: Copyable, comptime N: i64>(v: T) (i64, T) {
                for n in 0..N { yield (n, v); }
            }
        """)
        self.source("src/main.vqr", """
            package src
            import (src/upstream)
            func consume<T: Movable>(source: move T) i64 {
                var sum: i64 = 0;
                for a,b in move(source) { sum += a + b; }
                sum
            }
            func main() i32 {
                var first = upstream.repeated<i64, 2>(10);
                var second = upstream.repeated<i64, 3>(10);
                if consume(move(first)) == 21 && consume(move(second)) == 33 && consume(upstream.repeated<i64, 2>(1)) == 3 { return 0; }
                1
            }
        """)
        for opt in ("-O0", "-O2"):
            self.process(VAQC, "build", self.root, opt, "-o", "cross")
            self.process("./cross")

    def test_negative_semantics_and_layout_diagnostics(self):
        cases = {
            "plain": ("func main() void { return; yield 1; }", "only allowed"),
            "defer": ("generator g() i64 { defer { yield 1; } }", "only allowed"),
            "lambda": ("generator g() i64 { var l = () void => { yield 1; }; }", "only allowed"),
            "value_block": ("generator g() i64 { var x = { yield 1; 2 }; }", "inside an expression"),
            "arity": ("generator g() (i64,i64) { yield (1,2,3); }", "tuple arity"),
            "double_field_move": ("class R { pub init() {} pub deinit() {} } "
                                  "generator g() (R,R) { var r=R(); yield (move(r), move(r)); }", "not initialized"),
            "partial_move": ("generator g() (i64,i64) { var x=(1i64,2i64); yield (move(x.0), 2); }",
                             "complete local"),
            "distinct_type": ("generator a() i64 {} generator b() i64 {} "
                              "func f() void { var x = if true { a() } else { b() }; }", "different concrete types"),
            "tuple_spelling": ("generator g() (i64,i64) { yield 1,2; }", "using parentheses"),
            "return_value": ("generator g() (i64,i64) { return (1,2); }", "return cannot have a value"),
            "optional_propagation": ("generator g(v: ?i64) ?i64 { yield v?; }", "no propagation channel"),
            "result_propagation": ("generator g(v: !i64) !i64 { yield v!; }", "no propagation channel"),
            "borrow_arg": ("generator g(v: in i64) i64 { yield v; }", "cannot retain an in"),
            "nested_borrow": ("generator g(v: (?[]i64,i64)) i64 {}", "cannot retain"),
            "borrow_item": ("generator g() (?[]i64,i64) {}", "cannot contain"),
            "borrow_live": ("generator g() i64 { var x=1i64; ref r=x; yield r; }", "borrow across yield"),
            "move_deferred_binding": ("class R { pub init() {} pub deinit() {} "
                                      "pub method get() i64 { 1 } } "
                                      "generator g() i64 { var r=R(); defer { r.get(); } yield 1; var b=move(r); }",
                                      "conflicts with active borrow"),
            "yield_from": ("generator g() i64 { yield from other(); }", "yield from"),
            "comptime_call": ("generator g() i64 {} func main() void { comptime const x = g(); }", "compile-time"),
            "comptime_decl": ("comptime generator g() i64 {}", "native runtime"),
            "class_decl": ("class C { generator g() i64 {} }", "package scope"),
            "c_decl": ('export "C" generator g() i64 {}', "native runtime"),
            "async": ("async generator g() i64 {}", "async generators"),
            "copy": ("generator g() i64 {} func f() void { var a=g(); var b=a; }", "cannot copy"),
            "move_twice": ("generator g() i64 {} func f() void { var a=g(); var b=move(a); a.next(); }",
                           "not initialized"),
            "const_next": ("generator g() i64 {} func f() void { const a=g(); a.next(); }", "receiver"),
            "function_value": ("generator g() i64 {} func f() void { var a=g; }", "must be called directly"),
            "explicit_type": ("generator g() i64 {} func f() void { var a:g=g(); }", "infer its concrete type"),
            "bare_iteration": ("generator g() i64 {} func f() void { var a=g(); for x in a {} }", "use move(g)"),
            "recursive": ("generator g() i64 { var a=g(); yield 1; a.close#(); }", "recursive by-value layout"),
            "indirect_recursive": ("generator a() i64 { var b1=b(); yield 1; b1.close#(); } "
                                   "generator b() i64 { var a1=a(); yield 2; a1.close#(); }",
                                   "recursive by-value layout"),
        }
        for name, (code, message) in cases.items():
            with self.subTest(case=name):
                src = self.source(name + ".vqr", code)
                audit = ("--audit-borrows",) if "active borrow" in message else ()
                diagnostic = self.process(VAQC, "check", *audit, src, good=False).stderr.decode()
                self.assertIn(message, diagnostic)

    def test_generator_iteration_diagnostic_suggests_valid_calls(self):
        prefix = "generator make() i64 { yield 1; }\nfunc main() void { var g = make(); "
        for suggestion in ("for x in move(g) {}", "g.next#();"):
            with self.subTest(suggestion=suggestion):
                control = self.source("control.vqr", prefix + suggestion + " }")
                self.process(VAQC, "check", control)

        bad = self.source("borrow.vqr", prefix + "for x in g {} }")
        self.process(VAQC, "check", "--syntax-only", bad)
        result = self.process(VAQC, "check", "--diagnostics=json", bad, good=False)
        self.assertEqual(result.returncode, 1)
        diagnostic = json.loads(result.stderr)
        start = len(prefix.splitlines()[-1] + "for x in ")
        self.assertEqual(diagnostic["path"], str(bad))
        self.assertEqual(diagnostic["code"], "E230")
        self.assertEqual(diagnostic["range"], {
            "start": {"line": 1, "character": start},
            "end": {"line": 1, "character": start + 1},
        })
        self.assertIn("use move(g) or manually call g.next#()", diagnostic["message"])

    def test_syntax_cache_formatter_and_ast(self):
        unit = "package cached\npub generator pairs() (i64, i64) {\n    yield (1, 2);\n}\n"
        source = self.source("stdlib/cached/cached.vqr", unit + "// padding for syntax cache\n" * 1400)
        self.assertGreater(source.stat().st_size, 32768)
        consumer = self.source("use.vqr", """
            package use
            import (cached)
            func main() i32 {
                var g = cached.pairs();
                var pair = g.next#().unwrap();
                if pair.0 == 1 && pair.1 == 2 { return 0; }
                1
            }
        """)
        cache = self.root / "cache"
        runtime = VAQC.parent / "share" / "vaqrin" / "runtime"
        with patch.dict(os.environ, {"VAQRIN_AST_CACHE": str(cache), "VAQRIN_MODULE_CACHE": str(cache / "ir"),
                                     "VAQRIN_STDLIB_DIR": str(self.root / "stdlib"),
                                     "VAQRIN_RUNTIME_DIR": str(runtime)}):
            ast = self.process(VAQC, "--emit=ast", source).stdout
            self.assertIn(b"generator pairs", ast)
            self.assertIn(b"yield", ast)
            flags = (VAQC, consumer, "-O2", "--timings", "-o", "cached")
            self.assertIn(b"optimization cache miss", self.process(*flags).stderr)
            entries = list(cache.glob("*.ast"))
            self.assertEqual(len(entries), 1)
            timestamps = {path: path.stat().st_mtime_ns for path in entries}
            self.assertIn(b"optimization cache hit", self.process(*flags).stderr)
            self.process("./cached")
            self.assertEqual(timestamps, {path: path.stat().st_mtime_ns for path in entries})
        self.process(VAQC, "fmt", "--write", source)
        self.process(VAQC, "fmt", "--check", source)
        self.process(VAQC, "check", source)

    def test_freestanding_llvm_and_link(self):
        src = self.source("bare.vqr", """
            generator count(n: i32) i32 { for i in 0..n { yield i; } }
            export "C" func sum() i32 {
                var s: i32 = 0;
                for i in count(5) { s += i; }
                s
            }
        """)
        for opt in ("-O0", "-O2"):
            flags = ("--target", "thumbv7m-none-eabi", "--cpu", "cortex-m3", "--profile", "freestanding", opt)
            self.process(VAQC, src, *flags, "--emit=llvm-ir", "-o", "bare.ll")
            ir = (self.root / "bare.ll").read_text()
            self.assertIsNone(re.search(r"@(?:malloc|calloc|realloc|free|__vqr_rt_|pthread)", ir))
            if verifier := shutil.which("opt"):
                self.process(verifier, "-passes=verify", "-disable-output", "bare.ll")
            self.process(VAQC, src, *flags, "--emit=obj", "-o", "bare.o")
            with self.subTest(link=opt):
                linker = shutil.which("ld.lld")
                if not linker:
                    self.skipTest("LLD is unavailable for the Thumb link")
                self.process(linker, "-e", "sum", "-Ttext=0x08000000", "bare.o", "-o", "bare.elf")


if __name__ == "__main__":
    unittest.main()
