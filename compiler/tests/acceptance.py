"""Exercise the compiler as installed, including independent native consumers."""
import pathlib
import hashlib
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

VAQC = pathlib.Path(sys.argv.pop(1)).resolve()
REPOSITORY = pathlib.Path(__file__).resolve().parents[2]


class CompilerCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="vaqrin-test-")
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)

    def source(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def process(self, *args, good=True, input=None):
        result = subprocess.run(
            [str(arg) for arg in args], cwd=self.root, input=input, capture_output=True, timeout=25
        )
        if good:
            self.assertEqual(result.returncode, 0, "stderr:\n" + result.stderr.decode(errors="replace") +
                             "\nstdout:\n" + result.stdout.decode(errors="replace"))
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout.decode(errors="replace"))
        return result

    def hosted(self, program, output, *flags):
        source = self.source("main.vqr", "package main\nimport (io)\n" + program)
        self.process(VAQC, *flags, source, "-o", "program")
        self.assertEqual(self.process("./program").stdout.decode(), output)


class Acceptance(CompilerCase):
    def test_v020_box_allows_one_dot_but_no_other_implicit_dereference(self):
        setup = """
            class Item {
                pub var number: i32;
                pub init(n: i32) : number(n) {}
                pub method get() i32 { number }
            }
            type Callback = func(i32) i32;
            func identity(n: i32) i32 { n }
            func funcBorrow(item: in Item) void {}
            class Boxes {
                pub init() {}
                pub method# next() ?^Item {
                    some((new Item(11))! catch { panic("allocation failed"); })
                }
            }
        """
        self.hosted(setup + """
            func readBox(owner: in ^Item) i32 { (*owner).get() }
            func main() !void {
                var owner = new Item(5)!;
                owner.number++;
                io.println(owner.number)!;
                io.println(owner.get())!;
                {
                    ref payload = *owner;
                    io.println(payload.get())!;
                    io.println(readBox(owner))!;
                }
                io.println((move owner).intoInner().get())!;
                var items = new [2]i32([2]i32{8, 9})!;
                io.println((*items)[0])!;
                for item in *items { io.println(item)!; }
                var callback = new Callback(identity)!;
                io.println((*callback)(10))!;
                for owner in Boxes() {
                    io.println((*owner).get())!;
                    break;
                }
            }
        """, "6\n6\n6\n6\n6\n8\n8\n9\n10\n11\n", "-O2")
        for name, body in {
            "index": "var b = new [1]i32([1]i32{3})!; var x = b[0];",
            "iterate": "var b = new [1]i32([1]i32{3})!; for x in b {}",
            "borrow": "var b = new Item(3)!; funcBorrow(b);",
            "pattern": "var b = some(new Item(3)!); if let some(&x) = b {}",
            "indirect_iteration_item": "for &item in Boxes() {}",
            "call": "var b = new Callback(identity)!; var x = b(7);",
        }.items():
            with self.subTest(name=name):
                entry = self.source(name + ".vqr", setup + "func main() !void { " + body + " }")
                diagnostic = self.process(VAQC, "check", entry, good=False).stderr
                self.assertIn(b"no accessible overload" if name == "borrow" else b"explicit", diagnostic)

    def test_v020_pattern_borrow_and_explicit_box_dereference(self):
        self.hosted("""
            func main() !void {
                var input = some(new i32(40)!);
                if let some(ref# box) = input {
                    ref# value = *box;
                    value++;
                    io.println(value)!;
                }
                if let some(ref box) = input { io.println(*box)!; }
                if let some(box) = move(input) { io.println((move box).intoInner())!; }
            }
        """, "41\n41\n41\n")
        for pattern in ("some(&x)", "some(ref# &x)"):
            with self.subTest(pattern=pattern):
                source = self.source("legacy-pattern.vqr",
                    "func bad(x: ?*i32) void { if let " + pattern + " = x {} }")
                diagnostic = self.process(VAQC, "check", source, good=False).stderr
                self.assertIn(b"E110", diagnostic)

    def test_v020_optional_unwrap_then_selects_one_member_layer(self):
        setup = """
            class Item {
                pub var number: i32;
                pub init(n: i32) : number(n) {}
                pub method get() i32 { number }
            }
        """
        self.hosted(setup + """
            func main() !void {
                var item = Item(7);
                var value = some(item);
                io.println(value?.number orelse 0)!;
                io.println(value?.get() orelse 0)!;
                var pointer = some(raw item);
                if let some(p) = pointer { unsafe { io.println((*p).get())!; } }
                var advanced = unsafe { pointer?.offset(0) } orelse { return; };
                unsafe { io.println((*advanced).get())!; }
                io.println(pointer?.number orelse 0)!;
                io.println(pointer?.get() orelse 0)!;
                var boxed = some(new Item(8)!);
                io.println(boxed?.number orelse 0)!;
                io.println(boxed?.get() orelse 0)!;
                var absent: ?^Item = null;
                io.println(absent?.get() orelse 9)!;
                if let some(ref owner) = boxed {
                    io.println((*owner).get())!;
                    var address = owner.asPtr();
                    unsafe { io.println((*address).get())!; }
                }
            }
        """, "7\n7\n7\n7\n7\n7\n8\n8\n9\n8\n8\n")

        # Selecting a member borrows the active payload; obtaining the
        # whole Box by value is still prohibited without explicit move.
        entry = self.source("optional.vqr", setup + """
            func main() !void {
                var indirect = some(new Item(8)!);
                var stolen = indirect? orelse { return; };
            }
        """)
        diagnostic = self.process(VAQC, "check", entry, good=False).stderr
        self.assertIn(b"cannot copy the Optional payload", diagnostic)

    def test_v020_select_requires_explicit_dereference(self):
        program = """
            import (channel)
            func main() !void {
                writer, reader := channel.bounded<i32>(1)!;
                writer.send(19)!;
                var address = raw reader;
                var received = unsafe { select {
                    item := TARGET.recv#() => item.unwrap(),
                } }!;
                io.println(received)!;
            }
        """
        self.hosted(program.replace("TARGET", "(*address)"), "19\n", "-O2")
        entry = self.source("indirect_select.vqr", "import (io)\n" + program.replace("TARGET", "address"))
        diagnostic = self.process(VAQC, "check", entry, good=False).stderr
        self.assertIn(b"select endpoint requires explicit dereference", diagnostic)

    def test_v020_parameter_modes_and_address_sources(self):
        source = self.source("modes.vqr", '''
            package main;
            import (io);

            func add(value: i32) i32 { value++; value }
            func inspect<T: Copyable + Movable>(value: in T) T { value }
            func increment(value: mut i32) void { value++; }
            func first(a: in i32, b: in i32) *const i32 { raw a }
            func take(owner: move ^i32) i32 { (move owner).intoInner() }
            func identity(x: in i32) *const i32 { raw x }

            func main() !void {
                var value = 10;
                io.println(add(value))!;
                io.println(inspect(value))!;
                {
                    ref# alias = value;
                    var update: func(mut i32) void = increment;
                    update(mut alias);
                    var inspectAgain: func(in i32) i32 = (x: in i32) i32 => x;
                    io.println(inspectAgain(alias))!;
                }
                {
                    var pick: func(left: in i32, right: in i32) *const i32 = first;
                    var ignored = 2;
                    var selected = pick(value, ignored);
                    var direct = first(value, 2);
                    if *direct != *selected { panic("incorrect returned address"); }
                    ref position = *selected;
                    var pointer: *const i32 = raw position;
                    io.println(*pointer)!;
                }
                io.println(*identity(42))!;
                var pointer = raw value;
                increment(mut *pointer);
                var box = new i32(value)!;
                increment(mut *box);
                var consume: func(move ^i32) i32 = take;
                io.println(consume(move(box)))!;
                box = new i32(14)!;
                io.println(take(move(box)))!;
            }
        ''')
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                self.process(VAQC, "build", optimization, "-g", source, "-o", "modes")
                self.assertEqual(self.process("./modes").stdout, b"11\n10\n11\n11\n42\n13\n14\n")

    def test_v020_mut_and_in_are_access_path_permissions(self):
        source = self.source("aliases.vqr", """
            package main;
            import (io);

            func edit(a: mut i32, b: mut i32) i32 {
                a += 2;
                b *= 3;
                a + b
            }
            func observe(a: in i32, b: mut i32) i32 {
                var before = a;
                b++;
                a - before
            }
            class Counter {
                pub var value: i32;
                pub init() : value(0) {}
                pub method# update(other: mut i32) void { value++; other++; }
            }
            func main() !void {
                var n = 1;
                io.println(edit(mut n, mut n))!;
                var editAgain: func(mut i32, mut i32) i32 = edit;
                ref# first = n;
                ref# second = n;
                ref reader = n;
                io.println(editAgain(mut first, mut second))!;
                io.println(observe(reader, mut first))!;
                io.println(second)!;
                var counter = Counter();
                counter.update#(mut counter.value);
                io.println(counter.value)!;
            }
        """)
        self.process(VAQC, "check", source)
        audit = self.process(VAQC, "check", "--audit-borrows", source, good=False)
        self.assertIn(b"access conflicts with active borrow", audit.stderr)
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                self.process(VAQC, "build", optimization, source, "-o", "aliases")
                self.assertEqual(self.process("./aliases").stdout, b"18\n66\n1\n34\n2\n")
        self.process(VAQC, "build", "-O0", "--emit=llvm-ir", source, "-o", "aliases.ll")
        ir = (self.root / "aliases.ll").read_text()
        for function in ("edit", "observe", "update"):
            with self.subTest(function=function):
                signature = next(line for line in ir.splitlines()
                                 if line.startswith("define ") and f".{function}" in line)
                self.assertNotIn("noalias", signature)

    def test_v020_explicit_argument_modes_share_call_checks(self):
        program = """
            func read(value: in i32) i32 { value }
            func edit(a: mut i32, b: mut i32) void { a++; b++; }
            func accept<T>(value: in T) i32 { 1 }
            func show(value: in i32) void { io.println(value)! catch {}; }
            class Counter {
                pub var value: i32;
                pub init(seed: in i32) : value(seed) {}
            }
            func main() !void {
                var count = 3;
                var counter = Counter(in count);
                ref # alias = counter.value;
                var call: func(mut i32, mut i32) void = edit;
                call(mut alias, mut alias);
                io.println(read(in alias) + read(alias) + accept(in alias))!;
                defer show(in alias);
            }
        """
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                self.hosted(program, "11\n5\n", optimization)
        cases = {
            "value": ("func take(x: i32) void {} func f() void { take(in 1); }", "matching parameter mode"),
            "direct": ("func read(x: in i32) void {} func f() void { read(mut 1); }", "matching parameter mode"),
            "indirect": ("""
                func read(x: in i32) void {}
                func f() void { var callback: func(in i32) void = read; callback(mut 1); }
            """, "matching parameter mode"),
            "readonly": ("""
                func change(x: mut i32) void { x++; }
                func f() void { const x = 1; change(mut x); }
            """, "cannot borrow a read-only object mutably"),
            "missing_direct": ("""
                func change(x: mut i32) void { x++; }
                func f() void { var x = 1; change(x); }
            """, "writable argument must be marked 'mut'"),
            "missing_indirect": ("""
                func change(x: mut i32) void { x++; }
                func f() void { var x = 1; var callback: func(mut i32) void = change; callback(x); }
            """, "writable argument must be marked 'mut'"),
            "missing_constructor": ("""
                class Counter { pub init(x: mut i32) { x++; } }
                func f() void { var x = 1; var counter = Counter(x); }
            """, "writable argument must be marked 'mut'"),
            "missing_method": ("""
                class Counter { pub method# update(x: mut i32) void { x++; } }
                func f() void { var counter = Counter(); var x = 1; counter.update#(x); }
            """, "writable argument must be marked 'mut'"),
            "missing_generic_callback_argument": ("""
                func apply<F: func(mut i32) void>(f: in F, x: mut i32) void { f(x); }
            """, "writable argument must be marked 'mut'"),
            "missing_defer": ("""
                func change(x: mut i32) void { x++; }
                func f() void { var x = 1; defer change(x); }
            """, "writable argument must be marked 'mut'"),
            "standalone": ("func f() void { var x = in 1; }", "expected an expression"),
            "old_reference": ("type Old = ref mut i32;", "writable reference types have been removed"),
            "old_const_func": ("class Old { const func read() i32 { 0 } }", "instance methods are read-only by default"),
        }
        for name, (program, message) in cases.items():
            with self.subTest(case=name):
                source = self.source(name + ".vqr", program)
                self.assertIn(message.encode(), self.process(VAQC, "check", source, good=False).stderr)

    def test_v020_callable_receiver_constraints_preserve_modes_and_cleanup(self):
        program = """
            func inspect<F: func(value: in i32) i32>(callback: in F, value: in i32) i32 {
                callback(value)
            }
            func update<F: func#(value: in i32) i32>(callback: mut F, value: in i32) i32 {
                callback#(value) + callback#(in value)
            }
            func forward<F: func(value: in i32) i32>(callback: mut F, value: in i32) i32 {
                inspect(callback, value)
            }
            func invokeOnce<F: move func() i32>(callback: move F) i32 {
                (move callback)()
            }
            func invokeIndirect<F: move func() i32>(callback: move F) i32 {
                var invoke: func(move F) i32 = (f: move F) i32 => (move f)();
                invoke(move(callback))
            }
            func tryOnce<F: move func() !i32>(callback: move F) !i32 { (move callback)() }
            func findOnce<F: move func() ?i32>(callback: move F) ?i32 { (move callback)() }
            error Stop { Failure }
            func twice(value: in i32) i32 { value * 2 }
            class Ticket {
                pub var id: i32;
                pub init(value: i32) : id(value) {}
                deinit() { io.println(id)! catch {}; }
            }
            func finish(ticket: move Ticket) i32 { ticket.id }
            func main() !void {
                var total = 1;
                var number = 3;
                var add = [ref# total](value: in i32) i32 => {
                    total += value;
                    total
                };
                io.println(inspect(twice, number))!;
                io.println(update(mut add, number))!;
                io.println(total)!;
                var peek = [ref# total](value: in i32) i32 => total + value;
                io.println(inspect(peek, number))!;
                io.println(forward(mut peek, number))!;
                var asset = Ticket(10);
                var observer = [move asset](value: in i32) i32 => asset.id + value;
                io.println(inspect(observer, number))!;
                io.println(update(mut observer, number))!;
                var shared = Ticket(20);
                var onceRead = [move shared]() i32 => shared.id + 1;
                io.println(invokeOnce(move(onceRead)))!;
                var first = Ticket(30);
                var second = Ticket(40);
                var onceMove = [move first, move second]() i32 => finish(move(first)) + second.id;
                io.println(invokeOnce(move(onceMove)))!;
                var resource = Ticket(50);
                var failed = [move resource]() !i32 => {
                    if resource.id == 50 { return Stop.Failure; }
                    resource.id
                };
                var code = (tryOnce(move(failed)))! catch { 51 };
                io.println(code)!;
                var emptyResource = Ticket(60);
                var empty = [move emptyResource]() ?i32 => {
                    if emptyResource.id == 60 { return null; }
                    emptyResource.id
                };
                io.println((findOnce(move(empty)))? orelse 61)!;
                var held = Ticket(80);
                var moveWithBorrow = [move held, ref# total]() i32 => {
                    total++;
                    finish(move(held)) + total
                };
                io.println(invokeOnce(move(moveWithBorrow)))!;
                io.println(total)!;
                var indirectHeld = Ticket(90);
                var indirectWithBorrow = [move indirectHeld, ref# total]() i32 => {
                    total++;
                    finish(move(indirectHeld)) + total
                };
                io.println(invokeIndirect(move(indirectWithBorrow)))!;
                io.println(total)!;
            }
        """
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                self.hosted(program, "6\n11\n7\n10\n10\n13\n26\n20\n21\n30\n40\n70\n50\n51\n60\n61\n"
                                     "80\n88\n8\n90\n99\n9\n10\n", optimization)

    def test_v020_lexical_handlers_catch_signals_and_one_normal_wrapper(self):
        program = """
            import (core)
            error Fault { First, Second }
            func optional(value: ?i32, present: bool) i32 {
                ((if present { value?; some(1) } else { null }))? orelse 0
            }
            func errorValue(flag: bool) !i32 {
                if flag { Fault.First } else { ok(4) }
            }
            func nestedError(outer: core.Result<core.Result<i32>>) !i32 {
                outer! catch (reason) { if reason == Fault.Second { 20 } else { 21 } }
            }
            func absent() ?i32 { null }
            func away(value: ?i32) i32 { (value? orelse absent()?) orelse 10 }
            class User { pub var age: ?i32; }
            func ageOf(user: ?User) i32 { (user?.age)? orelse 0 }
            func ageOfExplicit(user: ?User) i32 { user? .age? orelse 0 }
            func separately(value: core.Result<core.Optional<i32>>) !i32 { value!? orelse 9 }
            func ordinaryReturn(value: ?i32) i32 {
                { if value == null { return 70; } value? } orelse 71
            }
            func counted(calls: mut i32, value: ?i32) ?i32 { calls++; value }
            generator produce(value: ?i32) i32 { yield value? orelse 40; }
            func deferred(value: ?i32) void { defer { report(value? orelse 41); } }
            func cleanup(value: ?i32) i32 {
                {
                    var first = Probe(30);
                    defer report(31);
                    var last = Probe(32);
                    value?;
                    report(33);
                    5
                } orelse { report(34); 6 }
            }
            func report(code: i32) void { io.println(code)! catch {}; }
            class Probe {
                var code: i32;
                pub init(value: i32) : code(value) {}
                deinit() { report(code); }
            }
            func main() !void {
                report(optional(some(2), true));
                report(optional(null, true));
                report(optional(some(2), false));
                var x: core.Optional<core.Optional<i32>> = some(null);
                report(if (x? orelse some(7)) == null { 2 } else { 12 });
                report((x?)? orelse 3);
                var v: core.Result<core.Result<i32>> = ok(Fault.First);
                report(nestedError(v)! catch (reason) { if reason == Fault.First { 5 } else { 15 } });
                report((v!)! catch (reason) { if reason == Fault.First { 6 } else { 16 } });
                v = Fault.Second;
                report(nestedError(v)! catch { 99 });
                report(errorValue(true)! catch (reason) { if reason == Fault.First { 7 } else { 17 } });
                report(errorValue(false)! catch { 99 });
                report(away(null));
                report(away(some(8)));
                report(ageOf(null));
                report(ageOf(some(User{age: null})));
                report(ageOf(some(User{age: some(25)})));
                report(ageOfExplicit(some(User{age: some(26)})));
                report(separately(ok(null))!);
                report(separately(Fault.First)! catch (reason) { if reason == Fault.First { 11 } else { 12 } });
                report(ordinaryReturn(null));
                var calls = 0;
                report((counted(mut calls, null)? + counted(mut calls, some(1))?) orelse 50);
                report(calls);
                var stream = produce(null);
                report(stream.next#().unwrap());
                deferred(null);
                report(cleanup(null));
                report(cleanup(some(2)));
            }
        """
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                self.hosted(program, "1\n0\n0\n2\n3\n5\n6\n20\n7\n4\n10\n8\n0\n0\n25\n26\n9\n11\n70\n50\n1\n40\n41\n"
                                     "32\n31\n30\n34\n6\n33\n32\n31\n30\n5\n", optimization)

    def test_v020_lexical_handlers_keep_channel_boundaries_and_move_state(self):
        cases = {
            "wrong_kind": (
                "func f(value: !i32) i32 { value! orelse 0 }",
                "error propagation requires a result and a fallible function",
            ),
            "ineffective": (
                "func f(value: i32) i32 { value orelse 0 }",
                "requires a matching postfix propagation",
            ),
            "own_alternative": (
                "func f(value: ?i32) i32 { value? orelse value? }",
                "requires an Optional return channel",
            ),
            "lambda_boundary": (
                "func f(value: ?i32) i32 { { var read = [value]() i32 => value?; read() } orelse 0 }",
                "requires an Optional return channel",
            ),
            "states": (
                """
                func consume(value: move ^i32) void {}
                func f(value: move ^i32, guard: ?i32) void {
                    var ignored = { consume(move value); guard? } orelse *value;
                }
                """,
                "not initialized",
            ),
            "partial_initialization": (
                """
                func f(gate: ?i32) i32 {
                    var value: i32;
                    var ignored = { gate?; value = 9; 1 } orelse 0;
                    value
                }
                """,
                "not initialized",
            ),
        }
        for name, (program, message) in cases.items():
            with self.subTest(name=name):
                source = self.source(name + ".vqr", program)
                self.assertIn(message.encode(), self.process(VAQC, "check", source, good=False).stderr)

    def test_v020_writable_receiver_markers_are_independent_of_arguments(self):
        setup = """
            class Counter {
                pub var count: i32;
                pub init() : count(1) {}
                pub method read() i32 { count }
                pub method# update<T: Copyable>(amount: T) *i32 {
                    count += amount;
                    raw count
                }
                pub method getOther(other: mut i32) *i32 { raw other }
            }
            func increase(value: mut i32) void { value++; }
            func inspect(value: in i32) i32 { value }
        """
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                self.hosted(setup + """
                    func main() !void {
                        var obj = Counter();
                        var other = 7;
                        increase(mut *obj.getOther(mut other));
                        increase(mut *obj.update#<i32>(2));
                        obj.update#(1);
                        io.println(inspect(obj.read()))!;
                        io.println(other)!;
                    }
                """, "5\n8\n", optimization)
        cases = {
            "plain_call": ("inspect#(1);", "'#' requires a writable receiver"),
            "readonly_method": ("var obj = Counter(); obj.read#();", "'#' requires a writable receiver"),
            "readonly_receiver": ("const obj = Counter(); obj.update#(1);", "'#' requires a writable receiver"),
            "post_generic": ("var obj = Counter(); obj.update<i32>#(1);", "write '#' before the generic arguments"),
            "no_call": ("var obj = Counter(); obj.update#;", "expected '('"),
        }
        for name, (body, message) in cases.items():
            with self.subTest(case=name):
                source = self.source(name + ".vqr", setup + "func bad() void { " + body + " }")
                self.assertIn(message.encode(), self.process(VAQC, "check", source, good=False).stderr)
        source = self.source("receiver_field.vqr", setup.replace(
            "pub method getOther(other: mut i32) *i32 { raw other }",
            "pub method getOther(other: mut i32) *i32 { raw count }"))
        self.assertIn(b"*const i32",
                      self.process(VAQC, "check", source, good=False).stderr)

    def test_v020_callable_receiver_constraint_rejections(self):
        cases = {
            "read_only_parameter": ("""
                func bad<F: func#() void>(f: in F) void { f(); }
            """, "a mutable callable requires a writable receiver"),
            "implicit_consume": ("""
                func bad<F: move func() void>(f: move F) void { f(); }
            """, "a consuming callable constraint requires '(move callback)(...)'"),
            "move_groups_operand": ("""
                func bad<F: move func() void>(f: move F) void { move(f)(); }
            """, "a consuming callable constraint requires '(move callback)(...)'"),
            "borrowed_consume": ("""
                func bad<F: move func() void>(f: mut F) void { (move f)(); }
            """, "a consuming callable requires an owning parameter"),
            "mode_outside_constraint": ("type Bad = func#() void;", "only a function type in callable constraints"),
            "old_writable_constraint": ("func bad<F: mut func() void>() void {}", "write 'func#'"),
            "missing_writable_marker": ("""
                func bad<F: func#() void>(f: mut F) void { f(); }
            """, "a writable callable constraint requires '#'"),
            "readonly_writable_marker": ("""
                func bad<F: func() void>(f: mut F) void { f#(); }
            """, "'#' requires a writable callable constraint"),
            "incorrect_arity": ("""
                func bad<F: func(i32) void>(f: in F) void { f(); }
            """, "argument count does not match the callable constraint"),
            "read_only_callback_argument": ("""
                func bad<F: func(mut i32) void>(f: in F, value: in i32) void { f(mut value); }
            """, "a mutable callable parameter requires a writable argument"),
            "move_into_callback_borrow": ("""
                func bad<F: func(in i32) void>(f: in F, value: i32) void { f(move(value)); }
            """, "a callable borrow parameter does not consume its argument"),
            "implicit_move_callback_argument": ("""
                func bad<F: func(move ^i32) void>(f: in F, owner: move ^i32) void { f(owner); }
            """, "a callable move parameter requires an explicit move"),
            "callback_value_needs_copy": ("""
                func bad<T, F: func#(value: T) void>(f: mut F) void {}
            """, "generic Value parameter requires a declared Copyable proof"),
            "copyable_consume_borrowed": ("""
                func apply<F: move func() void>(f: in F) void { (move f)(); }
            """, "a consuming callable requires an owning parameter"),
            "callback_parameter_mode": ("""
                func apply<F: func(in i32) i32>(f: in F) i32 { f(1) }
                func callback(value: i32) i32 { value }
                func bad() i32 { apply(callback) }
            """, "no accessible overload"),
            "mutable_as_read_only": ("""
                func apply<F: func() void>(f: in F) void { f(); }
                func bad() void {
                    var n = 0;
                    var callback = [n]() void => { n++; };
                    apply(callback);
                }
            """, "no accessible overload"),
            "after_consume": ("""
                func apply<F: move func() void>(f: move F) void {
                    (move f)();
                    (move f)();
                }
                func bad() !void {
                    var box = new i32(1)!;
                    var callback = [move box]() void => { (move box).intoInner(); };
                    apply(move(callback));
                }
            """, "not initialized"),
            "scoped_environment_escape": ("""
                func bad<F: move func() void>(f: move F) F { move(f) }
                func check() void {
                    var number = 1;
                    var callback = [ref# number]() void => { number++; };
                    var escaped = bad(move(callback));
                }
            """, "reference result requires a valid borrow source"),
        }
        for name, (code, message) in cases.items():
            with self.subTest(case=name):
                source = self.source(name + ".vqr", code)
                self.assertIn(message.encode(), self.process(VAQC, "check", source, good=False).stderr)

    def test_v020_consuming_copyable_callbacks(self):
        self.hosted("""
            func once<F: move func() i32>(callback: move F) i32 { (move callback)() }
            func answer() i32 { 7 }
            func main() !void {
                var f = answer;
                var saved = f;
                io.println(once(move f))!;
                io.println(saved())!;
                io.println(once(() => 8))!;
                var n = 9;
                var edit = [n]() i32 => { n++; n };
                io.println(once(move edit))!;
                io.println(n)!;
            }
        """, "7\n7\n8\n10\n9\n")
        source = self.source("used.vqr", """
            func once<F: move func() i32>(callback: move F) i32 { (move callback)() }
            func answer() i32 { 7 }
            func bad() i32 { var f=answer; once(move f); f() }
        """)
        self.assertIn(b"not initialized", self.process(VAQC, "check", source, good=False).stderr)

    def test_v020_captureless_lambda_uses_generic_callable_context(self):
        self.hosted("""
            class Edge {
                pub var distance: i32;
                pub init(distance: i32) : distance(distance) {}
                pub method evaluate<F: func(distance: in i32) i32>(weight: in F) i32 {
                    weight(distance)
                }
            }
            func measure<T, F: func(item: in T) i32>(measure: in F, item: in T) i32 { measure(item) }
            func combine<F: func#(left: in i32, right: in i32) i32 + Copyable>(operation: F) i32 {
                operation#(5, 8)
            }
            func main() !void {
                var edge = Edge(7);
                io.println(measure(item => item.distance * 2, edge))!;
                io.println(measure<Edge>(item => item.distance + 3, edge))!;
                io.println(edge.evaluate(distance => distance + 4))!;
                io.println(combine((left, right) => left + right))!;
            }
        """, "14\n10\n11\n13\n", "-O2")
        source = self.source("ambiguous.vqr", """
            func choose<F: func(i32) i32 + Copyable>(callback: F) i32 { callback(1) }
            func choose<F: func(bool) bool + Copyable>(callback: F) bool { callback(true) }
            func bad() void { choose(value => value); }
        """)
        self.assertIn(b"ambiguous overload", self.process(VAQC, "check", source, good=False).stderr)

    def test_v020_inline_capturing_lambda_uses_callable_context(self):
        program = """
            func inspect<T, F: func(value: in T) i32>(value: in T, f: in F) i32 { f(value) }
            func edit<F: func#(value: in i32) i32 + Copyable>(f: F) i32 { f#(2) }
            func once<F: move func() i32>(f: move F) i32 { (move f)() }
            func main() !void {
                var number = 3;
                io.println(inspect({ number = 5; number }, [number](value) => number + value))!;
                io.println(inspect(number, [ref# number](value) => number + value))!;
                io.println(edit([number](value) => { number += value; number }))!;
                io.println(number)!;
                var owner = new i32(11)!;
                io.println(once([move owner] () => (move owner).intoInner()))!;
            }
        """
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                self.hosted(program, "10\n10\n7\n5\n11\n", optimization)
        source = self.source("ambiguous.vqr", """
            func choose<F: func(i32) i32 + Copyable>(callback: F) i32 { callback(1) }
            func choose<F: func(bool) bool + Copyable>(callback: F) bool { callback(true) }
            func bad() void { var captured = 0; choose([captured](value) => value); }
        """)
        self.assertIn(b"ambiguous overload for capturing lambda", self.process(VAQC, "check", source, good=False).stderr)

    def test_v020_mutable_address_joins_keep_permissions_and_sources(self):
        program = """
            class Inner {
                pub var value: i32;
            }
            class Pair {
                pub var left: Inner;
                pub var right: Inner;
            }
            func edit(flag: bool) i32 {
                var a = 7;
                var b = 8;
                var picked: *i32 = if flag { raw a } else { raw b };
                ref# target = *picked;
                target++;
                a * 10 + b
            }
            func project(flag: bool) i32 {
                var pair = Pair{left: Inner{value: 7}, right: Inner{value: 8}};
                var picked: *Inner = if flag { raw pair.left } else { raw pair.right };
                ref# target = picked.value;
                target++;
                pair.left.value * 10 + pair.right.value
            }
            func main() !void {
                io.println(edit(true))!;
                io.println(edit(false))!;
                io.println(project(true))!;
                io.println(project(false))!;
            }
        """
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                self.hosted(program, "88\n79\n88\n79\n", optimization)
        cases = (
            ("permission", """
                func bad(flag: bool, a: mut i32, b: in i32) void {
                    var picked: *const i32 = if flag { raw a } else { raw b };
                    ref# target = *picked;
                }
            """, "ref# requires a writable location"),
            ("source", """
                func bad(flag: bool, a: mut i32) *i32 {
                    var local = 0;
                    if flag { return raw a; }
                    raw local
                }
            """, "local storage"),
        )
        for name, code, message in cases:
            with self.subTest(case=name):
                source = self.source(name + ".vqr", code)
                self.assertIn(message.encode(), self.process(VAQC, "check", source, good=False).stderr)

    def test_v020_slice_elements_can_be_borrowed_for_a_call(self):
        program = """
            func add(first: mut i32, second: mut i32) void { first++; second++; }
            func read(item: in i32) i32 { item }
            func entry(values: []i32, readOnly: []const i32) i32 {
                add(mut values[0], mut values[0]);
                read(readOnly[0])
            }
            func main() !void {
                var data = [_]i32{10};
                io.println(entry(data[:], data[:]))!;
            }
        """
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                self.hosted(program, "12\n", optimization)
        self.hosted("""
            func identity(value: in i32) *const i32 { raw value }
            func first(items: []const i32) *const i32 { identity(items[0]) }
            func main() !void {
                var data = [_]i32{42};
                var element = first(data[:]);
                io.println(*element)!;
            }
        """, "42\n")
        for expression in ("identity(data[:][0])", "first(data[:])"):
            with self.subTest(expression=expression):
                source = self.source("slice_escape.vqr", """
                    func identity(value: in i32) *const i32 { raw value }
                    func first(items: []const i32) *const i32 { identity(items[0]) }
                    func bad() *const i32 {
                        var data = [_]i32{7};
                        EXPR
                    }
                """.replace("EXPR", expression))
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(b"address of local storage cannot escape", result.stderr)

    def test_v020_rejects_invalid_argument_modes_and_borrows(self):
        prefix = '''
            func read(n: in i32) i32 { n }
            func edit(n: mut i32) void { n++; }
            func identity(n: in i32) *const i32 { raw n }
            func take(box: move ^i32) void {}
        '''
        cases = {
            "temporary_mut": ("edit(mut 1);", "borrow requires"),
            "const_mut": ("const n = 1; edit(mut n);", "read-only"),
            "shared_mut": ("var n = 1; ref r = n; edit(mut r);", "no accessible overload"),
            "implicit_pointer": ("var n = 1; var p = raw n; read(p);", "no accessible overload"),
            "raw_readonly": ("const n = 1; var p = raw n; edit(mut *p);", "read-only"),
            "implicit_box": ("var b = new i32(1)!; edit(mut b);", "no accessible overload"),
            "reference_escapes": ("var r = identity(1);", "borrow from a temporary"),
            "implicit_move": ("var b = new i32(1)!; take(b);", "move"),
            "moved_value": ("var b = new i32(1)!; take(move(b)); read(*b);", "not initialized"),
            "moved_box_borrow": ("var b = new i32(1)!; ref r = *b; (move b).intoInner(); read(r);",
                                 "the Box allocation lifetime has ended"),
            "shared_pattern": ("var n = some(1); if let some(ref r) = n { r++; }", "writable"),
            "exclusive_pattern": ("const n = some(1); if let some(ref# r) = n {}", "writable storage"),
            "temporary_pattern_escape": ("""
                var base = 0;
                var escaped: *const i32 = switch some(1) {
                    some(ref r) => raw r,
                    null => raw base,
                };
            """, "ref patterns require an existing storage position"),
        }
        for name, (body, message) in cases.items():
            with self.subTest(case=name):
                source = self.source(name + ".vqr", prefix + "func f() !void { " + body + " }")
                self.assertIn(message.encode(), self.process(VAQC, "check", source, good=False).stderr)
        source = self.source("bad_return.vqr", "func f() *const i32 { var n = 1; raw n }")
        self.assertIn(b"address of local storage cannot escape", self.process(VAQC, "check", source, good=False).stderr)
        source = self.source("move_scalar.vqr", "func f(n: move i32) void {}")
        self.process(VAQC, "check", source)

    def test_v020_fixed_aliases_follow_pointer_position_and_permission(self):
        prelude = '''
            class Record {
                pub var number: i32;
                pub method get() i32 { number }
            }
            func read(n: in i32) i32 { n }
            func bump(n: mut i32) void { n++; }
        '''
        self.hosted(prelude + '''
            func through(pointer: *Record) i32 {
                ref loan = *pointer;
                var field = raw loan.number;
                read(*field)
            }
            func main() !void {
                var record = Record{number: 42};
                io.println(through(raw record))!;
            }
        ''', "42\n")
        for body, diagnostic in (
            ("read(pointer);", b"no accessible overload"),
            ("var field: *i32 = raw pointer.number; *field = 1;", b"found '*const i32'"),
        ):
            argument = "*Record" if body.startswith("read") else "*const Record"
            source = self.source("pointer-permission.vqr",
                prelude + "func check(pointer: " + argument + ") void { " + body + " }")
            self.assertIn(diagnostic, self.process(VAQC, "check", source, good=False).stderr)
        self.hosted(prelude + '''
            func main() !void {
                var record = Record{number: 41};
                var pointer = raw record;
                bump(mut (*pointer).number);
                ref loan = *pointer;
                io.println(loan.number)!;
                ref field = pointer.number;
                io.println(field)!;
                io.println(read(pointer.get()))!;
                bump(mut pointer.number);
                io.println(record.number)!;
            }
        ''', "42\n42\n42\n43\n")

    def test_v020_class_field_literals_preserve_known_address_origins(self):
        setup = """
            class Wrapper { pub var address: *const i32; }
        """
        program = setup + """
            func main() !void {
                var first = 17;
                var second = 29;
                var box = Wrapper{address: raw first};
                var copy = box;
                box.address = raw second;
                drop first;
                io.println(*box.address)!;
                var field = copy.address;
                var another = Wrapper{address: raw second};
                io.println(*another.address)!;
            }
        """
        for level in ("-O0", "-O2"):
            self.hosted(program, "29\n29\n", level)
        cases = {
            "escape": ("""
                func leak() Wrapper { var value = 1; Wrapper{address: raw value} }
                func main() void { var box = leak(); }
            """, "local storage cannot escape"),
            "field-use": ("""
                func main() void {
                    var value = 1;
                    var box = Wrapper{address: raw value};
                    var copy = box;
                    drop value;
                    var dead = *copy.address;
                }
            """, "target lifetime has ended after drop"),
        }
        for name, (body, diagnostic) in cases.items():
            with self.subTest(case=name):
                source = self.source(name + "/main.vqr", "package main\n" + setup + body)
                self.assertIn(diagnostic.encode(), self.process(VAQC, "check", source, good=False).stderr)

    def test_v020_nested_aggregate_retains_field_address_origins(self):
        definitions = """
            class View { pub var address: *const i32; }
            class Outer { pub var inner: View; }
        """
        for level in ("-O0", "-O2"):
            self.hosted(definitions + """
                func main() !void {
                    var value = 31;
                    var outer = Outer{inner: {address: raw value}};
                    var copy = outer;
                    io.println(*copy.inner.address)!;
                }
            """, "31\n", level)
        source = self.source("invalid-nested/main.vqr", definitions + """
            func main() void {
                var value = 31;
                var outer = Outer{inner: {address: raw value}};
                var copy = outer;
                drop value;
                var dead = *copy.inner.address;
            }
        """)
        result = self.process(VAQC, "check", source, good=False)
        self.assertIn(b"target lifetime has ended after drop", result.stderr)

    def test_v020_aggregate_defaults_use_declaration_scope(self):
        self.source("models/config.vqr", """
            package models
            func defaultValue<T>(value: T) T { value }
            const seed: i32 = 17;
            pub class Config<T: Copyable, comptime Extra: i32> {
                pub var value: T = defaultValue<T>(seed);
                pub var extra: i32 = Extra;
                pub var other: i32;
            }
        """)
        source = self.source("main.vqr", """
            package main
            import (models, io)
            func defaultValue(value: i32) i32 { value + 1 }
            func main() !void {
                var seed = 25;
                var config = models.Config<i32, 4>{other: defaultValue(seed)};
                io.println(config.value)!;
                io.println(config.other)!;
                io.println(config.extra)!;
            }
        """)
        for level in ("-O0", "-O2"):
            self.process(VAQC, level, source, "-o", "program")
            self.assertEqual(self.process("./program").stdout, b"17\n26\n4\n")

    def test_v020_class_results_link_known_fields_to_callers(self):
        setup = """
            class Handle { pub var address: *const i32; }
            func hold(value: in i32) Handle { Handle{address: raw value} }
            class Source {
                pub var value: i32;
                pub method view() Handle { hold(value) }
            }
            const globalValue: i32 = 25;
            func choose(local: in i32, useLocal: bool) Handle {
                if useLocal { return hold(local); }
                Handle{address: raw globalValue}
            }
        """
        program = setup + """
            func main() !void {
                var source = Source{value: 47};
                var tracked = source.view();
                io.println(*tracked.address)!;
                var local = 11;
                var global = choose(local, false);
                drop local;
                io.println(*global.address)!;
            }
        """
        for level in ("-O0", "-O2"):
            self.hosted(program, "47\n25\n", level)
        cases = {
            "escaped": ("""
                func leak() Handle { var local = 11; hold(local) }
                func main() void { var handle = leak(); }
            """, "local storage cannot escape"),
            "temporary": ("""
                func main() void { var handle = hold(85); }
            """, "borrow from a temporary cannot escape"),
            "replaced": ("""
                func main() void {
                    var source = Source{value: 47};
                    var handle = source.view();
                    source = Source{value: 23};
                    var dead = *handle.address;
                }
            """, "projected storage position was invalidated"),
        }
        for name, (body, diagnostic) in cases.items():
            with self.subTest(case=name):
                source = self.source(name + "/main.vqr", "package main\n" + setup + body)
                self.assertIn(diagnostic.encode(), self.process(VAQC, "check", source, good=False).stderr)

    def test_v020_direct_methods_check_definite_reads_of_pointer_fields(self):
        setup = """
            class Handle {
                pub const addr: *const i32;
                pub method value() i32 { *addr }
                pub method describe() i32 { 42 }
                pub method maybe(read: bool) i32 { if read { *addr } else { 8 } }
                pub method addressOnly() *const i32 { raw *addr }
            }
            func hold(value: in i32) Handle { Handle{addr: raw value} }
        """
        program = setup + """
            func main() !void {
                var number = 17;
                var handle = hold(number);
                io.println(handle.value())!;
                drop number;
                io.println(handle.describe())!;
                io.println(handle.maybe(false))!;
                var pointer = handle.addressOnly();
            }
        """
        for level in ("-O0", "-O2"):
            self.hosted(program, "17\n42\n8\n", level)
        source = self.source("read-after-drop/main.vqr", "package main\n" + setup + """
            func main() void {
                var number = 17;
                var handle = hold(number);
                drop number;
                var dead = handle.value();
            }
        """)
        self.assertIn(b"target lifetime has ended after drop",
                      self.process(VAQC, "check", source, good=False).stderr)

    def test_v020_default_raw_pointer_access(self):
        prelude = """
            interface Readable { method get() i32; }
            class Item {
                #implements: Readable
                pub var number: i32;
                pub init(n: i32) : number(n) {}
                pub method get() i32 { self.number }
                pub method nested() i32 { self.get() }
            }
            func add<T:Copyable>(position: mut T, step: func(mut T) void) void { step(mut position); }
            func bump(position: mut i32) void { position++; }
            unsafe func restricted() i32 { 0 }
        """
        for body, diagnostic in (
            ("var number = two.number;", "only one layer is dereferenced"),
            ("var number = two.get();", "only one layer is dereferenced"),
            ("var number: Item = p;", "error[E201]: expected 'main.Item', found '*main.Item'"),
            ("(*readonly).number = 7;", "error[E200]: assignment requires a writable location"),
            ("add(mut readonly.number,bump);", "read-only"),
            ("restricted();", "requires an unsafe block"),
        ):
            with self.subTest(body=body):
                source = self.source("negative/raw-access.vqr", "package main\n" + prelude +
                    "func f(p: *Item, two: **Item, readonly: *const Item) void { " + body + " }")
                error = self.process(VAQC, "check", source, good=False).stderr
                self.assertIn(diagnostic.encode(), error)
        main = self.source("main.vqr", "package main\n" + prelude + """
            func main() !i32 {
                var item = Item(1);
                var p = raw item;
                (*p).number = 38;
                add(mut p.number,bump);
                add(mut (*p).number,bump);
                var reader: *const Readable = raw item;
                var ownedValue = new i32(2)!;
                if p.get() == 40 && reader.get() == 40 && item.nested() + *ownedValue == 42 { 0 } else { 1 }
            }
        """)
        self.process(VAQC, "check", "--editor-symbols", main)
        for level in ("-O0", "-O2"):
            self.process(VAQC, "run", level, main)

    def test_v020_wrapper_tag_queries_borrow_owned_payloads(self):
        main = self.source("main.vqr", """
            package main
            import (core, result)
            error ExampleError { Failed }
            func main() !i32 {
                var optional: ?^i32 = some(new i32(20)!);
                var success: !^i32 = ok(new i32(22)!);
                var failure: !^i32 = ExampleError.Failed;
                if !core.isSome(optional) || !core.isNone<i32>(null) ||
                   !core.isOk(success) || !result.isOk(success) ||
                   !core.isErr(failure) || !result.isErr(failure) ||
                   result.errorOf(success) != null ||
                   result.errorOf(failure).unwrap() != ExampleError.Failed { return 1; }
                var first = (move optional).unwrap();
                var second = (move success)!;
                if *first + *second == 42 { 0 } else { 1 }
            }
        """)
        self.process(VAQC, "run", main)
        invalid = self.source("invalid.vqr", """
            import (core)
            func f(p: *const ?i32) bool { core.isSome<i32>(p) }
        """)
        self.process(VAQC, "check", invalid, good=False)

    def test_v020_generic_call_infers_explicit_standalone_lambda(self):
        self.hosted("""
            func traced(value: i32) i32 { io.println(value)! catch {}; value }
            func run<F: func(i32) i32 + Copyable>(left: i32, callback: F, right: i32) i32 {
                callback(left + right)
            }
            func run(left: i32, callback: func(i64) i64, right: i32) i32 { 99 }
            func through<T: Copyable>(callback: func(T) T, value: T) T { callback(value) }
            func consuming<F: func(move ^i32) i32 + Copyable>(callback: F, value: move ^i32) i32 { callback(move(value)) }
            func main() !void {
                io.println(run(traced(2), (value: i32) i32 => traced(value * 2), traced(3)))!;
                io.println(through((value: u16) u16 => value + 1u16, 7u16))!;
                io.println(consuming((owner: move ^i32) i32 => (move owner).intoInner(), new i32(21)!))!;
            }
        """, "2\n3\n10\n10\n8\n21\n")
        prelude = "func use<F: Copyable>(callback: F) i32 { 0 }\n"
        for name, arg in {
            "missing_parameter_type": "value => value + 1",
            "missing_return_type": "(value: i32) => value + 1",
            "capturing_environment": "[local](value: i32) i32 => local + value",
        }.items():
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", prelude +
                    "func main() i32 { var local = 3; use(" + arg + ") }")
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(b"no accessible overload", result.stderr)

    def test_v020_audit_generic_copy_declarations(self):
        good = """
            import (meta)
            func copy<T>(value: T) T { value }
            func copyMovable<T: Movable>(value: T) T { value }
            func borrow<T>(value: in T) void {}
            func consume<T: Movable>(value: move T) void {}
            func descriptor<T>(p: *const T, s: []const T, r: in T) void {}
            func optional<T>(value: ?T) void {}
            func result<T>(value: !T) void {}
            func tuple<T>(value: (T, [2]T)) void {}
            type Callback<T: Copyable> = func(T) void;
            type BorrowCallback<T> = func(in T) void;
            class Holder<T> {
                comptime if meta.isCopyable<T>() {
                    pub method# accept(value: T) void {}
                } else {
                    pub method# accept(value: move T) void {}
                }
            }
            class Bounded<T: Copyable> {
                pub method# accept(value: T) void {}
                pub method# callback<U: Copyable>(value: func(U) T) void {}
            }
            class Implicit<T> {
                pub method# accept(value: T) void {}
                pub method# generic<U>(value: U) void {}
                comptime if true { pub method# conditional(value: T) void {} }
                pub method# shadow<T>(value: T) void {}
            }
            interface ImplicitInterface<T> { method# accept(value: T) void; }
            func main() void {}
        """
        source = self.source("generic-audit-good.vqr", good)
        self.process(VAQC, "check", source)
        cases = {
            "callback": "func invalid<T>(callback: func(T) void) void {}",
            "callback_alias": "type Bad<T> = func(T) void;",
            "field": "class Bad<T> { var callback: func(T) void; }",
            "else": ("import (meta)\nclass Bad<T> { comptime if meta.isCopyable<T>() {} "
                     "else { pub method accept(value: T) void {} } }"),
        }
        for name, body in cases.items():
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", body + "\nfunc main() void {}")
                result = self.process(VAQC, "check", source, good=False)
                diagnostic = (b"generic Value parameter requires a Copyable type" if name == "else"
                              else b"generic Value parameter requires a declared Copyable proof")
                self.assertIn(diagnostic, result.stderr, result.stderr.decode())
        # The transition switch must not be silently ignored by syntax-only mode.
        rejected = self.process(VAQC, "check", "--syntax-only", "--audit-generic-copy",
                                self.source("syntax.vqr", "func main() void {}"), good=False)
        self.assertIn(b"requires semantic check mode", rejected.stderr)

    def test_v020_default_generic_value_check_covers_build_and_run(self):
        cases = [
            ("func unused<T>(v: ^T) void {}", b"generic Value parameter requires a Copyable type"),
            ("func unused<T>() void { var callback: func(T) void; }",
             b"generic Value parameter requires a declared Copyable proof"),
        ]
        for signature, diagnostic in cases:
            source = self.source("main.vqr", signature + "\nfunc main() void {}")
            for command in ("build", "run"):
                with self.subTest(signature=signature, command=command):
                    result = self.process(VAQC, command, source, good=False)
                    self.assertIn(diagnostic, result.stderr)

    def test_v020_audit_generic_copy_aliases_and_nominal_types(self):
        prelude = """
            import (meta)
            type Identity<T> = T;
            type Wrapped<T> = ?Identity<T>;
            type Table<T, comptime N: usize> = [N]T;
            type Ptr<T> = *const T;
            type NeedsCopy<T: Copyable> = *const T;
            class Record<T> { var value: T; }
            class Descriptor<T> { var address: *const T; }
            enum Choice<T> { Empty, Value(T), }
            class Owner<T> {
                #copy: disabled
                var value: T;
            }
        """
        good = prelude + """
            func aliased<T>(value: Wrapped<Identity<T>>) void {}
            func array<T, comptime N: usize>(value: Table<T, N>) void {}
            func pointer<T>(value: Ptr<T>) void {}
            func record<T>(value: Record<T>) void {}
            func descriptor<T>(value: Descriptor<T>) void {}
            func enumValue<T>(value: Choice<T>) void {}
            func bounded<T: Copyable>(value: in NeedsCopy<Identity<T>>) void {}
            func nested<T: Copyable>(value: func(Identity<T>) void) void {}
            class SelfCopy<T> {
                var value: T;
                pub static func accept(value: Self) void {}
            }
            class Guarded<T, U> {
                comptime if meta.isCopyable<T>() && meta.isCopyable<U>() {
                    pub method# accept(value: (T, U)) void {}
                }
                comptime if !meta.isCopyable<T>() {} else {
                    pub method# acceptOther(value: Wrapped<T>) void {}
                }
            }
            func nestedRecord<T>(value: Record<Record<T>>) void {}
            class Either<T, U> {
                comptime if meta.isCopyable<T>() || meta.isCopyable<U>() {
                    pub method accept(value: (T, U)) void {}
                }
            }
            func main() void {}
        """
        source = self.source("symbolic-copy-good.vqr", good)
        self.process(VAQC, "check", source)
        cases = {
            "owner": ("func bad<T: Copyable>(value: Owner<T>) void {}", "generic Value parameter"),
            "box": ("func bad<T: Copyable>(value: ^T) void {}", "generic Value parameter"),
            "exclusive": ("func bad<T: Copyable>(value: (T, ^T)) void {}", "generic Value parameter"),
            "bound": ("func bad<T>(value: in NeedsCopy<T>) void {}", "generic type argument"),
            "alias_bound": ("type Bad<T> = NeedsCopy<T>;", "generic type argument"),
            "callback": ("func bad<T>(value: func(Identity<T>) void) void {}", "generic Value parameter"),
            "cycle": ("type A<T> = B<T>; type B<T> = A<T>; func bad<T>(value: A<T>) void {}",
                      "cyclic type alias"),
        }
        for name, (declaration, diagnostic) in cases.items():
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", prelude + declaration + "\nfunc main() void {}")
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(diagnostic.encode(), result.stderr, result.stderr.decode())

    def test_v020_nested_comptime_copy_conditions(self):
        source = self.source("nested.vqr", """
            import (meta)
            class Dispatch<T, U> {
                comptime if meta.isCopyable<T>() {
                    pub static func accept(value: T) i32 { 1 }
                } else {
                    comptime if meta.isCopyable<T>() || meta.isCopyable<U>() {
                        pub static func accept(value: U) i32 { 2 }
                    } else {
                        pub static func accept(value: move T) i32 { 3 }
                    }
                }
            }
            class Storage<T> {
                comptime if meta.isCopyable<T>() {
                    var value: T;
                } else {
                    comptime if !meta.isCopyable<T>() {
                        var address: *const T;
                    } else {
                        var impossible: ^T;
                    }
                }
            }
            func copyStorage<T>(value: Storage<T>) void {}
            func main() !i32 {
                Dispatch<i32, ^i32>.accept(1) + Dispatch<^i32, i32>.accept(2)
                    + Dispatch<^i32, ^i32>.accept(new i32(3)!) - 6
            }
        """)
        self.process(VAQC, "run", source)

        for case, member in {
            "reachable": "comptime if !meta.isCopyable<T>() { pub method take(value: T) void {} }",
            "unknown": "comptime if meta.isCopyable<U>() { pub method take(value: T) void {} }",
        }.items():
            with self.subTest(case=case):
                source = self.source(case + ".vqr", """
                    import (meta)
                    class Invalid<T, U> {
                        comptime if meta.isCopyable<T>() {} else {
                            """ + member + """
                        }
                    }
                """)
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(b"generic Value parameter requires a Copyable type", result.stderr)

    def test_v020_default_generic_copy_local_types_and_conditional_layout(self):
        prelude = """
            import (meta)
            type RequiresCopy<T: Copyable> = *const T;
            class BranchStorage<T> {
                comptime if meta.isCopyable<T>() {
                    var value: T;
                } else {
                    var address: *const T;
                }
            }
            class AlwaysOwned<T> {
                comptime if meta.isCopyable<T>() {
                    var value: ^T;
                } else {
                    var value: ^T;
                }
            }
            class ConditionalDrop<T> {
                comptime if meta.isCopyable<T>() {
                    deinit() {}
                } else {
                    deinit() {}
                }
                var address: *const T;
            }
            class SelectedCopy<T: Copyable> {
                #copy: enable
                var address: *const T;
                comptime if meta.isCopyable<T>() {
                    pub copy() Self { Self{address: address} }
                    deinit() {}
                }
            }
        """
        good = prelude + """
            func local<T: Copyable>(value: in T) void {
                var f: func(T) T = (v: T) T => v;
                var p: RequiresCopy<T>;
                var nested = { (v: T) T => v };
            }
            func borrowed<T>(value: in T) void {
                var f: func(in T) void;
                var g = (v: in T) void => {};
            }
            func selected<T>(value: BranchStorage<T>) void {}
            func custom<T: Copyable>(value: SelectedCopy<T>) void {}
            class Known<T: Copyable> {
                comptime if meta.isCopyable<T>() {
                    pub method# accept(value: T) void {}
                } else {
                    pub method# unreachable(value: ^T) void {}
                }
            }
            func main() void {}
        """
        source = self.source("copy-local-good.vqr", good)
        self.process(VAQC, "check", source)
        cases = {
            "binding": ("func bad<T>() void { var f: func(T) void; }", "generic Value parameter"),
            "lambda": ("func bad<T>() void { var f = (v: T) void => {}; }", "generic Value parameter"),
            "nested_lambda": ("func bad<T>() void { var f = () void => { "
                              "var g = (v: T) void => {}; }; }", "generic Value parameter"),
            "local_bound": ("func bad<T>() void { var p: RequiresCopy<T>; }", "generic type argument"),
            "new_type": ("func bad<T>() void { var x = new RequiresCopy<T>(null); }", "generic type argument"),
            "explicit_generic_arg": ("func bad<T>() void { meta.sizeOf<RequiresCopy<T>>(); }",
                                     "generic type argument"),
            "array_element": ("func bad<T>() void { var a: [2]func(T) void; }", "generic Value parameter"),
            "runtime_if": ("func bad<T>() void { if meta.isCopyable<T>() { var f = (v: T) void => {}; } }",
                           "generic Value parameter"),
            "conditional_owner": ("func bad<T>(value: AlwaysOwned<T>) void {}", "generic Value parameter"),
            "conditional_drop": ("func bad<T>(value: ConditionalDrop<T>) void {}", "generic Value parameter"),
        }
        for name, (declaration, diagnostic) in cases.items():
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", prelude + declaration + "\nfunc main() void {}")
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(diagnostic.encode(), result.stderr, result.stderr.decode())

    def test_v020_audit_generic_copy_call_constraints(self):
        prelude = """
            import (core)
            func needs<T: Copyable>(value: in T) void {}
            func needsPtr<T: Copyable>(value: *const T) void {}
            func pair<T: Copyable, U: Copyable>(a: in T, b: in U) void {}
            func size<T: Copyable>() usize { 0 }
            type Identity<T> = T;
            class Bounded<T: Copyable> {
                pub static func create() void {}
            }
            func overloaded<T: Copyable>(value: in T) void {}
            func overloaded<T>(value: *const T) void {}
        """
        good = prelude + """
            func explicit<T: Copyable>(value: in T) void { needs<T>(value); }
            func inferred<T: Copyable>(value: in T) void { needs(value); }
            func descriptor<T>(value: *const T) void { needs<*const T>(value); }
            func nested<T: Copyable>(value: *const T) void { needsPtr(value); }
            func mixed<T: Copyable, U: Copyable>(a: in T, b: in U) void { pair<T>(a, b); }
            func construct<T: Copyable>() void { Bounded<T>.create(); }
            func noGuess<T>(value: *const T) void { overloaded(value); }
            func shadow<T>(value: in T) void {
                var needs: func(in T) void = (x: in T) void => {};
                needs(value);
            }
            func main() void {}
        """
        source = self.source("copy-call-good.vqr", good)
        self.process(VAQC, "check", "--audit-generic-copy", source)
        cases = {
            "explicit": ("func bad<T>(value: in T) void { needs<T>(value); }", "generic call requires"),
            "inferred": ("func bad<T>(value: in T) void { needs(value); }", "generic call requires"),
            "pointer": ("func bad<T>(value: *const T) void { needsPtr(value); }", "generic call requires"),
            "local": ("func bad<T>() void { var value: T; needs(value); }", "generic call requires"),
            "partial": ("func bad<T: Copyable, U>(a: in T, b: in U) void { pair<T>(a, b); }",
                        "generic call requires"),
            "alias": ("func bad<T>() void { size<Identity<T>>(); }", "generic call requires"),
            "qualified": ("func bad<T: Movable>(value: in T) void { core.identity<T>(value); }",
                          "generic call requires"),
            "construction": ("func bad<T>() void { Bounded<T>.create(); }", "generic type argument"),
        }
        for name, (declaration, diagnostic) in cases.items():
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", prelude + declaration + "\nfunc main() void {}")
                result = self.process(VAQC, "check", "--audit-generic-copy", source, good=False)
                self.assertIn(diagnostic.encode(), result.stderr, result.stderr.decode())

    def test_v020_generic_copy_audit_of_named_instance_methods(self):
        self.source("workers/worker.vqr", """
            package workers
            import (meta)
            pub func reset<T>() void {}
            pub class Worker<Tag> {
                pub method reset<U: Copyable>() void {}
                pub method use<U: Copyable>(argument: in U) void {}
                pub method pair<A: Copyable, B: Copyable>(a: in A, b: in B) void {}
                pub method choose<U: Copyable>(argument: in U) void {}
                pub method choose<U>(argument: *const U) void {}
                comptime if meta.isCopyable<Tag>() {
                    pub method conditional<U: Copyable>(argument: in U) void {}
                } else {
                    pub method conditional<U>(argument: in U) void {}
                }
            }
        """)
        prelude = "import (workers as pkg)\n"
        cases = {
            "explicit": ("worker: in pkg.Worker<i32>, value: in T", "worker.use<T>(value)"),
            "inferred": ("worker: in pkg.Worker<i32>, value: in T", "worker.use(value)"),
            "partial": ("worker: in pkg.Worker<i32>, value: in T", "worker.pair<i32>(1, value)"),
        }
        for case, (parameters, call) in cases.items():
            for bound in ("", ": Copyable"):
                with self.subTest(case=case, bound=bound):
                    source = self.source(case + ("-good" if bound else "-bad") + ".vqr", prelude +
                                         f"func caller<T{bound}>({parameters}) void {{ {call}; }}")
                    result = self.process(VAQC, "check", "--audit-generic-copy", source, good=bool(bound))
                    if not bound:
                        self.assertIn(b"generic call requires a declared Copyable proof", result.stderr)

        bodies = {
            "local": "var worker: pkg.Worker<i32> = pkg.Worker<i32>(); { worker.use(value); }",
            "lambda": "var callback = (worker: in pkg.Worker<i32>) void => worker.reset<T>();",
        }
        for case, body in bodies.items():
            for bound in ("", ": Copyable"):
                with self.subTest(receiver=case, bound=bound):
                    source = self.source(case + ".vqr", prelude +
                                         f"func caller<T{bound}>(value: in T) void {{ {body} }}")
                    result = self.process(VAQC, "check", "--audit-generic-copy", source, good=bool(bound))
                    if not bound:
                        self.assertIn(b"generic call requires a declared Copyable proof", result.stderr)

        deferred = self.source("deferred.vqr", prelude + """
            func fallback<T>(worker: in pkg.Worker<i32>, argument: *const T) void {
                worker.choose<T>(argument);
            }
            func conditional<T, Tag>(worker: in pkg.Worker<Tag>, argument: in T) void {
                worker.conditional<T>(argument);
            }
            func shadow<T>(worker: in pkg.Worker<i32>, argument: in T) void {
                { var worker = 0; }
                worker.use<T>(argument);
            }
            func lexical<T>() void {
                pkg.reset<T>();
                { var pkg: pkg.Worker<i32> = pkg.Worker<i32>(); }
                pkg.reset<T>();
            }
            func uncaptured<T>() void {
                var pkg: pkg.Worker<i32> = pkg.Worker<i32>();
                var callback = () void => pkg.reset<T>();
            }
            func unknown<T, F>(worker: in F, argument: in T) void {
                worker.use<T>(argument);
            }
        """)
        self.process(VAQC, "check", "--audit-generic-copy", deferred)

    def test_v020_generic_copy_audit_alias_receivers_and_known_layouts(self):
        self.source("workers/worker.vqr", """
            package workers
            import (meta)
            pub class Worker<Tag> {
                pub method constrained<U: Copyable>(value: in U) void {}
                comptime if meta.isCopyable<Tag>() {
                    pub method conditional<U: Copyable>(value: in U) void {}
                } else {
                    pub method conditional<U>(value: in U) void {}
                }
            }
        """)
        self.source("aliases/alias.vqr", """
            package aliases
            import (workers as origin)
            pub type Renamed<T> = origin.Worker<T>;
            pub type Identity<T> = T;
        """)
        prelude = "import (workers, aliases as renamed)\ntype Local<T> = renamed.Renamed<T>;\n"
        cases = {
            "explicit": ("receiver: in Local<i32>, value: in T", "receiver.constrained<T>(value)"),
            "inferred": ("receiver: in renamed.Renamed<i32>, value: in T", "receiver.constrained(value)"),
            "concrete_layout": ("receiver: in workers.Worker<i32>, value: in T",
                                "receiver.conditional<T>(value)"),
            "alias_layout": ("receiver: in Local<i32>, value: in T", "receiver.conditional<T>(value)"),
            "generic_layout": ("receiver: in Local<Tag>, value: in T", "receiver.conditional<T>(value)"),
            "identity": ("receiver: in renamed.Identity<workers.Worker<i32>>, value: in T",
                         "receiver.constrained<T>(value)"),
        }
        for case, (parameters, call) in cases.items():
            for bound in ("", ": Copyable"):
                with self.subTest(case=case, bound=bound):
                    tag = ", Tag: Copyable" if case == "generic_layout" else ""
                    line = f"func use<T{bound}{tag}>({parameters}) void {{ {call}; }}"
                    source = self.source(case + ".vqr", prelude + line)
                    result = self.process(VAQC, "check", "--audit-generic-copy", "--diagnostics=json",
                                          source, good=bool(bound))
                    if not bound:
                        diagnostic = json.loads(result.stderr.splitlines()[0])
                        self.assertEqual(diagnostic["code"], "E230")
                        self.assertIn("generic call requires a declared Copyable proof", diagnostic["message"])
                        token = "<T>" if "<T>" in call else "value"
                        call_start = line.index(call)
                        begin = line.index(token, call_start) + (1 if token == "<T>" else 0)
                        end = begin + (1 if token == "<T>" else len(token))
                        self.assertEqual(diagnostic["range"]["start"], {"line": 2, "character": begin})
                        self.assertEqual(diagnostic["range"]["end"], {"line": 2, "character": end})

        control = self.source("known-layout-controls.vqr", prelude + """
            func unresolved<T, Tag>(receiver: in Local<Tag>, value: in T) void {
                receiver.conditional<T>(value);
            }
            func notCopyable<T>(receiver: in Local<^i32>, value: in T) void {
                receiver.conditional<T>(value);
            }
            class Fallback {
                pub method constrained<U>(value: in U) void {}
            }
            func lexical<T>(value: in T) void {
                var receiver: Local<i32> = Local<i32>();
                {
                    var receiver: Fallback = Fallback();
                    receiver.constrained<T>(value);
                }
            }
        """)
        self.process(VAQC, "check", "--audit-generic-copy", control)

    def test_v020_generic_copy_inference_in_nominal_and_callback_types(self):
        prelude = """
            class Slot<T, comptime N: usize> { pub var data: [N]T; }
            enum Choice<T> { Empty, Some(T), }
            func nested<U: Copyable>(x: in Slot<Choice<U>, 2>) void {}
            func callback<U: Copyable>(f: func(in U) void) void {}
            func factory<U: Copyable>(f: func() U) void {}
        """
        calls = {
            "nominal": ("x: in Slot<Choice<T>, 2>", "nested(x)"),
            "callback": ("x: func(in T) void", "callback(x)"),
            "result": ("x: func() T", "factory(x)"),
        }
        for case, (parameter, call) in calls.items():
            for bound in ("", ": Copyable"):
                with self.subTest(case=case, bound=bound):
                    source = self.source(case + ("-good" if bound else "-bad") + ".vqr", prelude +
                                         f"func caller<T{bound}>({parameter}) void {{ {call}; }}")
                    result = self.process(VAQC, "check", "--audit-generic-copy", source, good=bool(bound))
                    if not bound:
                        self.assertIn(b"generic call requires a declared Copyable proof", result.stderr)

    def test_v020_value_parameters_require_copyable_even_for_temporaries(self):
        cases = {
            "signature": "func f(x: ^i32) void {}",
            "nested_noncopyable_signature": "func f(x: (i32, ^i32)) void {}",
            "generic_temporary": """
                func f<T: Movable>(x: T) void {}
                func caller() !void { f<^i32>(new i32(1)!); }
            """,
            "generic_explicit_move": """
                func f<T: Movable>(x: T) void {}
                func caller() !void { var box = new i32(1)!; f(move(box)); }
            """,
            "constructor": """
                class Owner<T: Movable> {
                    var payload: T;
                    pub init(value: T) : payload(move(value)) {}
                }
                func caller() !void { var x = Owner<^i32>(new i32(1)!); }
            """,
            "promoted_method": """
                class Inner {
                    pub method use<T: Movable>(value: T) void {}
                }
                class Outer { pub embed Inner; pub init() : Inner(Inner()) {} }
                func caller() !void { var x = Outer(); x.use<^i32>(new i32(1)!); }
            """,
            "dynamic": """
                interface Receiver { method use<T: Movable>(value: T) void; }
                func caller(receiver: in Receiver) !void { receiver.use<^i32>(new i32(1)!); }
            """,
            "deferred": """
                func f<T: Movable>(x: T) void {}
                func caller() !void { defer f<^i32>(new i32(1)!); }
            """,
            "function_type": "type Handler = func(^(i32, i32)) void;",
            "recursive_function_type": """
                class Item { var next: ^i32; var callback: Callback; }
                type Callback = func(Item) void;
            """,
            "lambda": "func caller() void { var f = (value: ^i32) void => {}; }",
            "closure": "func caller() void { var n = 1; var f = [n](value: ^i32) i32 => n; }",
        }
        for name, program in cases.items():
            with self.subTest(case=name):
                source = self.source(name + "/main.vqr", program)
                error = self.process(VAQC, "check", source, good=False).stderr
                self.assertIn(b"Value parameter requires a Copyable type", error)

    def test_v020_value_copy_and_explicit_borrow_move_modes_remain_distinct(self):
        source = self.source("main.vqr", """
            class Item { var callback: Callback; }
            type Callback = func(Item) void;
            func scalar<T: Copyable>(value: T) T { value }
            func read(owner: in ^i32) i32 { *owner }
            func edit(owner: mut ^i32, value: i32) void { *owner = value; }
            func take(owner: move ^i32) i32 { (move owner).intoInner() }
            interface Dispatcher { method apply<T: Copyable>(value: T) T; }
            class Dispatch {
                #implements: Dispatcher
                pub method apply<U: Copyable>(value: U) U { value }
            }
            func dynamic(dispatch: *const Dispatcher) i32 { dispatch.apply(2) }
            func main() !i32 {
                var value = 1;
                ref r = value;
                var borrowCopy: func(in i32) i32 = (arg: in i32) i32 => arg;
                var owner = new i32(read(new i32(3)!) + borrowCopy(r))!;
                var update: func(mut ^i32, i32) void = edit;
                update(mut owner, scalar(5));
                var consume: func(move ^i32) i32 = take;
                var dispatch = Dispatch();
                var sum = dynamic(raw dispatch) + consume(move(owner)) + consume(new i32(7)!);
                sum - 14
            }
        """)
        self.process(VAQC, "build", "-O2", source, "-o", "program")
        self.process("./program")

    def test_v020_consuming_captured_box_requires_moving_the_closure(self):
        setup = """
            var owner = new i32(9)!;
            var take = [move owner]() i32 => (move owner).intoInner();
        """
        source = self.source("repeat.vqr", "func main() !void { " + setup + "take(); take(); }")
        self.assertIn(b"closure must be consumed with move",
                      self.process(VAQC, "check", source, good=False).stderr)
        self.hosted("func main() !void { " + setup + """
            io.println((move take)())!;
        }""", "9\n", "build", "-O2")
        source = self.source("again.vqr", "func main() !void { " + setup +
                             "(move take)(); (move take)(); }")
        self.assertIn(b"not initialized", self.process(VAQC, "check", source, good=False).stderr)

    def test_v020_if_let_and_labeled_loops(self):
        self.hosted('''
            func main() !void {
                var n = 0;
                outer: for n < 4 {
                    n++;
                    for i in 0..3 {
                        if n == 2 { continue outer; }
                        if n == 3 { break outer; }
                        if let some(value) = some(n + i) { io.println(value)!; }
                    }
                }
                var missing: ?i32 = null;
                if let some(value) = missing { io.println(value)!; } else { io.println(n)!; }
                var item = some(4);
                if let some(ref# value) = item { value++; }
                if let some(ref value) = item { io.println(value)!; }
                var six = some(6);
                if let some(ref value) = six {
                    ref saved = value;
                    io.println(saved)!;
                }
            }
        ''', "1\n2\n3\n3\n5\n6\n")

    def test_v020_explicit_capture_modes(self):
        self.hosted("""
            func main() !void {
                var count = 5;
                var scale = 2;
                {
                    var first = [ref count, ref scale]() i32 => count * scale;
                    var second = [ref count]() i32 => count + 1;
                    var copy = first;
                    io.println(first() + second() + copy())!;
                    ref borrowed = second;
                    io.println(borrowed())!;
                    io.println(count)!;
                }
                {
                    var increment = [ref# count, scale](by: i32) i32 => {
                        count += by * scale;
                        count
                    };
                    io.println(increment#(3))!;
                    var transferred = move(increment);
                    io.println(transferred#(2))!;
                }
                count++;
                io.println(count)!;
            }
        """, "26\n6\n5\n11\n15\n16\n")

    def test_v020_mixed_capture_permissions_follow_projections(self):
        self.hosted("""
            class Record {
                pub var shared: i32;
                pub var exclusive: i32;
                pub var spare: i32;
                pub init() : shared(2), exclusive(4), spare(6) {}
            }
            func main() !void {
                var record = Record();
                var a = 10;
                var d = new i32(20)!;
                {
                    ref b = record.shared;
                    ref# c = record.exclusive;
                    var callback = [a, ref b, ref# c, move d]() i32 => {
                        c += b;
                        a + c + *d
                    };
                    var anotherReader = [ref b]() i32 => b;
                    io.println(record.shared + anotherReader())!;
                    record.spare++;
                    io.println(callback#())!;
                    var transferred = move(callback);
                    io.println(transferred#())!;
                }
                io.println(record.exclusive + record.spare)!;
                var x = 2;
                var y = 6;
                {
                    var callback = [ref# x, ref# y]() void => { x++; y *= 2; };
                    callback#();
                }
                io.println(x + y)!;
            }
        """, "4\n36\n38\n15\n15\n")

    def test_v020_explicit_capture_rejections(self):
        cases = {
            "legacy": ("var n = 0; var f = [&n]() i32 => n;",
                       b"legacy closure capture"),
            "write_through_shared": ("var n = 0; var f = [ref n]() void => { n++; };",
                                     b"assignment requires a writable location"),
            "write_during_shared": ("var n = 0; var f = [ref n]() i32 => n; n++;",
                                    b"access conflicts with active borrow"),
            "read_during_exclusive": ("var n = 0; var f = [ref# n]() void => { n++; }; var copy = n;",
                                      b"access conflicts with active borrow"),
            "overlap": ("var n = 0; var f = [ref n]() i32 => n; var g = [ref# n]() i32 => n;",
                        b"access conflicts with active borrow"),
            "immutable_exclusive": ("const n = 1; var f = [ref# n]() i32 => n;",
                                    b"cannot borrow a read-only object mutably"),
            "copy_exclusive": ("var n = 0; var f = [ref# n]() i32 => n; var copy = f;",
                               b"cannot copy"),
            "escaping": ("var f = { var n = 0; [ref n]() i32 => n };",
                         b"reference would outlive its owner"),
            "escaping_environment": ("var n = 0; var f = { var g = [ref n]() i32 => n; raw g };",
                                     b"a raw address cannot expose reference storage"),
            "move_borrowed_environment": ("var n = 0; var f = [ref n]() i32 => n; "
                                          "ref alias = f; var moved = move(f);",
                                          b"access conflicts with active borrow of 'f'"),
            "raw_bypass": ("var n = 0; var f = [ref n]() *i32 => raw n;",
                           b"found '*const i32'"),
            "raw_pointer_capture": ("var n = 0; var p = raw n; var f = [ref p]() i32 => *p;",
                                    b"capture requires a place without untracked or nested borrows"),
            "copy_owner": ("var owner = new i32(4)!; var f = [owner]() i32 => *owner;",
                           b"copy capture requires a Copyable value"),
            "same_place_mixed": ("var n = 0; ref part = n; var f = [ref part, ref# n]() i32 => part + n;",
                                 b"access conflicts with active borrow"),
            "exclusive_alias_blocked": ("var n = 0; ref# part = n; var x = 1; "
                                         "var f = [ref x, ref# part]() i32 => x + part; part++;",
                                         b"access conflicts with active borrow"),
            "second_origin_escapes": ("var outer = 1; var f = { var inner = 1; "
                                      "[ref outer, ref# inner]() i32 => outer + inner };",
                                      b"reference would outlive its owner"),
            "owned_raw_bypass": ("var n = 0; var p = raw n; var f = [ref n, p]() i32 => n + *p;",
                                 b"owned captures in a scoped closure cannot carry untracked borrows"),
            "carrier_projection_escapes": ("var n = 0; var f = [ref n]() i32 => n; "
                                           "var alias = { var inner = (f, 1); ref slot = inner.1; raw slot }; "
                                           "var expired = *alias;",
                                           b"error[E230]: reference would outlive its owner"),
        }
        for name, (body, diagnostic) in cases.items():
            with self.subTest(name=name):
                source = self.source(f"{name}/main.vqr", "func run() !void { " + body + " }")
                audit = ("--audit-borrows",) if b"active borrow" in diagnostic else ()
                result = self.process(VAQC, "check", *audit, source, good=False)
                self.assertIn(diagnostic, result.stderr, result.stderr.decode())

    def test_v020_deferred_calls_capture_and_unwind(self):
        program = """
            class Probe {
                var id: i32;
                pub init(id: i32) : id(id) {}
                pub method report() void { record(id); }
                deinit() { record(id + 100); }
            }
            error Stop { Failure }
            func record(value: i32) void { io.println(value)! catch {}; }
            func other(value: i32) void { record(value + 1000); }
            func pair(left: i32, right: i32) void { record(left); record(right); }
            func observe(value: i32) i32 { record(value); value }
            func readBorrow(value: in i32) void { record(value); }
            func consume(box: move ^i32) void { record((move box).intoInner()); }
            func failArgument() !i32 { Stop.Failure }
            func pendingFailure() !void {
                defer record(30);
                defer record(failArgument()!);
            }
            func laterFailure() !void {
                defer record(33);
                var failed = failArgument()!;
            }
            func destroy(probe: move ^Probe, value: i32) void { record(value); }
            func failedAfterMove() !void {
                defer record(37);
                var ownedValue = new Probe(38)!;
                defer destroy(move(ownedValue), failArgument()!);
            }
            func optionalFailure() ?i32 {
                defer record(35);
                var missing: ?i32 = null;
                missing?
            }
            func returnCase() i32 {
                var first = Probe(1);
                var value = 2;
                defer record(observe(value));
                value = 3;
                var second = Probe(4);
                defer record(5);
                return observe(6);
            }
            func main() !void {
                record(returnCase());
                {
                    var target: func(i32) void = record;
                    defer target(7);
                    target = other;
                    var probe = Probe(8);
                    defer probe.report();
                    var box = new i32(9)!;
                    defer consume(move(box));
                    record(10);
                }
                var source = 11;
                { defer readBorrow(source); }
                source = 12;
                record(source);
                {
                    defer pair(observe(13), observe(14));
                    record(15);
                }
                pendingFailure()! catch { record(31); };
                laterFailure()! catch { record(34); };
                if optionalFailure() == null { record(36); }
                failedAfterMove()! catch { record(39); };
                outer: for n in 0..4 {
                    defer record(n + 40);
                    for m in 0..1 {
                        defer record(45);
                        if n == 0 { continue outer; }
                        if n == 2 { break outer; }
                    }
                    record(49);
                }
            }
        """
        expected = ("2\n6\n5\n104\n2\n101\n6\n10\n9\n8\n108\n7\n11\n12\n"
                    "13\n14\n15\n13\n14\n30\n31\n33\n34\n35\n36\n138\n37\n39\n"
                    "45\n40\n45\n49\n41\n45\n42\n")
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                self.hosted(program, expected, optimization)

    def test_v020_deferred_call_diagnostics(self):
        prefix = """
            class Probe {
                pub init() {}
                pub method report() void {}
                pub method withArg(value: i32) void {}
                deinit() {}
            }
            func record(x: i32) void {}
            func read(x: in i32) void {}
            func borrowProbe(x: in Probe) void {}
            func mutate(x: mut i32) void {}
            func mixed(x: (*const i32, str)) void {}
            func fallible() !void {}
            func value() i32 { 1 }
        """
        cases = {
            "non_call": ("defer 1;", "defer requires a call"),
            "missing_semicolon": ("defer record(1)", "expected ';'"),
            "temporary": ("defer read(1);", "borrow from a temporary"),
            "overwritten": ("var x = 1; defer read(x); x = 2;", "active borrow"),
            "exclusive": ("var x = 1; defer mutate(mut x); record(x);", "active borrow"),
            "moved": ("var x = Probe(); defer borrowProbe(x); var y = move(x);", "active borrow"),
            "method_receiver": ("var x = Probe(); defer x.report(); var y = move(x);", "active borrow"),
            "receiver_argument_replaces_owner": (
                "var box = new Probe()!; defer (*box).withArg({ box = new Probe()!; 0 });",
                "active borrow",
            ),
            "mixed_aggregate": (
                'var x = 1; var pair: (*const i32, str) = (raw x, "view"); defer mixed(pair);',
                "untracked borrows",
            ),
            "unhandled_error": ("defer fallible();", "defer requires a runtime void call"),
            "non_void": ("defer value();", "defer requires a runtime void call"),
        }
        for name, (body, message) in cases.items():
            with self.subTest(case=name):
                source = self.source(name + ".vqr", prefix + "func main() !void { " + body + " }")
                audit = ("--audit-borrows",) if "active borrow" in message else ()
                self.assertIn(message.encode(), self.process(VAQC, "check", *audit, source, good=False).stderr)

    def test_v020_defer_raw_selector_uses_explicit_dereference_checks(self):
        prelude = '''
            class Probe {
                pub var number: i32;
                pub method report() void { record(number); }
                pub method later() void { defer { record(self.number); } }
            }
            func record(n: i32) void { io.println(n)! catch {}; }
        '''
        cases = (
            ("defer pointer.report();", b"deferred borrow must have an owner"),
            ("defer (*pointer).report();", b"deferred borrow must have an owner"),
        )
        for body, diagnostic in cases:
            with self.subTest(body=body):
                source = self.source("defer-raw.vqr", "import (io)\n" + prelude +
                                     "func check(pointer: *Probe) void { " + body + " }")
                self.assertIn(diagnostic, self.process(VAQC, "check", source, good=False).stderr)
        program = prelude + '''
            class Holder {
                pub init() {}
                pub method report(value: i32) void { record(value); }
                pub method delayed() void {
                    var pointer = self;
                    defer pointer.report(20);
                    defer (*pointer).report(21);
                }
            }
            class Initialized {
                var number: i32;
                pub init(n: i32) : number(n) { defer record(self.number); }
            }
            func main() void {
                var holder = Holder();
                holder.delayed();
                var initialized = Initialized(13);
                var probe = Probe{number: 7};
                var pointer = raw probe;
                defer record((*pointer).number);
                probe.number = 9;
                defer (*pointer).report();
                probe.later();
                defer {
                    var n = 11;
                    var p = raw n;
                    record(*p);
                    var other = Probe{number: 12};
                    var address = raw other;
                    record(address.number);
                }
            }
        '''
        for level in ("-O0", "-O2"):
            with self.subTest(level=level):
                self.hosted(program, "21\n20\n13\n9\n11\n12\n9\n7\n", level)

    def test_v020_deferred_blocks_capture_lexical_bindings(self):
        program = """
            error BlockError { Failed }
            class Receiver {
                var id: i32;
                pub init(id: i32) : id(id) {}
                pub method reportLater() void {
                    defer { record(id); }
                    record(61);
                }
            }
            func record(value: i32) void { io.println(value)! catch {}; }
            func cleanup() !void { BlockError.Failed }
            func formerExit() !i32 {
                defer {
                    cleanup()! catch (reason) {
                        if reason == BlockError.Failed { record(100); }
                    };
                }
                return 101;
            }
            func preservedError() !void {
                defer { cleanup()! catch { record(102); }; }
                cleanup()!;
            }
            func main() !void {
                var outside = 7;
                {
                    defer {
                        record(outside);
                        var local = 3;
                        defer { record(local); }
                        for i in 0..4 {
                            if i == 0 { continue; }
                            if i == 2 { break; }
                            record(40 + i);
                        }
                    }
                    var outside = 8;
                    record(outside);
                }
                var state = 1;
                {
                    defer { state += 3; }
                    defer record(55);
                    record(50);
                }
                record(state);
                var free: i32;
                {
                    defer { var free = 10; record(free); }
                    free = 9;
                    record(free);
                }
                var receiver = Receiver(62);
                receiver.reportLater();
                record(formerExit()!);
                preservedError()! catch (reason) {
                    if reason == BlockError.Failed { record(103); }
                };
            }
        """
        expected = "8\n7\n41\n3\n50\n55\n4\n9\n10\n61\n62\n100\n101\n102\n103\n"
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                self.hosted(program, expected, optimization)

    def test_v020_deferred_block_rejects_escaping_control_and_invalid_captures(self):
        prefix = """
            error BlockError { Failed }
            func cleanup() !void { BlockError.Failed }
            func show(n: i32) void {}
        """
        cases = {
            "returns": ("defer { return; }", "deferred cleanup cannot return"),
            "loop_exit": ("for { defer { break; } break; }", "deferred cleanup cannot jump"),
            "propagated_error": ("defer { cleanup()!; }", "deferred cleanup cannot propagate"),
            "propagated_absence": (
                "defer { var missing: ?i32 = null; var value = missing?; }",
                "deferred cleanup cannot propagate",
            ),
            "ignored_error": ("defer { cleanup(); }", "unused error result"),
            "bound_but_ignored_error": (
                "defer { var unused = cleanup(); }",
                "handle the error before binding",
            ),
            "empty_catch": ("defer { cleanup()! catch {}; }", "empty catch discards"),
            "write_after_read_capture": ("var x = 1; defer { show(x); } x = 2;", "active borrow"),
            "read_after_write_capture": ("var x = 1; defer { x = 2; } show(x);", "active borrow"),
            "uninitialized": ("var x: i32; defer { show(x); } x = 1;", "not initialized"),
            "move_capture": (
                "var box = new i32(1)!; defer { var moved = move(box); }",
                "source cannot be moved",
            ),
            "deferred_raw": (
                "var x = 1; var y = raw x; defer { unsafe { show(*y); } }",
                "untracked borrows",
            ),
        }
        for name, (body, message) in cases.items():
            with self.subTest(case=name):
                source = self.source(name + ".vqr", prefix + "func main() !void { " + body + " }")
                audit = ("--audit-borrows",) if "active borrow" in message else ()
                self.assertIn(message.encode(), self.process(VAQC, "check", *audit, source, good=False).stderr)

    def test_v020_deferred_closures_keep_their_environment(self):
        program = """
            error Stop { Failure }
            class Probe {
                var id: i32;
                pub init(id: i32) : id(id) {}
                deinit() { record(id + 100); }
            }
            func record(value: i32) void { io.println(value)! catch {}; }
            func failed() !i32 { Stop.Failure }
            func abandon() !void {
                var resource = new Probe(24)!;
                var callback = [move resource] (value: i32) void => { record(value); };
                defer (move callback)(failed()!);
            }
            func main() !void {
                {
                    var base = 20;
                    var callback = [base] (amount: i32) void => { base += amount; record(base); };
                    defer callback#(2);
                    base = 99;
                    record(21);
                }
                {
                    var ownedValue = new i32(23)!;
                    var consuming = [move ownedValue] () void => { var box = move(ownedValue); record((move box).intoInner()); };
                    defer (move consuming)();
                    record(22);
                }
                abandon()! catch { record(25); };
            }
        """
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                self.hosted(program, "21\n22\n22\n23\n124\n25\n", optimization)

        invalid = self.source("moved_callback.vqr", """
            func main() void {
                var number = 1;
                var callback = [number] () void => { number++; };
                defer callback#();
                var moved = move(callback);
            }
        """)
        self.assertIn(b"conflicts with active borrow", self.process(VAQC, "check", "--audit-borrows", invalid, good=False).stderr)
        invalid = self.source("mutable_callback_capture.vqr", """
            func main() void {
                var number = 1;
                var callback = [number] () void => { number++; };
                defer { callback#(); }
                callback#();
            }
        """)
        self.assertIn(b"conflicts with active borrow", self.process(VAQC, "check", "--audit-borrows", invalid, good=False).stderr)

    def test_v020_defer_checked_reference_captures(self):
        program = """
            func log(value: i32) void { io.println(value)! catch {}; }
            class Record {
                pub var left: i32;
                pub var right: i32;
                pub var spare: i32;
                pub init() : left(3), right(4), spare(5) {}
                deinit() { log(100 + right); }
            }
            func main() void {
                var record = Record();
                {
                    ref a = record.left;
                    ref# b = record.right;
                    var shared = [ref a](amount: i32) void => { log(a + amount); };
                    var exclusive = [ref a, ref# b]() void => { b += a; log(b); };
                    defer shared(1);
                    defer shared(2);
                    defer { exclusive#(); }
                    record.spare++;
                    log(record.spare);
                }
                log(record.right);
                {
                    var direct = [ref# record]() void => { record.right++; log(record.right); };
                    defer direct#();
                }
                {
                    var separately = 20;
                    var moved = [ref# separately]() void => { separately++; log(separately); };
                    defer (move moved)();
                    log(19);
                }
            }
        """
        for level in ("-O0", "-O2"):
            with self.subTest(level=level):
                self.hosted(program, "6\n7\n5\n4\n7\n8\n19\n21\n108\n", level)

    def test_v020_defer_checked_reference_capture_rejections(self):
        prelude = "import (io); func log(value: i32) void { io.println(value)! catch {}; }\n"
        cases = {
            "repeat_exclusive": ("var n = 1; var f = [ref# n]() void => { n++; }; "
                                 "defer f#(); defer f#();", "active borrow of 'f'"),
            "call_exclusive_before_cleanup": ("var n = 1; var f = [ref# n]() void => { n++; }; "
                                              "defer f#(); f#();", "active borrow of 'f'"),
            "call_after_deferred_block": ("var n = 1; var f = [ref# n]() void => { n++; }; "
                                          "defer { f#(); } f#();", "active borrow of 'f'"),
            "move_shared": ("var n = 1; var f = [ref n]() void => log(n); "
                            "defer f(); var g = move(f);", "active borrow of 'f'"),
            "overlapping_argument": ("var n = 1; var f = [ref# n](x: mut i32) void => { n++; x++; }; "
                                     "defer f#(mut n);", "active borrow of 'n'"),
            "expired_capture": ("defer ({ var n = 1; [ref n]() void => log(n) })();", "outlive"),
        }
        for name, (body, diagnostic) in cases.items():
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", prelude + "func main() void { " + body + " }")
                audit = ("--audit-borrows",) if "active borrow" in diagnostic else ()
                self.assertIn(diagnostic.encode(), self.process(VAQC, "check", *audit, source, good=False).stderr)

    def test_v020_closure_environment_mutation_preserves_shared_referents(self):
        self.hosted("""
            func record(value: i32) void { io.println(value)! catch {}; }
            func main() void {
                var referent = 10;
                {
                    ref view = referent;
                    var counter = 0;
                    var first = [ref view, counter]() void => {
                        counter++;
                        record(view + counter);
                    };
                    var second = first;
                    first#();
                    defer first#();
                    defer { second#(); }
                }
                referent++;
                record(referent);
            }
        """, "11\n11\n12\n11\n")

        invalid = self.source("closure_environment_reserved.vqr", """
            func main() void {
                var referent = 1;
                ref view = referent;
                var counter = 0;
                var update = [ref view, counter]() void => { counter += view; };
                defer update#();
                update#();
            }
        """)
        self.assertIn(b"active borrow of 'update'", self.process(VAQC, "check", "--audit-borrows", invalid, good=False).stderr)

    def test_v020_return_address_checks_permissions_and_known_local_escape(self):
        self.hosted("""
            import (opt);
            type MaybeAddress = ?*i32;
            func borrowAddress(value: mut ?i32) !MaybeAddress { opt.asMutPtr(mut value) }
            func main() !void {
                var number: ?i32 = some(41);
                (*borrowAddress(mut number)!.unwrap())++;
                io.println(number.unwrap())!;
            }
        """, "42\n")
        # v0.2 spec §4: source identity is internal; storage and permission
        # violations are checked on actual returned addresses, not type labels.
        cases = {
            "copied_parameter": ("func bad(value: i32) *const i32 { raw value }", "local storage"),
            "wrapped_copy": ("func bad(value: i32) ?*const i32 { some(raw value) }", "local storage"),
            "owned_parameter": ("func bad(owner: move ^i32) *const i32 { raw *owner }", "local storage"),
            "readonly": ("func bad(value: in i32) *i32 { raw value }", "*const i32"),
            "readonly_wrapped": ("type MaybeAddress = ?*i32; "
                                 "func bad(value: in i32) !MaybeAddress { ok(some(raw value)) }", "*const i32"),
            "readonly_receiver": ("class C { pub var n: i32; pub method address() *i32 { raw self.n } } "
                                  "func bad(c: in C) void { c.address(); }", "*const i32"),
        }
        for name, (body, diagnostic) in cases.items():
            with self.subTest(case=name):
                source = self.source(name + "/main.vqr", "package main; " + body + " func main() void {}")
                self.process(VAQC, "check", "--syntax-only", source)
                error = self.process(VAQC, "check", source, good=False).stderr
                self.assertIn(diagnostic.encode(), error, error.decode())

    def test_v020_borrow_projections(self):
        prelude = '''
            class Pair {
                pub var left: i32;
                pub var right: i32;
                pub init() : left(1), right(2) {}
            }
            func adjust(a: mut i32, b: mut i32) void { a++; b += 10; }
            func clear(pair: mut Pair) void { pair.left = 0; pair.right = 0; }
        '''
        self.hosted(prelude + '''
            func main() !void {
                var pair = Pair();
                adjust(mut pair.left, mut pair.right);
                {
                    ref# left = pair.left;
                    pair.right++;
                    left++;
                }
                io.println(pair.left)!;
                io.println(pair.right)!;
            }
        ''', "3\n13\n")
        for name, body in {
            "same_field": "var p = Pair(); adjust(mut p.left, mut p.left);",
            "whole_owner": "var p = Pair(); ref# r = p.left; clear(mut p);",
            "dynamic_indices": "var a = [2]i32{1, 2}; var i = 1; adjust(mut a[0], mut a[i]);",
        }.items():
            with self.subTest(case=name):
                source = self.source(name + ".vqr", prelude + "func f() void { " + body + " }")
                self.assertIn(b"active borrow", self.process(VAQC, "check", "--audit-borrows", source, good=False).stderr)

    def test_v020_read_fields_after_indexing_and_joining_borrows(self):
        self.hosted("""
            class Item {
                pub var count: i32;
                pub init(count: i32) : count(count) {}
            }
            class Inventory {
                pub var items: [2]Item;
                pub var visits: i32;
                pub init() : items([2]Item{Item(12), Item(30)}), visits(0) {}
            }
            class Choices {
                pub var primary: Item;
                pub var secondary: Item;
                pub init() : primary(Item(12)), secondary(Item(30)) {}
            }
            func printCount(first: bool) !void {
                var inventory = Inventory();
                var index: usize = if first { 0 } else { 1 };
                {
                    ref count = inventory.items[index].count;
                    inventory.visits++;
                    io.println(count)!;
                }
                var choices = Choices();
                var selected: *const Item = if first { raw choices.primary } else { raw choices.secondary };
                ref count = selected.count;
                io.println(count + inventory.visits)!;
            }
            func main() !void {
                printCount(true)!;
                printCount(false)!;
            }
        """, "12\n13\n30\n31\n")

    def test_v020_receiver_reservation_preserves_order_and_nested_reads(self):
        source = self.source("receiver-order.vqr", """
            package main;
            import (coll, io);
            var order: i32 = 0;
            func step(expected: i32) i32 {
                if order != expected { panic("incorrect operand evaluation order"); }
                order++;
                expected
            }
            interface Reader { method readMore(extra: i32) i32; }
            class Counter {
                #implements: Reader
                pub var value: i32;
                pub init() : value(4) {}
                pub method read() i32 { value }
                pub method readMore(extra: i32) i32 { value + extra }
                pub method# add(a: i32, b: i32) i32 { value += a + b; value }
            }
            func selectCounter(counter: mut Counter) *Counter {
                step(0);
                raw counter
            }
            func main() !void {
                var counter = Counter();
                io.println(selectCounter(mut counter).add#(step(1), step(2)))!;
                io.println(counter.add#(counter.read(), if order == 3 { counter.read() } else { 0 }))!;
                var reader: *const Reader = raw counter;
                io.println(reader.readMore(reader.readMore(1)))!;
                var data = coll.Vec<usize>();
                data.push#(999)!;
                data.push#(data.len())!;
                data.push#(data[1] + 2)!;
                io.println(data.len())!;
                io.println(*data.getPtr(2).unwrap())!;
            }
        """)
        for level in ("-O0", "-O2"):
            with self.subTest(optimization=level):
                self.process(VAQC, "build", level, source, "-o", "receiver-order")
                self.assertEqual(self.process("./receiver-order").stdout, b"7\n21\n43\n3\n3\n")

    def test_v020_receiver_reservation_rejects_invalidation_and_overlap(self):
        prelude = """
            package main;
            class Item {
                pub var tag: i32;
                pub init(n: i32) : tag(n) {}
                pub method read(extra: i32) i32 { tag + extra }
                pub method# write(extra: in i32) i32 { tag += extra; tag }
            }
            func consume(value: move ^Item) i32 {
                var ownedValue = (move value).intoInner();
                ownedValue.tag
            }
        """
        cases = {
            "replace_owner": "var box = new Item(1)!; (*box).read({ box = new Item(2)!; 0 });",
            "move_owner": "var box = new Item(1)!; (*box).read(consume(move(box)));",
            "overlapping_arg": "var item = Item(1); item.write#(item.tag);",
        }
        for name, body in cases.items():
            with self.subTest(case=name):
                source = self.source(name + "/main.vqr", prelude + "func main() !void { " + body + " }")
                self.assertIn(b"active borrow", self.process(VAQC, "check", "--audit-borrows", source, good=False).stderr)

    def test_v020_readonly_views_of_caller_storage(self):
        source = self.source("views.vqr", """
            package main;
            import (io);
            func word(value: in string) str { value }
            func bytes(value: in [3]u8) []const u8 { value[0..3] }
            func wordAgain(value: in string) str {
                if true { word(value) } else { value }
            }
            class Label {
                var contents: string;
                pub init(value: string) : contents(move(value)) {}
                pub method text() str { contents }
                pub method bytes() []const u8 { contents.asBytes() }
            }
            func main() !void {
                var message: string = "label";
                var indirect: func(source: in string) str = wordAgain;
                {
                    var view = indirect(message);
                    var forwarded = view;
                    io.println(forwarded)!;
                    io.println(view.asBytes()[1..4].len())!;
                }
                message = "another";
                io.println(word(message).byteLen())!;
                var letters = [3]u8{1, 2, 3};
                {
                    var tail = bytes(letters)[1..3];
                    io.println(tail[0])!;
                }
                letters[1] = 4;
                var label = Label("owned");
                io.println(label.text())!;
                io.println(label.bytes()[0])!;
                io.println(Label("temporary").text().byteLen())!;
            }
        """)
        for level in ("-O0", "-O2"):
            with self.subTest(optimization=level):
                self.process(VAQC, "build", level, source, "-o", "caller-view")
                self.assertEqual(self.process("./caller-view").stdout,
                                 b"label\n3\n7\n2\nowned\n111\n9\n")

    def test_v020_byte_token_view_lifetime(self):
        prelude = """
            import (bufio, bytes, coll)
            func firstByte(data: []const u8) u8 { data[0] }
            func makeToken() !bufio.ByteToken {
                var data = coll.Vec<u8>();
                data.push#(97)!;
                bufio.ByteToken(move(data), 0, 1)
            }
        """
        for name, body, diagnostic in (
            ("dropped_token", "var token = makeToken()!; var view = token.bytes(); drop token; var _ = view[0];",
             b"target lifetime has ended after drop"),
            ("returned_token_view", "var token = makeToken()!; return token.bytes();",
             b"address of local storage cannot escape"),
            ("temporary_token", "var view = (makeToken()!).bytes();", b"temporary"),
        ):
            with self.subTest(name=name):
                result = "![]const u8" if name == "returned_token_view" else "!void"
                source = self.source(name + ".vqr", prelude + f"func f() {result} {{" + body + "}")
                error = self.process(VAQC, "check", source, good=False).stderr
                self.assertIn(diagnostic, error)
        self.hosted(prelude + """
            func main() !void {
                var token = makeToken()!;
                {
                    var view = token.bytes();
                    if !bytes.equal(view, "a".asBytes()) || firstByte(view) != 97 {
                        panic("incorrect byte token");
                    }
                }
                var moved = move(token);
                if moved.bytes()[0] != 97 { panic("incorrect moved byte token"); }
            }
        """, "")

    def test_v020_peek_buffered_borrows_reader(self):
        for peek in ("reader.peekBuffered(2).unwrap()", "reader.peek#(2)!"):
            with self.subTest(peek=peek):
                source = self.source("reader.vqr", f"""
                    import (bufio, io)
                    func f(source: *io.Reader) !void {{
                        var reader = bufio.BufferedReader(source, 4)!;
                        reader.preparePeek#(2)!;
                        var view = {peek};
                        drop reader;
                        var _ = view[0];
                    }}
                """)
                error = self.process(VAQC, "check", source, good=False).stderr
                self.assertIn(b"target lifetime has ended after drop", error)
        self.hosted("""
            import (bufio, bytes)
            func main() !void {
                var input = io.MemoryReader("abcd".asBytes());
                var reader = bufio.BufferedReader(raw input, 4)!;
                if reader.peekBuffered(2) != null { panic("unexpected buffered bytes"); }
                var view = reader.peek#(2)!;
                if !bytes.equal(view, "ab".asBytes()) { panic("incorrect peek"); }
                if reader.discard#(1)! != 1 { panic("incorrect discard"); }
                if reader.peekBuffered(1).unwrap()[0] != 98 { panic("peek consumed input"); }
                reader.peek#(5)! catch (reason) {
                    if reason != bufio.BufferError.BufferFull { return reason; }
                    return;
                };
                panic("peek past capacity unexpectedly succeeded");
            }
        """, "")

    def test_v020_explicit_and_implicit_self_share_receiver_provenance(self):
        prelude = """
            class Owner {
                var data: [2]i32;
                pub init() : data([2]i32{2, 3}) {}
                pub method view() []const i32 { self.data[:] }
                pub method explicitView() []const i32 { self.view() }
                pub method implicitView() []const i32 { view() }
                pub method first() *const i32 { raw self.data[0] }
                pub method# setFirst(value: i32) void { self.data[0] = value; }
            }
            class Enclosing {
                pub var inner: Owner;
                pub init() : inner(Owner()) {}
            }
        """
        for level in ("-O0", "-O2"):
            with self.subTest(level=level):
                self.hosted(prelude + """
                    func main() !void {
                        var owner = Owner();
                        {
                            var a = owner.explicitView();
                            var b = owner.implicitView();
                            io.println(a[0] + b[1] + *owner.first())!;
                        }
                        owner.setFirst#(8);
                        io.println(owner.explicitView()[0])!;
                        var enclosing = Enclosing();
                        var pointer = raw enclosing.inner;
                        io.println(pointer.explicitView()[1])!;
                        io.println((*pointer).implicitView()[0])!;
                        var retained = pointer.view();
                        enclosing.inner.setFirst#(9);
                        io.println(retained[0])!;
                    }
                """, "7\n8\n3\n2\n9\n", level)
        for index, (code, diagnostic) in enumerate((
            ("var owner = Owner(); var v = owner.explicitView(); drop owner; var n = v[0];",
             "lifetime"),
            ("var owner = Owner(); var p = raw owner; var v = (*p).view(); drop owner; var n = v[0];",
             "lifetime"),
            ("var v = Owner().implicitView();", "temporary"),
        )):
            with self.subTest(code=code):
                source = self.source(f"self-negative/{index}.vqr", prelude + "func main() void {" + code + "}")
                self.process(VAQC, "check", "--syntax-only", source)
                self.assertIn(diagnostic.encode(), self.process(VAQC, "check", source, good=False).stderr)

    def test_v020_slice_element_aliases_and_addresses(self):
        prelude = """
            func bytes(owner: in [3]u8) []const u8 { owner[0..3] }
            func byteAt(owner: in [3]u8, index: usize) *const u8 {
                raw bytes(owner)[index]
            }
        """
        program = prelude + """
            func main() !void {
                var owner = [3]u8{3, 5, 8};
                {
                    var view = bytes(owner)[1..3];
                    ref a = view[0];
                    var b = byteAt(owner, 2);
                    io.println(a + *b)!;
                    owner[1] = 7;
                    io.println(a)!;
                }
                owner[1] = 10;
                io.println(*byteAt(owner, 1))!;
                io.println(*byteAt([3]u8{1, 2, 3}, 0))!;
            }
        """
        for level in ("-O0", "-O2"):
            with self.subTest(level=level):
                self.hosted(program, "13\n7\n10\n1\n", level)

        # Descriptor input is legal even without a proven owner; these
        # controls do not read through an invalid pointer.
        unknown = self.source("unknown.vqr", prelude + """
            func first(view: []const u8) u8 { ref item = view[0]; item }
            func address(view: in []const u8) *const u8 { raw view[0] }
            func chosen(owner: in [3]u8, other: []const u8, choose: bool) u8 {
                var slice = if choose { bytes(owner) } else { other };
                ref item = slice[0];
                item
            }
        """)
        self.process(VAQC, "check", unknown)
        cases = {
            "readonly": ("func bad(owner: in [3]u8) void { ref# item = bytes(owner)[0]; }", "ref# requires a writable location"),
            "temporary": ("func bad() void { ref item = bytes([3]u8{1, 2, 3})[0]; }", "temporary"),
            "local_escape": ("func bad() *const u8 { var inner = [3]u8{1, 2, 3}; "
                             "raw bytes(inner)[0] }", "local storage"),
            "invalidated": ("func bad() void { var owner = [3]u8{1, 2, 3}; ref item = bytes(owner)[0]; "
                            "drop owner; var byte = item; }", "lifetime"),
        }
        for name, (body, diagnostic) in cases.items():
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", prelude + body)
                self.process(VAQC, "check", "--syntax-only", source)
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(diagnostic.encode(), result.stderr, result.stderr.decode())

    def test_v020_slice_reference_iteration(self):
        self.hosted("""
            func bytes(value: in [4]u8) []const u8 { value[0..4] }
            func sum(view: in []const u8) u64 {
                var total: u64 = 0;
                for ref item in view {
                    if item == 2 { continue; }
                    ref alias = item;
                    total += u64(alias);
                }
                total
            }
            func sumOrdinary(view: []const u8) u64 {
                var total: u64 = 0;
                for ref item in view { total += u64(item); }
                total
            }
            func main() !void {
                var owner = [4]u8{1, 2, 3, 4};
                {
                    var view = bytes(owner);
                    var count: u64 = 0;
                    outer: for ref item in view {
                        for ref other in view {
                            if item == 3 { break outer; }
                            count += u64(item) + u64(other);
                        }
                    }
                    io.println(count)!;
                    io.println(sum(view))!;
                    var empty = view[2..2];
                    io.println(sum(empty))!;
                }
                owner[0] = 8;
                io.println(sum(bytes(owner)))!;
                io.println(sumOrdinary(owner[:]))!;
                var total: u64 = 0;
                for ref item in bytes(owner) { total += u64(item); }
                io.println(total)!;
                for ref# item in owner[1..3] { item++; }
                io.println(owner[1] + owner[2])!;
                var evaluations: i32 = 0;
                for ref item in { evaluations++; owner[:] } { if item == 8 { continue; } }
                io.println(evaluations)!;
            }
        """, "32\n8\n0\n15\n17\n17\n7\n1\n")

    def test_v020_slice_reference_iteration_rejects_invalid_sources(self):
        prelude = """
            func bytes(value: in [4]u8) []const u8 { value[0..4] }
        """
        cases = {
            "temporary": ("func f() void { for ref x in bytes([4]u8{1, 2, 3, 4}) {} }",
                          "owner must outlive the loop"),
            "exclusive": ("func f(value: []const u8) void { for ref# x in value {} }",
                          "read-only slice with ref#"),
            "write_element": ("func f(value: in []const u8) void { for ref x in value { x++; } }",
                              "writable"),
            "return_local": ("func f(otherwise: *const u8) *const u8 { var owner = [4]u8{1, 2, 3, 4}; "
                             "for ref x in bytes(owner) { return raw x; } otherwise }",
                             "local storage"),
            "drop_owner": ("func f() void { var owner = [4]u8{1, 2, 3, 4}; "
                           "for ref x in bytes(owner) { drop owner; var byte = x; break; } }", "lifetime"),
        }
        for name, (body, diagnostic) in cases.items():
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", prelude + body)
                self.process(VAQC, "check", "--syntax-only", source)
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(diagnostic.encode(), result.stderr, result.stderr.decode())

    def test_v020_ordinary_views_cross_value_boundaries(self):
        prelude = """
            func word(value: in string) str { value }
            func bytes(value: in [3]u8) []const u8 { value[0..3] }
            func identity(value: str) str { value }
            func choose(a: in string, b: in string) str { word(b) }
            func literal(a: in string) str { "literal" }
            func address(a: in i32) *const i32 { raw a }
            func optional(a: in string) ?str { some(word(a)) }
            func result(a: in string) !str { word(a) }
            class Holder { pub var value: str; }
            enum Choice { Text(str), }
        """
        # v0.2 spec §4: views carry no ownership, and an unproven or distinct
        # caller source is not itself an error. Keep owners live during reads.
        self.hosted(prelude + """
            func main() !void {
                var a: string = "first";
                var b: string = "second";
                var pair = (word(a), 1);
                var assigned: str = "before";
                assigned = word(a);
                var h = Holder{value: word(a)};
                var choice = Choice.Text(word(a));
                var f: func(str) str = identity;
                var read = [assigned]() usize => assigned.byteLen();
                var p = raw assigned;
                var known = if true { word(a) } else { "literal" };
                var alternate = if false { word(a) } else { word(b) };
                io.println(pair.0)!;
                io.println(h.value)!;
                switch choice { Choice.Text(value) => { io.println(value)!; }, }
                io.println(f(word(a)))!;
                io.println(read())!;
                io.println((*p).byteLen())!;
                io.println(known)!;
                io.println(alternate)!;
                io.println(identity(choose(a, b)))!;
                io.println(literal(a))!;
                io.println(*address(7))!;
                io.println(optional(a).unwrap())!;
                io.println(result(a)!)!;
                var nums = [3]u8{0, 1, 2};
                var slice = bytes(nums);
                nums[0] = 3;
                io.println(slice[0])!;
            }
        """, "first\nfirst\nfirst\nfirst\n5\n5\nfirst\nsecond\nsecond\nliteral\n7\nfirst\nfirst\n3\n")

        negatives = {
            "local_escape": ('func bad() str { var s: string = "local"; word(s) }', "local storage"),
            "temporary": ('func bad() void { var v = word("temporary"); }', "borrow from a temporary"),
            "block_local": ('func bad() void { var v = { var s: string = "local"; word(s) }; '
                            'var byte = v.asBytes()[0]; }', "outlive"),
            "joined_local": ('func bad(flag: bool) str { var a: string = "first"; var b: string = "second"; '
                             'if flag { word(a) } else { word(b) } }', "local storage"),
            "replacement": ('func bad() void { var s: string = "first"; var v = word(s); '
                            's = "second"; var byte = v.asBytes()[0]; }', "invalidat"),
            "drop_array": ('func bad() void { var a = [3]u8{0, 1, 2}; var v = bytes(a); '
                           'drop a; var byte = v[0]; }', "lifetime"),
        }
        for name, (body, diagnostic) in negatives.items():
            with self.subTest(case=name):
                source = self.source(name + "/main.vqr", prelude + body + "\nfunc main() void {}")
                self.process(VAQC, "check", "--syntax-only", source)
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(diagnostic.encode(), result.stderr, result.stderr.decode())

    def test_v020_ordinary_optional_text_views(self):
        prelude = """
            func word(owner: in string) str { owner }
            func maybeWord(owner: in string, take: bool) ?str {
                if take { some(word(owner)) } else { null }
            }
            func propagate(owner: in string, take: bool) ?str {
                maybeWord(owner, take)?
            }
            func pick(owner: in string, take: bool) str {
                maybeWord(owner, take)? orelse word(owner)
            }
            func sink(view: ?str) ?str { view }
            func mixed(a: in string, b: str, take: bool) ?str {
                if take { maybeWord(a, true) } else { some(b) }
            }
        """
        program = prelude + """
            func main() !void {
                var owner: string = "text";
                {
                    var f: func(value: in string, take: bool) ?str = maybeWord;
                    var optional = f(owner, true);
                    if let some(view) = optional { io.println(view)!; }
                    io.println(propagate(owner, false) == null)!;
                    io.println(propagate(owner, true).unwrap().byteLen())!;
                    io.println(pick(owner, false))!;
                    io.println(pick(owner, true))!;
                }
                owner = "next";
                io.println(maybeWord(owner, true).unwrap())!;
                var assigned: ?str = null;
                assigned = sink(maybeWord(owner, true));
                io.println(assigned.unwrap())!;
                io.println(mixed(owner, "literal", false).unwrap())!;
                if let some(view) = assigned {
                    io.println(view)!;
                }
                var empty: string = "";
                io.println(maybeWord(empty, true).unwrap().byteLen())!;
            }
        """
        for level in ("-O0", "-O2"):
            with self.subTest(level=level):
                self.hosted(program, "text\ntrue\n4\ntext\ntext\nnext\nnext\nliteral\nnext\n0\n", level)

        # v0.2 spec §4 requires proven escapes to be rejected, not unknown
        # caller sources or overlapping access without an actual invalidation.
        cases = {
            "temporary": ('func bad() void { var v = maybeWord("temp", true); }', "temporary"),
            "local": ('func bad() ?str { var s: string = "text"; maybeWord(s, true) }',
                      "local storage"),
            "replacement": ('func bad() void { var s: string = "text"; var v = maybeWord(s, true); '
                            's = "next"; var byte = v.unwrap().asBytes()[0]; }', "invalidat"),
            "pattern": ('func bad() void { var s: string = "text"; '
                        'if let some(v) = maybeWord(s, true) { drop s; var byte = v.asBytes()[0]; } }', "lifetime"),
        }
        for name, (body, diagnostic) in cases.items():
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", prelude + body + "\nfunc main() void {}")
                self.process(VAQC, "check", "--syntax-only", source)
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(diagnostic.encode(), result.stderr, result.stderr.decode())

    def test_v020_readonly_view_from_mut_parameter_is_non_owning(self):
        prelude = """
            func prepare(owner: mut [2]u8) []const u8 {
                owner[0]++;
                owner[:]
            }
            func snapshot(source: mut []u8) []const u8 { source }
        """
        self.hosted(prelude + """
            func main() !void {
                var owner = [2]u8{10, 30};
                var first = prepare(mut owner);
                io.println(first[0])!;
                var prepareAgain: func(value: mut [2]u8) []const u8 = prepare;
                var second = prepareAgain(mut owner);
                io.println(second[0])!;
                owner[0] = 100;
                io.println(first[0])!;
                var descriptor = owner[:];
                io.println(snapshot(mut descriptor)[1])!;
            }
        """, "11\n12\n100\n30\n")

        cases = {
            "readonly": ("""func bad() void {
                const owner = [2]u8{1, 2};
                var view = prepare(mut owner);
            }""", "read-only"),
            "lifetime": ("""func bad() void {
                var owner = [2]u8{1, 2};
                var view = prepare(mut owner);
                drop owner;
                var byte = view[0];
            }""", "lifetime"),
        }
        for name, (body, diagnostic) in cases.items():
            with self.subTest(name=name):
                source = self.source(name + ".vqr", prelude + body)
                self.process(VAQC, "check", "--syntax-only", source)
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(diagnostic.encode(), result.stderr, result.stderr.decode())

    def test_v020_ordinary_result_views(self):
        prelude = """
            error Lookup { Missing }
            func view(owner: in [2]u8, fail: bool) ![]const u8 {
                if fail { return Lookup.Missing; }
                ok(owner[:])
            }
            func forward(owner: in [2]u8, fail: bool) ![]const u8 {
                view(owner, fail)!
            }
        """
        self.hosted(prelude + """
            func label(owner: in string, fail: bool) !str {
                if fail { Lookup.Missing } else { ok(owner) }
            }
            func length<F: func() ![]const u8 + Copyable>(factory: F) !usize { factory()!.len() }
            func main() !void {
                var owner = [2]u8{12, 30};
                var alternative = [2]u8{40, 50};
                {
                    var bytes = forward(owner, false)!;
                    io.println(bytes[0])!;
                }
                var failure = forward(owner, true);
                var fallback = failure! catch (reason) {
                    if reason != Lookup.Missing { return reason; }
                    forward(alternative, false)!
                };
                io.println(fallback[1])!;
                var lookup: func(source: in [2]u8, fail: bool) ![]const u8 = view;
                io.println(lookup(owner, false)![0])!;
                io.println((view(owner, true)! catch { "literal".asBytes() }).len())!;
                io.println(forward([2]u8{4, 9}, false)![1])!;
                io.println(length(() ![]const u8 => ok("other".asBytes()))!)!;
                var message: string = "shared";
                io.println(label(message, false)!)!;
                io.println(label(message, true)! catch { label(message, false)! })!;
            }
        """, "12\n50\n12\n7\n9\n5\nshared\nshared\n")

        cases = {
            "local_result": ("""func bad() ![]const u8 {
                var local = [2]u8{4, 5};
                return ok(local[:]);
            }""", "local storage"),
            "temporary": ("""func bad() !void {
                var bytes = forward([2]u8{2, 3}, false)!;
            }""", "borrow from a temporary cannot escape"),
            "invalidated_after_drop": ("""func bad() !void {
                var owner = [2]u8{2, 3};
                var result = forward(owner, false);
                drop owner;
                var byte = result![0];
            }""", "lifetime"),
        }
        for name, (body, diagnostic) in cases.items():
            with self.subTest(name=name):
                source = self.source(name + ".vqr", prelude + body)
                self.process(VAQC, "check", "--syntax-only", source)
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(diagnostic.encode(), result.stderr, result.stderr.decode())

    def test_v020_ordinary_view_consumers_and_deferred_reads(self):
        self.hosted("""
            import (parse);
            func borrowWord(value: in string) str { value }
            func byteCount(value: in []const u8) usize { value.len() }
            func measure(value: in str) usize { byteCount(value.asBytes()) }
            func main() !void {
                var truth: string = "true";
                var fn: func(in str) usize = measure;
                io.println(parse.parseBool(borrowWord(truth))!)!;
                io.println(fn(borrowWord(truth)))!;
                io.println(parse.parseBool("false")!)!;
                io.println(fn(truth))!;
            }
        """, "true\n4\nfalse\n4\n")
        self.hosted("""
            func sink(view: str) void { io.print(view)! catch panic("output failed"); }
            func word(value: in string) str { value }
            func main() void {
                var s: string = "still live";
                defer { sink(word(s)); }
            }
        """, "still live")
        source = self.source("dangling-argument.vqr", """
            func word(value: in string) str { value }
            func first(byte: u8) u8 { byte }
            func bad() void { var s: string = "yes"; var v = word(s); drop s; first(v.asBytes()[0]); }
        """)
        error = self.process(VAQC, "check", source, good=False).stderr
        self.assertIn(b"lifetime", error, error.decode())

    def test_v020_run_single_file(self):
        source = self.source("test run.vqr", '''
            import (bufio, io)
            func main() !i32 {
                var scan = bufio.newScanner(io.stdin())!;
                io.println(scan.readInt#<i32>()!)!;
                7
            }
        ''')
        result = self.process(VAQC, "run", source, "--", "--any-program-argument",
                              input=b"18\n", good=False)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (7, b"18\n", b""))
        self.assertEqual(list(self.root.iterdir()), [source])
        result = self.process(VAQC, "run", "--emit=obj", source, good=False)
        self.assertIn(b"temporary host executable", result.stderr)

    def test_dependency_manifest_preserves_other_links_and_build_outputs(self):
        source = self.source("main.vqr", "func main() i32 { 0 }\n")
        original = self.source("original.json", '{"existing":true}\n')
        manifest = self.root / "dependencies.json"
        os.link(original, manifest)
        self.process(VAQC, "check", "--dependencies", manifest, source)
        self.assertEqual(original.read_text(encoding="utf-8"), '{"existing":true}\n')
        self.assertIn(str(source), json.loads(manifest.read_bytes())["files"])

        unchanged = manifest.read_bytes()
        result = self.process(VAQC, "build", "--dependencies", manifest, source,
                              "-o", manifest, good=False)
        self.assertIn(b"--dependencies must name a separate .json file", result.stderr)
        self.assertEqual(manifest.read_bytes(), unchanged)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux runtime cache")
    def test_runtime_cache_requires_a_protected_directory(self):
        source = self.source("main.vqr", 'import (io)\nfunc main() !void { io.print("safe")!; }\n')
        cache = self.root / "cache"
        runtime = cache / "vaqrin/runtime"
        runtime.mkdir(parents=True)
        with patch.dict(os.environ, XDG_CACHE_HOME=str(cache)):
            runtime.chmod(0o777)
            first = self.process(VAQC, "build", "--timings", source, "-o", "program")
            self.assertIn(b"io_posix.cpp uncached", first.stderr)
            self.assertEqual(list(runtime.iterdir()), [])
            runtime.chmod(0o700)
            second = self.process(VAQC, "build", "--timings", source, "-o", "program")
            self.assertIn(b"io_posix.cpp cache miss", second.stderr)
            third = self.process(VAQC, "build", "--timings", source, "-o", "program")
            self.assertIn(b"io_posix.cpp cache hit", third.stderr)
            self.assertEqual(self.process("./program").stdout, b"safe")

    @unittest.skipUnless(os.name == "posix", "Zed run task uses POSIX file locking")
    def test_zed_rerun_verifies_successful_artifacts(self):
        runner = self.root / ".zed/run.py"
        runner.parent.mkdir()
        shutil.copyfile(REPOSITORY / ".zed/run.py", runner)
        build = self.root / "build/host"
        build.mkdir(parents=True)
        (build / "vaqc").symlink_to(VAQC)
        source = self.source("main.vqr", "func main() i32 { 0 }\n")
        arguments = (sys.executable, runner)
        self.assertIn(b"building main.vqr", self.process(*arguments, "run", source).stderr)
        self.assertIn(b"skipping compilation", self.process(*arguments, "run", source).stderr)
        source.write_text("func main() i32 { 17 }\n", encoding="utf-8")
        self.assertIn(b"reusing last successful", self.process(*arguments, "rerun", source).stderr)

        program, = (build / "run").glob("*/program")
        previous = program.with_name("previous")
        program.rename(previous)
        program.symlink_to(previous)
        rejected = self.process(*arguments, "rerun", source, good=False)
        self.assertIn(b"no verified successful build", rejected.stderr)
        updated = self.process(*arguments, "run", source, good=False)
        self.assertEqual(updated.returncode, 17, updated.stderr)
        self.assertFalse(program.is_symlink())

    def test_shipped_packages_load_together(self):
        packages = sorted({source.parent.name for source in (REPOSITORY / "stdlib").glob("*/*.vqr")})
        program = self.source("packages.vqr", "import (" + ", ".join(packages) + ")\nfunc f() void {}")
        self.process(VAQC, "check", program)
        self.process(VAQC, "check", "--audit-generic-copy", program)

    def test_indexed_standard_library_tokens_preserve_lexical_diagnostics(self):
        source = self.source("main.vqr", "import (probe)\nfunc main() void {}\n")
        module = self.source("stdlib/probe/probe.vqr", "")
        with patch.dict(os.environ, VAQRIN_STDLIB_DIR=str(module.parents[1]),
                        VAQRIN_RUNTIME_DIR=str(REPOSITORY / "compiler/runtime")):
            for size in (0, 9000):
                with self.subTest(padding=size):
                    module.write_text("package probe\n" + "// x\n" * size +
                                      "pub func invalid() i32 { 1 +| 2 }\n", encoding="utf-8")
                    result = self.process(VAQC, "check", source, good=False)
                    self.assertIn(b"error[E104]: saturating operators were removed", result.stderr)
                    module.write_text("package probe\n" + "// x\n" * size +
                                      'pub func nested() !string { f"literal +| {f"{1 +| 2}"!}" }\n',
                                      encoding="utf-8")
                    nested = self.process(VAQC, "check", source, good=False)
                    self.assertIn(b"error[E104]: saturating operators were removed", nested.stderr)
                    self.assertIn(f":{size + 2}:".encode(), nested.stderr)
            module.write_bytes(b"package probe\n// \xff\npub func value() i32 { 0 }\n")
            result = self.process(VAQC, "check", source, good=False)
            self.assertIn(b"error[E100]: invalid UTF-8", result.stderr)

    def test_box_address_survives_propagation_and_handle_exchange(self):
        source = self.source("box_flow.vqr", """
            import (core)
            func succeeds() !void {}
            func main() !i32 {
                var a = new i32(4)!;
                var p = raw *a;
                succeeds()!;
                var b = new i32(7)!;
                core.swap(mut a, mut b);
                drop a;
                if *p != 4 { return 1; }
                return 0;
            }
        """)
        self.process(VAQC, "run", source)

    def test_v020_call_rechecks_known_borrow_sources_after_arguments(self):
        for callee in ("read", "indirect"):
            with self.subTest(callee=callee):
                source = self.source(f"{callee}.vqr", f"""
                    func read(value: in i32, unused: i32) i32 {{ value }}
                    func take(owner: move ^i32) i32 {{ (move owner).intoInner() }}
                    func check() !i32 {{
                        var owner = new i32(1)!;
                        var indirect: func(in i32, i32) i32 = read;
                        {callee}(*owner, take(move(owner)))
                    }}
                """)
                diagnostic = self.process(VAQC, "check", source, good=False).stderr
                self.assertIn(b"borrowed owner is no longer initialized", diagnostic)

    def test_persistent_standard_library_syntax_cache(self):
        source = self.source("run.vqr", "import (fixture)\nfunc main() i32 { fixture.value() }\n")
        package = self.source("stdlib/fixture/module.vqr",
                              "package fixture\n" + " // cached source\n" * 2200 +
                              """
                              func apply<F: func#() i32>(callback: mut F) i32 { callback#() }
                              pub func value() i32 {
                                  var count = 0;
                                  var callback = [count]() i32 => { count++; 19 };
                                  apply(mut callback)
                              }
                              """)
        cache = self.root / "syntax"
        with patch.dict(os.environ, VAQRIN_AST_CACHE=str(cache),
                        VAQRIN_STDLIB_DIR=str(package.parents[1]),
                        VAQRIN_RUNTIME_DIR=str(REPOSITORY / "compiler/runtime")):
            self.process(VAQC, source, "-o", "from-source")
            self.assertEqual(self.process("./from-source", good=False).returncode, 19)
            entry, = cache.glob("*.ast")
            signature = entry.stat().st_ino, entry.stat().st_mtime_ns
            self.process(VAQC, source, "-o", "from-cache")
            self.assertEqual(self.process("./from-cache", good=False).returncode, 19)
            self.assertEqual((entry.stat().st_ino, entry.stat().st_mtime_ns), signature)

            entry.write_bytes(b"broken syntax record")
            self.process(VAQC, source, "-o", "after-corruption")
            self.assertEqual(self.process("./after-corruption", good=False).returncode, 19)
            self.assertGreater(entry.stat().st_size, 64)

            package.write_text(package.read_text().replace("count++; 19", "count++; 27"), encoding="utf-8")
            self.process(VAQC, source, "-o", "after-edit")
            self.assertEqual(self.process("./after-edit", good=False).returncode, 27)
            self.assertEqual(len(list(cache.glob("*.ast"))), 2)

    def test_compiled_standard_library_integer_tables(self):
        program = self.source("main.vqr", """
            import (fixture)
            func main() i32 {
                if fixture.wide[511] != 4294967296u64 { return 1; }
                if fixture.table[1000] == 19u32 { return 19; }
                if fixture.table[1000] == 31u32 { return 31; }
                2
            }
        """)
        base = "package fixture\n"
        base += "pub const table = [_]u32{" + ",".join(["19u32"] * 1024) + "};\n"
        base += "pub const wide = [_]u64{" + ",".join(["4294967296u64"] * 1024) + "};\n"
        module = self.source("stdlib/fixture/data.vqr", base)
        cache = self.root / "cache"
        with patch.dict(os.environ, VAQRIN_AST_CACHE=str(cache),
                        VAQRIN_STDLIB_DIR=str(module.parents[1]),
                        VAQRIN_RUNTIME_DIR=str(REPOSITORY / "compiler/runtime")):
            def run(expected):
                self.process(VAQC, program, "-o", "table-program")
                self.assertEqual(self.process("./table-program", good=False).returncode, expected)

            run(19)
            entries = sorted(cache.glob("*.table"))
            self.assertEqual(len(entries), 2)
            signatures = [file.stat().st_mtime_ns for file in entries]
            run(19)
            self.assertEqual([file.stat().st_mtime_ns for file in entries], signatures)

            entries[0].write_bytes(b"broken compiled constant")
            run(19)
            self.assertGreater(len(entries[0].read_bytes()), 64)

            module.write_text(base.replace("19u32", "31u32"), encoding="utf-8")
            run(31)
            self.assertEqual(len(list(cache.glob("*.table"))), 4)

    def test_optimized_module_cache_reuses_verified_bitcode(self):
        helper = self.source("math_data/values.vqr", "package math_data\npub func square() i32 { 42 }")
        source = self.source("main.vqr", "import (math_data)\nfunc main() i32 { math_data.square() }")
        cache = self.root / "artifacts"
        with patch.dict(os.environ, VAQRIN_MODULE_CACHE=str(cache)):
            def build(expected, hit=False, level="-O2"):
                compiled = self.process(VAQC, "build", "--timings", level, source, "-o", "cached")
                keyword = "hit" if hit else "miss"
                self.assertIn(f"optimization cache {keyword}".encode(), compiled.stderr)
                self.assertEqual(self.process("./cached", good=False).returncode, expected)

            build(42)
            entry, = cache.glob("*.bc")
            signature = entry.stat().st_mtime_ns
            build(42, hit=True)
            self.assertEqual(entry.stat().st_mtime_ns, signature)

            entry.write_bytes(b"invalid cache")
            build(42)
            invalid = b"not LLVM bitcode"
            entry.write_bytes(hashlib.sha256(invalid).hexdigest().encode() + invalid)
            build(42)
            build(42, hit=True)
            build(42, level="-O1")

            helper.write_text("package math_data\npub func square() i32 { 19 }", encoding="utf-8")
            build(19)
            self.assertEqual(len(list(cache.glob("*.bc"))), 3)

            args = ("build", "--timings", "-O2", "--emit=llvm-ir", source)
            self.process(VAQC, *args, "-o", "fresh.ll")
            warm = self.process(VAQC, *args, "-o", "cached.ll")
            self.assertIn(b"optimization cache hit", warm.stderr)
            self.assertEqual((self.root / "fresh.ll").read_bytes(), (self.root / "cached.ll").read_bytes())

    def test_large_zeroed_byte_array_native_codegen(self):
        program = self.source("zeros.vqr", """
            import (mem)
            const count: usize = 131072;
            const example = mem.zeroedBytes<4>();
            func main() i32 {
                var bytes = mem.zeroedBytes<count>();
                for byte in bytes[:] { if byte != 0 { return 1; } }
                bytes[count - 1] = 7;
                if bytes[count - 1] != 7 || example[0] != 0 { return 2; }
                0
            }
        """)
        self.process(VAQC, "build", "-O0", program, "-o", "zeros")
        self.process("./zeros")
        self.process(VAQC, "build", "-O0", "--emit=obj", program, "-o", "zeros.o")
        self.process(VAQC, "build", "-O0", "--profile=freestanding",
                     "--emit=obj", program, "-o", "freestanding.o")
        symbols = self.process("llvm-nm", "--undefined-only", "freestanding.o")
        self.assertNotIn(b"memset", symbols.stdout)

    def test_large_local_array_copy_at_o0(self):
        source = self.source("local.vqr", """
            import (mem)
            func main() i32 {
                var original = mem.zeroedBytes<131072>();
                original[131071] = 18;
                var copy = original;
                original[131071] = 29;
                if copy[131071] != 18 { return 1; }
                0
            }
        """)
        self.process(VAQC, "build", "-O0", "-g", source, "-o", "copy")
        self.process("./copy")
        self.process(VAQC, "build", "-O0", "--profile=freestanding", "--emit=obj", source, "-o", "local.o")
        symbols = self.process("llvm-nm", "--undefined-only", "local.o").stdout
        self.assertNotIn(b"memcpy", symbols)

    def test_large_constant_arrays_copy_in_bulk(self):
        pattern = ",".join("17u32" if index % 2 == 0 else "254u32" for index in range(32768))
        literals = ",".join("7u8" for _ in range(4096))
        source = self.source("large_arrays.vqr", f"""
            const base = [_]u32{{{pattern}}};
            func main() i32 {{
                var copied = base;
                var inline = [_]u8{{{literals}}};
                copied[0] = 10;
                inline[0] = 1;
                if base[0] != 17u32 || copied[0] != 10u32 || copied[32767] != 254u32 {{ return 1; }}
                if inline[0] != 1u8 || inline[4095] != 7u8 {{ return 2; }}
                0
            }}
        """)
        self.process(VAQC, "build", "-O0", source, "-o", "copied")
        self.process("./copied")
        self.process(VAQC, "build", "-O0", "--profile=freestanding", "--emit=obj", source, "-o", "copied.o")
        symbols = self.process("llvm-nm", "--undefined-only", "copied.o").stdout
        self.assertNotIn(b"memcpy", symbols)
        self.assertNotIn(b"memset", symbols)

    def test_release_tag_matches_compiler_version_before_packaging(self):
        script = REPOSITORY / "compiler/tools/release.py"
        version = (REPOSITORY / "compiler/VERSION").read_text(encoding="utf-8").strip()
        major, minor, patch_level = map(int, version.split("."))
        for tag in (f"v{version}", f"v{version}-rc.1"):
            with self.subTest(tag=tag):
                self.process(sys.executable, script, "check-tag", tag)
        wrong = f"v{major + 1}.{minor}.{patch_level}"
        mismatch = self.process(sys.executable, script, "check-tag", wrong, good=False)
        self.assertIn(b"does not match compiler/VERSION", mismatch.stderr)
        self.assertIn(wrong.encode(), mismatch.stderr)
        invalid = self.process(sys.executable, script, "check-tag", f"v{version}-rc..1", good=False)
        self.assertIn(b"Release tags must use", invalid.stderr)

    def test_windows_release_entry_uses_native_system_entropy(self):
        release = runpy.run_path(str(REPOSITORY / "compiler/tools/release.py"))
        source = self.source("release.vqr", release["WINDOWS_SMOKE_SOURCE"])
        for arch in ("x86_64", "aarch64"):
            with self.subTest(arch=arch):
                filename = f"{arch}.obj"
                target = f"{arch}-pc-windows-msvc"
                self.process(VAQC, "build", "--target", target, "--emit=obj", source, "-o", filename)
                symbols = self.process("llvm-nm", "--extern-only", filename).stdout
                self.assertIn(b"T main", symbols)
                self.assertIn(b"U BCryptGenRandom", symbols)
                self.assertNotIn(b"__vqr_io_random", symbols)

    def test_large_constant_compilation(self):
        def timings(path):
            run = self.process(VAQC, "check", "--timings", path)
            result = dict(re.findall(r"vaqc: (compile[.a-z]*) (\d+(?:\.\d+)?(?:[eE][+-]?\d+)?) ms",
                                     run.stderr.decode()))
            self.assertTrue({"compile", "compile.types", "compile.instantiation",
                             "compile.ctfe", "compile.lowering"}.issubset(result))
            return float(result["compile"])

        samples = []
        for size in (4096, 8192):
            values = ",".join(str(index) for index in range(size))
            path = self.source(f"const{size}.vqr", f"const values: [{size}]u32 = [{size}]u32{{{values}}};")
            samples.append(timings(path))
        self.assertLess(samples[1], samples[0] * 3 + 200)
        self.assertLess(timings(REPOSITORY / "examples/stdlib/regex.vqr"), 6000)

    def test_git_and_registry_dependencies_build_offline(self):
        if not shutil.which("git"):
            self.skipTest("git is required to prepare dependency fixtures")

        def repository(directory, package, number):
            folder = self.root / directory
            self.source(f"{directory}/src/{package}.vqr",
                        f"package {package}\npub func number() i32 {{ {number} }}")
            self.process("git", "-C", folder, "init", "--quiet")
            self.process("git", "-C", folder, "add", "--", "src")
            self.process("git", "-C", folder, "-c", "user.name=Acceptance",
                         "-c", "user.email=acceptance@example.invalid", "commit", "--quiet", "-m", "Fixture")
            return self.process("git", "-C", folder, "rev-parse", "HEAD").stdout.decode().strip()

        revision = repository("git-source", "model", 40)
        indexed = repository("index-source", "offset", 2)
        project = self.root / "offline"
        entry = self.source("offline/main.vqr",
                            "package offline\nimport (model, offset)\nfunc main() i32 { model.number() + offset.number() - 42 }")
        self.source("offline/package.toml", f"""
            [build]
            entry = "offline::main"
            [registry]
            index = "index.json"
            [dependencies]
            model = {{ git = "../git-source", rev = "{revision}", path = "src" }}
            offset = {{ version = "1.2.3" }}
        """)
        index = self.source("offline/index.json", json.dumps({
            "offset": {"1.2.3": {"git": "../index-source", "rev": indexed, "path": "src"}}
        }))
        cache = self.root / "cache"
        environment = {**os.environ, "VAQRIN_PACKAGE_CACHE": str(cache)}

        def compiler(*args, good=True):
            result = subprocess.run([str(VAQC), *(str(x) for x in args)], env=environment,
                                    cwd=self.root, capture_output=True, timeout=25)
            self.assertEqual(result.returncode == 0, good, result.stderr.decode(errors="replace"))
            return result

        self.assertIn(b"offline cache", compiler("check", entry, good=False).stderr)
        compiler("lock", project)
        lock = (project / "package.lock").read_text()
        self.assertIn(revision, lock)
        self.assertIn('registry "." "offset" "1.2.3"', lock)
        index.unlink()
        shutil.move(self.root / "git-source", self.root / "unavailable-git")
        shutil.move(self.root / "index-source", self.root / "unavailable-index")
        relocated = self.root / "relocated-cache"
        shutil.move(cache, relocated)
        environment["VAQRIN_PACKAGE_CACHE"] = str(relocated)
        compiler("build", project, "-o", "offline-build")
        self.process("./offline-build")
        generated = next(relocated.glob("*/src/model.vqr"))
        generated.write_text("package model\npub func number() i32 { 99 }", encoding="utf-8")
        self.assertIn(b"missing or stale", compiler("check", entry, good=False).stderr)

    def test_local_path_dependencies_and_lock(self):
        project = self.root / "app"
        self.source("app/package.toml", '[build]\nentry = "app::main"\n'
                    '[dependencies]\nmodels = { path = "../model-files" }\n')
        main = self.source("app/main.vqr", "package app\nimport (models)\nfunc main() i32 { models.answer() - 42 }")
        self.source("model-files/package.toml", "[dependencies]\nbase = { path = '../base-files' }\n")
        self.source("model-files/models.vqr",
                    "package models\nimport (base)\npub func answer() i32 { base.answer() }")
        base = self.source("base-files/base.vqr", "package base\npub func answer() i32 { 42 }")
        self.assertIn(b"missing or stale", self.process(VAQC, "check", main, good=False).stderr)
        self.process(VAQC, "lock", project)
        lock = project / "package.lock"
        first_lock = lock.read_bytes()
        self.assertIn(b"base.vqr", first_lock)
        self.process(VAQC, "lock", project)
        self.assertEqual(lock.read_bytes(), first_lock)
        self.process(VAQC, "build", project, "-o", "locked")
        self.process("./locked")
        base.write_text("package base\npub func answer() i32 { 43 }", encoding="utf-8")
        self.assertIn(b"missing or stale", self.process(VAQC, "check", main, good=False).stderr)
        self.process(VAQC, "lock", project)
        self.process(VAQC, "check", main)
        self.assertNotEqual(lock.read_bytes(), first_lock)

    def test_tuple_projections_and_optional_tag_without_copy(self):
        self.hosted('''
            class Owned {
                #copy: disabled
                pub var value: i32;
                deinit() { io.println(value)! catch {}; }
            }
            func main() !void {
                var tuple = ((1, 2), 3);
                tuple.0.1 = 9;
                var pointer: *const ((i32, i32), i32) = raw tuple;
                io.println((*pointer).0.1)!;
                var optional = some(tuple.0);
                io.println((optional?).1 orelse 0)!;
                var moveOnly = some(Owned{value: 40});
                io.println(null != moveOnly)!;
                io.println(move(moveOnly) == null)!;
            }
        ''', '9\n9\ntrue\n40\nfalse\n')
        for code, diagnostic in (
            ("func f(t: (i32,i32)) i32 { t.2 }", "tuple field index is out of range"),
            ("func f(t: *const (i32,i32)) void { (*t).0 = 9; }", "writable"),
        ):
            file = self.source("invalid_tuple.vqr", code)
            result = self.process(VAQC, "check", file, good=False)
            self.assertIn(diagnostic.encode(), result.stderr)

    def test_syntax_sema(self):
        self.source("geometry/math.vqr", '''
            package geometry
            pub func twice(x: i32) i32 { x * 2 }
        ''')
        source = self.source("root/main.vqr", '''
            package main
            import (geometry as g, io)
            type NestedOptional = ??i32;
            type Nested = !NestedOptional;
            func id<T: Copyable>(x: T) T { x }
            func main() !void {
                café := [_]i32{g.twice(3), id<i32>(4),};
                var value: i32;
                if true { value = café[0]; } else { value = 1; }
                for i, n in enumerate(café[:]) {
                    io.println(usize(n)! + i)!;
                }
                for i := 0; i < 2; i++ { io.println(i)!; }
                io.println(value)!;
            }
        ''')
        self.process(VAQC, "build", source.parent, "--package-path", self.root, "-o", "program")
        self.assertEqual(self.process("./program").stdout, b"6\n5\n0\n1\n6\n")
        cases = {
            "uninitialized": ("func f(c: bool) i32 { var x: i32; if c { x = 1; } x }", "E230"),
            "moved": ("func f() i32 { x := 1; y := move(x); x }", "E230"),
            "nfc": ("func f() void { café := 1; café := 2; }", "duplicate local"),
            "array": ("type T = [_]i32;", "E111"),
            "unknown": ("func f() void { @; }", "E104"),
            "unchecked": ("func f() !i32 { 1 } func g() void { f(); }", "E231"),
            "read-only": ("func f() void { const x = [_]i32{1}; x[0] = 4; }", "writable"),
        }
        for name, (snippet, diagnostic) in cases.items():
            with self.subTest(name=name):
                bad = self.source("bad.vqr", "package t\n" + snippet)
                result = self.process(VAQC, "check", bad, good=False)
                self.assertIn(diagnostic, result.stderr.decode())

    def test_v020_raw_address_and_ampersand_operators(self):
        self.hosted('''
            func read(pointer: *const i32) i32 { unsafe { *pointer } }
            func overwrite(pointer: *i32, value: i32) void { unsafe { *pointer = value; } }
            func borrowed(value: in i32) i32 { read(raw value) }
            func main() !void {
                var numbers = [_]i32{2, 3};
                const immutable = 6;
                var writable: *i32 = raw (numbers)[1];
                var readOnly: *const i32 = raw immutable;
                overwrite(writable, 7);
                io.println(read(raw numbers[1]))!;
                io.println(read(readOnly))!;
                io.println(borrowed(11))!;
                var bits = 6 & 3;
                bits &= 1;
                if bits == 0 && read(raw(numbers[1])) == 7 { io.println(bits)!; }
            }
        ''', "7\n6\n11\n0\n")
        for code, diagnostic in (
            ("func bad() void { var x = 0; var p = &x; }", "use 'raw place'"),
            ("func bad(x: in i32) *i32 { raw x }", "found '*const i32'"),
            ("func bad() *const i32 { raw (1) }", "existing storage location"),
        ):
            with self.subTest(code=code):
                source = self.source("bad_raw.vqr", code)
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(diagnostic.encode(), result.stderr)

    def test_pointer_return_tracks_only_proven_borrowed_argument(self):
        helpers = """
            func first(a: in i32, b: in i32, flip: bool) *const i32 {
                if flip { return raw a; }
                ref view = a;
                raw view
            }
            func forwarded(a: in i32, b: in i32) *const i32 {
                first(a, b, true)
            }
            func choose(a: in i32, b: in i32, flip: bool) *const i32 {
                if flip { return raw a; }
                raw b
            }
        """
        self.hosted(helpers + """
            func main() !void {
                var score = 11;
                var address = first(score, 0, false);
                io.println(*address)!;
                var forwardedAddress = forwarded(score, 0);
                io.println(*forwardedAddress)!;
                io.println(*first(19, 0, false))!;
            }
        """, "11\n11\n19\n")
        for definition, reason in (
            ("func bad() void { var address = first(1, 0, true); }", "temporary cannot escape"),
            ("func bad(flip: bool) void { var a = 1; var address = choose(a, 0, flip); }",
             "temporary cannot escape"),
            ("func bad() *const i32 { var a = 1; first(a, 0, true) }",
             "address of local storage cannot escape"),
        ):
            with self.subTest(definition=definition):
                source = self.source("pointer_return_check.vqr", helpers + definition)
                diagnostic = self.process(VAQC, "check", source, good=False).stderr
                self.assertIn(b"error[E230]", diagnostic)
                self.assertIn(reason.encode(), diagnostic)

    def test_v020_direct_wrappers_and_alias_composition(self):
        self.hosted('''
            type NestedOptional = ??i32;
            type DeepResult = !NestedOptional;
            type NestedResult = !!i32;
            type WrapperOnEitherSideOfPointer = !?*??i32;
            type GroupedPair = !(?i32);

            func mixed() GroupedPair { some(42) }
            func bump() GroupedPair { mixed()!? + 1 }
            func main() !void {
                var nested: DeepResult = ok(some(some(40)));
                var outside: ?!i32 = some(ok(41));
                var errors: NestedResult = ok(ok(42));
                io.println(nested!.unwrap().unwrap())!;
                io.println(outside.unwrap()!)!;
                io.println(errors!!)!;
                io.println(bump()!? orelse 0)!;
            }
        ''', "40\n41\n42\n43\n")

        # v0.2.0 permits finite wrapping at every type position, including
        # signatures and nested types. Check the formatted output too.
        for code in (
            *(f"type Deep = {outer}{middle}{inner}i32;"
              for outer in "?!" for middle in "?!" for inner in "?!"),
            "type Spaced = ? ! ? i32; type Grouped = ?(!(?i32));",
            "func f(value: !??i32, array: [2]!?i32) void {}",
            "func f() !(?i32) { null }",
            "interface I { method f() !?i32; }",
            "class C { var field: (?i32, !??i32); }",
            "type WrappedBox = ^!!?i32;",
            "enum E { Variant(!?i32) }",
            "type Callback = func(?(!i32)) !void;",
            "type Callback = func() !?i32;",
            "func f() void { var callback = (x: !?i32) i32 => 0; }",
            "func f() void { var callback = () !?i32 => null; }",
        ):
            with self.subTest(code=code):
                source = self.source("direct_wrapper.vqr", code)
                self.process(VAQC, "check", source)
                formatted = self.process(VAQC, "fmt", "-", input=code.encode()).stdout
                self.assertTrue(formatted.strip())
                source.write_bytes(formatted)
                self.process(VAQC, "check", source)

        source = self.source("wrong_postfix.vqr", "func f(x: !?i32) ?i32 { x? }")
        diagnostic = self.process(VAQC, "check", source, good=False).stderr
        self.assertIn(b"error[E201]", diagnostic)
        self.assertIn(b"postfix '?' requires an Optional operand", diagnostic)

    def test_v020_generic_wrapper_aliases_are_transparent(self):
        self.source("wrappers/types.vqr", """
            package wrappers
            pub type LocalOptional<T> = ?T;
            pub type View<T> = !LocalOptional<T>;
            pub type Same<T> = View<T>;
            pub type Cells<T, comptime N: usize> = [N]T;
        """)
        self.hosted("""
            import (core, wrappers)
            type Deep<T> = core.ResultOptional<core.OptionalResult<T>>;
            type Layer<T> = ?T;
            func peel<T: Copyable>(value: Layer<Layer<T>>) ?T { value? }
            func infer<T: Copyable>(value: wrappers.Same<T>) ?T {
                value! catch null
            }
            func inferArray<T: Copyable, comptime N: usize>(cells: wrappers.Cells<T, N>) T {
                cells[N-1]
            }
            func produce() core.ResultOptional<i32> { some(42) }
            func main() !void {
                var callback: func() wrappers.View<i32> = produce;
                var lambda = () core.ResultOptional<i32> => some(7);
                var deep: Deep<i32> = ok(some(some(ok(9))));
                var fromCallback = callback();
                var fromLambda = lambda();
                io.println(infer(fromCallback)? orelse 1)!;
                io.println(infer(fromLambda)? orelse 2)!;
                var cells = [_]i32{3, 4};
                io.println(inferArray(cells))!;
                io.println(deep!.unwrap().unwrap()!)!;
                var both: Layer<Layer<i32>> = some(some(8));
                io.println(peel(both)? orelse 0)!;
            }
        """, "42\n7\n4\n9\n8\n")

        cycle = self.source("cycle.vqr", """
            type A<T> = B<T>;
            type B<T> = ?A<T>;
            func invalid() void { var value: A<i32>; }
        """)
        self.assertIn(b"cyclic type alias", self.process(VAQC, "check", cycle, good=False).stderr)

    def test_v020_integer_width_and_overflow(self):
        for level in ("-O0", "-O2"):
            with self.subTest(level=level):
                self.hosted('''
                    import (convert)
                    func add(a: u8, b: u8) u8 { a + b }
                    func run(a: i8, b: u8) !void {
                        var total: u8 = add(b, 4);
                        var inverted: u8 = ~b;
                        var signed: i8 = -a;
                        var wrap: u8 = b +% 250;
                        var shifted: u8 = b << 1;
                        var count: u8 = 8;
                        var inferred: i32 = (1 << count) + 1;
                        io.println(0 < 2 < total)!;
                        io.println(total)!;
                        io.println(inverted)!;
                        io.println(signed)!;
                        io.println(wrap)!;
                        io.println(shifted)!;
                        io.println(inferred)!;
                        io.println(convert.truncBits<i8, u16>(u16(511)))!;
                        io.println((convert.narrow<u8, u16>(u16(256)))! catch u8(7))!;
                    }
                    func main() !void { run(-2, 8)!; }
                ''', "true\n12\n247\n2\n2\n16\n257\n-1\n7\n", level)
                for body in ("n += 1; n", "n + 1", "n << 1", "u8(0) - n"):
                    with self.subTest(body=body):
                        source = self.source("overflow.vqr", f"""
                            func operation(n: u8) u8 {{ {body} }}
                            func main() i32 {{ i32(operation(255)) }}
                        """)
                        self.process(VAQC, level, source, "-o", "overflow")
                        result = self.process("./overflow", good=False)
                        self.assertLess(result.returncode, 0)
        mixed = self.source("mixed.vqr", "func add(a: u8, b: i16) i16 { a + b }")
        self.assertIn(b"incompatible operands", self.process(VAQC, "check", mixed, good=False).stderr)
        for operator in ("+|", "-|", "*|", "<<|", "+|=", "-|=", "*|=", "<<|="):
            with self.subTest(operator=operator):
                removed = self.source("removed.vqr", f"func f(n: u8) void {{ n {operator} 1; }}")
                self.assertIn(b"saturating operators were removed",
                              self.process(VAQC, "check", "--syntax-only", removed, good=False).stderr)

    def test_numerics_ctfe(self):
        self.hosted('''
            import (num)
            comptime func add(n: usize) usize {
                var s: usize = 0;
                for i in usize(1)..=n { s += i; }
                s
            }
            comptime const N = add(4);
            type Buffer = [N]u8;
            func narrow(x: i32) !i8 { i8(x) }
            func scale(comptime factor: i32, x: i32) i32 { factor * x }
            func length<T, comptime Len: usize>(x: *const [Len]T) usize { Len }
            func typedRem(x, y: i32) i32 { x % y }
            func main() !void {
                io.println(N)!;
                comptime const A: usize = 2;
                comptime const B: usize = add(A);
                a := [B]u8{4, 5, 6};
                io.println(length(raw a))!;
                io.println(length<u8, (1 + 2)>(raw a))!;
                io.println(scale(2 + 3, 8))!;
                io.println(add(5))!;
                io.println(u8(250) + u8(5))!;
                u := u8(250); u +%= 10;
                io.println(u)!;
                io.println(num.saturatingAdd(u8(250), u8(10)))!;
                io.println(narrow(127)!)!;
                io.println(narrow(128)! catch i8(7))!;
                io.println(typedRem(-2147483648, -1))!;
                io.println(typedRem(-7, 3))!;
                io.println(0 < 2 < 3)!;
                count := 0;
                for n in u8(254)..=u8(255) { count++; }
                io.println(count)!;
            }
        ''', "10\n3\n3\n40\n15\n255\n4\n255\n127\n7\n0\n-1\ntrue\n2\n", "-O2")
        for expression in ["i32(2147483647) + 1", "i32(1) << -1", "typed(0)", "1 / 0"]:
            with self.subTest(expression=expression):
                bad = self.source("bad.vqr", f'''
                    package test
                    func typed(x: i32) i32 {{ 1 / x }}
                    const Bad = {expression};
                ''')
                self.assertIn("E2", self.process(VAQC, "check", bad, good=False).stderr.decode())
        for expression in ["a[-1]", "a[4294967296u64]", "a[3]", "i32(1) / z", "i32(2147483647) + one"]:
            with self.subTest(expression=expression):
                source = self.source("trap.vqr", f'''
                    package main
                    func main() void {{
                        a := [_]i32{{1}};
                        z := 0;
                        one := 1;
                        {expression};
                    }}
                ''')
                self.process(VAQC, "-O2", source, "-o", "trap")
                self.assertLess(self.process("./trap", good=False).returncode, 0)

    def test_ownership(self):
        self.hosted('''
            class Probe {
                var number: i32;
                pub init(n: i32) : number(n) {}
                pub deinit() { io.println(number)! catch {}; }
            }
            error Stop { Failure }
            func fail() !Probe { Stop.Failure }
            func test() !void {
                a := Probe(10);
                a = move(a);
                b := move(a);
                a = Probe(20);
                a = fail()!;
            }
            func main() !void {
                test()! catch { io.println(99)!; };
                x := Probe(30);
                x = Probe(31);
            }
        ''', "20\n10\n99\n30\n31\n")

    def test_closures_and_boxes(self):
        self.hosted('''
            class Probe {
                var number: i32;
                pub init(n: i32) : number(n) {}
                pub init() : self(10) {}
                pub method get() i32 { number }
                pub deinit() { io.println(number)! catch {}; }
            }
            enum Pair { None, Both(Probe, Probe) }
            func main() !void {
                const sq: func(i32) i32 = n => n*n;
                io.println(sq(5))!;
                x := 1;
                f := [ref# x](n: i32) i32 => { x += n; x };
                io.println(f#(8))!;
                a := new Probe()!;
                io.println(a.asPtr().get())!;
                ptr := Box.intoRaw(move(a));
                b := unsafe { Box<Probe>.fromRaw(ptr) };
                handler := [move b]() ^Probe => move(b);
                v := (move handler)();
                tmp := Pair.Both(Probe(20), Probe(30));
                switch move(tmp) {
                    Pair.Both(x, _) => io.println(x.get())!,
                    Pair.None => {},
                }
            }
        ''', "25\n9\n10\n20\n20\n30\n10\n")

    def test_pattern_results(self):
        self.hosted('''
            enum Item { Unit, Num(i32), }
            error Lookup { Unavailable }
            type NestedItem = ??Item;
            func lookup(i: i32) !NestedItem {
                if i < 0 { return Lookup.Unavailable; }
                if i == 0 { return null; }
                if i == 1 { return some(null); }
                some(some(Item.Num(i)))
            }
            func pretty(i: i32) !i32 {
                switch lookup(i)! {
                    null => 10,
                    some(null) => 20,
                    some(some(Item.Num(value))) => value,
                    some(some(Item.Unit)) => 0,
                }
            }
            func main() !void {
                io.println(pretty(-1)! catch (e) {
                    switch e { Lookup.Unavailable => 99, _ => 0 }
                })!;
                io.println(pretty(0)!)!;
                io.println(pretty(1)!)!;
                io.println(pretty(42)!)!;
            }
        ''', "99\n10\n20\n42\n")

    def test_standard_packages(self):
        self.hosted('''
            import (std/core, std/text, coll as seq, iter)
            func twice(x: i32) i32 { x * 2 }
            func seven() i32 { 7 }

            func main() !void {
                var values = seq.Vec<i32>();
                for i in 0..5 { values.push#(i)!; }
                values[0] = 9;
                var copy = values.clone()!;
                copy[0] = 0;
                io.println(values[0])!;
                io.println(copy[0])!;
                var array = [_]i32{1, 2, 3};
                for i, value in iter.enumerate<iter.SliceIter<i32>, i32>(iter.iter(array[:])) { io.println(value)!; }
                for value in iter.map<iter.SliceIter<i32>, i32, i32>(iter.iter(array[:]), twice) { io.println(value)!; }
                for value in iter.filter<iter.SliceIter<i32>, i32>(iter.iter(array[:]), x => x % 2 == 0) {
                    io.println(value)!;
                }
                for x, y in iter.zip<iter.SliceIter<i32>, iter.SliceIter<i32>, i32, i32>(iter.iter(array[:]), copy.iter()) { io.println(x + y)!; }
                for value in iter.take<iter.SliceIter<i32>, i32>(iter.iter(array[:]), 2) { io.println(value)!; }
                for value in iter.skip<iter.SliceIter<i32>, i32>(iter.iter(array[:]), 2) { io.println(value)!; }
                var total = 0;
                for value in copy { total += value; }
                io.println(total)!;
                io.println(text.equal("中é🙂", "中é🙂"))!;
                io.println(text.equal("é", "é"))!;
                io.println(text.byteLen("中é🙂"))!;
                io.println(text.scalarCount("中é🙂"))!;
                var it = text.chars("中é🙂");
                io.println(it.next#().unwrap() == '中')!;
                io.println(it.next#().unwrap() == 'é')!;
                io.println(it.next#().unwrap() == '🙂')!;
                var optional: ?i32 = 41;
                var result: !i32 = 42;
                io.println(core.isSome(optional))!;
                io.println(core.isOk(result))!;
                io.println(core.unwrapOr<i32>(null, seven))!;
                var box: core.Box<i32> = new i32(4)!;
                io.println(*box.asPtr())!;
            }
        ''', "9\n0\n1\n2\n3\n2\n4\n6\n2\n1\n3\n5\n1\n2\n3\n10\ntrue\nfalse\n9\n3\ntrue\ntrue\ntrue\ntrue\ntrue\n7\n4\n")

    def test_core_unwrap_or_copy_and_owned_fallback(self):
        setup = """
            import (core)
            class Owner {
                #copy: disabled
                pub var id: i32;
                pub init(id: i32) : id(id) {}
                deinit() { io.println(id)! catch {}; }
            }
            func ownerFallback() Owner { Owner(71) }
            func neverOwnerFallback() Owner { panic("unexpected fallback") }
        """
        self.hosted(setup + """
            class Counted {
                #copy: enable
                pub var id: i32;
                pub init(id: i32) : id(id) {}
                pub copy() Self {
                    io.println(50)! catch {};
                    Counted(id)
                }
            }
            func forbidden() Counted { panic("unexpected copy fallback") }
            func seven() i32 { 7 }
            func main() !void {
                var copy: ?Counted = some(Counted(11));
                var got = core.unwrapOr(copy, forbidden);
                io.println(got.id)!;
                var original = (move copy).unwrap();
                if original.id != 11 { panic("copy path consumed the caller"); }
                var copied: ?i32 = some(31);
                if core.unwrapOrOwned(move copied, seven) != 31 { panic("lost movable scalar"); }
                var missing: ?i32 = null;
                var scalarFallback: func() i32 = seven;
                io.println(core.unwrapOr(missing, scalarFallback))!;

                {
                    var ownedValue: ?Owner = some(Owner(61));
                    var first = core.unwrapOrOwned(move(ownedValue), neverOwnerFallback);
                    if first.id != 61 { panic("lost original owner"); }
                }
                {
                    var empty: ?Owner = null;
                    var makeOwner: func() Owner = ownerFallback;
                    var second = core.unwrapOrOwned(move(empty), makeOwner);
                    if second.id != 71 { panic("wrong fallback owner"); }
                }
                {
                    var temporary = core.unwrapOrOwned<Owner>(some(Owner(81)), neverOwnerFallback);
                    if temporary.id != 81 { panic("did not accept fresh owner"); }
                }
            }
        """, "50\n11\n7\n61\n71\n81\n", "-O2")
        for label, statement, diagnostic in (
            ("unchecked", "core.unwrapOr(ownedValue, ownerFallback);", b"no accessible overload"),
            ("missing_move", "core.unwrapOrOwned(ownedValue, ownerFallback);",
             b"move parameter requires 'move object' or an owning temporary"),
            ("copy_after_move", "core.unwrapOrOwned(move(copied), seven); copied.unwrap();",
             b"not initialized"),
            ("use_after_transfer", "core.unwrapOrOwned(move(ownedValue), ownerFallback); ownedValue.unwrap();",
             b"not initialized"),
        ):
            with self.subTest(label=label):
                source = self.source(label + ".vqr", "import (io)\n" + setup + """
                    func seven() i32 { 7 }
                    func main() void {
                        var ownedValue: ?Owner = some(Owner(63));
                        var copied: ?i32 = some(31);
                """ + statement + "\n}")
                self.assertIn(diagnostic, self.process(VAQC, "check", source, good=False).stderr)

    def test_optional_payloads_and_collection_aliases(self):
        self.hosted('''
            import (std/opt, coll, std/coll as seq, iter, core)
            func missing(x: i32) ?i32 { null }
            func positive(x: i32) ?i32 {
                if x > 0 { return x; }
                null
            }
            func tag(x: core.NestedOptional<i32>) i32 {
                switch x { null => 0, some(null) => 1, some(some(_)) => 2 }
            }
            func sequenceLen(v: *seq.Vec<?i32>) usize { v.len() }
            func main() !void {
                var v = coll.Vec<?i32>();
                v.push#(null)!;
                io.println(sequenceLen(raw v))!;
                var cursor = v.iter();
                io.println(tag(cursor.next#()))!;
                io.println(tag(cursor.next#()))!;
                io.println(tag(v.pop#()))!;
                io.println(tag(v.pop#()))!;
                var nested = opt.map<i32, ?i32>(7, missing);
                io.println(tag(nested))!;
                io.println(opt.flatten(nested)? orelse 9)!;
                io.println(opt.andThen<i32, i32>(7, missing)? orelse 8)!;
                var data = [_]i32{0, 3};
                var mapped = iter.map<iter.SliceIter<i32>, i32, ?i32>(iter.iter(data[:]), positive);
                io.println(tag(mapped.next#()))!;
                io.println(tag(mapped.next#()))!;
                var kept = iter.filterMap<iter.SliceIter<i32>, i32, i32>(iter.iter(data[:]), positive);
                io.println(kept.next#()? orelse -1)!;
                io.println(kept.next#()? orelse -1)!;
            }
        ''', "1\n1\n0\n1\n0\n1\n9\n8\n1\n2\n3\n-1\n")

    def test_dynamic_text(self):
        self.hosted('''
            import (core, text)
            const greeting = "静态";
            comptime const scalars = text.scalarCount(greeting);
            comptime const exact = "é" != "é";
            func main() !void {
                io.println(greeting)!;
                io.println(scalars)!;
                io.println(exact)!;
                var builder = text.StringBuilder();
                builder.append#("中")!;
                builder.append#("🙂")!;
                var built = builder.build()!;
                var sibling = built;
                built = "replacement";
                builder.clear#();
                builder.append#("latest")!;
                io.println(sibling)!;
                io.println(sibling == "中🙂")!;
                io.println(sibling.byteLen())!;
                io.println(builder.build()!)!;
                var bytes = [_]u8{0xc3, 0xa9};
                var decoded = text.fromBytes(bytes[:])!;
                bytes[0] = 0x20;
                io.println(text.equal(decoded, "é"))!;
                var bad = [_]u8{0xed, 0xa0, 0x80};
                var invalid = text.fromBytes(bad[:]);
                io.println(core.isOk(invalid))!;
            }
        ''', "静态\n2\ntrue\n中🙂\ntrue\n7\nlatest\ntrue\nfalse\n", "-O2")

    def test_vec_ownership_and_allocation_failure(self):
        self.hosted('''
            import (coll)
            class Probe {
                var id: i32;
                pub init(id: i32) : id(id) {}
                pub method get() i32 { id }
                pub deinit() { io.println(id + 100)! catch {}; }
            }
            func main() !void {
                var items = coll.Vec<Probe>();
                for n in 0..9 { items.push#(Probe(n))!; }
                io.println(items.len())!;
                items.reserve#(~usize(0))! catch { io.println(items.len())!; };
                var previous = items.replace#(0, Probe(20)).unwrap();
                io.println(previous.get())!;
                var last = items.pop#().unwrap();
                io.println(last.get())!;
                items.clear#();
            }
        ''', "9\n9\n0\n8\n107\n106\n105\n104\n103\n102\n101\n120\n108\n100\n", "-O2")

    def test_host_allocation_lifetime(self):
        source = self.source("allocation.vqr", """
            package allocation
            import (core, coll, text)
            extern "C" func fail_next() void;
            extern "C" func dropped(id: c_int) void;
            class Probe {
                var id: i32;
                pub init(id: i32) : id(id) {}
                pub deinit() { unsafe { dropped(id); } }
            }
            func check() !i32 {
                var vec = coll.Vec<Probe>();
                for id in 1..=4 { vec.push#(Probe(id))!; }
                unsafe { fail_next(); }
                var push = vec.push#(Probe(99));
                if core.isOk(push) || vec.len() != 4 { return 1; }

                var builder = text.StringBuilder();
                builder.append#("持久")!;
                unsafe { fail_next(); }
                var failed = builder.build();
                if core.isOk(failed) { return 2; }
                var value = builder.build()!;
                var copied = value;
                value = "";
                if copied != "持久" { return 3; }
                0
            }
            export "C" func exercise() c_int { check()! catch 4 }
        """)
        consumer = self.source("allocation.c", """
            #include <stddef.h>
            static int live, fail, rejected, drops, sum;
            void *__real_malloc(size_t);
            void *__real_aligned_alloc(size_t, size_t);
            void __real_free(void *);
            extern int exercise(void);
            void fail_next(void) { fail = 1; }
            void dropped(int id) { ++drops; sum += id; }
            static int reject(void) {
                if (!fail) return 0;
                fail = 0;
                ++rejected;
                return 1;
            }
            void *__wrap_malloc(size_t size) {
                if (reject()) return NULL;
                void *p = __real_malloc(size);
                if (p) ++live;
                return p;
            }
            void *__wrap_aligned_alloc(size_t align, size_t size) {
                if (reject()) return NULL;
                void *p = __real_aligned_alloc(align, size);
                if (p) ++live;
                return p;
            }
            void __wrap_free(void *p) {
                if (p) --live;
                __real_free(p);
            }
            int main(void) {
                int status = exercise();
                if (status) return status;
                return live == 0 && rejected == 2 && drops == 5 && sum == 109 ? 0 : 5;
            }
        """)
        self.process(VAQC, source, "--emit=obj", "-O2", "-o", "allocation.o")
        self.process("cc", consumer, "allocation.o", "-Wl,--wrap=malloc,--wrap=aligned_alloc,--wrap=free",
                     "-o", "allocation")
        self.process("./allocation")

    def test_freestanding_standard_packages(self):
        source = self.source("empty.vqr", """
            package empty
            import (coll, io)
            export "C" func size() usize {
                var v = coll.Vec<u8>();
                v.len()
            }
        """)
        options = ["--target", "thumbv7m-none-eabi", "--cpu", "cortex-m3", "--profile", "freestanding"]
        self.process(VAQC, source, *options, "-O2", "--emit=obj", "-o", "empty.o")
        self.assertEqual(self.process("llvm-nm", "-u", "empty.o").stdout, b"")
        allocation = self.source("allocation.vqr", """
            package denied
            import (coll, mem)
            export "C" func allocate_default() c_int {
                var v = coll.Vec<u8>();
                v.push#(1)! catch (reason) {
                    if reason == mem.AllocationError.AllocatorUnavailable { return 37; }
                    return 4;
                };
                5
            }
            export "C" func allocate_explicit() c_int {
                var backing = mem.zeroedBytes<64>();
                var allocator = mem.FixedBufferAllocator(backing[:]);
                var v = coll.Vec<u8>.withAllocator(unsafe { mem.AllocatorRef.fromRaw(raw allocator) });
                v.push#(19)! catch { return 3; };
                v.push#(10)! catch { return 4; };
                i32(v[0]) + i32(v[1])
            }
        """)
        self.process(VAQC, allocation, *options, "-O2", "--emit=obj", "-o", "bare-storage.o")
        self.assertEqual(self.process("llvm-nm", "-u", "bare-storage.o").stdout, b"")
        self.process(VAQC, allocation, "--profile", "freestanding", "-O2", "--emit=obj", "-o", "native-storage.o")
        consumer = self.source("storage.c", """
            extern int allocate_default(void), allocate_explicit(void);
            int main(void) { return allocate_default() != 37 || allocate_explicit() != 29; }
        """)
        self.process("cc", consumer, "native-storage.o", "-o", "storage")
        self.process("./storage")

    def test_standard_intrinsics_require_standard_package(self):
        source = self.source("bad.vqr", """
            package coll
            func steal(p: *i32) i32 { unsafe { __vqr_slot_take<i32>(p) } }
        """)
        result = self.process(VAQC, "check", source, good=False)
        self.assertIn(b"intrinsic is private to the Vaqrin standard library", result.stderr)

    def test_error_exit(self):
        source = self.source("bad.vqr", """
            package report
            error Problem { Unavailable }
            func main() !void { Problem.Unavailable }
        """)
        self.process(VAQC, source, "-o", "program")
        result = self.process("./program", good=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"report.Problem.Unavailable", result.stderr)
        if not pathlib.Path("/dev/full").exists():
            return
        source = self.source("bad.vqr", """
            package report
            import (io)
            func main() !void { io.println("write me")!; }
        """)
        self.process(VAQC, source, "-o", "program")
        with open("/dev/full", "wb") as device:
            result = subprocess.run(["./program"], cwd=self.root, stdout=device,
                                    stderr=subprocess.PIPE, timeout=25)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"IoError.WriteFailed", result.stderr)

    def test_c_aggregate_abi_and_function_pointers(self):
        source = self.source("aggregate.vqr", r"""
            import (ffi)
            class Mixed {
                #repr: C
                pub var gain: f64;
                pub var count: i32;
            }
            class Pair {
                #repr: C
                pub var x: f32;
                pub var y: f32;
            }
            class Homogeneous {
                #repr: C
                pub var pairs: [2]Pair;
            }
            class Large {
                #repr: C
                pub var a: u64;
                pub var b: u64;
                pub var c: u64;
            }
            class Bytes {
                #repr: C
                pub var a: u8;
                pub var b: u8;
                pub var c: u8;
            }
            extern "C" func transform(value: Mixed) Mixed;
            extern "C" func pressure(a,b,c,d,e,f: i64, value: Mixed, tail: i8) Mixed;
            extern "C" func callbackHost(value: Homogeneous,
                action: extern "C" func(Homogeneous) Homogeneous) Homogeneous;
            extern "C" func makeLarge(value: Large) Large;
            extern "C" func bytes(value: Bytes) Bytes;
            export "C" func modifyFours(value: Homogeneous) Homogeneous {
                value.pairs[1].y += 7.0;
                value
            }
            export "C" func echoLarge(value: Large) Large {
                unsafe { makeLarge(value) }
            }
            export "C" func checkLayout(bytes, alignment, gainOffset, countOffset: usize) i32 {
                var layout = ffi.cLayout<Mixed>();
                if layout.fieldCount != 2 || layout.size != bytes || layout.alignment != alignment { return 7; }
                if ffi.cFieldOffset<Mixed, 0>() != gainOffset || ffi.cFieldOffset<Mixed, 1>() != countOffset { return 8; }
                var floats = ffi.cLayout<[2]Pair>();
                if floats.size != 16 || floats.alignment != 4 || floats.fieldCount != 0 { return 9; }
                0
            }
            export "C" func exercise() i32 {
                var input = Mixed{gain: 2.5, count: 17};
                var changed = unsafe { transform(input) };
                if changed.gain != 5.0 || changed.count != 20 { return 1; }
                var callback = transform;
                var indirect = unsafe { callback(input) };
                if indirect.gain != 5.0 || indirect.count != 20 { return 2; }
                var forced = unsafe { pressure(1,2,3,4,5,6,input,-3) };
                if forced.count != 35 || forced.gain != 2.5 { return 3; }
                var pairs = Homogeneous{pairs: [2]Pair{Pair{x: 1.0, y: 2.0}, Pair{x: 3.0, y: 4.0}}};
                var floats = unsafe { callbackHost(pairs, modifyFours) };
                if floats.pairs[0].x != 1.0 || floats.pairs[1].y != 11.0 { return 4; }
                var packed = unsafe { bytes(Bytes{a: 1, b: 2, c: 3}) };
                if packed.a != 3 || packed.b != 2 || packed.c != 1 { return 5; }
                0
            }
        """)
        c = self.source("caller.c", r"""
            #include <stddef.h>
            #include <stdint.h>
            typedef struct { double gain; int32_t count; } Mixed;
            typedef struct { float x, y; } Pair;
            typedef struct { Pair pairs[2]; } Homogeneous;
            typedef struct { uint64_t a, b, c; } Large;
            typedef struct { uint8_t a,b,c; } Bytes;
            Mixed transform(Mixed v) { return (Mixed){v.gain * 2, v.count + 3}; }
            Mixed pressure(int64_t a, int64_t b, int64_t c, int64_t d, int64_t e, int64_t f,
                           Mixed v, int8_t tail) {
                v.count += a + b + c + d + e + f + tail;
                return v;
            }
            Homogeneous callbackHost(Homogeneous v, Homogeneous (*f)(Homogeneous)) { return f(v); }
            Large makeLarge(Large v) { return (Large){v.c, v.a, v.b}; }
            Bytes bytes(Bytes v) { return (Bytes){v.c, v.b, v.a}; }
            extern Large echoLarge(Large);
            extern int32_t exercise(void);
            extern int32_t checkLayout(size_t, size_t, size_t, size_t);
            int main(void) {
                int status = checkLayout(sizeof(Mixed), _Alignof(Mixed), offsetof(Mixed, gain), offsetof(Mixed, count));
                if (status) return status;
                Large v = echoLarge((Large){1,2,3});
                if (v.a != 3 || v.b != 1 || v.c != 2) return 6;
                return exercise();
            }
        """)
        for flags in (("-g",), ("-O2",)):
            self.process(VAQC, source, "--emit=obj", *flags, "-o", "aggregate.o")
            self.process("cc", c, "aggregate.o", "-o", "caller")
            self.process("./caller")
        for triple in ("aarch64-unknown-linux-gnu", "arm64-apple-darwin",
                       "x86_64-pc-windows-msvc", "aarch64-pc-windows-msvc"):
            self.process(VAQC, source, "--emit=obj", f"--target={triple}", "-o", "foreign.o")

        invalid = self.source("invalid.vqr", """
            class Native { pub var payload: i32; }
            extern "C" func bad(value: Native) Native;
        """)
        result = self.process(VAQC, "check", invalid, good=False)
        self.assertIn(b"#repr: C", result.stderr)

    def test_c_field_offset_completes_unused_generic_layout(self):
        self.hosted("""
            import (ffi)
            class Layout<T> {
                #repr: C
                pub var marker: u8;
                pub var item: T;
            }
            func main() !void {
                const offset = ffi.cFieldOffset<Layout<u64>, 1>();
                io.println(offset)!;
            }
        """, "8\n")

    def test_c_layout_rejects_native_records_and_invalid_field_indices(self):
        invalid = self.source("invalid-layout.vqr", """
            import (ffi)
            class Record { pub var field: i32; }
            func f() usize { ffi.cLayout<Record>().size }
        """)
        result = self.process(VAQC, "check", invalid, good=False)
        self.assertIn(b"C layout requires", result.stderr)
        invalid.write_text("""
            import (ffi)
            class Record { #repr: C
                pub var field: i32;
            }
            func f() usize { ffi.cFieldOffset<Record, 1>() }
        """)
        result = self.process(VAQC, "check", invalid, good=False)
        self.assertIn(b"C field index is outside", result.stderr)

    def test_debug_source_location_reports_lexical_call_site(self):
        lines = [
            "package locations",
            "import (debug as dbg, io)",
            "const globalLocation = dbg.sourceLocation();",
            "func report() !void {",
            '    var label = "é"; var here = dbg.sourceLocation();',
            "    io.println(here.line)!;",
            "    io.println(here.column)!;",
            "    io.println(here.functionName)!;",
            "    io.println(here.file == globalLocation.file)!;",
            "    io.println(globalLocation.line)!;",
            "}",
            "func main() !void { report() }",
        ]
        column = lines[4].index("dbg.sourceLocation()") + 1
        expected = f"5\n{column}\nreport\ntrue\n3\n".encode()
        source = self.root / "locations.vqr"
        for newline in ("\n", "\r\n", "\r"):
            with self.subTest(newline=repr(newline)):
                source.write_bytes(newline.join(lines).encode())
                self.process(VAQC, source, "-O2", "-o", "program")
                self.assertEqual(self.process("./program").stdout, expected)

    def test_source_diagnostics_handle_mixed_line_endings(self):
        source = self.root / "invalid.vqr"
        source.write_bytes(b"package probe\r\nfunc f() i32 {\r    0xG\r}")
        result = self.process(VAQC, "check", source, good=False)
        self.assertIn(b"invalid.vqr:3:5: error[E102]", result.stderr)
        self.assertIn(b"    0xG\n    ^\n", result.stderr)

    def test_debug_panic_with_location_prints_call_site(self):
        source = self.source("panic-location.vqr", """package locations
import (debug)
func main() !void {
    debug.panicWithLocation("sample panic", debug.sourceLocation());
}
""")
        self.process(VAQC, source, "-O2", "-o", "program")
        result = self.process("./program", good=False)
        self.assertIn(b"panic-location.vqr:4:45 in main: sample panic\n", result.stderr)

    def test_ffi_debug(self):
        if not shutil.which("llvm-dwarfdump"):
            self.skipTest("llvm-dwarfdump is unavailable")
        lib = self.source("api.vqr", '''
            package api
            extern "C" func plus(a, b: c_int) c_int;
            export "C" func twice(a: c_int) c_int {
                var result = unsafe { plus(a, a) };
                result
            }
        ''')
        c = self.source("caller.c", '''
            int plus(int a, int b) { return a + b; }
            extern int twice(int);
            int main(void) { return twice(21) != 42; }
        ''')
        self.process(VAQC, lib, "--emit=obj", "-g", "-o", "api.o")
        self.process("llvm-dwarfdump", "--verify", "api.o")
        dwarf = self.process("llvm-dwarfdump", "--debug-info", "api.o").stdout
        self.assertIn(b"twice", dwarf)
        self.assertIn(b"result", dwarf)
        self.assertIn(b"DW_TAG_formal_parameter", dwarf)
        self.process("cc", c, "api.o", "-o", "caller")
        self.process("./caller")

    def test_freestanding(self):
        if not shutil.which("arm-none-eabi-gcc"):
            self.skipTest("ARM GCC toolchain is unavailable")
        board = REPOSITORY / "boards" / "stm32f103c8"
        source = self.source("board.vqr", '''
            package board
            var counter: u32 = 9;
            export "C" func app_write(reg: *u32, bits: u32) void {
                unsafe { volatileStore(reg, bits); }
            }
            export "C" func board_main() void {
                counter += 1;
            }
        ''')
        target = ["--target", "thumbv7m-none-eabi", "--cpu", "cortex-m3", "--profile", "freestanding"]
        self.process(VAQC, source, *target, "--emit=llvm-ir", "-o", "app.ll")
        self.assertIn("store volatile i32", (self.root / "app.ll").read_text())
        self.process("arm-none-eabi-gcc", "-mcpu=cortex-m3", "-mthumb", "-c", board / "startup.S", "-o", "startup.o")
        self.process(VAQC, source, *target, "--cc", "arm-none-eabi-gcc", "--link-input", "startup.o",
                     "--linker-script", board / "board.ld", "-o", "firmware.elf")
        sections = self.process("arm-none-eabi-readelf", "-SW", "firmware.elf").stdout
        self.assertRegex(sections, rb"\.vectors\s+PROGBITS\s+08000000")
        self.assertEqual(self.process("arm-none-eabi-nm", "-u", "firmware.elf").stdout, b"")
        self.process("arm-none-eabi-objcopy", "-O", "binary", "firmware.elf", "firmware.bin")
        self.assertGreater((self.root / "firmware.bin").stat().st_size, 236)

    def test_v020_explicit_files_do_not_discover_anonymous_siblings(self):
        program = self.source("program.vqr", "func main() i32 { 13 }")
        helper = self.source("helpers.vqr", "pub func twice(n: i32) i32 { n * 2 }")
        other = self.source("other.vqr", "func main() i32 { 22 }")
        self.source("build/ignored.vqr", "func main() void {}")
        self.assertEqual(self.process(VAQC, "run", program, good=False).returncode, 13)
        result = self.process(VAQC, "build", self.root, good=False)
        for filename in (b"program.vqr", b"other.vqr"):
            self.assertIn(filename, result.stderr)
        self.assertNotIn(b"ignored.vqr", result.stderr)
        self.assertIn(b"directory build and package::main",
                      self.process(VAQC, "build", program, other, "--entry", other, good=False).stderr)
        for expr in ("twice(5)", "helpers.twice(5)"):
            with self.subTest(expr=expr):
                program.write_text(f"func main() i32 {{ {expr} }}", encoding="utf-8")
                self.process(VAQC, "check", program, good=False)
                self.process(VAQC, "check", program, helper, good=False)

        program.write_text("package demo; func main() i32 { twice(5) }", encoding="utf-8")
        helper.write_text("package demo; func twice(n: i32) i32 { n * 2 }", encoding="utf-8")
        self.assertEqual(self.process(VAQC, "run", program, good=False).returncode, 10)
        program.write_text("package demo; func main() i32 { helpers.twice(5) }", encoding="utf-8")
        self.process(VAQC, "check", program, good=False)

    def test_single_file_build_preserves_lex_error_before_main(self):
        source = self.source("bad.vqr", "const invalid = 0xG;\nfunc main() i32 { 0 }")
        result = self.process(VAQC, "build", source, "-o", "program", good=False)
        diagnostics = result.stderr.decode()
        self.assertIn("bad.vqr:1:", diagnostics)
        self.assertIn("error[E102]", diagnostics)

    def test_v020_named_package_entry(self):
        self.source("a/main.vqr", "package alpha; func main() i32 { answer() }")
        self.source("a/shared.vqr", "package alpha; func answer() i32 { 13 }")
        self.source("b/main.vqr", "package beta; func main() i32 { 27 }")
        self.process(VAQC, "build", self.root, "--entry", "beta::main", "-o", "app")
        self.assertEqual(self.process("./app", good=False).returncode, 27)
        self.source("package.toml", "[package]\nname = 'project'\n[build]\nentry = 'alpha::main'\n")
        self.process(VAQC, "build", self.root, "-o", "app")
        self.assertEqual(self.process("./app", good=False).returncode, 13)
        self.assertIn(b"package::main", self.process(
            VAQC, "build", self.root, "--entry", "a/main.vqr", good=False).stderr)
        missing = self.process(VAQC, "build", self.root, "--entry", "missing::main", good=False)
        self.assertIn(b"no main in package missing", missing.stderr)
        self.source("a/second.vqr", "package alpha; func main() void {}")
        duplicate = self.process(VAQC, "build", self.root, "--entry", "alpha::main", good=False)
        self.assertIn(b"multiple main files in package alpha", duplicate.stderr)
        self.source("package.toml", "[build]\nentry = 'a/main.vqr'\n")
        self.assertIn(b"package::main", self.process(VAQC, "build", self.root, good=False).stderr)

    def test_v020_catch_binding_tail_and_function_return(self):
        self.hosted("""
            error Failure { Missing, Broken }
            func read(fail: bool) !i32 {
                if fail { return Failure.Missing; }
                5
            }
            func fallback(fail: bool) i32 {
                var ran = false;
                value := read(fail)! catch (reason) {
                    ran = true;
                    if reason == Failure.Missing { 40 } else { 90 }
                };
                if ran { value + 2 } else { value + 1 }
            }
            func early(fail: bool) i32 {
                value := read(fail)! catch (reason) {
                    if reason == Failure.Missing { return 41; }
                    13
                };
                value + 1
            }
            func shadow() i32 {
                reason := 7;
                value := read(true)! catch (reason) {
                    if reason == Failure.Missing { 9 } else { 0 }
                };
                reason + value
            }
            func forward() !i32 {
                var value = read(true)! catch (reason) { return reason; };
                value + 100
            }
            func main() !void {
                for result in [_]i32{fallback(false), fallback(true), early(false), early(true), shadow()} {
                    io.println(result)!;
                }
                io.println(forward()! catch (reason) {
                    if reason == Failure.Missing { 11 } else { 0 }
                })!;
            }
        """, "6\n42\n6\n41\n16\n11\n")

        source = self.source("catch-leak.vqr", """
            error Failure { Missing }
            func read() !i32 { Failure.Missing }
            func main() i32 {
                value := read()! catch (onlyInHandler) { 0 };
                if onlyInHandler == Failure.Missing { 1 } else { value }
            }
        """)
        result = self.process(VAQC, "check", source, good=False)
        self.assertIn(b"unknown value 'onlyInHandler'", result.stderr)

    def test_v020_if_branches_are_blocks(self):
        for body, diagnostic in (
            ("if (true) 7 else 0", "if branch must be a block"),
            ("if (true) { 7 } else 0", "else branch must be a block"),
            ("if (true) 7 else { 0 }", "if branch must be a block"),
        ):
            with self.subTest(body=body):
                entry = self.source("removed-if.vqr", f"func main() i32 {{ {body} }}")
                result = self.process(VAQC, "check", "--syntax-only", entry, good=False)
                self.assertIn(diagnostic.encode(), result.stderr)

        self.source("helper/values.vqr", "package helper; pub func value() i32 { 4 }")
        for package_suffix, import_suffix in (("", ";"), (";", ""), ("", "")):
            with self.subTest(package_suffix=package_suffix, import_suffix=import_suffix):
                entry = self.source("main.vqr", f"""
                    package app{package_suffix}
                    import (helper){import_suffix}
                    func choose(n: i32) i32 {{
                        if (n < 0) {{
                            magnitude := 0 - n;
                            magnitude + 1
                        }} else if (n == 0) {{
                            2
                        }} else {{
                            helper.value()
                        }}
                    }}
                    func main() i32 {{ choose(-3) + choose(0) + choose(7) }}
                """)
                self.assertEqual(self.process(VAQC, "run", entry, good=False).returncode, 10)

    def test_v020_reference_iteration_tracks_array_and_iteration_scope(self):
        self.hosted("""
            func main() !void {
                values := [_]i32{1, 2, 3};
                increments := [_]i32{10, 20};
                outer: for ref# value in values {
                    for ref increment in increments {
                        if increment == 10 { value++; continue; }
                        if value == 3 { continue outer; }
                        value += increment;
                    }
                }
                sum := 0;
                for ref left in values {
                    for ref right in values { sum += left + right; }
                }
                io.println(sum)!;
                values[0] = 1;
                io.println(values[0])!;

                var owners = [_]^i32{new i32(6)!};
                for ref# box in owners { *box += 1; }
                io.println(*owners[0])!;
            }
        """, "294\n1\n7\n")

        cases = (
            ("for ref item in [_]i32{1} {}", "existing fixed array"),
            ("for ref item in (0..2) {}", "existing fixed array"),
            ("var views = [_][]i32{values[:]}; for ref item in views {}", "fixed array without borrowed elements"),
            ("var iter = RawItems(); for ref item in iter {}", "fixed array without borrowed elements"),
            ("const fixed = [_]i32{1}; for ref# item in fixed {}", "read-only array"),
            ("for ref item in values { item++; }", "writable"),
            ("for ref item in values { values[0]++; }", "conflicts with active borrow"),
            ("for ref# item in values { values[0]++; }", "conflicts with active borrow"),
            ("for ref# item in values { for ref other in values {} }", "conflicts with active borrow"),
            ("var saved: ?*i32 = null; for ref item in values { saved = some(raw item); }",
             "found '*const i32'"),
            ("for ref item in values { var callback = [ref item](argument: in i32) *i32 => raw item; }",
             "found '*const i32'"),
        )
        for code, diagnostic in cases:
            with self.subTest(code=code):
                source = self.source("ref-iteration-bad.vqr", f"""
                    class RawItems {{
                        pub init() {{}}
                        pub method next() ?*i32 {{ null }}
                    }}
                    func f() void {{ values := [_]i32{{1, 2}}; {code} }}
                """)
                audit = ("--audit-borrows",) if "active borrow" in diagnostic else ()
                result = self.process(VAQC, "check", *audit, source, good=False)
                self.assertIn(diagnostic.encode(), result.stderr, result.stderr.decode())

    def test_v020_reference_iteration_reborrows_owned_array_alias(self):
        self.hosted("""
            func main() !void {
                var owner = [3]i32{1, 2, 3};
                {
                    ref# outer = owner;
                    ref# inner = outer;
                    for ref# item in inner {
                        var start = item;
                        defer { item++; }
                        if start == 1 { continue; }
                        if start == 2 { break; }
                    }
                }
                io.println(owner[0] + owner[1] + owner[2])!;
                {
                    ref alias = owner;
                    var total = 0;
                    for ref item in alias { total += item; }
                    io.println(total)!;
                }
                owner[2] = 5;
                io.println(owner[2])!;
            }
        """, "8\n8\n5\n")

        cases = {
            "readonly": ("func check() void { var values = [2]i32{1, 2}; "
                         "ref alias = values; for ref# item in alias {} }", "read-only array"),
            "alias_access": ("func check() void { var values = [2]i32{1, 2}; "
                             "ref# alias = values; for ref# item in alias { alias[0]++; } }",
                             "conflicts with active borrow"),
            "owner_access": ("func check() void { var values = [2]i32{1, 2}; "
                             "ref# alias = values; for ref# item in alias { var n = values[0]; } }",
                             "conflicts with active borrow"),
            "callback_escape": ("func check() void { var values = [2]i32{1, 2}; "
                                "ref alias = values; for ref item in alias { "
                                "var callback = [ref item](input: in i32) *i32 => raw item; } }",
                                "found '*const i32'"),
        }
        for name, (body, diagnostic) in cases.items():
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", body)
                audit = ("--audit-borrows",) if "active borrow" in diagnostic else ()
                self.assertIn(diagnostic.encode(), self.process(VAQC, "check", *audit, source, good=False).stderr)

    def test_v020_reference_iteration_borrows_fixed_array_parameters(self):
        self.hosted("""
            func sum(values: in [3]i32) i32 {
                var total = 0;
                for ref item in values { total += item; }
                total
            }
            func increment(values: mut [3]i32) void {
                ref# alias = values;
                for ref# item in alias { item++; }
            }
            func main() !void {
                var values = [3]i32{10, 20, 30};
                io.println(sum(values))!;
                increment(mut values);
                var bump: func(mut [3]i32) void = (items: mut [3]i32) void => {
                    for ref# item in items { item += 2; }
                };
                bump(mut values);
                io.println(sum(values))!;
            }
        """, "60\n69\n")

        cases = {
            "read_only": ("values: in [2]i32", "for ref# item in values {}", "read-only array"),
            "overlap": ("values: mut [2]i32", "for ref# item in values { values[0]++; }",
                        "conflicts with active borrow"),
            "escape": ("otherwise: *const i32",
                       "var values = [2]i32{1, 2}; for ref item in values { return raw item; } otherwise",
                       "local storage"),
        }
        for name, (parameter, body, diagnostic) in cases.items():
            with self.subTest(name=name):
                result = "*const i32" if name == "escape" else "void"
                source = self.source(name + ".vqr", f"func check({parameter}) {result} {{ {body} }}")
                audit = ("--audit-borrows",) if "active borrow" in diagnostic else ()
                self.assertIn(diagnostic.encode(), self.process(VAQC, "check", *audit, source, good=False).stderr)

    def test_v020_iteration_requires_explicit_reference_binding(self):
        for header in ("for &item in items", "for index, &item in enumerate(items)",
                       "for &first, second in items"):
            with self.subTest(header=header):
                source = self.source("legacy-iteration.vqr",
                    "func f() void { var items = [2]i32{1, 2}; " + header + " {} }")
                stderr = self.process(VAQC, "check", source, good=False).stderr
                self.assertIn(b"error[E110]: legacy '&' iteration binding", stderr)
        self.hosted("""
            func main() !void {
                var items = [2]i32{5, 7};
                for ref# item in items { item += 1; }
                for index, value in enumerate(items) {
                    io.println(value & i32(index + 6)!)!;
                }
            }
        """, "6\n0\n")

    def test_v020_loop_headers_require_canonical_spelling(self):
        for header, diagnostic in (
            ("for (j in 0..3)", "expected ','"),
            ("for (i = 0; i < 3; i++)", "expected ','"),
            ("while (i < 3)", "expected ';' after expression"),
            ("while i < 3", "expected ';' after expression"),
            ("for i++", "expected ';' after for initializer"),
        ):
            with self.subTest(header=header):
                source = self.source("removed-loop.vqr", f"func main() void {{ i := 0; {header} {{ break; }} }}")
                result = self.process(VAQC, "check", "--syntax-only", source, good=False)
                self.assertIn(diagnostic.encode(), result.stderr)

        self.hosted("""
            func main() !void {
                total := 0;
                for (total < 2) { total++; }
                total -= 2;
                for i in (0..3) { total += i; }
                for i := (1 + 1); i > 0; i-- { total += i; }
                outer: for (total + 1) < 10 {
                    for {
                        total++;
                        if total == 8 { continue outer; }
                        if total == 9 { break outer; }
                        break;
                    }
                }
                if let some(number) = some(total) { io.println(number)!; }
            }
        """, "9\n")

    def test_v020_pinned_local_construction_and_structural_value_parameters(self):
        self.hosted("""
            class Anchor {
                #copy: disabled
                #move: disabled
                var number: i32;
                var address: ?*const i32;
                pub init(n: i32): number(n), address(null) { address = some(raw number); }
                pub method correct() bool { address.unwrap() == raw number }
                deinit() {
                    var expected: *const i32 = raw number;
                    if address.unwrap() != expected { panic("Anchor relocated"); }
                    io.println(number)! catch {};
                }
            }
            class Snapshot {
                #copy: enable
                #move: disabled
                pub var number: i32;
                pub init(n: i32): number(n) {}
            }
            func makeAnchor() Anchor { Anchor(7) }
            func copyValue(snapshot: Snapshot) i32 { snapshot.number++; snapshot.number }
            func forward<T: Copyable>(item: T, f: func(T) i32) i32 { f(item) }
            func main() !void {
                var anchor = makeAnchor();
                const also: Anchor = Anchor(9);
                io.println(anchor.correct() && also.correct())!;
                var value = Snapshot(20);
                var callback: func(Snapshot) i32 = copyValue;
                io.println(copyValue(value))!;
                io.println(callback(value))!;
                io.println(forward(value, callback))!;
                io.println(value.number)!;
            }
        """, "true\n21\n21\n21\n20\n9\n7\n", "-O2")
        for code, diagnostic in (
            ("func f(value: Snapshot) void { var other = unsafe { move value }; }",
             b"error[E230]: source cannot be moved"),
            ("func f(value: Snapshot) *const i32 { raw value.number }",
             b"address of local storage cannot escape"),
            ("func f() void { var value: ?Snapshot = Snapshot(1); }",
             b"needs a final local binding"),
        ):
            source = self.source("pinned.vqr", """
                class Snapshot {
                    #copy: enable
                    #move: disabled
                    pub var number: i32;
                    pub init(n: i32): number(n) {}
                }
            """ + code)
            error = self.process(VAQC, "check", source, good=False).stderr
            self.assertIn(diagnostic, error)

    def test_v020_empty_class_construction_forms(self):
        self.hosted("""
            class Marker {}
            class Config { pub var id: i32 = 7; }
            class Explicit {
                var id: i32;
                pub init(a, b: i32) : id(a * 10 + b) {}
                pub method value() i32 { id }
            }
            func next(counter: mut i32) i32 { counter++; counter }
            func construct(marker: in Marker) i32 {
                counter := 0;
                var value = Explicit(next(mut counter), next(mut counter));
                value.value()
            }
            func main() !void {
                var empty = Marker();
                io.println(construct(empty))!;
                var emptyArray = [0]Marker{};
                var tuple = (emptyArray.len(), 42);
                io.println(tuple.1)!;
                var brace = Marker{};
                var configured: Config = {};
                io.println(configured.id)!;
            }
        """, "12\n42\n7\n")

        for declaration, call, diagnostic in (
            ("class Empty {}", "Empty(1)", "class has no matching constructor"),
            ("class Hidden { init() {} }", "Hidden()", "no accessible overload"),
            ("class Fielded { pub var id: i32 = 7; }", "Fielded()", "class has no matching constructor"),
        ):
            with self.subTest(call=call):
                source = self.source("construct.vqr", f"{declaration} func f() void {{ var item = {call}; }}")
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(diagnostic.encode(), result.stderr, result.stderr.decode())

    def test_v020_local_reference_bindings_are_explicit(self):
        for binding in (
            "var &loan = raw number;",
            "var &loan: i32 = raw number;",
            "&loan := raw number;",
            "key, &loan := (7, raw number);",
            "&loan, key := (raw number, 7);",
        ):
            with self.subTest(binding=binding):
                source = self.source("legacy-binding.vqr", f"func f() void {{ number := 4; {binding} }}")
                result = self.process(VAQC, "check", "--syntax-only", source, good=False)
                self.assertIn(b"legacy reference binding", result.stderr)

        for body, diagnostic in (
            ("ref# loan = *new i32(4)!; loan", "borrow from a temporary cannot escape"),
            ("owner := new i32(4)!; ref loan = *owner; next := move(owner); loan",
             "access conflicts with active borrow"),
        ):
            source = self.source("bad-borrow.vqr", f"func f() !i32 {{ {body} }}")
            audit = ("--audit-borrows",) if "active borrow" in diagnostic else ()
            result = self.process(VAQC, "check", *audit, source, good=False)
            self.assertIn(diagnostic.encode(), result.stderr)

        self.hosted("""
            func main() !void {
                key, owner := (7, new i32(34)!);
                {
                    ref# value = *owner;
                    value++;
                }
                ref value = *owner;
                io.println(key + value)!;
            }
        """, "42\n")

    def test_v020_fixed_reference_bindings_and_legacy_ampersand_types(self):
        for spelling in ("&i32", "&const i32", "&mut i32", "?&i32", "&&i32"):
            with self.subTest(spelling=spelling):
                source = self.source("legacy-type.vqr", f"type Legacy = {spelling};")
                result = self.process(VAQC, "check", "--syntax-only", source, good=False)
                self.assertIn(b"legacy reference type; use a fixed 'ref name = place' binding or a pointer type", result.stderr)

        source = self.source("ref-types.vqr", """
            func read(value: in i32) i32 { value }
            func bump(value: mut i32) void { value++; }
            func main() i32 {
                number := 4;
                {
                    ref# cursor = number;
                    bump(mut cursor);
                }
                ref loan = number;
                read(loan) + (7 & 3)
            }
        """)
        self.assertEqual(self.process(VAQC, "run", source, good=False).returncode, 8)

    def test_v020_removed_access_and_borrow_syntax(self):
        for code, diagnostic in (
            ("class C { public: func next() i32 { 1 } }", b"use 'pub'"),
            ("class C { private: var n: i32; }", b"private by default"),
            ("#return_borrow: x\nfunc f(x: in i32) *const i32 { raw x }", b"#return_borrow has been removed"),
            ("type F = func(in i32) borrow(1) *const i32;", b"borrow(...) has been removed"),
            ("func f(x: in i32) *const i32 from x { raw x }", b"'from' return source clauses have been removed"),
            ("type F = func(x: in i32) *const i32 from x;", b"'from' return source clauses have been removed"),
            ("func f(x: in &const i32) void {}", b"write the data type"),
            ("func f<T: Copyable & Movable>(x: T) void {}", b"use '+'"),
        ):
            with self.subTest(code=code):
                source = self.source("removed.vqr", code)
                self.assertIn(diagnostic, self.process(VAQC, "check", "--syntax-only", source, good=False).stderr)

    def test_v020_logical_imports_and_same_package_recursion(self):
        entry = self.source("src/root.vqr",
                            "package src; import (src/lib/helpers as h, src/lib/helpers as j) "
                            "func main() i32 { h.answer() + j.answer() }")
        dep = self.source("src/lib/helpers/helper-tools.vqr",
                          "package helpers; pub func answer() i32 { secret() } func secret() i32 { 3 }")
        self.process(VAQC, "build", self.root, "-o", "app")
        self.assertEqual(self.process("./app", good=False).returncode, 6)
        entry.write_text("package src; import (src/lib/helpers as h) func main() i32 { h.secret() }")
        self.assertIn(b"private", self.process(VAQC, "check", entry, good=False).stderr)
        entry.write_text('import ("lib/helpers/helper-tools.vqr" as h) func main() i32 { h.answer() }')
        for flags in (("check",), ("check", "--syntax-only"), ("fmt", "--check")):
            result = self.process(VAQC, *flags, entry, good=False)
            self.assertIn(b"use a logical package import", result.stderr)
        entry.write_text("package src; import (src/lib/helpers as h) func main() i32 { h.secret() }")
        dep.write_text("package helpers; import (src) pub func secret() i32 { 3 }")
        self.assertIn(b"cyclic", self.process(VAQC, "check", entry, good=False).stderr)
        entry.write_text("package src; func main() i32 { even(4) }")
        self.source("src/e.vqr", "package src; func even(n: i32) i32 { if n == 0 { 1 } else { odd(n-1) } }")
        self.source("src/o.vqr", "package src; func odd(n: i32) i32 { if n == 0 { 0 } else { even(n-1) } }")
        self.assertEqual(self.process(VAQC, "run", entry, good=False).returncode, 1)

    def test_module_identity_and_unused_code(self):
        self.source("a/utils/one.vqr", "package utils pub func value() i32 { 1 }")
        self.source("b/utils/two.vqr", "package utils pub func value() i32 { 2 }")
        self.source("invalid_entry.vqr", "func main() bool { true }")
        self.source("app.vqr", '''
            import (a/utils as a, b/utils as b)
            extern "C" func missing() void;
            pub func unused() void { unsafe { missing(); } }
            func main() i32 { a.value() + b.value() }
        ''')
        self.process(VAQC, self.root, "-o", "app")
        self.assertEqual(self.process("./app", good=False).returncode, 3)

    def test_unavailable_hosted_packages_have_target_diagnostics(self):
        packages = {"task": "var group = task.TaskGroup();",
                    "channel": "var ends = channel.bounded<i32>(1)! catch { return; };", "net": ""}
        for package, operation in packages.items():
            with self.subTest(package=package):
                source = self.source("target.vqr", f"import ({package}) func f() void {{ {operation} }}")
                result = self.process(VAQC, "check", source, "--target", "thumbv7m-none-eabi",
                                      "--profile", "freestanding", good=False)
                self.assertIn(b"E290", result.stderr)
                self.assertIn(package.encode(), result.stderr)

    def test_revision_diagnostics(self):
        c_entry = self.source("native.vqr", 'export "C" func main() i32 { 0 }')
        self.process(VAQC, c_entry, "--emit=obj", "-o", "native.o")
        self.assertIn(b" T main", self.process("llvm-nm", "native.o").stdout)
        self.assertIn(b"C symbol main", self.process(VAQC, c_entry, good=False).stderr)
        for code, diagnostic in (
            ("func main() void {} func main(x: i32) void {}", "file-private"),
            ("pub func main() void {}", "file-private"),
            ("func main(a: i32) void {}", "no parameters"),
            ("func main() bool { true }", "main must return"),
            ("func f() (i32,i32) { return 1, 2; }", "tuple"),
            ("func f(x: i32) void { x move= x; }", "expected"),
            ("func f() i32 { if (true) 7 }", "if branch must be a block"),
            ("func f() never {}", "never"),
            ("func f() void { var n = 0; ref x = n; ref x = n; }", "duplicate local"),
            ("func f() void { var n = 0; ref x = n; x = 2; }", "writable"),
            ("func f() void { var n = 0; ref# x = n; y := move(x); }", "cannot be moved"),
            ("func f(&x: *i32) void {} func f(p: *i32) void {}", "identifier"),
            ("func f(p: *const ?i32) void { switch *p { some(ref x) => { x++; }, null => {} } }", "writable"),
            ("func f(v: ?i32) void { switch v { some(ref x) => { a := move(v); }, null => {} } }", "active borrow"),
            ("enum E { A(i32), B(i32) } func f(v: E) i32 { switch v { E.A(x), E.B(ref x) => x } }", "alternative"),
        ):
            with self.subTest(source=code):
                f = self.source("test.vqr", code)
                audit = ("--audit-borrows",) if "active borrow" in diagnostic else ()
                self.assertIn(diagnostic.encode(), self.process(VAQC, "check", *audit, f, good=False).stderr)

    def test_borrowing_and_control_flow(self):
        self.hosted("""
            enum Event { Link(*i32), Num(i32) }
            func inc(x: mut i32) void { x++; }
            func pair(x: i32, p: *i32) (i32, *i32) { return (x, p); }
            class C { pub var n: i32; pub method value() !i32 { n } }
            func abort() never { panic("stop") }
            func liveValue(okay: bool) i32 { if okay { 7 } else { abort() } }
            func main() !void {
                a := 1; b := 8; p := raw a;
                {
                    ref# x = a;
                    f := (target: mut i32) void => { target++; };
                    p = raw b; f(mut x); inc(mut x);
                }
                { ref# slot = p; slot = raw a; }
                n, address := pair(4, p);
                unsafe { *address += n; }
                event := Event.Link(raw a);
                switch event {
                    Event.Link(pointer) => { unsafe { (*pointer)++; } },
                    Event.Num(ref# v) => { v++; },
                }
                for pointer in [_]*i32{raw a, raw b} { unsafe { (*pointer)++; } }
                { ref readOnly = a; io.println(readOnly)!; }
                io.println(b)!;
                c := C{n: 9}; maybe := some(c);
                var nested = (some(maybe?.value()))? orelse { return; };
                io.println(nested!)!;
                i := 0;
                for i < 3 { i++; }
                io.println(if i == 3 { liveValue(true) } else { 0 })!;
            }
        """, "9\n9\n9\n7\n")

    def test_optional_propagation(self):
        program = """
            import (opt, coll, core)
            error Lookup { Missing, Broken }
            class Item { pub var id: i32; }
            class Probe {
                #copy: disabled
                pub var id: i32;
                pub init(value: i32) : id(value) {}
                deinit() { io.println(id)! catch {}; }
            }
            func lookup(mode: i32) core.ResultOptional<i32> {
                if mode < 0 { return Lookup.Broken; }
                if mode == 0 { return null; }
                mode
            }
            func increment(mode: i32) core.ResultOptional<i32> { lookup(mode)!? + 1 }
            func nested(value: core.NestedOptional<i32>) core.NestedOptional<i32> { some(value?) }
            func peel(value: core.NestedOptional<i32>) ?i32 { (value?)? }
            func outside(value: core.OptionalResult<i32>) core.OptionalResult<i32> { some(value?) }
            func field(value: ?Item) ?i32 { (value?).id }
            func readOwned(value: move ?^Probe) ?i32 {
                var outer = Probe(90);
                var inner = (move value)?;
                (*inner).id
            }
            func record(counter: *i32) ?i32 { (*counter)++; null }
            func once(counter: *i32) ?i32 { record(counter)? }
            func borrowed(value: in ?*const i32) core.ResultOptional<*const i32> { value? }
            comptime func atCompileTime(value: ?i32) ?i32 { value? + 1 }
            comptime const answer = atCompileTime(some(40));
            func main() !void {
                io.println(increment(4)!? orelse 0)!;
                io.println(increment(0)!? orelse 0)!;
                var failed = increment(-1)! catch (reason) {
                    io.println(reason == Lookup.Broken)!;
                    null
                };
                io.println(failed? orelse 0)!;
                var value: ??i32 = some(null);
                io.println(nested(value) != null)!;
                io.println(peel(value) == null)!;
                var outer: ?!i32 = null;
                io.println(outside(outer) == null)!;
                outer = some(ok(42));
                io.println(outside(outer).unwrap()!)!;
                var item: ?Item = some(Item{id: 8});
                io.println(field(item)? orelse 0)!;
                io.println(item?.id orelse 0)!;
                var callback: func(?i32) ?i32 = (x: ?i32) => x? + 1;
                io.println((callback(some(7)))? orelse 0)!;
                io.println(callback(null)? orelse 0)!;
                var counter = 0;
                io.println(once(raw counter)? orelse counter)!;
                io.println((readOwned(some(new Probe(7)!)))? orelse 0)!;
                io.println(readOwned(null)? orelse 0)!;
                var present: ?i32 = some(21);
                {
                    var unused = [ref# counter]() ErrorId => { counter++; Lookup.Missing };
                    io.println(opt.okOrElseMut(present, mut unused)!)!;
                }
                var missing: ?i32 = null;
                {
                    var failure = [ref# counter]() ErrorId => { counter++; Lookup.Missing };
                    opt.okOrElseMut(missing, mut failure)! catch (reason) {
                        if reason != Lookup.Missing { return reason; }
                        0
                    };
                }
                io.println(counter)!;
                var map = coll.i32Map<i32>();
                map.insert#(5, 30)!;
                {
                    var r = map.getPtr(5)? orelse { return Lookup.Missing; };
                    io.println(*r)!;
                }
                var absent = map.getPtr(6);
                switch absent { null => {}, some(_) => panic("unexpected pointer") }
                var pointer: ?*i32 = some(raw counter);
                var unwrapped = (x: ?*i32) ?*i32 => x?;
                io.println(*unwrapped(pointer).unwrap())!;
                io.println(answer.unwrap())!;
            }
        """
        output = "5\n0\ntrue\n0\ntrue\ntrue\ntrue\n42\n8\n8\n8\n0\n1\n7\n90\n7\n90\n0\n21\n2\n30\n2\n41\n"
        for level in ("-O0", "-O2"):
            with self.subTest(level=level):
                self.hosted(program, output, level)
        for code, message in [
            ("func f() ?i32 { 2? }", "requires an Optional operand"),
            ("func f(v: ?i32) i32 { v? }", "requires an Optional return channel"),
            ("func f(v: ?i32) !i32 { v? }", "LookupError.NotFound"),
            ("type Maybe = ?i32; type StackedError = !!Maybe; func f(v: ?i32) StackedError { v? }", "requires '?U' or '!?U'"),
            ("func f(v: move ?^i32) ?^i32 { v? }", "(move value)?"),
            ("comptime const n = some(2)?;", "error[E220]"),
            ("func read(x: in i32) ?*const i32 { some(raw x) } "
             "func leak() ?i32 { var view = read(5)?; *view }", "temporary"),
            ("import (opt) func f(v: ?i32, wrong: func() i32) !i32 { opt.okOrElse(v, wrong) }",
             "no accessible overload matches the argument types and receiver"),
        ]:
            with self.subTest(code=code):
                source = self.source("invalid.vqr", code)
                self.assertIn(message, self.process(VAQC, "check", source, good=False).stderr.decode())

    def test_v020_ok_or_else_mut_lends_reason_without_eager_call(self):
        self.hosted("""
            import (opt, result)
            error Lookup { Missing }
            func ordinaryReason() ErrorId { Lookup.Missing }
            func main() !void {
                var present: ?i32 = some(21);
                var missing: ?i32 = null;
                var pointerCase = opt.okOrElse(missing, ordinaryReason);
                io.println(result.errorOf(pointerCase).unwrap() == Lookup.Missing)!;
                calls := 0;
                {
                    reason := [ref# calls]() ErrorId => { calls++; Lookup.Missing };
                    var success: !i32 = opt.okOrElseMut(present, mut reason);
                    io.println(success!)!;
                    var failure: !i32 = opt.okOrElseMut(missing, mut reason);
                    io.println(result.errorOf(failure).unwrap() == Lookup.Missing)!;
                    io.println(opt.okOrElseMut(present, mut reason)!)!;
                }
                io.println(present.unwrap())!;
                io.println(calls)!;
            }
        """, "true\n21\ntrue\n21\n21\n1\n")

    def test_unwrap_trap_diagnostics(self):
        source = self.source("unwrap.vqr", "func main() i32 { var absent: ?i32 = null; absent.unwrap() }\n")
        for flags in [("-O2",), ("-g",)]:
            self.process(VAQC, *flags, source, "-o", "trap")
            result = self.process("./trap", good=False)
            self.assertLess(result.returncode, 0)
            self.assertEqual(result.stderr.splitlines().count(b"VAQRIN_TRAP:InvalidUnwrap"), 1)
            if "-g" in flags:
                self.assertIn(b"unwrap.vqr:1: unwrap() called on null in main", result.stderr)
            else:
                self.assertEqual(result.stderr, b"VAQRIN_TRAP:InvalidUnwrap\n")
        target = self.source("freestanding.vqr", """
            func unwrap(value: ?i32) i32 { value.unwrap() }
            func forward(value: ?i32) ?i32 { value? + 1 }
        """)
        self.process(VAQC, "build", "--emit=llvm-ir", "--target", "thumbv7m-none-eabi", "--cpu", "cortex-m3",
                     "--profile", "freestanding", "-g", target, "-o", "bare.ll")
        ir = (self.root / "bare.ll").read_text()
        self.assertIn("@llvm.trap", ir)
        for symbol in ("@fprintf", "@fflush", "@stderr"):
            self.assertNotIn(symbol, ir)

    def test_joined_raw_addresses_fail_only_when_every_known_target_has_ended(self):
        self.hosted("""
            func oneLive(flag: bool) i32 {
                var a = 7; var b = 11;
                var p = if flag { raw a } else { raw b };
                drop b;
                *p
            }
            func externalTarget(flag: bool, outside: *i32) i32 {
                var a = 7; var b = 11;
                var p = if flag { outside } else { if flag { raw a } else { raw b } };
                drop a; drop b;
                *p
            }
            func branchReplacement(flag: bool) i32 {
                var a = (7, 1); var b = (11, 2);
                var p = if flag { raw a.0 } else { raw b.0 };
                if flag { b = (4, 5); } else { a = (6, 8); }
                return *p;
            }
            func copyAddress(flag: bool) bool {
                var a = 7; var b = 11;
                var p = if flag { raw a } else { raw b };
                drop a; drop b;
                var copy = p;
                copy == p
            }
            func main() !void {
                var live = 19;
                io.println(oneLive(true))!;
                io.println(externalTarget(true, raw live))!;
                io.println(copyAddress(true))!;
                io.println(branchReplacement(true))!;
                io.println(branchReplacement(false))!;
            }
        """, "7\n19\ntrue\n7\n11\n")
        for setup, choose, invalidate, use in (
            ("var a = 1; var b = 2;",
             "if flag { raw a } else { raw b }", "drop a; drop b;", "*p"),
            ("var a = 1; var b = 2;",
             "switch flag { true => raw a, false => raw b }", "drop a; drop b;",
             "{ ref target = *p; target }"),
            ("var a = 1; var b = 2;",
             "if flag { raw a } else { raw b }", "drop a; drop b;",
             "{ var pair = (p, 0); *pair.0 }"),
            ("var a = (1, 2); var b = (3, 4);",
             "if flag { raw a.0 } else { raw b.0 }", "a = (5, 6); b = (7, 8);", "*p"),
            ("var a = 1; var b = 2;",
             "(if flag { some(raw a) } else { some(raw b) }).unwrap()",
             "drop a; drop b;", "*p"),
        ):
            with self.subTest(choose=choose, use=use):
                source = self.source("merged-address.vqr",
                    f"func bad(flag: bool) i32 {{ {setup} var p = {choose}; {invalidate} {use} }}")
                error = self.process(VAQC, "check", source, good=False).stderr
                self.assertIn(b"all possible address targets have ended", error)

    def test_readonly_address_joins_keep_permissions_and_known_lifetimes(self):
        self.hosted("""
            func choose(a: in i32, b: in i32, first: bool) !void {
                var left = raw a;
                var right = raw b;
                var selected = if first { left } else { right };
                var switched = switch first { true => right, false => selected };
                io.println(*selected)!;
                io.println(*switched)!;
            }
            func main() !void {
                choose(7, 42, true)!;
                choose(7, 42, false)!;
            }
        """, "7\n42\n42\n42\n")
        for join in ("if flag { raw a } else { raw b }",
                     "switch flag { true => raw a, false => raw b }"):
            code = ("func bad(flag: bool) *const i32 { const a = 1; const b = 2; " + join + " }")
            error = self.process(VAQC, "check", self.source("join.vqr", code), good=False).stderr
            self.assertIn(b"address of local storage cannot escape", error)

    def test_nonowning_pointer_fields_keep_provenance_through_wrappers(self):
        self.hosted("""
            class View<T> {
                pub var first: *const T;
                pub var second: *const T;
                pub var tag: i32;
            }
            func pair(value: in i32) View<i32> {
                View<i32>{first: raw value, second: raw value, tag: 1}
            }
            func first(value: in View<i32>) *const i32 { value.first }
            func main() !void {
                var number = 11;
                var alternate = 30;
                {
                    var both = View<i32>{first: raw number, second: raw alternate, tag: 99};
                    io.println(*both.first + *both.second + both.tag)!;
                    var included: ?View<i32> = some(both);
                    var first = included?.first orelse { return; };
                    io.println(*first)!;
                    both.first = raw alternate;
                    io.println(*both.first)!;
                }
                number++;
                ref borrow = number;
                var held = pair(borrow);
                io.println(*first(held))!;
            }
        """, "140\n11\n30\n12\n")
        view = """
            class Owner {
                #copy: disabled
                pub var number: i32;
                deinit() {}
            }
            class View {
                pub var owner: *const Owner;
                pub var tag: i32;
            }
            func consume(value: move Owner) i32 { value.number }
        """
        cases = {
            "move_owner": ("""func bad() i32 {
                var x = Owner{number: 1};
                var saved = View{owner: raw x, tag: 3};
                var next = move x;
                saved.owner.number
            }""", b"borrowed owner is no longer initialized"),
            "initializer_reorders_owner": ("""func bad() i32 {
                var x = Owner{number: 1};
                var view = View{owner: raw x, tag: consume(move x)};
                view.owner.number
            }""", b"borrowed owner is no longer initialized"),
            "escape": ("""func bad(source: in Owner) View {
                var x = Owner{number: 1};
                View{owner: raw x, tag: 3}
            }""", b"address of local storage cannot escape"),
            "readonly_target": ("""func bad(v: in View) void { v.owner.number++; }""",
                               b"writable"),
        }
        for name, (body, diagnostic) in cases.items():
            with self.subTest(name=name):
                source = self.source(f"{name}/main.vqr", view + body)
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(diagnostic, result.stderr, result.stderr.decode())

    def test_scoped_mut_callable_reborrows_the_environment_without_consuming_it(self):
        self.hosted("""
            class Asset {
                #copy: disabled
                pub var id: i32;
                deinit() { io.println(id)! catch {}; }
            }
            func apply<F: func#(i32) i32>(callback: mut F, n: i32) i32 { callback#(n) }
            func forward<F: func#(i32) i32>(callback: mut F, n: i32) i32 {
                var direct = apply(mut callback, n);
                var indirect: func(mut F, i32) i32 = (f: mut F, m: i32) i32 => apply(mut f, m);
                var viaPointer = indirect(mut callback, n);
                var extra = 0;
                var lambda = [extra](f: mut F, m: i32) i32 => f#(m) + extra;
                direct + viaPointer + lambda(mut callback, n)
            }
            func main() !void {
                var value = 1;
                var readOnly = 10;
                {
                    ref# written = value;
                    ref observed = readOnly;
                    var held = Asset{id: 71};
                    var initial = [ref# written, ref observed, move held](n: i32) i32 => {
                        if held.id != 71 { panic("borrowed the wrong environment"); }
                        written += n;
                        written + observed
                    };
                    var callback = move(initial);
                    io.println(forward(mut callback, readOnly - 8))!;
                    io.println(callback#(1))!;
                }
                io.println(value)!;
                io.println(readOnly)!;
            }
        """, "45\n18\n71\n8\n10\n", "-O2")

    def test_scoped_mut_callable_prohibits_storage_aliasing_and_escape(self):
        callSetup = """
            func use<F: func#() void>(callback: mut F) void { callback#(); }
            func read<F>(callback: mut F, n: i32) void {}
            func two<F>(first: mut F, second: mut F) void {}
        """
        scopes = {
            "duplicate": ("", "two(mut callback, mut callback);", "active borrow"),
            "later_call": ("", "read(mut callback, { callback#(); 0 });", "active borrow"),
            "unbound_environment": ("", "use(mut { callback });", "name its whole local environment"),
            "deferred_argument": ("", "defer use(mut callback);", "cannot be saved for a deferred call"),
            "deferred_block_argument": (
                "", "defer { use(mut callback); }", "cannot be borrowed through a deferred block"),
            "deferred_indirect_argument": (
                """
                func outer<F: func#() void>(f: mut F) void {
                    var apply: func(mut F) void = (callback: mut F) void => { callback#(); };
                    defer apply(mut f); // TARGET
                }
                """, "outer(mut callback);", "cannot be saved for a deferred call"),
            "deferred_direct": (
                "func outer<F: func#() void>(f: mut F) void { defer f#(); }",
                "outer(mut callback);", "cannot be invoked through defer"),
            "deferred_block": (
                "func outer<F: func#() void>(f: mut F) void { defer { f#(); } }",
                "outer(mut callback);", "only be invoked or reborrowed"),
            "move": (
                """
                func outer<F: func#() void>(f: mut F) void {
                    var moved = move f; // TARGET
                }
                """, "outer(mut callback);", "move requires a complete writable owning binding"),
            "raw": (
                "func outer<F>(f: mut F) void { var ptr = unsafe { raw f }; }",
                "outer(mut callback);", "only be invoked or reborrowed"),
            "capture": (
                """
                func outer<F: func#() void>(f: mut F) void {
                    var escape = [ref# f]() void => { f#(); }; // TARGET
                }
                """, "outer(mut callback);", "a scoped callable parameter cannot be captured"),
            "return": (
                "func outer<F>(f: mut F) F { f }",
                "outer(mut callback);", "declared Copyable proof"),
            "reference_value": (
                "func outer<F>(f: mut F) void { var alias: ref# F = ref# f; }",
                "outer(mut callback);", "error[E110]: writable reference types have been removed"),
        }
        for name, (support, statement, expected) in scopes.items():
            with self.subTest(case=name):
                code = callSetup + support + """
                    func main() void {
                        var state = 0;
                        var callback = [ref# state]() void => { state++; };
                """ + statement + "\n}"
                source = self.source(name + "/main.vqr", code)
                audit = ("--audit-borrows",) if "active borrow" in expected else ()
                if name in ("deferred_indirect_argument", "capture", "move"):
                    lines = code.splitlines()
                    target, = [i for i, line in enumerate(lines) if "// TARGET" in line]
                    control_statement = "apply(mut f);" if name == "deferred_indirect_argument" else "use(mut f);"
                    lines[target] = control_statement
                    control = self.source(name + "/control.vqr", "\n".join(lines))
                    self.process(VAQC, "check", control)
                    result = self.process(VAQC, "check", "--diagnostics=json", source, good=False)
                    diagnostic = json.loads(result.stderr.splitlines()[0])
                    self.assertEqual(diagnostic["code"], "E230")
                    self.assertEqual(pathlib.Path(diagnostic["path"]), source)
                    self.assertEqual(diagnostic["range"]["start"]["line"], target)
                    self.assertIn(expected, diagnostic["message"])
                else:
                    diagnostic = self.process(VAQC, "check", *audit, source, good=False).stderr
                    self.assertIn(expected.encode(), diagnostic)
        for name, source_code, expected in (
            # A shared capture satisfies Copyable, so this reaches the
            # scoped-loan restriction rather than failing the generic bound.
            ("copy_scoped_copyable", """
                func outer<F: Copyable>(f: mut F) void { var value = f; }
                func main() void {
                    var state = 0;
                    var callback = [ref state]() void => { var observed = state; };
                    outer(mut callback);
                }
            """, "only be invoked or reborrowed"),
            ("forward_as_value", """
                func erase<F: Copyable>(callback: F) void {}
                func outer<F: Copyable>(f: mut F) void { erase<F>(f); }
                func main() void {
                    var state = 0;
                    var shared = [ref state]() void => { var observed = state; };
                    outer(mut shared);
                }
            """, "only be invoked or reborrowed"),
            ("immutable", """
                func use<F: func() i32>(f: mut F) i32 { f() }
                func main() i32 {
                    var value = 1;
                    const callback = [ref value]() i32 => value;
                    use(mut callback)
                }
            """, "cannot borrow a read-only object mutably"),
            ("later_copy", """
                func use<F: func() i32>(f: mut F, n: i32) i32 { f() + n }
                func main() i32 {
                    var value = 1;
                    var callback = [ref value]() i32 => value;
                    use(mut callback, { var alias = callback; alias() })
                }
            """, "active borrow"),
            ("consuming", """
                class Owner { #copy: disabled; pub var label: i32; }
                func use<F: func() i32>(f: mut F) i32 { f() }
                func main() i32 {
                    var value = 1;
                    var ownedValue = Owner{label: 2};
                    var callback = [ref value, move ownedValue]() i32 => {
                        var taken = move(ownedValue);
                        taken.label + value
                    };
                    use(mut callback)
                }
            """, "no accessible overload"),
            ("foreign", """
                type Foreign<F> = extern "C" func(mut F) void;
                func use<F>(f: mut F) void { var foreign: ?Foreign<F> = null; }
                func main() void {
                    var value = 1;
                    var callback = [ref# value]() void => { value++; };
                    use(mut callback);
                }
            """, "references and interface views cannot use the C ABI"),
        ):
            with self.subTest(case=name):
                source = self.source(name + "/main.vqr", source_code)
                audit = ("--audit-borrows",) if "active borrow" in expected else ()
                diagnostic = self.process(VAQC, "check", *audit, source, good=False).stderr
                self.assertIn(expected.encode(), diagnostic)

    def test_scoped_closure_captures_pin_referents(self):
        self.hosted(r"""
            func forward<T: Copyable>(value: in T) T { value }
            func main() !void {
                var left = 10;
                var right = 20;
                {
                    ref view = left;
                    ref other = right;
                    var bias = 3;
                    var reader = [ref view, ref other, bias]() i32 => view + other + bias;
                    var get = forward(reader);
                    var copy = get;
                    io.println(get() + copy())!;
                }
                left++;
                right++;
                io.println(left + right)!;
            }
        """, "66\n32\n")
        cases = {
            "value_return_source": """func forward<T: Copyable>(value: T) T { value }
                func bad() void {
                    var number = 10;
                    ref view = number;
                    var callback = [ref view]() i32 => view;
                    var copied = forward(callback);
                }""",
            "owner_change": """func bad() i32 {
                var number = 10;
                ref view = number;
                var callback = [ref view]() i32 => view;
                number++;
                callback()
            }""",
            "escaping_owner": """func bad() void {
                var callback = {
                    var number = 10;
                    ref loan = number;
                    [ref loan]() i32 => loan
                };
            }""",
            "captured_return": """func bad() void {
                var number = 10;
                ref loan = number;
                var callback = [ref loan](argument: in i32) *i32 => raw loan;
            }""",
            "mutable_capture": """func bad() void {
                var number = 10;
                ref# loan = number;
                var callback = [ref loan]() i32 => loan;
                loan++;
            }""",
            "mixed_capture": """func bad() void {
                var number = 10;
                ref loan = number;
                var callback = [ref loan, ref# number]() i32 => loan + number;
            }""",
        }
        for name, body in cases.items():
            with self.subTest(name=name):
                source = self.source(f"{name}/main.vqr", body)
                audit = ("--audit-borrows",) if name in ("owner_change", "mutable_capture", "mixed_capture") else ()
                result = self.process(VAQC, "check", *audit, source, good=False)
                self.assertIn(b"found '*const i32'" if name == "captured_return" else b"E230", result.stderr, result.stderr.decode())

    def test_readonly_addresses_in_tuples(self):
        self.hosted("""
            type Same = (*const i32, *const i32);
            func twice(value: in i32) Same { (raw value, raw value) }
            func main() !void {
                var first = 17;
                var second = 25;
                var pair: (*const i32, *const i32, i32) = (raw first, raw second, 1);
                io.println(*pair.0 + *pair.1 + pair.2)!;
                first++;
                ref input = first;
                a, b := twice(input);
                io.println(*a + *b)!;
                second++;
                io.println(*pair.1)!;
            }
        """, "43\n36\n26\n")
        for code, diagnostic in (
            ("func bad() (i32, *const i32) { var local = 1; (2, raw local) }",
             b"address of local storage cannot escape"),
            ("func bad() void { const a = 1; var pair = (raw a, 2); *pair.0 = 3; }",
             b"writable"),
        ):
            error = self.process(VAQC, "check", self.source("tuple-bad.vqr", code), good=False).stderr
            self.assertIn(diagnostic, error)

    def test_tuple_scalar_slots_are_independent_of_pointer_payloads(self):
        self.hosted("""
            func main() !void {
                var owner = 40;
                {
                    var pair = (raw owner, 1, 2);
                    {
                        ref# count = pair.1;
                        pair.2++;
                        count++;
                        io.println(*pair.0 + pair.2 + count)!;
                    }
                    var copied = pair;
                    io.println(copied.1 + copied.2)!;
                }
                owner++;
                io.println(owner)!;
            }
        """, "45\n5\n41\n")
        cases = {
            "short_lived_tuple_slot": ("func bad() *const i32 { var n = 1; "
                                      "var pair = (raw n, 2); raw pair.1 }",
                                      b"address of local storage cannot escape"),
            "whole_tuple_read": ("func bad() void { var n = 1; var pair = (raw n, 2); "
                                 "ref# count = pair.1; var copied = pair; }",
                                 b"active borrow of 'pair'"),
            "whole_tuple_move": ("func bad() void { var n = 1; var pair = (raw n, 2); "
                                 "ref count = pair.1; var relocated = move(pair); }",
                                 b"active borrow of 'pair'"),
            "whole_tuple_loan": ("func bad() void { var n = 1; var pair = (raw n, 2); "
                                 "ref whole = pair; pair.1++; }",
                                 b"active borrow of 'pair'"),
        }
        for name, (body, diagnostic) in cases.items():
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", body)
                audit = ("--audit-borrows",) if b"active borrow" in diagnostic else ()
                error = self.process(VAQC, "check", *audit, source, good=False).stderr
                self.assertIn(diagnostic, error)

    def test_nonowning_addresses_in_arrays_support_reads_and_iteration(self):
        self.hosted("""
            func twice(number: in i32) [2]*const i32 {
                [_]*const i32{raw number, raw number}
            }
            func main() !void {
                var left = 20;
                var right = 22;
                {
                    var items = [_]*const i32{raw left, raw right};
                    var total = 0;
                    for item in items { total += *item; }
                    io.println(total)!;
                    io.println(*items[1])!;
                    var slice = items[:];
                    io.println(*slice[1])!;
                }
                left++;
                ref input = left;
                io.println(*twice(input)[0] + *twice(input)[1])!;
            }
        """, "42\n22\n22\n42\n")
        cases = {
            "readonly_target": ("""func bad() void {
                const number = 42;
                var values = [_]*const i32{raw number};
                *values[0] = 1;
            }""", b"writable"),
            "local_escape": ("""func bad() [1]*const i32 {
                var number = 42;
                [_]*const i32{raw number}
            }""", b"address of local storage cannot escape"),
            "move_during_loop": ("""func bad() void {
                var number = 42;
                var addresses = [_]*const i32{raw number};
                for ref item in addresses { move(addresses); }
            }""", b"fixed array without borrowed elements"),
            "move_during_index": ("""func take(items: move [1]*const i32) usize { 0 }
                func bad() i32 {
                    var number = 42;
                    var addresses = [_]*const i32{raw number};
                    *addresses[take(move(addresses))]
                }""", b"not initialized"),
        }
        for name, (code, diagnostic) in cases.items():
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", code)
                audit = ("--audit-borrows",) if name == "move_during_loop" else ()
                error = self.process(VAQC, "check", *audit, source, good=False).stderr
                self.assertIn(diagnostic, error)

    def test_enum_alternatives_merge_only_binding_contract_and_payload_provenance(self):
        self.hosted("""
            enum Choice { First(i32), Second(i32), }
            enum Link { First(*const i32), Second(*const i32), }
            func update(value: mut Choice) i32 {
                switch value {
                    Choice.First(ref# target), Choice.Second(ref# target) => { target++; target },
                }
            }
            func read(value: Link) i32 {
                switch value {
                    Link.First(address), Link.Second(address) => *address,
                }
            }
            func main() !void {
                var left = Choice.First(5);
                var right = Choice.Second(7);
                io.println(update(mut left))!;
                io.println(update(mut right))!;
                var n = 9;
                io.println(read(Link.First(raw n)))!;
                io.println(read(Link.Second(raw n)))!;
            }
        """, "6\n8\n9\n9\n")
        setup = "enum Link { First(*const i32), Second(*const i32), }\n"
        for function, diagnostic in (
            ("func bad(value: Link) i32 { switch value { Link.First(a), Link.Second(b) => *a } }",
             b"alternative patterns must bind the same names, types and permissions"),
            ("""func bad() *const i32 {
                var local = 1;
                var value = Link.Second(raw local);
                switch value { Link.First(_) => raw local, Link.Second(address) => address }
            }""", b"address of local storage cannot escape"),
        ):
            source = self.source("alternatives.vqr", setup + function)
            error = self.process(VAQC, "check", source, good=False).stderr
            self.assertIn(diagnostic, error)

    def test_pointer_payload_enums_and_empty_branches(self):
        self.hosted("""
            enum Hit {
                Empty = 7,
                Match(*const i32, i32),
            }
            func find(value: in i32, found: bool) Hit {
                var empty = Hit.Empty;
                if found { Hit.Match(raw value, 3) } else { empty }
            }
            func fallback(hit: in ?Hit) Hit {
                var empty = Hit.Empty;
                hit? orelse empty
            }
            func increment(hit: in Hit) Hit {
                switch hit {
                    Hit.Empty => Hit.Empty,
                    Hit.Match(number, count) => Hit.Match(number, count + 1),
                }
            }
            func print(hit: Hit) !void {
                switch hit {
                    Hit.Empty => { io.println("empty")!; },
                    Hit.Match(number, count) => { io.println(*number + count)!; },
                }
            }
            func main() !void {
                var number = 40;
                ref view = number;
                var match = find(view, true);
                print(increment(match))!;
                var empty = find(view, false);
                print(increment(empty))!;
                var wrapped = some(Hit.Match(raw view, 3));
                print(fallback(wrapped))!;
            }
        """, "44\nempty\n43\n")
        for code, diagnostic in (
            ("""enum Hit { Empty, Match(*const i32), }
                func bad() Hit { var local = 1; Hit.Match(raw local) }""",
             b"address of local storage cannot escape"),
            ("""enum Hit { Empty, Match(*const i32), }
                func bad(hit: Hit) void {
                    switch hit { Hit.Empty => {}, Hit.Match(number) => { *number = 3; } }
                }""", b"writable"),
        ):
            error = self.process(VAQC, "check", self.source("enum-bad.vqr", code), good=False).stderr
            self.assertIn(diagnostic, error)

    def test_indirect_address_calls_use_permission_not_source_identity(self):
        self.hosted(r"""
            type Pick = func(left: in i32, right: in i32) *const i32;
            func pick(left, right: in i32) *const i32 { raw right }
            func other(left, right: in i32) *const i32 { raw left }
            func forward(fn: Pick, left, right: in i32) *const i32 { fn(left, right) }
            func main() !void {
                var number = 42;
                var first = 7;
                var call: Pick = pick;
                var selected = forward(call, first, number);
                io.println(*selected)!;
                call = other;
                io.println(*forward(call, first, number))!;
                var identity = [](value: in i32) *const i32 => raw value;
                io.println(*identity(*selected))!;
                var bias = 1;
                var closure = [bias](value: in i32) *const i32 => {
                    if bias == 1 { return raw value; }
                    raw value
                };
                io.println(*closure(*selected))!;
            }
        """, "42\n7\n42\n42\n")
        mismatched = self.source("mismatch.vqr", r"""
            type Pick = func(left: in i32, right: in i32) *i32;
            func pick(left, right: in i32) *const i32 { raw right }
            func test() void { var invalid: Pick = pick; }
        """)
        error = self.process(VAQC, "check", mismatched, good=False).stderr
        self.assertIn(b"*const i32", error, error.decode())
        escapes = self.source("escapes.vqr", r"""
            func identity(value: in i32) *const i32 { raw value }
            func invalid(other: in i32) *const i32 {
                var value = 42;
                ref position = value;
                identity(position)
            }
        """)
        error = self.process(VAQC, "check", escapes, good=False).stderr
        self.assertIn(b"local storage", error, error.decode())

    def test_reference_contracts(self):
        source = REPOSITORY / "examples/language/references.vqr"
        self.process(VAQC, "build", "-g", "-O2", source, "-o", "references")
        self.assertEqual(self.process("./references").stdout.decode(), "11\n24\n*i32\ni32\n42\n10\n21\n11\n12\n31\n")
        self.hosted("""
            class Large {
                #copy: disabled
                pub var values: [4]i32;
                pub init() : values([4]i32{0, 1, 2, 3}) {}
            }
            func read(value: in Large) i32 { value.values[3] }
            interface Reader {
                method get() *const i32;
                method read(value: in Large) i32;
            }
            class Impl {
                #implements: Reader
                pub method get() *const i32 { raw id }
                pub var id: i32;
                pub method read(value: in Large) i32 { value.values[2] }
            }
            func second(first, second: in i32) *const i32 { raw second }
            func main() !void {
                var ownedValue = Large();
                io.println(read(ownedValue) + read(Large()))!;
                var impl = Impl{id: 7};
                var reader: *const Reader = raw impl;
                io.println(reader.read(ownedValue))!;
                ref checked = impl;
                io.println(checked.read(ownedValue))!;
                var value = checked.get();
                io.println(*second(*value, *value))!;
            }
        """, "6\n2\n2\n7\n")
        self.hosted("""
            import (opt)
            class Items {
                var sent: bool;
                pub init() : sent(false) {}
                pub method# next() ?^i32 {
                    if sent { return null; }
                    sent = true;
                    return some((new i32(41))! catch panic("allocation failed"));
                }
            }
            func main() !void {
                for owner in Items() { (*owner)++; io.println(*owner)!; }
                key, owner := (7, new i32(34)!);
                {
                    ref# value = *owner;
                    value++;
                    io.println(key + value)!;
                }
                var item: ?i32 = some(41);
                {
                    ref# slot = item;
                    switch slot { some(ref# n) => { n++; }, null => {} }
                }
                switch item { some(ref n) => { io.println(n)!; }, null => {} }
            }
        """, "42\n42\n42\n")
        self.hosted("""
            error Failure { Stop }
            class Probe {
                #copy: disabled
                pub var id: i32;
                deinit() { io.println(id)! catch {}; }
            }
            func use(item: in Probe, value: i32) !void { io.println(item.id + value)!; }
            func stop() !i32 { return Failure.Stop; }
            func attempt() !void { use(Probe{id: 2}, stop()!)!; }
            func main() !void {
                use(Probe{id: 1}, 100)!;
                attempt()! catch (reason) {
                    if reason != Failure.Stop { return reason; }
                    io.println(3)!;
                };
            }
        """, "101\n1\n2\n3\n")
        for code, diagnostic in [
            ("func f(r: mut i32) void {} func g() void { var n = 0; ref r = n; f(mut r); }", "no accessible overload"),
            ("func f(r: in i32) void {} func g() void { var n = 0; f(raw n); }", "no accessible overload"),
            ("func f(r: in i32) void { ref# p = r; }", "ref# requires a writable location"),
            ("func f() void { var n = 0; ref# p = n; ref# q = n; }", "active borrow"),
            ("func f(x: in i32) *const i32 { var n = 0; ref r = n; return raw r; }",
             "address of local storage cannot escape"),
            ("func get(x: in i32) *const i32 { raw x } func f() void { var r = get(7); }", "temporary"),
            ("func f() !void { var b = new i32(7)!; ref r = *b; var next = move(b); }",
             "active borrow"),
            ("func f() !i32 { var v = coll.Vec<i32>(); v.push#(7)!; var r = v.getPtr(0).unwrap(); drop v; *r }",
             "target lifetime has ended after drop"),
            ("func f() !void { var b = new i32(7)!; var b2 = b; }", "cannot copy"),
            ("func f() void { var r: in i32; }", "only permitted in parameter"),
            ("func f() in i32 { return 0; }", "only permitted in parameter"),
            ("func f(r: in &i32) void {}", "write the data type"),
            ("func f(r: ref# ref# i32) void {}", "writable reference types have been removed"),
            ("func f(r: i32) void {} func f(r: in i32) void {}", "duplicate overload"),
            ("func f(a, b: mut i32) void {} func g() void { var n = 0; ref# r = n; f(mut r, mut r); }",
             "active borrow"),
            ("func f(obj: ?i32) void { switch obj { some(&x) => {}, null => {}, } }",
             "legacy indirect pattern"),
            ("func f(r: in i32) void {} func g() void { var n = 0; var p = raw n; var pp = raw p; f(pp); }",
             "no accessible overload"),
            ("func f() !void { var v = coll.Vec<i32>(); v.push#(7)!; var opt = v.getPtr(0);"
             " switch opt { some(value) => { *value = 8; }, null => {}, } }", "assignment requires a writable location"),
            ("func f() void { var n = 0; var b = 1; var p = raw n; var pp = raw p;"
             " *pp = raw b; var r: ref# i32 = unsafe { ref# *p }; }", "writable reference types have been removed"),
            ("func set(p: *i32) void { *p = 18; } func f() void { var n = 0; var p = raw n;"
             " ref r = *p; set(p); }", "active borrow"),
            ("func f(use: bool) void { var n = 0; var b = 1; var p: ?*i32 = some(raw n);"
             " var address = p? orelse raw b; var r = {ref# *address}; }", "writable reference expressions have been removed"),
            ("func f() !void { var box = new i32(1)!; var p = box.asPtr();"
             " box = new i32(2)!; ref r = *p; }", "the Box allocation lifetime has ended"),
            ("func f() i32 { var n = 0; var b = 1; var p = raw n;"
             " for i in 0..2 { ref r = *p; p = raw b; r++; } 0 }", "writable"),
        ]:
            with self.subTest(code=code):
                bad = self.source("bad-reference.vqr", "import (coll)\n" + code)
                audit = ("--audit-borrows",) if "active borrow" in diagnostic else ()
                self.assertIn(diagnostic, self.process(VAQC, "check", *audit, bad, good=False).stderr.decode())

    def test_unchecked_storage_replacement_apis_removed(self):
        for package in ("core", "mem"):
            with self.subTest(package=package):
                source = self.source("unchecked-replacement.vqr", f"""
                    import ({package})
                    func main() void {{
                        var slot = 1;
                        var old = {package}.replace<i32>(raw slot, 2);
                    }}
                """)
                failure = self.process(VAQC, "check", source, good=False)
                self.assertIn(f"unknown value '{package}'".encode(), failure.stderr)

    def test_drop_consumes_the_complete_owner(self):
        self.hosted("""
            import (core)
            class Owned {
                #copy: disabled
                pub init() {}
                pub deinit() { io.println(17)! catch {}; }
            }
            func main() !void {
                var owner = Owned();
                drop owner;
                io.println(core.identity(23))!;
            }
        """, "17\n23\n")
        for line in ("drop owner; drop owner;", "drop 23;"):
            with self.subTest(line=line):
                source = self.source("wrong_drop.vqr", """
                    import (core)
                    func main() !void {
                        var owner = new i32(17)!;
                        """ + line + """
                    }
                """)
                self.process(VAQC, "check", source, good=False)

    def test_optional_transforms_take_only_the_owners_they_need(self):
        setup = """
            class Counted {
                #copy: enable
                pub var id: i32;
                pub copy() Self {
                    io.println(100 + id)! catch {};
                    Counted{id: id}
                }
                deinit() { io.println(200 + id)! catch {}; }
            }
            class Owned {
                #copy: disabled
                pub var id: i32;
                deinit() { io.println(id)! catch {}; }
            }
            func takeItem(item: move Owned) i32 { item.id }
            func borrowItem(item: in Owned) i32 { item.id }
        """
        self.hosted("import (opt)\n" + setup + """
            func main() !void {
                {
                    var offset = 1;
                    var read = [ref offset](value: i32) i32 => value + offset;
                    io.println(opt.map<i32, i32>(some(1), read).unwrap())!;
                }
                {
                    var seed = Counted{id: 1};
                    var callable = [seed](value: i32) i32 => value + seed.id;
                    var transformed = opt.map<i32, i32>(some(7), callable);
                    io.println(transformed.unwrap())!;
                }
                {
                    var capture = Owned{id: 2};
                    var callback = [move capture](value: i32) i32 => {
                        var ownedValue = move(capture);
                        value + ownedValue.id
                    };
                    io.println(opt.Transform<i32>.mapOwned<i32>(some(7), move(callback)).unwrap())!;
                }
                {
                    var capture = Owned{id: 3};
                    var callback = [move capture](value: i32) ?i32 => {
                        panic("an absent input must not invoke its callback");
                    };
                    if opt.Transform<i32>.andThenOwned<i32>(null, move(callback)) != null {
                        panic("an absent input must stay absent");
                    }
                }
                {
                    var payload = some(Owned{id: 4});
                    var transformed = opt.Transform<Owned>.map<i32>(move(payload), takeItem);
                    io.println(10 + transformed.unwrap())!;
                }
                {
                    var capture = Owned{id: 5};
                    var callback = [move capture](item: move Owned) ?Owned => {
                        var independent = move(capture);
                        some(move(item))
                    };
                    var payload = some(Owned{id: 6});
                    var outcome = opt.Transform<Owned>.andThenOwned<Owned>(move(payload), move(callback));
                    var retained = (move outcome).unwrap();
                    if retained.id != 6 { panic("the callback lost its result owner"); }
                    io.println(16)!;
                }
                {
                    var payload = some(Owned{id: 7});
                    // A movable, read-only function value may satisfy
                    // the move-func receiver; its argument still moves.
                    var outcome = opt.Transform<Owned>.mapOwned<i32>(move(payload), takeItem);
                    io.println(10 + outcome.unwrap())!;
                }
            }
        """, "2\n101\n101\n201\n8\n201\n201\n2\n9\n3\n4\n14\n5\n16\n6\n7\n17\n", "-O2")
        cases = (
            ("payload", "opt.Transform<Owned>.map<i32>(payload, takeItem);",
             b"move parameter requires 'move object' or an owning temporary"),
            ("callback", "opt.Transform<i32>.mapOwned<i32>(1, callback);",
             b"move parameter requires 'move object' or an owning temporary"),
            ("borrow_as_move", "opt.Transform<Owned>.mapOwned<i32>(move(payload), borrowItem);",
             b"no accessible overload matches the argument types and receiver"),
        )
        for name, statement, expected in cases:
            with self.subTest(name=name):
                entry = self.source(name + "/main.vqr", "import (io, opt)\n" + setup + """
                    func f() void {
                        var capture = Owned{id: 1};
                        var callback = [move capture](value: i32) i32 => value + capture.id;
                        var payload = some(Owned{id: 2});
                """ + statement + "\n}")
                diagnostic = self.process(VAQC, "check", entry, good=False).stderr
                self.assertIn(expected, diagnostic)

    def test_optional_inspect_reborrows_scoped_observers_and_keeps_function_values(self):
        self.hosted("""
            import (opt)
            class Resource {
                #copy: disabled
                pub var label: i32;
                deinit() { io.println(label)! catch {}; }
            }
            func expectFourBorrowed(value: in i32) void {
                if value != 4 { panic("inspection passed the wrong borrowed payload"); }
            }
            func main() !void {
                var seen = 0;
                var present: ?i32 = some(4);
                {
                    var held = Resource{label: 71};
                    var observer = [ref# seen, move held](value: in i32) void => {
                        if held.label != 71 { panic("inspection consumed the observer"); }
                        seen += value;
                    };
                    if opt.inspectMut<i32>(null, mut observer) != null { panic("absence changed"); }
                    var copy = opt.inspectMut(present, mut observer);
                    if copy.unwrap() != 4 || present.unwrap() != 4 {
                        panic("inspection changed a Copyable payload");
                    }
                    if opt.inspectMut<i32>(some(5), mut observer).unwrap() != 5 {
                        panic("inspection lost the copied payload");
                    }
                }
                io.println(seen)!;
                var plain = opt.inspect(present, expectFourBorrowed);
                var indirect: func(in i32) void = expectFourBorrowed;
                var viaPointer = opt.inspect(present, indirect);
                var borrowed: func(in i32) void = expectFourBorrowed;
                var viaBorrow = opt.inspectMut(present, mut borrowed);
                var lambda = opt.inspect<i32>(present, (value: in i32) void => expectFourBorrowed(value));
                if plain.unwrap() != 4 || viaPointer.unwrap() != 4 ||
                   viaBorrow.unwrap() != 4 || lambda.unwrap() != 4 {
                    panic("routine callback inspection changed its payload");
                }
            }
        """, "71\n9\n", "-O2")
        source = self.source("observer/main.vqr", """
            import (opt)
            func f() void {
                var state = 0;
                var observer = [ref# state](value: in i32) void => { state += value; };
                opt.inspectMut<i32>(1, mut move(observer));
            }
        """)
        diagnostic = self.process(VAQC, "check", source, good=False).stderr
        self.assertIn(b"name its whole local environment", diagnostic)
        escape = self.source("escape/main.vqr", """
            import (opt)
            func f() void {
                var observed = 0;
                var observer = [ref# observed](value: in i32) void => {
                    var retained = new *i32(raw value)! catch { panic("allocation failed"); };
                    observed = value;
                };
                opt.inspectMut<i32>(1, mut observer);
            }
        """)
        diagnostic = self.process(VAQC, "check", escape, good=False).stderr
        self.assertIn(b"found '*const i32'", diagnostic)

    def test_optional_insertion_returns_provenanced_pointer(self):
        program = """
            import (opt)
            func seven() i32 { 7 }
            func unused() i32 { panic("factory must not run for a present value"); }
            func main() !void {
                var slot: ?i32 = null;
                io.println(opt.contains(slot, 7))!;
                {
                    var item = opt.getOrInsertWith(mut slot, seven);
                    *item += 1;
                }
                io.println(opt.isSome(slot))!;
                {
                    var other = opt.getOrInsertWith(mut slot, unused);
                    var alias = opt.getOrInsert(mut slot, 0);
                    io.println(*other)!;
                    if *alias != *other { panic("optional pointers disagree"); }
                }
                {
                    var newValue = opt.insert(mut slot, 9);
                    *newValue += 1;
                }
                io.println(opt.contains(slot, 10))!;
            }
        """
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                self.hosted(program, "false\ntrue\n8\ntrue\n", optimization)
        setup = "import (opt)\n"
        cases = {
            "pointer": ("var loan = opt.insert(mut raw slot, 1);", b"no accessible overload"),
            "mutation": ("var loan = opt.insert(mut slot, 1); slot = null; var n = *loan;",
                         b"the projected storage position was invalidated by replacement or move"),
        }
        for name, (statement, reason) in cases.items():
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", setup + "func main() void { var slot: ?i32 = null; "
                                     + statement + " }")
                diagnostic = self.process(VAQC, "check", source, good=False).stderr
                self.assertIn(reason, diagnostic, diagnostic.decode())

        source = self.source("escape/main.vqr", setup + """
            func wrong() *i32 {
                var local: ?i32 = null;
                opt.getOrInsert(mut local, 5)
            }
        """)
        diagnostic = self.process(VAQC, "check", source, good=False).stderr
        self.assertIn(b"the address of local storage cannot escape through a return", diagnostic, diagnostic.decode())

    def test_optional_core_and_iterator_contracts(self):
        self.hosted("""
            import (core, opt, iter, coll)
            error Broken { Stop }
            func bumped(x: in i32) bool { x > 3 }
            func sum(x, y: i32) i32 { x + y }
            func seven() i32 { 7 }
            func noReturn(message: str) never { panic(message) }
            func wouldTrap() i32 { unsafe { core.unreachableUnchecked() } }
            func main() !void {
                a := 18; b := 2;
                core.swap(mut a, mut b); core.swap(mut a, mut a);
                io.println(core.Exchange<i32>.replace(mut b, core.identity(a)))!;
                var o: ?i32 = null;
                io.println(opt.isNone(o))!;
                {
                    var value = opt.getOrInsert(mut o, 3);
                    *value += 2;
                }
                opt.getOrInsertWith(mut o, seven);
                io.println(*opt.asPtr(in o).unwrap())!;
                io.println(opt.Storage<i32>.replace(mut o, 8).unwrap())!;
                io.println(opt.take(mut o).unwrap())!;
                io.println(opt.isNone(o))!;
                {
                    var newValue = opt.insert(mut o, 9);
                    (*newValue)--;
                }
                io.println(opt.contains(o, 8))!;
                seed := 3;
                transform := [seed](n: i32) ?i32 => { if n > seed { some(n) } else { null } };
                io.println(opt.andThen<i32, i32>(o, move(transform)).unwrap())!;
                filtered := opt.filter(o, bumped);
                seen := 0;
                {
                    observe := [ref# seen](item: in i32) void => { seen = item; };
                    opt.inspectMut(filtered, mut observe);
                }
                io.println(seen)!;
                x, y := opt.unzip<i32, i32>(opt.zip<i32, i32>(o, some(4)));
                io.println(opt.zipWith<i32, i32, i32>(x, y, sum).unwrap())!;
                io.println(opt.unwrapOrElse<i32>(opt.xor<i32>(o, null), seven))!;
                io.println(opt.unwrapOr<i32>(null, 2))!;
                io.println(opt.expect(o, "expected present"))!;
                var bad: ?!i32 = some(Broken.Stop);
                io.println(((opt.transpose(bad)! catch some(23)))? orelse 0)!;
                var nested: ?!i32 = some(ok(11));
                io.println(opt.transpose(nested)!.unwrap())!;
                var items = opt.Collection<i32>.toVec(o)!;
                items.push#(9)!; items.push#(10)!;
                for index in 0..items.len() {
                    var item = items.getPtr#(index).unwrap();
                    *item += i32(index)!;
                }
                var cursor = items.iterRef();
                io.println(*cursor.nextBack#().unwrap())!;
                io.println(cursor.remaining())!;
                io.println(*cursor.next#().unwrap())!;
                var once = opt.Collection<i32>.intoIter(opt.take(mut o));
                io.println(once.next#().unwrap())!;
                var exhausted = once.next#(); io.println(opt.isNone(exhausted))!;
                var listed = iter.iter(items.asConstSlice());
                io.println(listed.sizeHint().lower)!;
                for index, pointer in iter.enumerate<iter.SliceIterMut<i32>, *i32>(items.iterMut#()) {
                    (*pointer) += i32(index)!;
                }
                io.println(*items.lastPtr().unwrap())!;
                io.println(core.isNone(o))!;
            }
        """, "18\ntrue\n5\n5\n8\ntrue\ntrue\n8\n8\n12\n8\n2\n8\n23\n11\n12\n2\n8\n8\ntrue\n3\n14\ntrue\n")

    def test_v020_single_item_collections_copy_or_transfer_and_drop_once(self):
        cases = """
            import (iter, opt)
            class Owner {
                #copy: disabled
                var drops: *i32;
                var number: i32;
                pub init(drops: *i32, value: i32) : drops(drops), number(value) {}
                pub deinit() { unsafe { (*drops)++; } }
                pub method value() i32 { number }
            }
        """
        valid = self.source("owned/main.vqr", cases + """
            func main() !i32 {
                var drops = 0;
                var number = 3;
                var copy = iter.OnceIter<i32>(number);
                if copy.next#().unwrap() != 3 || number != 3 || copy.next#() != null { return 1; }
                var original: ?i32 = some(4);
                var copied = opt.Collection<i32>.toVec(original)!;
                if copied[0] != 4 || original.unwrap() != 4 { return 2; }
                {
                    var owner = Owner(raw drops, 11);
                    var single = iter.OnceIter<Owner>(move(owner));
                    var lifted = single.next#().unwrap();
                    if lifted.value() != 11 || single.next#() != null || drops != 0 { return 3; }
                }
                {
                    var source: ?Owner = some(Owner(raw drops, 22));
                    var iterated = opt.Collection<Owner>.intoIter(move(source));
                    if drops != 1 { return 4; }
                }
                {
                    var collected = opt.Collection<Owner>.toVec(some(Owner(raw drops, 33)))!;
                    if collected[0].value() != 33 || drops != 2 { return 5; }
                }
                var empty = opt.Collection<Owner>.toVec(null)!;
                if empty.len() != 0 || drops != 3 { return 6; }
                0
            }
        """)
        self.process(VAQC, "build", "-O2", valid, "-o", "once-run")
        self.process("./once-run")
        for name, code in {
            "once": "var x = Owner(raw drops, 1); iter.OnceIter<Owner>(x);",
            "optional": "var x: ?Owner = some(Owner(raw drops, 1)); iter.OnceOptional<Owner>(x);",
            "collect": "var x: ?Owner = some(Owner(raw drops, 1)); opt.Collection<Owner>.toVec(x)!;",
            "into_iter": "var x: ?Owner = some(Owner(raw drops, 1)); opt.Collection<Owner>.intoIter(x);",
        }.items():
            with self.subTest(api=name):
                source = self.source(name + "/main.vqr", cases +
                                     "func main() !void { var drops = 0; " + code + " }")
                error = self.process(VAQC, "check", source, good=False).stderr
                # The iter constructors use ADR-016 owned; the opt APIs
                # retain separate Copy/Move dispatch and its diagnostic.
                expected = (b"owned parameter requires 'move object' or an owning temporary for non-Copyable arguments"
                            if name in ("once", "optional")
                            else b"move parameter requires 'move object' or an owning temporary")
                self.assertIn(expected, error)

    def test_result_contracts(self):
        self.hosted("""
            import (result, core, iter)
            error Problem { Missing }
            func plus(x: i32) i32 { x + 1 }
            func twice(x: i32) !i32 { x * 2 }
            func recover(e: ErrorId) !i32 { if e == Problem.Missing { 10 } else { 0 } }
            func recoverValue(e: ErrorId) i32 { if e == Problem.Missing { 11 } else { 0 } }
            func main() !void {
                var original: !i32 = 2;
                var failed: !i32 = Problem.Missing;
                io.println(result.isOk(original))!;
                io.println(result.isErr(failed))!;
                io.println(result.errorOf(failed).unwrap() == Problem.Missing)!;
                io.println(*result.asPtr(in original).unwrap())!;
                io.println(result.map<i32, i32>(original, plus)!)!;
                io.println(result.andThen<i32, i32>(original, twice)!)!;
                io.println(result.orElse(failed, recover)!)!;
                io.println(result.unwrapOr(failed, 6))!;
                io.println(result.unwrapOrElse(failed, recoverValue))!;
                io.println(result.expect(original, "failed"))!;
                seen := 0;
                {
                    observe := [ref# seen](item: in i32) void => { seen += item; };
                    result.inspectMut(original, mut observe)!;
                }
                {
                    onError := [ref# seen](e: ErrorId) void => { if e == Problem.Missing { seen += 7; } };
                    var checked = result.inspectErrMut(failed, mut onError);
                    io.println(result.isErr(checked))!;
                }
                io.println(seen)!;
                var missing: !?i32 = null;
                var absent = result.transpose(missing);
                io.println(core.isNone(absent))!;
                var present: !?i32 = some(9);
                io.println(result.transpose(present).unwrap()!)!;
                var rejected: !?i32 = Problem.Missing;
                io.println((result.transpose(rejected).unwrap())! catch 13)!;
                values := [_]!i32{4, 5};
                var results = iter.iter(values[:]);
                var collected = result.collect<i32>(move(results))!;
                io.println(collected[0] + collected[1])!;
            }
        """, "true\ntrue\ntrue\n2\n3\n4\n10\n6\n11\n2\ntrue\n9\ntrue\n9\n13\n9\n")

    def test_v020_result_inspect_scoped_callbacks_preserve_value_and_error(self):
        self.hosted("""
            import (result)
            error Problem { Missing }
            func observer(value: in i32) void {
                if value != 5 { panic("wrong observer payload"); }
            }
            func checkError(reason: ErrorId) void {
                if reason != Problem.Missing { panic("wrong error identity"); }
            }
            func main() !void {
                var original: !i32 = 5;
                var failed: !i32 = Problem.Missing;
                io.println(result.inspect(original, observer)!)!;
                var copiedError = result.inspectErr(failed, checkError);
                if result.errorOf(copiedError).unwrap() != Problem.Missing {
                    panic("inspectErr changed its error");
                }
                seen := 0;
                {
                    observe := [ref# seen](item: in i32) void => { seen += item; };
                    io.println(result.inspectMut(original, mut observe)!)!;
                    var errorAgain = result.inspectMut(failed, mut observe);
                    io.println(result.errorOf(errorAgain).unwrap() == Problem.Missing)!;
                }
                {
                    onError := [ref# seen](e: ErrorId) void => { if e == Problem.Missing { seen += 7; } };
                    io.println(result.inspectErrMut(original, mut onError)!)!;
                    var errorAgain = result.inspectErrMut(failed, mut onError);
                    io.println(result.errorOf(errorAgain).unwrap() == Problem.Missing)!;
                }
                io.println(seen)!;
            }
        """, "5\n5\ntrue\n5\ntrue\n12\n")

    def test_v020_optional_and_result_observers_reject_raw_payload_callbacks(self):
        for package, wrapper in (("opt", "?"), ("result", "!")):
            with self.subTest(package=package):
                source = self.source(f"{package}.vqr", f"""
                    import ({package})
                    func observe(value: *const i32) void {{}}
                    func check(value: {wrapper}i32) void {{
                        {package}.inspect(value, observe);
                    }}
                """)
                diagnostic = self.process(VAQC, "check", source, good=False).stderr
                self.assertIn(b"no accessible overload matches the argument types and receiver", diagnostic)
                self.assertIn(b"candidate inspect", diagnostic)

    def test_v020_grpc_typed_response_selects_payload_ownership(self):
        self.hosted("""
            import (coll, grpc)
            func main() !void {
                var scalar = 21;
                var copied = grpc.typedResponse(scalar);
                io.println(scalar)!;
                io.println(copied.message.unwrap())!;

                var bytes = coll.Vec<i32>();
                bytes.push#(37)!;
                var ownedValue = grpc.typedResponseOwned(move(bytes));
                switch ownedValue.message {
                    some(ref numbers) => { io.println(numbers[0])!; },
                    null => panic("response lost its owned payload"),
                }

                var errorStatus = grpc.status(grpc.StatusCode.Aborted, "not sent");
                var failure = grpc.typedError<i32>(move(errorStatus));
                io.println(failure.status.code == grpc.StatusCode.Aborted)!;
                io.println(failure.message == null)!;
            }
        """, "21\n21\n37\ntrue\ntrue\n")
        bad = self.source("invalid/main.vqr", """
            import (coll, grpc)
            func main() void {
                var payload = coll.Vec<i32>();
                var response = grpc.typedResponseOwned(payload);
            }
        """)
        diagnostic = self.process(VAQC, "check", bad, good=False).stderr
        self.assertIn(b"move parameter requires 'move object' or an owning temporary", diagnostic)

    def test_v020_ordering_helpers_borrow_operands(self):
        self.hosted("""
            import (cmp)
            func main() !void {
                var low: i32 = 2;
                var high: i32 = 9;
                {
                    ref borrowed = low;
                    io.println(cmp.compare(borrowed, high) == cmp.Ordering.Less)!;
                    io.println(cmp.between(5, borrowed, high))!;
                    io.println(cmp.between(10, borrowed, high))!;
                    io.println(cmp.partialCmp(low, low).unwrap() == cmp.Ordering.Equal)!;
                }
                low = high;
                io.println(cmp.compare(low, high) == cmp.Ordering.Equal)!;
            }
        """, "true\ntrue\nfalse\ntrue\ntrue\n")
        invalid = self.source("pointers.vqr", """
            package main
            import (cmp)
            func main() void {
                var number: i32 = 2;
                var address = raw number;
                var order = cmp.compare<i32>(address, number);
            }
        """)
        result = self.process(VAQC, "check", invalid, good=False)
        self.assertIn(b"error[E202]: no accessible overload matches", result.stderr)
        self.assertIn(b"candidate compare(a: in, b: in)", result.stderr)

    def test_v020_address_type_names_use_canonical_source_spelling(self):
        self.hosted("""
            import (meta)
            const shared = meta.typeName<*const i32>();
            const writablePointer = meta.typeName<*i32>();
            const maybe = meta.typeName<?*const i32>();
            const rawReadonly = meta.typeName<*const i32>();
            func main() !void {
                io.println(shared)!;
                io.println(writablePointer)!;
                io.println(maybe)!;
                io.println(rawReadonly)!;
            }
        """, "*const i32\n*i32\n?*const i32\n*const i32\n")

    def test_layout_ordering_and_vec_contracts(self):
        self.hosted("""
            import (cmp, meta, coll, core, iter)
            const width = meta.bitWidth<u24>();
            const stride = meta.strideOf<[3]u32>();
            const typeLabel = meta.typeName<i64>();
            func shorter(a: *const i32, b: *const i32) bool { *a < *b }
            func main() !void {
                io.println(width)!; io.println(stride)!; io.println(typeLabel)!;
                io.println(meta.alignOf<u32>())!;
                io.println(meta.isTriviallyDrop<i32>())!;
                io.println(meta.isCopyable<coll.Vec<i32>>())!;
                io.println(meta.isMovable<coll.Vec<i32>>())!;
                io.println(meta.isZeroSized<[0]u8>())!;
                a := -0.0f64; b := 0.0f64;
                io.println(cmp.totalCmp(a, b) == cmp.Ordering.Less)!;
                c := bitCast<f64>(0x7ff8000000000001u64);
                var unordered = cmp.partialCmp(b, c);
                io.println(core.isNone(unordered))!;
                io.println(cmp.totalCmp(b, c) == cmp.Ordering.Less)!;
                io.println(cmp.minBy(3, 2, shorter))!;
                io.println(cmp.clamp(8, 2, 5))!;
                var input = [_]i32{1, 2, 3};
                io.println(meta.arrayLen(raw input))!;
                var v = coll.Vec<i32>.fromSlice(input[:])!;
                v.reserveAdditional#(5)!;
                v.insert#(1, 9)!;
                v.insert#(v.len(), 8)!;
                io.println(v.remove#(1).unwrap())!;
                io.println(v.swapRemove#(0).unwrap())!;
                v.reverse#();
                io.println(v[0])!;
                io.println(v[2])!;
                v.truncate#(2);
                v.shrinkToFit#()!;
                io.println(v.capacity())!;
                v.clear#();
                v.shrinkToFit#()!;
                io.println(v.capacity())!;
                v.push#(15)!;
                io.println(v[0])!;
                var source = iter.iter(input[:]);
                var copy = coll.Vec<i32>.fromIter(move(source))!;
                io.println(copy[1])!;
            }
        """, "24\n12\ni64\n4\ntrue\nfalse\ntrue\ntrue\ntrue\ntrue\ntrue\n2\n5\n3\n9\n1\n3\n8\n2\n0\n15\n2\n")

    def test_cmp_copies_ordered_values_and_comparators(self):
        source = self.source("main.vqr", """
            package main
            import (std/cmp)
            func less(a: *const i32, b: *const i32) bool { unsafe { *a < *b } }
            func exercise<T: Movable + Copyable, F: func#(*const T, *const T) bool + Movable + Copyable>(
                a: T, b: T, pred: F
            ) !void {
                if cmp.min(a, b) != b || cmp.max(a, b) != a ||
                   cmp.minBy(a, b, pred) != b || cmp.maxBy(a, b, pred) != a ||
                   cmp.clamp(a, b, b) != b { panic("order changed"); }
            }
            func main() !void {
                var first: i32 = 3;
                var second: i32 = -7;
                exercise(first, second, less)!;
                var reverse = true;
                var capture = [reverse](a: *const i32, b: *const i32) bool =>
                    unsafe { if reverse { *a > *b } else { *a < *b } };
                if cmp.minBy(first, second, capture) != first ||
                   cmp.maxBy(first, second, capture) != second ||
                   first != 3 || second != -7 { panic("copy or comparator changed"); }
            }
        """)
        self.process(VAQC, "build", source, "-o", "cmp-probe")
        self.process("./cmp-probe")

    def test_bits_and_compile_time_word_size(self):
        self.hosted("""
            import (bits, core)
            const count = bits.countOnes(0xabc123u24);
            const leading = bits.leadingZeros(0x123u24);
            const rev = bits.reverseBits(1u7);
            const rotated = bits.rotateLeft(0x81u8, 9);
            func main() !void {
                io.println(count)!; io.println(leading)!;
                io.println(rev)!; io.println(rotated)!;
                io.println(bits.trailingZeros(0u7))!;
                io.println(bits.countZeros(1u7))!;
                io.println(bits.reverseBytes(0x123456u24))!;
                io.println(bits.byteSwap(0x1234u16))!;
                io.println(bits.rotateRight(1u7, 1))!;
                io.println(bits.firstSet(128u8).unwrap())!;
                io.println(bits.lastSet(130u8).unwrap())!;
                var empty = bits.firstSet(0u8);
                io.println(core.isNone(empty))!;
                io.println(bits.clearBit(128u8, 7))!;
                io.println(bits.toggleBit(0u8, 7))!;
                io.println(bits.testBit(128u8, 7))!;
                io.println(bits.maskLow<u24>(24))!;
                io.println(bits.extractBits(0x124u16, 4, 4))!;
                io.println(bits.extractBits(0x124u16, 16, 0))!;
                io.println(bits.insertBits(0x102u16, 0xffu16, 4, 4))!;
                io.println(bits.nextPowerOfTwo(4u8)!)!;
                io.println(bits.nextPowerOfTwo(5u8)!)!;
                io.println(bits.nextPowerOfTwo(127i8)! catch 22i8)!;
                io.println(bits.alignUp(17, 16)!)!;
                io.println(bits.alignDown(17, 16))!;
                var data = [_]u8{0, 0};
                var writer = bits.BitWriter(data[:], bits.BitOrder.MsbFirst);
                writer.writeBits#(5, 3)!;
                var failed = writer.writeBits#(0, 14);
                io.println(core.isErr(failed))!;
                writer.alignByte#(true)!;
                writer.writeBits#(1, 8)!;
                io.println(writer.writtenBytes())!;
                io.println(data[0])!;
                var reader = bits.BitReader(data[:], bits.BitOrder.MsbFirst);
                io.println(reader.peekBits(3)!.unwrap())!;
                io.println(reader.position())!;
                io.println(reader.readBits#(3)!.unwrap())!;
                reader.alignByte#();
                io.println(reader.readBits#(8)!.unwrap())!;
                var eof = reader.readBits#(1)!;
                io.println(core.isNone(eof))!;
                var little = bits.BitReader(data[:], bits.BitOrder.LsbFirst);
                io.println(little.readBits#(3)!.unwrap())!;
            }
        """, "11\n15\n64\n3\n7\n6\n5649426\n13330\n64\n7\n7\ntrue\n0\n128\ntrue\n16777215\n2\n0\n498\n4\n8\n22\n32\n16\ntrue\n2\n191\n5\n0\n5\n1\ntrue\n7\n")

    def test_bits_copyable_value_words_are_forwardable(self):
        self.hosted("""
            import (bits)
            type Word = u24;
            func replaceAndCount<T: Copyable>(value: T, field: T) usize {
                var replaced = bits.insertBits<T>(value, field, 3, 4);
                bits.countZeros(replaced) + bits.countOnes(value)
            }
            const mask = bits.maskLow<Word>(4);
            const count = replaceAndCount<Word>(0x103u24, mask);
            func main() !void {
                var value: i7 = 5;
                var field: i7 = 2;
                io.println(replaceAndCount(value, field))!;
                io.println(value)!;
                io.println(field)!;
                io.println(count)!;
            }
        """, "6\n5\n2\n20\n")

        invalid = self.source("bits_float.vqr", """
            package main
            import (bits)
            func main() void { bits.countZeros(2.0f32); }
        """)
        diagnostic = self.process(VAQC, "check", invalid, good=False).stderr
        self.assertIn(b"bit operations require integer types", diagnostic)

    def test_slice_search_and_heap(self):
        self.hosted("""
            import (algo, core)
            func less(a, b: in i32) bool { a < b }
            func pointerLess(a, b: *const i32) bool { unsafe { *a < *b } }
            func equal(a, b: in i32) bool { a == b }
            func positive(value: in i32) bool { value > 0 }
            func main() !void {
                var values = [_]i32{7, 3, 2, 3, 4};
                var key = 3;
                io.println(algo.allOf(values[:], positive))!;
                io.println(algo.anyOf(values[:], positive))!;
                io.println(algo.noneOf(values[:], positive))!;
                io.println(algo.countIf(values[:], positive))!;
                io.println(algo.count(values[:], raw key))!;
                io.println(algo.find(values[:], raw key).unwrap())!;
                io.println(algo.findLast(values[:], raw key).unwrap())!;
                io.println(algo.findIf(values[:], positive).unwrap())!;
                var missing = algo.findIfNot(values[:], positive);
                io.println(core.isNone(missing))!;
                algo.heapify(values[:], less);
                io.println(algo.isHeap(values[:], less))!;
                algo.popHeap(values[:], less);
                io.println(values[4])!;
                algo.pushHeap(values[:], less);
                io.println(values[0])!;
                algo.sortHeap(values[:], less);
                io.println(algo.isSorted(values[:], less))!;
                lo, hi := algo.equalRange(values[:], raw key, pointerLess);
                io.println(lo)!; io.println(hi)!;
                io.println(algo.lowerBound(values[:], raw key, pointerLess))!;
                io.println(algo.upperBound(values[:], raw key, pointerLess))!;
                io.println(algo.binarySearch(values[:], raw key, pointerLess).unwrap())!;
                io.println(algo.adjacentFind(values[:], equal).unwrap())!;
                algo.rotate(values[:], 2);
                io.println(values[4])!;
                algo.reverse(values[:]);
                io.println(values[0])!;
                offset := -1;
                descending := [offset](a, b: in i32) bool => a * offset < b * offset;
                algo.sortBy(values[:], move(descending));
                io.println(values[0])!;
                algo.sort(values[:]);
                io.println(values[0])!;
            }
        """, "true\ntrue\nfalse\n5\n2\n1\n3\n0\ntrue\ntrue\n7\n7\ntrue\n1\n3\n1\n3\n1\n1\n3\n3\n7\n2\n")

    def test_atomic_orders_and_target_capability(self):
        source = self.source("atomics.vqr", """
            import (atomic, core, io)
            const supported = atomic.isAlwaysLockFree<u32>();
            func main() !void {
                var value = atomic.Atomic<i32>.new(1);
                io.println(supported)!;
                io.println(value.fetchAdd#(2, atomic.Order.AcqRel))!;
                io.println(value.load(atomic.Order.Acquire))!;
                var exchanged = value.compareExchange#(3, 7, atomic.Order.AcqRel, atomic.Order.Acquire);
                io.println(exchanged.old)!; io.println(exchanged.exchanged)!;
                var rejected = value.compareExchange#(3, 8);
                io.println(rejected.old)!; io.println(rejected.exchanged)!;
                var weakRejected = value.compareExchangeWeak#(3, 8);
                io.println(weakRejected.old)!; io.println(weakRejected.exchanged)!;
                io.println(value.fetchSub#(1))!;
                io.println(value.fetchOr#(8))!;
                io.println(value.fetchAnd#(11))!;
                io.println(value.fetchXor#(1))!;
                io.println(value.fetchMax#(-5))!;
                io.println(value.fetchMin#(-4))!;
                io.println(value.load())!;
                io.println(atomic.Atomic<i32>.intoInner(move(value)))!;
                var flag = atomic.AtomicFlag(false);
                io.println(flag.testAndSet#())!;
                io.println(flag.test())!;
                flag.clear#(atomic.Order.Release);
                io.println(flag.test(atomic.Order.Acquire))!;
                n := 19;
                var slot = atomic.AtomicPtr<i32>.new(null);
                var empty = slot.swap#(raw n);
                io.println(core.isNone(empty))!;
                io.println(*slot.load().unwrap())!;
                var removed = slot.compareExchange#(raw n, null);
                io.println(*removed.old.unwrap())!; io.println(removed.exchanged)!;
                var stillEmpty = slot.compareExchange#(raw n, raw n);
                io.println(stillEmpty.old == null)!; io.println(stillEmpty.exchanged)!;
                atomic.compilerFence(atomic.Order.Acquire);
                atomic.fence(atomic.Order.SeqCst);
                io.println(atomic.supportedWidths().len())!;
            }
        """)
        self.process(VAQC, source, "-o", "atomic-test")
        self.assertEqual(self.process("./atomic-test").stdout.decode(),
                         "true\n1\n3\n3\ntrue\n7\nfalse\n7\nfalse\n7\n6\n14\n10\n11\n11\n-4\n-4\nfalse\ntrue\nfalse\ntrue\n19\n19\ntrue\ntrue\nfalse\n4\n")
        bare = self.source("bare.vqr", """
            import (atomic)
            export "C" func update(p: *atomic.Atomic<u32>) u32 {
                p.fetchAdd#(1, atomic.Order.SeqCst)
            }
        """)
        flags = ("--target", "thumbv7m-none-eabi", "--cpu", "cortex-m3", "--profile", "freestanding")
        self.process(VAQC, bare, *flags, "--emit=obj", "-O2", "-o", "bare.o")
        self.assertEqual(self.process("llvm-nm", "-u", "bare.o").stdout, b"")
        bare.write_text("import (atomic) func unsupported() void { x := atomic.Atomic<u64>(0); }")
        result = self.process(VAQC, "check", bare, *flags, good=False)
        self.assertIn(b"does not support native atomics", result.stderr)
        invalid = self.source("invalid.vqr", """
            import (atomic)
            func main() i32 {
                var x = atomic.Atomic<i32>(1);
                x.load(atomic.Order.Release)
            }
        """)
        self.process(VAQC, invalid, "-o", "invalid")
        self.assertLess(self.process("./invalid", good=False).returncode, 0)

    def test_atomic_value_parameters_require_copyable_payload(self):
        definitions = """
            import (atomic)
            class Owner {
                #copy: disabled
                var value: i32;
                pub init(value: i32) : value(value) {}
            }
        """
        for ctor in ("atomic.Atomic<Owner>(Owner(1))",
                     "atomic.CompareExchange<Owner>(Owner(1), false)"):
            with self.subTest(ctor=ctor):
                source = self.source("noncopy.vqr", definitions +
                                     f"func main() void {{ value := {ctor}; }}")
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(b"does not satisfy Copyable", result.stderr)

        source = self.source("no-move.vqr", definitions + """
            func main() i32 {
                var value = atomic.Atomic<i32>(42);
                atomic.Atomic<i32>.intoInner(value)
            }
        """)
        result = self.process(VAQC, "check", source, good=False)
        self.assertIn(b"move parameter requires 'move object'", result.stderr)

        self.hosted(definitions + """
            func main() !void {
                var owner = Owner(1);
                var slot = atomic.AtomicPtr<Owner>.new(null);
                slot.store#(raw owner);
                var result = slot.compareExchange#(raw owner, null);
                io.println(result.exchanged && result.old != null && slot.load() == null)!;
            }
        """, "true\n")

    def test_binary_endianness_and_cursor(self):
        self.hosted("""
            import (binary, core)
            func main() !void {
                var bytes = [32]u8{0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0};
                var writer = binary.Writer(bytes[:], binary.Endian.Big);
                writer.writeU16#(258)!;
                writer.writeI32#(-6)!;
                writer.writeF64#(-0.5)!;
                writer.writeVarUint#(300)!;
                writer.writeVarInt#(-3)!;
                writer.writeU8#(3)!;
                var payload = [_]u8{31, 32, 33};
                writer.writeBytes#(payload[:])!;
                io.println(writer.position())!;
                var reader = binary.Reader(writer.written(), binary.Endian.Big);
                io.println(bytes[0])!; io.println(bytes[1])!;
                io.println(reader.readU16#()!)!;
                io.println(reader.readI32#()!)!;
                io.println(reader.readF64#()!)!;
                io.println(reader.readVarUint#()!)!;
                io.println(reader.readVarInt#()!)!;
                var rejected = reader.readLengthPrefixed#(2);
                io.println(core.isErr(rejected))!;
                io.println(reader.position())!;
                var payloadRead = reader.readLengthPrefixed#(3)!;
                io.println(payloadRead[2])!;
                var end = reader.readU8#();
                io.println(core.isErr(end))!;
                reader.seek#(0)!;
                io.println(reader.readI8#()!)!;
                var small = [_]u8{8};
                var failedWrite = binary.writeVarUint(300, small[:]);
                io.println(core.isErr(failedWrite))!;
                io.println(small[0])!;
                var invalid = [_]u8{128, 0};
                var bad = binary.readVarUint(invalid[:]);
                io.println(core.isErr(bad))!;
                var value = binary.u32ToBytes(0x01020304u32, binary.Endian.Little);
                io.println(value[0])!;
                io.println(binary.readU32(value[:], binary.Endian.Little)!)!;
                binary.writeF32(value[:], 1.25f32, binary.Endian.Native)!;
                io.println(binary.readF32(value[:], binary.Endian.Native)!)!;
                io.println(binary.zigZagDecode(binary.zigZagEncode(bitCast<i64>(0x8000000000000000u64))))!;
            }
        """, "21\n1\n2\n258\n-6\n-0.5\n300\n-3\ntrue\n17\n33\ntrue\n1\ntrue\n8\ntrue\n4\n16909060\n1.25\n-9223372036854775808\n")

    def test_comptime_nominal_types_and_members(self):
        self.hosted("""
            import (core)
            comptime const size: usize = 3;
            type Buffer<T, comptime N: usize> = [N]T;
            class Sized<T: Copyable, comptime N: usize> {
                pub var data: Buffer<T, N>;
                pub init(data: Buffer<T, N>) : data(move(data)) {}
                pub method len() usize { N }
                pub method tail() [1]T { [1]T{data[N - 1]} }
                comptime if N == 3 {
                    pub method marker() i32 { 3 }
                } else {
                    pub method marker() i32 { 1 }
                    pub var different: MissingType = invalid;
                }
            }
            class Selection<comptime Enabled: bool> {
                comptime if Enabled {
                    pub static func selected() i32 { 10 }
                } else {
                    pub static func selected() i32 { 20 }
                }
            }
            enum Code<comptime N: usize> {
                Well = N,
                Next,
            }
            func length<T: Copyable, comptime N: usize>(value: *const Sized<T, N>) usize { N }
            func main() !void {
                var one = Sized<i32, size>([_]i32{1, 2, 3});
                var two = Sized<i32, (1 + 2)>([_]i32{6, 7, 8});
                one = move(two);
                io.println(length(raw one))!;
                io.println(one.len())!;
                io.println(one.marker())!;
                io.println(one.tail()[0])!;
                io.println(Selection<true>.selected())!;
                io.println(Selection<false>.selected())!;
                var code = Code<4>.fromInt(5);
                var missing = Code<4>.fromInt(6);
                io.println(core.isSome(code))!;
                io.println(core.isNone(missing))!;
            }
        """, "3\n3\n3\n8\n10\n20\ntrue\ntrue\n")

    def test_once_lock_consumes_move_only_factory(self):
        self.hosted("""
            import (cell)
            error Attempt { Failed }
            class Item {
                #copy: disabled
                pub var id: i32;
                pub deinit() { io.println(id)! catch {}; }
            }
            func main() !void {
                var once = cell.OnceLock<i32>.new();
                var first = Item{id: 1};
                var rejected = [move first]() !i32 => {
                    io.println(first.id + 10)!;
                    Attempt.Failed
                };
                const fallback: i32 = 0;
                once.getOrTryInitOwned#(move(rejected))! catch (reason) {
                    if reason != Attempt.Failed { panic("unexpected error"); }
                    raw fallback
                };
                var second = Item{id: 2};
                var accepted = [move second]() i32 => second.id + 20;
                io.println(unsafe { *once.getOrInitOwned#(move(accepted)) })!;
                var third = Item{id: 3};
                var unused = [move third]() i32 => third.id + 30;
                io.println(unsafe { *once.getOrInitOwned#(move(unused)) })!;
            }
        """, "11\n1\n2\n22\n3\n22\n", "-O2")

    def test_cell_storage_accepts_explicitly_moved_values(self):
        self.hosted("""
            import (cell)
            class Item {
                #copy: disabled
                pub var id: i32;
            }
            func main() !void {
                var first = Item{id: 1};
                var second = Item{id: 2};
                var once = cell.OnceCell<Item>.new();
                if once.set#(move(first)) != null { panic("initial value rejected"); }
                var rejected = once.set#(move(second)).unwrap();
                io.println(rejected.id)!;
                var taken = once.take#().unwrap();
                io.println(taken.id)!;
                var locked = cell.OnceLock<Item>.new();
                if locked.set#(move(taken)) != null { panic("lock value rejected"); }
                var unused = locked.set#(move(rejected)).unwrap();
                io.println(unused.id)!;
                var slot = cell.UnsafeCell<Item>.new(move(unused));
                io.println(unsafe { (*slot.get#()).id })!;
            }
        """, "2\n1\n2\n2\n", "-O2")

    def test_scope_guard_owns_move_only_callback(self):
        self.hosted("""
            import (mem)
            class Item {
                #copy: disabled
                pub var id: i32;
                pub deinit() { io.println(id)! catch {}; }
            }
            func guard<F: func#() void + Movable>(callback: move F) mem.ScopeGuard<F> {
                mem.ScopeGuard<F>(move(callback))
            }
            func main() void {
                var item = Item{id: 7};
                var callback = [move item]() void => { io.println(item.id + 10)! catch {}; };
                var cleanup = guard(move(callback));
                cleanup.runNow#();
                cleanup.runNow#();
            }
        """, "17\n7\n", "-O2")

    def test_raw_storage_and_fixed_vector(self):
        self.hosted("""
            import (coll, core, mem, meta)
            class Probe {
                var number: i32;
                pub init(number: i32) : number(number) {}
                pub method id() i32 { number }
                pub deinit() { io.println(number)! catch {}; }
            }
            func even(n: *const i32) bool { *n % 2 == 0 }
            func cleanup<F: func#() void + Movable + Copyable>(callback: F) mem.ScopeGuard<F> {
                mem.ScopeGuard<F>(move(callback))
            }
            func main() !void {
                io.println(meta.sizeOf<mem.MaybeUninit<[5]u32>>() == meta.sizeOf<[5]u32>())!;
                io.println(meta.alignOf<mem.MaybeUninit<u64>>() == meta.alignOf<u64>())!;
                var empty = coll.FixedVec<i32, 0>();
                switch empty.tryPush#(3) {
                    coll.PushResult.Full(value) => io.println(value)!,
                    _ => panic("zero capacity"),
                }
                var numbers = coll.FixedVec<i32, 4>();
                numbers.push#(1); numbers.push#(2); numbers.push#(4);
                numbers.insert#(2, 6);
                numbers.retain#(even);
                io.println(numbers.len())!;
                io.println(numbers.asConstSlice()[1])!;
                var alias = numbers.getPtr#(2).unwrap();
                *alias = 8;
                var cursor = coll.FixedVec<i32, 4>.intoIter(move(numbers));
                io.println(cursor.nextBack#().unwrap())!;
                io.println(cursor.next#().unwrap())!;
                io.println(cursor.next#().unwrap())!;
                var end = cursor.next#();
                io.println(core.isNone(end))!;
                {
                    var probes = coll.FixedVec<Probe, 2>();
                    probes.push#(Probe(11)); probes.push#(Probe(12));
                    switch probes.push#(Probe(13)) {
                        coll.PushResult.Full(value) => io.println(value.id())!,
                        _ => panic("capacity"),
                    }
                    var first = probes.remove#(0).unwrap();
                    io.println(first.id())!;
                }
                var slot = mem.MaybeUninit<Probe>.uninit();
                unsafe { slot.write#(Probe(21)); slot.assumeInitDrop#(); }
                var manually = mem.ManuallyDrop<Probe>.new(Probe(22));
                var extracted = mem.ManuallyDrop<Probe>.intoInner(move(manually));
                drop extracted;
                {
                    var ran = 0;
                    var callback = [ran]() void => { io.println(ran + 1)! catch {}; };
                    var guard = cleanup(move(callback));
                    io.println(guard.isArmed())!;
                    guard.runNow#();
                    guard.dismiss#();
                }
            }
        """, "true\ntrue\n3\n3\n6\n8\n2\n6\ntrue\n13\n13\n11\n11\n12\n21\n22\ntrue\n1\n")

    def test_memory_layout_transferability_and_mmio(self):
        self.hosted("""
            import (core, coll, cmp, mem, meta, mmio)
            class Node {
                var next: ?^Node;
            }
            func inspect<T: Sendable + Shareable>(value: in T) bool { true }
            func main() !void {
                var byte = mem.Layout.fromSizeAlign(1, 1)!;
                var wordLayout = mem.layout<u32>();
                var layout = byte.extend(wordLayout)!;
                io.println(layout.size())!;
                io.println(layout.align())!;
                var empty = mem.Layout.array<u64>(0)!;
                io.println(empty.size())!;
                var wrong = mem.Layout.fromSizeAlign(6, 3);
                io.println(core.isErr(wrong))!;
                var overflow = mem.Layout.array<u64>(~usize(0));
                io.println(core.isErr(overflow))!;
                var bytes = [_]u8{1, 2, 3, 4, 5, 6};
                mem.moveBytes(bytes[0..4], bytes[1..5])!;
                io.println(bytes[1])!;
                io.println(bytes[4])!;
                mem.copyBytes(bytes[1..5], bytes[0..4])!;
                io.println(bytes[0])!;
                io.println(bytes[3])!;
                io.println(mem.compareBytes(bytes[0..2], bytes[0..3]) == cmp.Ordering.Less)!;
                mem.zeroBytes(bytes[0..2]);
                io.println(bytes[1])!;
                io.println(inspect(1))!;
                io.println(meta.isSendable<^Node>())!;
                io.println(meta.isShareable<coll.FixedVec<u8, 2>>())!;
                io.println(meta.isSendable<coll.Vec<*i32>>())!;
                io.println(meta.isShareable<str>())!;
                var word: u32 = 3;
                var lhs = mmio.MmioRegion.new(mmio.addressOf(raw word), 4);
                unsafe {
                    var reg = lhs.registerAt<u32>(0)!;
                    reg.setBits#(4);
                    reg.clearBits#(2);
                    io.println(reg.read())!;
                    var invalid = lhs.registerAt<u32>(1);
                    io.println(core.isErr(invalid))!;
                    var flag = mmio.Volatile<u32>.new(raw word);
                    flag.store#(9);
                    io.println(flag.load())!;
                }
            }
        """, "8\n4\n0\ntrue\ntrue\n1\n4\n1\n4\ntrue\n0\ntrue\nfalse\ntrue\nfalse\nfalse\n5\ntrue\n9\n")
        source = self.source("mmio.vqr", """
            import (mmio)
            export "C" func update(register: *u32) void {
                unsafe { mmio.volatileStore(register, 7); }
                mmio.compilerBarrier();
                mmio.memoryBarrier();
                mmio.instructionBarrier();
            }
        """)
        self.process(VAQC, source, "--target", "thumbv7m-none-eabi", "--cpu", "cortex-m3",
                     "--profile", "freestanding", "--emit=asm", "-O2", "-o", "mmio.s")
        assembly = (self.root / "mmio.s").read_text()
        self.assertRegex(assembly, r"\bdmb\b")
        self.assertRegex(assembly, r"\bisb\b")

    def test_nested_explicit_generic_results_drive_outer_inference(self):
        self.source("types/helpers.vqr", """
            package types
            pub func identity<T: Copyable>(value: T) T { value }
            pub class Passthrough {
                pub method call<T: Copyable>(value: T) T { value }
            }
        """)
        self.hosted(r"""
            import (types as source)
            func wrap<T: Copyable>(value: T) T { value }
            func check<T: Copyable>(value: T) T {
                var instance = source.Passthrough();
                wrap(instance.call<T>(value) - source.identity<T>(T(1)))
            }
            func main() !void {
                io.println(check<f32>(8.0) == 7.0f32)!;
                io.println(check<f64>(8.0) == 7.0f64)!;
            }
        """, "true\ntrue\n")

    def test_generic_interface_methods(self):
        self.hosted(r"""
            interface Transformer<C: Copyable> {
                method apply<T: Movable + Copyable>(value: T, fallback: C) T;
                method block<comptime N: usize>(value: [N]u8) [N]u8;
                method number() i32;
            }
            class Identity {
                #implements: Transformer<i32>
                pub method apply<U: Copyable + Movable>(value: U, unused: i32) U { value }
                pub method block<comptime Count: usize>(value: [Count]u8) [Count]u8 { value }
                pub method number() i32 { 1 }
            }
            class Forward {
                #implements: Transformer<i32>
                pub embed inner: Identity;
                pub method number() i32 { 2 }
            }
            func use(value: *const Transformer<i32>) !void {
                io.println(value.apply<i16>(13, 0))!;
                io.println(value.apply<f64>(2.5, 0) == 2.5)!;
                var bytes = value.block<3>([3]u8{1, 5, 9});
                io.println(bytes[1])!;
                io.println(value.number())!;
            }
            func main() !void {
                var direct = Identity();
                var embedded = Forward{inner: Identity()};
                use(raw direct)!;
                use(raw embedded)!;
            }
        """, "13\ntrue\n5\n1\n13\ntrue\n5\n2\n")
        invalid = self.source("bad-generic-interface.vqr", """
            interface Transform { method apply<T: Copyable>(x: T) T; }
            class Bad {
                #implements: Transform
                pub method apply<U: Copyable + Movable>(x: U) U { x }
            }
        """)
        failure = self.process(VAQC, "check", invalid, good=False)
        self.assertIn(b"one public implementation", failure.stderr)

    def test_generic_interface_preserves_nested_function_move_modes(self):
        source = """
            interface Runner {
                method run<T: Copyable>(callback: func(move ^i32, T) i32, value: T) i32;
            }
            class Implementation {
                #implements: Runner
                pub method run<U: Copyable>(callback: func(MODE ^i32, U) i32, value: U) i32 { 0 }
            }
            func main() void { var implementation = Implementation(); }
        """
        self.process(VAQC, "check", self.source("matching.vqr", source.replace("MODE", "move")))
        failure = self.process(
            VAQC, "check", self.source("mismatched.vqr", source.replace("MODE", "in")), good=False,
        )
        self.assertIn(b"one public implementation", failure.stderr)

    def test_v020_immovable_method_uses_interface_return_slot(self):
        declarations = """
            class Pinned { #move: disabled; pub var value: i32; }
            interface Factory { method build() Pinned; }
            class Maker {
                #implements: Factory;
                pub method build() Pinned { Pinned{value: 7} }
            }
        """
        for level in ("-O0", "-O2"):
            self.hosted(declarations + """
                func main() !void {
                    var maker=Maker{};
                    var direct=maker.build();
                    var erased:*const Factory=raw maker;
                    var dispatched=erased.build();
                    io.println(direct.value + dispatched.value)!;
                }
            """, "14\n", level)

    def test_interfaces_and_embedded_receivers(self):
        self.hosted("""
            import (meta)
            interface Readable<T> { method read() T; }
            interface Writable { method# write(value: i32) void; }
            interface Comparable { method same(other: *const Self) bool; }
            class Cell {
                #implements: Readable<i32>, Writable, Comparable
                var number: i32;
                pub init(number: i32) : number(number) {}
                pub method read() i32 { number }
                pub method# write(value: i32) void { number = value; }
                pub method same(other: *const Self) bool { number == other.number }
            }
            class Wrapper {
                #implements: Readable<i32>, Writable
                pub embed cell: Cell;
                pub init(n: i32) : cell(Cell(n)) {}
                pub method read() i32 { cell.read() + 1 }
                pub method# write(flag: bool) void { cell.write#(if flag { 1 } else { 0 }); }
            }
            class Outer {
                #implements: Readable<i32>
                pub embed Wrapper;
                pub init(n: i32) : Wrapper(Wrapper(n)) {}
            }
            class Private {
                embed cell: Cell;
                pub init(n: i32) : cell(Cell(n)) {}
                pub method inside() i32 { read() }
            }
            func statically<T: Readable<i32> + Copyable>(target: *const T) i32 { target.read() }
            func dynamically(target: *const Readable<i32>) i32 {
                var restored = target;
                var call = [target]() i32 => target.read();
                if target == restored { call() } else { 0 }
            }
            func mutate(target: *Writable) void { target.write#(88); }
            func main() !void {
                var wrapper = Wrapper(11);
                io.println(statically(raw wrapper))!;
                io.println(dynamically(raw wrapper))!;
                wrapper.write#(44);
                io.println(wrapper.cell.read())!;
                wrapper.write#(false);
                io.println(wrapper.read())!;
                mutate(raw wrapper);
                io.println(wrapper.read())!;
                var outer = Outer(31);
                io.println(outer.read())!;
                io.println(dynamically(raw outer))!;
                var secret = Private(9);
                io.println(secret.inside())!;
                var a = Cell(5);
                var b = Cell(5);
                io.println(a.same(raw b))!;
                io.println(meta.hasInterface<Outer, Readable<i32>>())!;
                io.println(meta.hasInterface<Private, Readable<i32>>())!;
            }
        """, "12\n12\n44\n1\n89\n32\n32\n9\ntrue\ntrue\nfalse\n")
        cases = (
            ("interface Read { method# read() i32; } class Missing { #implements: Read\n }",
             "public implementation"),
            ("interface Read { method read() i32; } class Cell { #implements: Read\n "
             "pub method# read() i32 { 1 } }", "public implementation"),
            ("class Base { pub method value() i32 { 1 } } class Bad { pub embed base: Base; "
             "pub method value() bool { true } }", "conflicts with an embedded method"),
            ("class Base { pub method value() i32 { 1 } } class Bad { pub embed first: Base; "
             "pub embed second: Base; } func f(x: *Bad) i32 { x.value() }", "ambiguous overload"),
            ("class Base { pub method# value() i32 { 1 } } class Bad { embed privateBase: Base; } "
             "func f(x: *Bad) i32 { x.value() }", "no accessible overload"),
            ("interface Change { method# go() void; } func f(x: *const Change) void { x.go(); }",
             "no accessible overload"),
            ("interface Compare { method eq(other: *const Self) bool; } "
             "func f(a, b: *const Compare) bool { a.eq(b) }", "concrete interface"),
            ("interface Change { method# go() void; } func f(x: Change) void {}", "no by-value"),
        )
        for program, error in cases:
            with self.subTest(source=program):
                src = self.source("bad.vqr", program)
                self.assertIn(error.encode(), self.process(VAQC, "check", src, good=False).stderr)

    def test_custom_allocator_requires_explicit_admission(self):
        positive = self.source("live/main.vqr", """
            package main
            import (coll, mem)
            func main() !i32 {
                var allocator = mem.GlobalAllocator();
                {
                    var holder = unsafe { mem.AllocatorRef.fromRaw(raw allocator) };
                    var values = coll.Vec<i32>.withAllocator(holder);
                    values.push#(17)!;
                    if values[0] != 17 { return 1; }
                }
                0
            }
        """)
        for optimization in ("-O0", "-O2"):
            self.process(VAQC, "build", optimization, positive, "-o", "allocator-client")
            self.process("./allocator-client")
        for name, statement, expected in (
            ("admit", "var capability = mem.AllocatorRef.fromRaw(raw allocator);", b"E240"),
            ("construct", "var capability = mem.AllocatorRef(raw allocator);", b"E202"),
            ("empty_constructor", "var capability = mem.AllocatorRef();", b"E202"),
            ("field_constructor", "var capability = mem.AllocatorRef{address: raw allocator};", b"E200"),
            ("uninitialized", """
                var capability: mem.AllocatorRef;
                var copy = capability;
            """, b"E230"),
            ("private_field", """
                var capability = unsafe { mem.AllocatorRef.fromRaw(raw allocator) };
                var address = capability.address;
            """, b"E200"),
            ("raw_address", """
                var capability = unsafe { mem.AllocatorRef.fromRaw(raw allocator) };
                var address = capability.rawAddress();
            """, b"E240"),
            ("pass_raw", "var values = coll.Vec<i32>.withAllocator(raw allocator);", b"E202"),
            ("free", """
                var capability = unsafe { mem.AllocatorRef.fromRaw(raw allocator) };
                var layout = mem.Layout.fromSizeAlign(16, 8)! catch { return; };
                var bytes = capability.alloc(layout)! catch { return; };
                switch bytes {
                    null => {},
                    some(address) => { capability.free(address, layout); },
                }
            """, b"E240"),
        ):
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", """
                    package main
                    import (coll, mem)
                    func main() void {
                        var allocator = mem.GlobalAllocator();
                """ + statement + "}")
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(b"error[" + expected + b"]", result.stderr)

        returned = self.source("returned/main.vqr", """
            package main
            import (mem)
            func reject(address: *mem.Allocator) mem.AllocatorRef {
                mem.AllocatorRef(address)
            }
            func main() void {
                var allocator = mem.GlobalAllocator();
                var capability = reject(raw allocator);
            }
        """)
        result = self.process(VAQC, "check", returned, good=False)
        self.assertIn(b"error[E202]: no accessible overload matches", result.stderr)

    def test_custom_box_allocator_and_raw_parts(self):
        self.hosted("""
            import (core, mem)
            error Trouble { Refused, Constructor }
            class Tracker {
                #implements: mem.Allocator
                var defaultAllocator: mem.GlobalAllocator;
                pub var releases: i32;
                pub var refuse: bool;
                pub init() : defaultAllocator(mem.GlobalAllocator()), releases(0), refuse(false) {}
                pub method# alloc(layout: mem.Layout) core.ResultOptional<*u8> {
                    if refuse { return Trouble.Refused; }
                    defaultAllocator.alloc#(layout)
                }
                pub unsafe method# free(ptr: *u8, layout: mem.Layout) void {
                    releases++;
                    unsafe { defaultAllocator.free#(ptr, layout); }
                }
            }
            class Guarded {
                var number: i32;
                pub init(value: i32) !void : number(value) {
                    if value < 0 { return Trouble.Constructor; }
                }
                pub method get() i32 { number }
                pub deinit() { io.println(number)! catch {}; }
            }
            func check(allocator: mem.AllocatorRef) !i32 {
                var value = unsafe { new(*allocator.rawAddress()) i32(33) }!;
                *value
            }
            func main() !void {
                var heap = Tracker();
                {
                    var first = unsafe { new(heap) Guarded(19) }!;
                    ptr, context := Box.intoRawParts(move(first));
                    var restored = unsafe { Box<Guarded>.fromRawParts(ptr, move(context)) };
                    io.println((*restored).get())!;
                    io.println(heap.releases)!;
                }
                io.println(heap.releases)!;
                var address = raw heap;
                var failed = unsafe { new(*address) Guarded(-1) };
                io.println(core.isErr(failed))!;
                io.println(heap.releases)!;
                io.println(check(unsafe { mem.AllocatorRef.fromRaw(raw heap) })!)!;
                io.println(heap.releases)!;
                {
                    var boxed = unsafe { new(heap) Guarded(41) }!;
                    var taken = (move boxed).intoInner();
                    io.println(heap.releases)!;
                    io.println(taken.get())!;
                }
                io.println(heap.releases)!;
                heap.refuse = true;
                var disabled = unsafe { new(heap) i32(4) };
                var refused = (move disabled)! catch (e) {
                    io.println(e == Trouble.Refused)!;
                    return;
                };
                panic("allocator unexpectedly succeeded");
            }
        """,
                    "19\n0\n19\n1\ntrue\n2\n33\n3\n4\n41\n41\n4\ntrue\n")
        bare = self.source("fixed.vqr", """
            import (mem)
            export "C" func allocate(buffer: *[64]u8) c_int {
                var arena = mem.FixedBufferAllocator(unsafe { (*buffer)[:] });
                var value = (unsafe { new(arena) i32(97) })! catch { return -1; };
                *value
            }
        """)
        flags = ("--target", "thumbv7m-none-eabi", "--cpu", "cortex-m3", "--profile", "freestanding")
        self.process(VAQC, bare, *flags, "--emit=obj", "-O2", "-o", "fixed.o")
        self.assertEqual(self.process("llvm-nm", "-u", "fixed.o").stdout, b"")

    def test_custom_box_requires_explicit_allocator_contract(self):
        for name, allocator in (("owner", "allocator"), ("pointer", "raw allocator")):
            with self.subTest(allocator=name):
                source = self.source(name + "/main.vqr", """
                    package main
                    import (mem)
                    func main() !void {
                        var allocator = mem.GlobalAllocator();
                        var item = new(""" + allocator + """) i32(17)!;
                    }
                """)
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(b"error[E240]: custom Box allocator requires unsafe", result.stderr)

        implicit = self.source("implicit/main.vqr", """
            package main
            import (mem)
            func main() !void {
                var allocator = mem.GlobalAllocator();
                var address = raw allocator;
                var item = unsafe { new(address) i32(17) }!;
            }
        """)
        result = self.process(VAQC, "check", implicit, good=False)
        self.assertIn(b"error[E230]: using a raw pointer allocator requires explicit dereference", result.stderr)

    def test_simd_scalar_lanes(self):
        self.hosted("""
            import (core, simd)
            func main() !void {
                var input = [4]i32{1, 4, 3, 2};
                var a = simd.load<i32, 4>(input[:])!;
                var three = simd.Simd<i32, 4>.splat(3);
                var mask = a.compareLt(three);
                io.println(mask.countTrue())!;
                io.println(mask.any())!;
                io.println(mask.all())!;
                io.println(mask.and(mask.not()).none())!;
                io.println(mask.or(mask.not()).all())!;
                io.println(mask.xor(mask.not()).countTrue())!;
                var selected = simd.select(mask, a, three);
                io.println(simd.reduceAdd(selected))!;
                io.println(simd.reduceMul(selected))!;
                io.println(simd.reduceMin(selected))!;
                io.println(simd.reduceMax(selected))!;
                io.println(a.add(three).sub(three).mul(three).div(three).extract(1))!;
                io.println(a.min(three).reduceAdd())!;
                io.println(a.max(three).reduceAdd())!;
                var indices = [4]usize{3, 2, 1, 0};
                io.println(simd.shuffle(a, indices).extract(0))!;
                var combined = [4]usize{0, 1, 4, 6};
                io.println(simd.permute(a, three, combined).reduceAdd())!;
                var gathered = simd.gather(input[:], indices)!;
                io.println(gathered.extract(1))!;
                var badIndices = [4]usize{1, 0, 2, 4};
                var rejected = simd.scatter(input[:], badIndices, gathered);
                io.println(core.isErr(rejected))!;
                io.println(input[1])!;
                simd.store(input[:], gathered)!;
                io.println(input[0])!;
                io.println(simd.horizontalSum(input[:]))!;
                var bytes = [_]u8{0, 0, 0, 0, 0};
                unsafe {
                    var address = ptrCast<*u16>(raw bytes[1]);
                    simd.storeUnaligned<u16, 2>(address, simd.Simd<u16, 2>.splat(1000));
                    io.println(simd.loadUnaligned<u16, 2>(address).reduceAdd())!;
                }
            }
        """, "2\ntrue\nfalse\ntrue\ntrue\n4\n9\n18\n1\n3\n4\n9\n13\n2\n11\n3\ntrue\n4\n2\n10\n2000\n")

    def test_into_bytes_consumes_memory_writer_and_buffer(self):
        self.hosted("""
            import (bytes)
            func main() !void {
                var writer = io.MemoryWriter();
                writer.write#("owned".asBytes())!;
                var data = io.MemoryWriter.intoBytes(move(writer));
                writer = io.MemoryWriter();
                io.println(bytes.equal(data.asConstSlice(), "owned".asBytes()) &&
                    writer.asSlice().len() == 0)!;
                var empty = io.MemoryWriter.intoBytes(io.MemoryWriter());
                io.println(empty.isEmpty())!;

                var buffer = bytes.Buffer();
                buffer.write#("prefix".asBytes())!;
                buffer.advance#(2)!;
                var all = bytes.Buffer.intoVec(move(buffer));
                io.println(bytes.equal(all.asConstSlice(), "prefix".asBytes()))!;
            }
        """, "true\n" * 3)

        for case, statement, expected in (
            ("writer", "var bytes = io.MemoryWriter.intoBytes(writer);", b"move parameter requires 'move object'"),
            ("buffer", "var data = bytes.Buffer.intoVec(buffer);", b"move parameter requires 'move object'"),
            ("reuse", "var data = io.MemoryWriter.intoBytes(move(writer)); writer.flush()!;", b"not initialized"),
        ):
            with self.subTest(case=case):
                source = self.source(case + "/main.vqr", """
                    package main
                    import (bytes, io)
                    func main() !void {
                        var writer = io.MemoryWriter();
                        var buffer = bytes.Buffer();
                """ + statement + "}")
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(expected, result.stderr)

    def test_stream_protocols_and_partial_io(self):
        self.hosted("""
            import (core)
            class ShortReader {
                #implements: io.Reader
                var remaining: usize;
                pub init() : remaining(2) {}
                pub method# read(dst: []u8) !usize {
                    if dst.len() == 0 { return 0; }
                    if remaining == 0 { return io.IoError.WouldBlock; }
                    dst[0] = 55;
                    remaining--;
                    1
                }
            }
            class ShortWriter {
                #implements: io.Writer
                var remaining: usize;
                pub init() : remaining(3) {}
                pub method# write(src: []const u8) !usize {
                    if src.len() == 0 { return 0; }
                    if remaining == 0 { return io.IoError.Interrupted; }
                    remaining--;
                    1
                }
                pub method# flush() !void {}
            }
            func main() !void {
                var source = [_]u8{2, 4, 6, 9};
                var scratch = [_]u8{0, 0, 0, 0};
                var reader = io.MemoryReader(source[:]);
                io.println(reader.seek#(-2, io.SeekOrigin.End)!)!;
                var progress = io.readExactProgress(raw reader, scratch[:])!;
                io.println(progress.processed)!;
                io.println(progress.status == io.ReadStatus.Eof)!;
                io.println(scratch[1])!;
                reader.seek#(0, io.SeekOrigin.Start)!;
                var limited = io.limit(raw reader, 3);
                var counted = io.CountingReader(raw limited);
                io.println(io.readAtLeast(raw counted, scratch[:], 2)!)!;
                io.println(counted.count())!;
                io.println(limited.remaining())!;
                io.println(io.read(raw limited, scratch[:])!)!;
                var fixed = io.FixedWriter(scratch[0..2]);
                io.println(io.write(raw fixed, source[:])!)!;
                var full = io.write(raw fixed, source[:]);
                io.println(core.isErr(full))!;
                io.println(fixed.written()[1])!;
                var short = ShortReader();
                var partial = io.readExactProgress(raw short, scratch[:])!;
                io.println(partial.processed)!;
                io.println(partial.status == io.ReadStatus.WouldBlock)!;
                var narrow = ShortWriter();
                var interrupted = io.writeAllProgress(raw narrow, source[:])!;
                io.println(interrupted.processed)!;
                io.println(interrupted.status == io.ReadStatus.Interrupted)!;
                var first = io.MemoryReader(source[0..2]);
                var second = io.MemoryReader(source[2..4]);
                var readers = [2]*io.Reader{raw first, raw second};
                var multi = io.MultiReader(readers[:]);
                var output = io.MemoryWriter();
                var writer = io.CountingWriter(raw output);
                io.println(io.copyAll(raw multi, raw writer)!)!;
                io.println(writer.count())!;
                io.writeAll(raw output, output.asSlice())!;
                var list = io.MemoryWriter.intoBytes(move(output));
                io.println(list.len())!;
                io.println(list[7])!;
                var tiny = io.MemoryReader(source[:]);
                var oversize = io.readToEnd(raw tiny, 3);
                io.println(core.isErr(oversize))!;
                var chars = "中文".asBytes();
                var text = io.MemoryReader(chars);
                var decoded = io.readToString(raw text, 6)!;
                io.println(decoded)!;
            }
        """, "2\n2\ntrue\n9\n3\n3\n0\n0\n2\ntrue\n4\n2\ntrue\n3\ntrue\n4\n4\n8\n9\ntrue\n中文\n")

    def test_conversion_facade_declares_only_copyable_sources(self):
        source = self.source("main.vqr", """
            package main
            import (std/convert, std/core)
            type Narrow = u24;
            type Single = f32;
            func exercise<F: Copyable, U: Copyable>(fraction: F, value: U) !void {
                if convert.truncToInt<i32>(fraction)! != -2 ||
                   convert.floorToInt<i32>(fraction)! != -3 ||
                   convert.ceilToInt<i32>(fraction)! != -2 ||
                   convert.roundToInt<i32>(fraction)! != -2 {
                    panic("float-to-integer rounding changed");
                }
                if convert.narrow<u8>(value)! != 42 || convert.widen<u64>(value) != 42u64 ||
                   convert.truncBits<u8>(value) != 42 || convert.toFloat<f32>(value) != 42.0f32 {
                    panic("integer conversion changed");
                }
            }
            func replay<T, U: Copyable>(source: U) !T {
                convert.checkedCast<T, U>(source)!.unwrap()
            }
            func main() !void {
                var word: Narrow = 42;
                var fraction: Single = -2.25f32;
                exercise<Single, Narrow>(fraction, word)!;
                exercise<f64, u64>(-2.25f64, 42u64)!;
                if word != 42 || fraction != -2.25f32 { panic("source was changed"); }
                if convert.bitCast<u32>(1.0f32) != 0x3f800000u32 ||
                   convert.bitCast<f64>(0x3ff0000000000000u64) != 1.0 ||
                   replay<i16, i8>(-7i8)! != -7 { panic("representation changed"); }
                var tooWide: u32 = 256;
                var absent = convert.checkedCast<u8>(tooWide)!;
                if !core.isNone(absent) || tooWide != 256 { panic("checked failure changed"); }
            }
        """)
        self.process(VAQC, "build", source, "-o", "convert-probe")
        self.process("./convert-probe")

    def test_numeric_conversion_facade(self):
        self.hosted("""
            import (convert, core)
            comptime const floor = convert.floorToInt<i32>(-5.75)! catch 0;
            comptime const ceil = convert.ceilToInt<i32>(-5.75)! catch 0;
            func main() !void {
                io.println(floor)!;
                io.println(ceil)!;
                var x = 5.75f32;
                io.println(convert.truncToInt<i32>(x)!)!;
                io.println(convert.floorToInt<i32>(-x)!)!;
                io.println(convert.ceilToInt<i32>(x)!)!;
                var half = 2.5f64;
                io.println(convert.roundToInt<i32>(half)!)!;
                io.println(convert.roundToInt<i32>(half + 1.0)!)!;
                var nan = convert.bitCast<f64>(0x7ff8000000000001u64);
                var rejected = convert.floorToInt<i32>(nan);
                io.println(core.isErr(rejected))!;
                var max = 255u32;
                io.println(convert.narrow<u8>(max)!)!;
                io.println(convert.widen<u32>(17u8))!;
                var missing = convert.checkedCast<u8>(max + 1)!;
                io.println(core.isNone(missing))!;
                io.println(convert.toFloat<f64>(max) == 255.0)!;
                io.println(convert.fromChar('中'))!;
                io.println(convert.toChar(20013)! == '中')!;
                var surrogate = convert.toChar(0xd800);
                io.println(core.isErr(surrogate))!;
                io.println(convert.toBool(1)!)!;
                var invalidBool = convert.toBool(2);
                io.println(core.isErr(invalidBool))!;
            }
        """, "-6\n-5\n5\n-6\n6\n2\n4\ntrue\n255\n17\ntrue\ntrue\n20013\ntrue\ntrue\ntrue\ntrue\n")

    def test_checked_cast_copies_its_source_and_keeps_float_ingress(self):
        self.hosted("""
            import (convert, math)
            type Single = f32;
            type Double = f64;
            type Narrow = i24;
            func castFrom<U: Copyable, T>(value: U) !T {
                convert.checkedCast<T, U>(value)!.unwrap()
            }
            func main() !void {
                var negative: Narrow = -7;
                var positive: u64 = 9;
                var single: Single = -8.5f32;
                var double: Double = 9.25f64;
                io.println(castFrom<Narrow, Single>(negative)! == -7.0f32)!;
                io.println(convert.checkedCast<f64>(positive)!.unwrap() == 9.0f64)!;
                io.println(castFrom<Single, Double>(single)! == -8.5f64)!;
                io.println(castFrom<Double, Single>(double)! == 9.25f32)!;
                io.println(math.signbit(negative) && !math.signbit(positive))!;
                io.println(math.isFinite(-8i32) && math.signbit(single) && math.isFinite(double))!;
                var letter = '中';
                var flag = true;
                io.println(castFrom<char, char>(letter)! == letter && convert.fromChar(letter) == 20013)!;
                io.println(castFrom<bool, bool>(flag)! && flag && convert.toBool(1)!)!;
                io.println(negative == -7 && positive == 9 && single == -8.5f32 && double == 9.25f64)!;
            }
        """, "true\n" * 9)

    def test_byte_slices_patterns_and_buffer(self):
        self.hosted("""
            import (bytes, cmp, core, text)
            func main() !void {
                var source = "  aa,b,cc,  ".asBytes();
                var spaces = " ".asBytes();
                var cut = bytes.trim(source, spaces);
                io.println(bytes.startsWith(cut, "aa".asBytes()))!;
                io.println(bytes.endsWith(cut, ",".asBytes()))!;
                io.println(bytes.equal(cut, "aa,b,cc,".asBytes()))!;
                io.println(bytes.compare(cut, "z".asBytes()) == cmp.Ordering.Less)!;
                io.println(bytes.compareConstantTime(cut, "aa,b,cc,".asBytes()))!;
                io.println(bytes.compareConstantTime(cut, "ba,b,cc,".asBytes()))!;
                io.println(bytes.count(cut, 44))!;
                io.println(bytes.find(cut, 44).unwrap())!;
                io.println(bytes.findLast(cut, 44).unwrap())!;
                var pattern = bytes.BytePattern.compile("aba".asBytes())!;
                io.println(pattern.find("abbaba".asBytes()).unwrap())!;
                var fields = bytes.split(cut, ",".asBytes())!;
                for field in fields { io.println(field.len())!; }
                var split = bytes.splitOnce(cut, ",".asBytes()).unwrap();
                io.println(bytes.contains(cut, "cc".asBytes()))!;
                var repeated = bytes.repeat("hi".asBytes(), 2)!;
                var replaced = bytes.replace(repeated.asConstSlice(), "i".asBytes(), "o".asBytes())!;
                io.println(text.fromBytes(replaced.asConstSlice())!)!;
                var buffer = bytes.Buffer.withCapacity(2)!;
                buffer.write#("AB".asBytes())!;
                buffer.write#(buffer.asSlice())!;
                io.println(buffer.readByte#().unwrap())!;
                io.println(buffer.discard#(1))!;
                buffer.compact#();
                io.println(buffer.len())!;
                io.println(text.fromBytes(buffer.asSlice())!)!;
                buffer.writeByte#(67)!;
                var first = buffer.peek(2);
                io.println(first[1])!;
                var copy = bytes.Buffer.intoVec(move(buffer));
                var read = bytes.ByteReader(copy.asConstSlice());
                io.println(read.readByte#().unwrap())!;
                var short = [_]u8{0, 0};
                var out = bytes.ByteWriter(short[:]);
                io.println(out.write#(read.peek(5)))!;
                io.println(out.writeByte#(90))!;
                out.reset#();
                io.println(out.writeByte#(92))!;
                io.println(out.written()[0])!;
                io.println(bytes.isAscii("é".asBytes()))!;
            }
        """, "true\ntrue\ntrue\ntrue\ntrue\nfalse\n3\n2\n7\n3\n2\n1\n2\n0\ntrue\nhoho\n65\n1\n2\nAB\n66\n65\n2\nfalse\ntrue\n92\nfalse\n", "-O2")

    def test_standard_byte_encodings(self):
        self.hosted("""
            import (core, encoding, meta, text)
            func main() !void {
                var bytes = [_]u8{0, 31, 255};
                io.println(encoding.hexEncode(bytes[:])!)!;
                var decoded = encoding.hexDecode("00Ffff")!;
                io.println(decoded[1])!;
                var odd = encoding.hexDecode("aba");
                io.println(core.isErr(odd))!;
                var malformed = encoding.hexDecode("0g");
                io.println(core.isErr(malformed))!;
                io.println(encoding.percentEncode("a+/ 😀".asBytes(), "/".asBytes())!)!;
                var unescaped = encoding.percentDecode("%E4%B8%AD+%2F")!;
                io.println(text.fromBytes(unescaped.asConstSlice())!)!;
                var high = [_]u8{0xe9};
                io.println(encoding.latin1Decode(high[:])!)!;
                var wrongAscii = encoding.asciiDecode(high[:]);
                io.println(core.isErr(wrongAscii))!;
                var latin = encoding.latin1Encode("é")!;
                io.println(latin[0])!;
                var utf16 = encoding.utf16Encode("中😀", meta.Endian.Little)!;
                io.println(utf16.len())!;
                io.println(utf16[0])!;
                io.println(encoding.utf16Decode(utf16.asConstSlice(), meta.Endian.Little)!)!;
                var big = encoding.utf16Encode("😀", meta.Endian.Big)!;
                io.println(big[0])!;
                io.println(encoding.utf16Decode(big.asConstSlice(), meta.Endian.Big)!)!;
                var broken = [_]u8{0xd8, 0x00};
                var rejected = encoding.utf16Decode(broken[:], meta.Endian.Big);
                io.println(core.isErr(rejected))!;
                var overlong = [_]u8{0xc0, 0x80};
                var invalid = encoding.utf8Validate(overlong[:]);
                io.println(core.isErr(invalid))!;
                var opts = encoding.Base64Options(encoding.Base64Alphabet.Standard, true, 0, false);
                io.println(encoding.base64EncodedLen(4)!)!;
                io.println(encoding.base64Encode("f".asBytes(), opts)!)!;
                io.println(encoding.base64Encode("fo".asBytes(), opts)!)!;
                io.println(encoding.base64Encode("foo".asBytes(), opts)!)!;
                var base = encoding.base64Decode("Zm9v", opts)!;
                io.println(text.fromBytes(base.asConstSlice())!)!;
                var noncanonical = encoding.base64Decode("Zh==", opts);
                io.println(core.isErr(noncanonical))!;
                opts.alphabet = encoding.Base64Alphabet.UrlSafe;
                opts.padding = false;
                opts.lineWidth = 0;
                var sample = [_]u8{255};
                io.println(encoding.base64Encode(sample[:], opts)!)!;
                var url = encoding.base64Decode("_w", opts)!;
                io.println(url[0])!;
                var streaming = encoding.Utf8Decoder();
                var leading = [_]u8{0xe4};
                var suffix = [_]u8{0xb8, 0xad};
                streaming.push#(leading[:])!;
                var unfinished = streaming.finish();
                io.println(core.isErr(unfinished))!;
                streaming.push#(suffix[:])!;
                streaming.finish()!;
                io.println(streaming.offset())!;
                streaming.reset#();
                io.println(streaming.offset())!;
                var decoder = encoding.Utf16Decoder(meta.Endian.Little);
                for i in usize(0)..utf16.len() {
                    decoder.feed#(utf16.asConstSlice()[i..i+1])!;
                }
                io.println(decoder.finish#()!)!;
                opts.alphabet = encoding.Base64Alphabet.Standard;
                opts.padding = true; opts.lineWidth = 4; opts.ignoreWhitespace = true;
                var wrapped = encoding.base64Encode("foobar".asBytes(), opts)!;
                io.println(wrapped)!;
                var recovered = encoding.base64Decode(wrapped, opts)!;
                io.println(text.fromBytes(recovered.asConstSlice())!)!;
            }
        """, "001fff\n255\ntrue\ntrue\na%2B/%20%F0%9F%98%80\n中+/\né\ntrue\n233\n6\n45\n中😀\n216\n😀\ntrue\ntrue\n8\nZg==\nZm8=\nZm9v\nfoo\ntrue\n_w\n255\ntrue\n3\n0\n中😀\nZm9v\nYmFy\nfoobar\n")

    def test_parsing_boundaries_and_utf8_cursor(self):
        self.hosted("""
            import (convert, parse)
            func wrapped(value: str) !u16 { parse.parseHex<u16>(value) }
            func main() !void {
                io.println(parse.parseInt<i8>("-128", 10)!)!;
                io.println(parse.parseInt<i8>("128", 10)! catch i8(91))!;
                io.println(parse.parseInt<i8>("-129", 10)! catch i8(92))!;
                io.println(parse.parseUint<u8>("-0", 10)! catch u8(93))!;
                io.println(parse.parseInt<i64>("-9223372036854775808", 10)!)!;
                var top = parse.parseUint<u128>("340282366920938463463374607431768211455", 10)!;
                var bottom = parse.parseInt<i128>("-170141183460469231731687303715884105728", 10)!;
                io.println(top == ~u128(0))!;
                io.println(convert.bitCast<u128, i128>(bottom) == (1u128 << 127))!;
                var overflow = parse.parseUint<u128>("340282366920938463463374607431768211456", 10)!
                               catch u128(73);
                io.println(overflow == 73)!;
                var prefix = parse.parseIntPrefix<i32>("+Z0𐐷", 36)!;
                io.println(prefix.value)!;
                io.println(prefix.consumed)!;
                io.println(parse.parseInt<i32>("1a", 10)! catch i32(94))!;
                io.println(parse.parseInt<i32>("1", 1)! catch i32(95))!;
                io.println(parse.parseWith<u16, func(str) !u16>("0x1a", wrapped)!)!;
                io.println(parse.parseBinary<u16>("0B1011")!)!;
                io.println(parse.parseOctal<i16>("-0o17")!)!;
                io.println(parse.isInt("+Aabc", 16))!;
                io.println(parse.isInt(" 3", 10))!;
                io.println(parse.parseBool("true")!)!;
                io.println(convert.fromChar(parse.parseChar("𐐷")!))!;
                var cursor = parse.Cursor("\u2003中𝄞+abc");
                cursor.skipWhitespace#();
                io.println(cursor.offset())!;
                var mark = cursor.mark();
                io.println(cursor.consumeString#("中𝄞"))!;
                io.println(cursor.remaining())!;
                cursor.reset#(mark);
                io.println(convert.fromChar(cursor.next#().unwrap()))!;
                io.println(cursor.offset())!;
                for field in parse.splitFields("  α\u00a0 β \t中 ") { io.println(field)!; }
            }
        """, "-128\n91\n92\n93\n-9223372036854775808\ntrue\ntrue\ntrue\n1260\n3\n94\n95\n26\n11\n-15\ntrue\nfalse\ntrue\n66615\n3\ntrue\n+abc\n20013\n6\nα\nβ\n中\n")
        source = self.source("bare.vqr", """
            import (parse)
            export "C" func read_number(data: u8, radix: u8) i32 {
                if data == 0 { return 0; }
                parse.parseInt<i32>("ABC123!", radix)! catch i32(-1)
            }
        """)
        self.process(VAQC, source, "--target", "thumbv7m-none-eabi", "--cpu", "cortex-m3",
                     "--profile", "freestanding", "--emit=obj", "-O2", "-o", "bare.o")
        self.assertEqual(self.process("llvm-nm", "-u", "bare.o").stdout, b"")

    def test_ref_cell_moves_owned_replacements_and_contents(self):
        self.hosted("""
            import (cell)
            func main() !void {
                var first = new i32(7)!;
                var storage = cell.RefCell<^i32>.new(move(first));
                var old = storage.replace#(new i32(8)!)!;
                io.println(*old)!;
                var final = cell.RefCell<^i32>.intoInner(move(storage));
                io.println(*final)!;
            }
        """, "7\n8\n")
        for line in ("cell.RefCell<^i32>.new(owner);",
                     "storage.replace#(owner)!;",
                     "cell.RefCell<^i32>.intoInner(storage);"):
            with self.subTest(line=line):
                source = self.source("implicit_ref_cell_move.vqr", """
                    import (cell)
                    func main() !void {
                        var owner = new i32(2)!;
                        var storage = cell.RefCell<^i32>.new(new i32(17)!);
                        """ + line + """
                    }
                """)
                self.process(VAQC, "check", source, good=False)

    def test_cells_and_borrow_guards(self):
        self.hosted("""
            import (cell, core, meta)
            error Failure { Once }
            class Pair {
                pub var number: i32;
                pub var marker: i32;
            }
            func view(ptr: *const Pair) *const i32 { raw ptr.number }
            func edit(ptr: *Pair) *i32 { raw ptr.number }
            func twelve() i32 { 12 }
            func makeLazy<F: func#() !i32 + Movable + Copyable>(callback: F) cell.Lazy<i32, F> {
                cell.Lazy<i32, F>(move(callback))
            }
            func main() !void {
                var small = cell.Cell<i32>.new(2);
                var triple = (value: i32) i32 => value * 3;
                small.update#(triple);
                io.println(small.replace#(4))!;
                io.println(cell.Cell<i32>.intoInner(move(small)))!;
                var storage = cell.RefCell<Pair>.new(Pair{number: 7, marker: 9});
                {
                    var borrowed = storage.borrow#()!;
                    var leaf = borrowed.map<i32>(view);
                    io.println(*leaf.get())!;
                    var conflict = storage.borrowMut#();
                    io.println(core.isErr(conflict))!;
                }
                {
                    var borrowed = storage.borrowMut#()!;
                    var leaf = cell.BorrowMut<Pair>.map<i32>(move(borrowed), edit);
                    var x = leaf.get#();
                    *x = 20;
                    var conflict = storage.tryBorrow#();
                    io.println(core.isNone(conflict))!;
                }
                var pair = cell.RefCell<Pair>.intoInner(move(storage));
                io.println(pair.number)!;
                var once = cell.OnceCell<i32>.new();
                io.println(*once.getOrInit#(twelve))!;
                io.println(once.set#(17).unwrap())!;
                io.println(once.take#().unwrap())!;
                var tried = 0;
                {
                    var fail = [ref# tried]() !i32 => { tried++; Failure.Once };
                    var failed = once.getOrTryInitMut#(mut fail);
                    io.println(core.isErr(failed))!;
                }
                {
                    var succeed = [ref# tried]() !i32 => { tried++; 21 };
                    io.println(*once.getOrTryInitMut#(mut succeed)!)!;
                }
                if tried != 2 { panic("once retry did not call the factory"); }
                var callback = [tried]() !i32 => {
                    tried++;
                    if tried != 3 { panic("lazy callback ran more than once"); }
                    21
                };
                var lazy = makeLazy(move(callback));
                io.println(*lazy.force#()!)!;
                io.println(*lazy.force#()!)!;
                io.println(tried + 1)!;
                var locked = cell.OnceLock<i32>.new();
                var callbackFail = () !i32 => Failure.Once;
                var lockFailure = locked.getOrTryInit#(callbackFail);
                io.println(core.isErr(lockFailure))!;
                io.println(*locked.getOrInit#(twelve))!;
                io.println(locked.set#(4).unwrap())!;
                io.println(*locked.get().unwrap())!;
                io.println(meta.isShareable<cell.OnceLock<i32>>())!;
                io.println(meta.isShareable<cell.RefCell<i32>>())!;
                var unsafeCell = cell.UnsafeCell<i32>.new(5);
                unsafe { *unsafeCell.get#() = 11; io.println(*unsafeCell.get#())!; }
            }
        """,
                    "6\n4\n7\ntrue\ntrue\n20\n12\n17\n12\ntrue\n21\n21\n21\n3\ntrue\n12\n4\n12\ntrue\nfalse\n11\n")

    def test_once_cell_borrows_factory_for_retry_and_skips_published_value(self):
        self.hosted("""
            import (cell, result)
            error Failure { Retry }
            class Resource {
                #copy: disabled
                pub var label: i32;
                deinit() { io.println(label)! catch {}; }
            }
            func reject() !i32 { Failure.Retry }
            func accept() !i32 { 27 }
            func main() !void {
                var storage = cell.OnceCell<i32>.new();
                var calls = 0;
                {
                    var held = Resource{label: 71};
                    var make = [ref# calls, move held]() !i32 => {
                        if held.label != 71 { panic("initializer was consumed"); }
                        calls++;
                        if calls == 1 { return Failure.Retry; }
                        41
                    };
                    var failed = storage.getOrTryInitMut#(mut make);
                    if result.errorOf(failed).unwrap() != Failure.Retry || storage.get() != null {
                        panic("failed initializer was published");
                    }
                    var first = storage.getOrTryInitMut#(mut make)!;
                    var again = storage.getOrTryInitMut#(mut make)!;
                    if first != again || unsafe { *again } != 41 {
                        panic("the initialized value changed");
                    }
                }
                io.println(calls)!;

                var legacy = cell.OnceCell<i32>.new();
                var legacyFailure = legacy.getOrTryInit#(reject);
                if result.errorOf(legacyFailure).unwrap() != Failure.Retry { panic("legacy retry"); }
                var legacyFirst = legacy.getOrTryInit#(accept)!;
                if legacy.getOrTryInit#(reject)! != legacyFirst || unsafe { *legacyFirst } != 27 {
                    panic("legacy factory should not run when ready");
                }

                var reentrant = cell.OnceCell<i32>.new();
                var address = raw reentrant;
                var make = [address]() !i32 => {
                    // Deliberately re-enter this local cell through a raw alias.
                    // The inner callback must never run while initialization is active.
                    var forbidden = () !i32 => { panic("ran a recursive initializer"); };
                    var rejected = unsafe { (*address).getOrTryInitMut#(mut forbidden) };
                    if result.errorOf(rejected).unwrap() != cell.CellError.RecursiveInitialization {
                        panic("missed recursive initialization");
                    }
                    if unsafe { (*address).set#(7) }.unwrap() != 7 ||
                       unsafe { (*address).take#() } != null {
                        panic("an operation bypassed the initialization guard");
                    }
                    23
                };
                var published = reentrant.getOrTryInitMut#(mut make)!;
                io.println(unsafe { *published })!;

                {
                    var ownedValue = cell.OnceCell<Resource>.new();
                    var make = () !Resource => Resource{label: 17};
                    var published = ownedValue.getOrTryInitMut#(mut make)!;
                    if unsafe { (*published).label } != 17 { panic("lost the published owner"); }
                }
            }
        """, "71\n2\n23\n17\n", "-O2")
        source = self.source("moved_factory/main.vqr", """
            import (cell)
            func f() !void {
                var seen = 0;
                var stored = cell.OnceCell<i32>.new();
                var make = [ref# seen]() !i32 => { seen++; seen };
                stored.getOrTryInitMut#(mut move(make))!;
            }
        """)
        diagnostic = self.process(VAQC, "check", source, good=False).stderr
        self.assertIn(b"name its whole local environment", diagnostic)

    def test_once_lock_publishes_once_across_native_threads(self):
        source = self.source("once.vqr", '''
            import (atomic, cell, core)
            class State {
                pub var hits: atomic.Atomic<i32>;
                pub var once: cell.OnceLock<i32>;
                pub init() : hits(atomic.Atomic<i32>(0)), once(cell.OnceLock<i32>.new()) {}
            }
            export "C" func make_state() *State {
                var state = (new State())! catch { panic("allocation failed"); };
                Box.intoRaw(move(state))
            }
            export "C" func read_state(state: *State) c_int {
                var initializer = [state]() i32 => {
                    state.hits.fetchAdd#(1);
                    97
                };
                *state.once.getOrInit#(move(initializer))
            }
            export "C" func init_count(state: *State) c_int { state.hits.load() }
            export "C" func free_state(state: *State) void {
                var handle = unsafe { Box<State>.fromRaw(state) };
                drop handle;
            }
        ''')
        client = self.source("once.c", '''
            #include <pthread.h>
            #include <stdatomic.h>
            #include <sched.h>
            struct State;
            extern struct State *make_state(void);
            extern int read_state(struct State *);
            extern int init_count(struct State *);
            extern void free_state(struct State *);
            static _Atomic int start;
            static void *worker(void *ptr) {
                while (!atomic_load_explicit(&start, memory_order_acquire)) sched_yield();
                if (read_state(ptr) == 97) return 0;
                return ptr;
            }
            int main(void) {
                struct State *state = make_state();
                pthread_t threads[8];
                for (int i = 0; i != 8; ++i)
                    if (pthread_create(&threads[i], 0, worker, state)) return 1;
                atomic_store_explicit(&start, 1, memory_order_release);
                for (int i = 0; i != 8; ++i) {
                    void *failed = 0;
                    if (pthread_join(threads[i], &failed) || failed) return 2;
                }
                int count = init_count(state);
                free_state(state);
                return count != 1;
            }
        ''')
        self.process(VAQC, source, "--emit=obj", "-O2", "-o", "once.o")
        self.process("cc", client, "once.o", "-pthread", "-o", "thread-client")
        self.process("./thread-client")

    def test_native_thread_move_join_and_cooperative_stop(self):
        self.hosted('''
            import (meta, thread)
            error WorkError { Rejected }
            class Record {
                #copy: disabled
                pub var value: i32;
            }
            func main() !void {
                var mainId = thread.currentId().value;
                var worker = [mainId]() !i32 => {
                    if thread.currentId().value == mainId { return WorkError.Rejected; }
                    for !thread.stopRequested() { thread.yieldNow(); }
                    42
                };
                var job = thread.Thread<i32>.spawn(move(worker))!;
                io.println(job.id().value != mainId)!;
                io.println(job.isFinished())!;
                job.requestStop();
                io.println(job.join#()!)!;
                io.println(job.join#()! catch i32(-2))!;
                var transfer = Record{value: 17};
                var owner = [move transfer]() Record => move(transfer);
                var ownership = thread.Thread<Record>.spawnOwned(move(owner))!;
                var result = ownership.join#()!;
                io.println(result.value)!;
                var fail = () !i32 => WorkError.Rejected;
                var failure = thread.Thread<i32>.spawn(fail)!;
                io.println(failure.join#()! catch (reason) {
                    if reason == WorkError.Rejected { i32(-3) } else { i32(-4) }
                })!;
                const noResult: func() void = () void => {};
                var finished = thread.spawn<void, func() void>(noResult)!;
                finished.join#()!;
                var abandoned = thread.Thread<void>.spawn(noResult)!;
                abandoned.detach#();
                io.println(thread.cpuCount() > 0)!;
                io.println(meta.isSendable<thread.Thread<Record>>())!;
                io.println(thread.stopRequested())!;
            }
        ''', 'true\nfalse\n42\n-2\n17\n-3\ntrue\ntrue\nfalse\n')
        source = self.source("borrowed.vqr", '''
            import (thread)
            func launch() !void {
                var counter = 0;
                var callback = [ref counter]() i32 => counter;
                var worker = thread.Thread<i32>.spawn(move(callback))!;
            }
        ''')
        result = self.process(VAQC, "check", source, good=False)
        self.assertIn(b"error[E202]: no accessible overload", result.stderr)
        source = self.source("thread-named-owner.vqr", """
            import (thread)
            func launch() !void {
                var state = new i32(1)!;
                var callback = [move state]() i32 => (move state).intoInner();
                var worker = thread.Thread<i32>.spawnOwned(callback)!;
            }
        """)
        result = self.process(VAQC, "check", source, good=False)
        self.assertIn(b"candidate spawnOwned(callback: move)", result.stderr)
        source = self.source("no-host.vqr", '''
            import (thread)
            func run() void { thread.yieldNow(); }
        ''')
        result = self.process(VAQC, "check", source, "--profile", "freestanding", good=False)
        self.assertIn(b"native threads require a hosted", result.stderr)

    def test_native_thread_failed_start_and_detached_cleanup(self):
        source = self.source("ownership.vqr", '''
            import (thread)
            extern "C" func record_drop(id: c_int) void;
            extern "C" func await_permission() void;
            class Probe {
                #copy: disabled
                pub var id: c_int;
                deinit() { unsafe { record_drop(id); } }
            }
            export "C" func try_start(which: c_int) c_int {
                var resource = Probe{id: which};
                var callback = [move resource]() Probe => {
                    unsafe { await_permission(); }
                    move(resource)
                };
                var threadHandle = (thread.Thread<Probe>.spawnOwned(move(callback)))! catch (reason) {
                    if reason == thread.ThreadError.StartFailed { return 1; }
                    return 2;
                };
                threadHandle.detach#();
                0
            }
        ''')
        client = self.source("ownership.c", '''
            #include <errno.h>
            #include <pthread.h>
            #include <sched.h>
            #include <stdatomic.h>

            extern int try_start(int);
            extern int __real_pthread_create(pthread_t *, const pthread_attr_t *,
                                              void *(*)(void *), void *);
            static int reject = 1;
            static _Atomic int proceed, freed[2];
            int __wrap_pthread_create(pthread_t *id, const pthread_attr_t *attributes,
                                      void *(*work)(void *), void *context) {
                if (reject) return EAGAIN;
                return __real_pthread_create(id, attributes, work, context);
            }
            void record_drop(int id) { atomic_fetch_add(&freed[id], 1); }
            void await_permission(void) { while (!atomic_load(&proceed)) sched_yield(); }
            int main(void) {
                if (try_start(0) != 1 || atomic_load(&freed[0]) != 1) return 1;
                reject = 0;
                if (try_start(1) != 0 || atomic_load(&freed[1])) return 2;
                atomic_store(&proceed, 1);
                while (!atomic_load(&freed[1])) sched_yield();
                return atomic_load(&freed[1]) != 1;
            }
        ''')
        self.process(VAQC, source, "--emit=obj", "-O2", "-o", "ownership.o")
        self.process("cc", client, "ownership.o", "-Wl,--wrap=pthread_create", "-pthread", "-o", "ownership")
        self.process("./ownership")

    def test_thread_completion_waits_for_capture_cleanup(self):
        source = self.source("completion.vqr", '''
            import (thread)
            extern "C" func cleanup() void;
            extern "C" func await_cleanup() void;
            extern "C" func allow_cleanup() void;
            class Probe {
                #copy: disabled
                pub init() {}
                pub deinit() { unsafe { cleanup(); } }
            }
            export "C" func exercise() c_int {
                var probe = Probe();
                var callback = [move probe]() i32 => 23;
                var worker = (thread.Thread<i32>.spawnOwned(move(callback)))! catch { return 1; };
                unsafe { await_cleanup(); }
                var premature = worker.isFinished();
                unsafe { allow_cleanup(); }
                var result = worker.join#()! catch { return 2; };
                if premature || result != 23 { 3 } else { 0 }
            }
        ''')
        client = self.source("completion.c", '''
            #include <stdatomic.h>
            #include <sched.h>
            static _Atomic int entered, allowed;
            extern int exercise(void);
            void cleanup(void) {
                atomic_store(&entered, 1);
                while (!atomic_load(&allowed)) sched_yield();
            }
            void await_cleanup(void) {
                while (!atomic_load(&entered)) sched_yield();
            }
            void allow_cleanup(void) { atomic_store(&allowed, 1); }
            int main(void) { return exercise(); }
        ''')
        self.process(VAQC, source, "--emit=obj", "-O2", "-o", "completion.o")
        self.process("cc", client, "completion.o", "-pthread", "-o", "completion")
        self.process("./completion")
    def test_mutex_payload_and_timed_guard_transfer_are_explicit(self):
        self.hosted("""
            import (sync, time)
            class Counted {
                #copy: enable
                pub var id: i32;
                pub copy() Self {
                    io.println(100 + id)! catch {};
                    Counted{id: id}
                }
                deinit() { io.println(200 + id)! catch {}; }
            }
            class Owned {
                #copy: disabled
                pub var id: i32;
                deinit() { io.println(id)! catch {}; }
            }
            func main() !void {
                {
                    var source = Counted{id: 1};
                    var lock = sync.Mutex<Counted>.new(source);
                    if source.id != 1 { panic("mutex consumed a copy source"); }
                    var signal = sync.CondVar.new();
                    {
                        var acquired = lock.lock()!;
                        held, timedOut := signal.waitTimeout(move(acquired), time.Duration.fromMillis(5))!;
                        if !timedOut || lock.tryLock() != null || unsafe { (*held.get#()).id } != 1 {
                            panic("timed wait did not return exactly one locked guard");
                        }
                    }
                    {
                        var again = lock.tryLock();
                        if again == null { panic("the returned guard did not release the mutex"); }
                    }
                    var result = sync.Mutex<Counted>.intoInner(move(lock));
                    io.println(result.id)!;
                }
                {
                    var source = Owned{id: 2};
                    var lock = sync.Mutex<Owned>.new(move(source));
                    var result = sync.Mutex<Owned>.intoInner(move(lock));
                    if result.id != 2 { panic("mutex lost the transferred owner"); }
                }
            }
        """, "101\n1\n201\n201\n2\n", "-O2")
        for name, statement in (
            ("new", "var other = sync.Mutex<Owned>.new(owner);"),
            ("wait", "var again = signal.waitTimeout(guard, time.Duration.fromMillis(1))!;"),
            ("into_inner", "var extracted = sync.Mutex<i32>.intoInner(lock);"),
        ):
            with self.subTest(operation=name):
                entry = self.source(name + "/main.vqr", """
                    import (sync, time)
                    class Owned { #copy: disabled; pub var id: i32; }
                    func f() !void {
                        var owner = Owned{id: 2};
                        var lock = sync.Mutex<i32>.new(3);
                        var guard = lock.lock()!;
                        var signal = sync.CondVar.new();
                """ + statement + "\n}")
                diagnostic = self.process(VAQC, "check", entry, good=False).stderr
                self.assertIn(b"move parameter requires 'move object' or an owning temporary", diagnostic)

    def test_mutex_guards_and_once(self):
        self.hosted('''
            import (cell, core, meta, sync)
            error Failure { Retry }
            class Pair {
                #copy: disabled
                pub var value: i32;
                pub var other: i32;
            }
            func choose(pair: *Pair) *i32 { raw pair.other }
            func main() !void {
                var lock = sync.Mutex<Pair>.new(Pair{value: 13, other: 2});
                {
                    var first = lock.lock()!;
                    var unavailable = lock.tryLock();
                    io.println(core.isNone(unavailable))!;
                    var entry = sync.MutexGuard<Pair>.map<i32>(move(first), choose);
                    var number = entry.get#();
                    *number *= 4;
                    entry.unlock#();
                }
                var observe = (pair: *Pair) !void => io.println(pair.other);
                sync.withLock(raw lock, observe)!;
                var value = sync.Mutex<Pair>.intoInner(move(lock));
                io.println(value.value)!;
                io.println(meta.isShareable<sync.Mutex<cell.Cell<i32>>>())!;
                io.println(meta.isSendable<sync.MutexGuard<Pair>>())!;
                var once = sync.Once.new();
                var fail = () !void => { io.println(1)!; Failure.Retry };
                once.callOnce#(fail)! catch {};
                io.println(once.isDone())!;
                var finish = () !void => io.println(2);
                once.callOnce#(finish)!;
                once.callOnce#(finish)!;
                io.println(once.isDone())!;
            }
        ''', 'true\n8\n13\ntrue\nfalse\n1\nfalse\n2\ntrue\n')

    def test_mutex_condition_and_wait_group_across_threads(self):
        source = self.source("synchronization.vqr", '''
            import (sync)
            class Counter {
                pub var value: u32;
                pub var waiting: bool;
            }
            class State {
                pub var counter: sync.Mutex<Counter>;
                pub var pending: sync.WaitGroup;
                pub var condition: sync.CondVar;
                pub init() : counter(sync.Mutex<Counter>.new(Counter{value: 0, waiting: false})),
                              pending(sync.WaitGroup.new()), condition(sync.CondVar.new()) {}
            }
            export "C" func make_state() *State {
                var value = (new State())! catch { panic("state allocation failed"); };
                value.asPtr().pending.add(6)! catch { panic("add failed"); };
                Box.intoRaw(move(value))
            }
            export "C" func worker(state: *const State) void {
                for index in 0..2000 {
                    var guard = state.counter.lock()! catch { panic("lock failed"); };
                    var value = guard.get#();
                    value.value++;
                }
                state.pending.done();
                state.condition.notifyAll();
            }
            export "C" func monitor(state: *const State) void {
                var guard = state.counter.lock()! catch { panic("lock failed"); };
                guard.get#().waiting = true;
                var threshold = (value: *Counter) bool => value.value == 12000;
                var final = (sync.waitUntil(raw state.condition, move(guard), threshold))!
                            catch { panic("condition failed"); };
            }
            export "C" func is_waiting(state: *const State) c_int {
                var guard = state.counter.lock()! catch { panic("lock failed"); };
                if guard.get#().waiting { 1 } else { 0 }
            }
            export "C" func finish(state: *State) u32 {
                state.pending.wait()! catch { panic("wait failed"); };
                var guard = state.counter.lock()! catch { panic("lock failed"); };
                guard.get#().value
            }
            export "C" func free_state(state: *State) void {
                var ownedValue = unsafe { Box<State>.fromRaw(state) };
            }
        ''')
        client = self.source("synchronization.c", '''
            #include <pthread.h>
            #include <sched.h>
            #include <stdint.h>

            extern void *make_state(void);
            extern void worker(const void *), monitor(const void *), free_state(void *);
            extern int is_waiting(const void *);
            extern uint32_t finish(void *);
            static void *run_worker(void *value) { worker(value); return 0; }
            static void *run_monitor(void *value) { monitor(value); return 0; }
            int main(void) {
                void *state = make_state();
                pthread_t watcher, threads[6];
                if (pthread_create(&watcher, 0, run_monitor, state)) return 1;
                while (!is_waiting(state)) sched_yield();
                for (int i = 0; i < 6; ++i)
                    if (pthread_create(&threads[i], 0, run_worker, state)) return 2;
                if (finish(state) != 12000) return 3;
                for (int i = 0; i < 6; ++i)
                    if (pthread_join(threads[i], 0)) return 4;
                if (pthread_join(watcher, 0)) return 5;
                free_state(state);
                return 0;
            }
        ''')
        if sys.platform == "darwin":
            # The archive includes the native address-wait provider.
            library = "libsync.a"
            self.process(VAQC, source, "--emit=staticlib", "-O2", "-o", library)
        else:
            library = "sync.o"
            self.process(VAQC, source, "--emit=obj", "-O2", "-o", library)
        self.process("cc", client, library, "-pthread", "-o", "sync-client")
        self.process("./sync-client")

    def test_condition_wait_uses_absolute_deadline(self):
        self.hosted('''
            import (cmp, sync, time)
            func main() !void {
                var mutex = sync.Mutex<i32>.new(23);
                var condition = sync.CondVar.new();
                var delay = time.Duration.fromMillis(5);
                var start = time.Instant.now()!;
                var instant = start.checkedAdd(delay)!;
                var deadline = time.Deadline.at(instant);
                var guard = mutex.lock()!;
                for {
                    acquired, elapsed := condition.waitUntilDeadline<i32>(move(guard), deadline)!;
                    guard = move(acquired);
                    if elapsed { break; }
                }
                io.println(start.elapsed()!.compare(delay) != cmp.Ordering.Less)!;
                io.println(*guard.get#())!;
            }
        ''', "true\n23\n")

    def test_shared_creation_copies_once_and_reclaims_failed_allocation(self):
        source = self.source("shared.vqr", """
            import (mem, result)
            extern "C" func fail_next() void;
            extern "C" func copied() void;
            extern "C" func dropped(id: c_int) void;

            class Counted {
                #copy: enable
                pub var id: c_int;
                pub copy() Self {
                    unsafe { copied(); }
                    Counted{id: id}
                }
                deinit() { unsafe { dropped(id); } }
            }

            class Owned {
                #copy: disabled
                pub var id: c_int;
                deinit() { unsafe { dropped(id); } }
            }

            func run() !i32 {
                var scalar: u32 = 42;
                {
                    var share = mem.Shared<u32>.new(scalar)!;
                    var copy = share;
                    var weak = copy.downgrade();
                    var upgraded = weak.upgrade().unwrap();
                    if unsafe { *upgraded.asPtr() } != scalar || share.strongCount() != 3 {
                        return 1;
                    }
                }
                var seed = Counted{id: 1};
                {
                    var shared = mem.Shared<Counted>.new(seed)!;
                    if unsafe { (*shared.asPtr()).id } != 1 || seed.id != 1 || shared.strongCount() != 1 {
                        return 2;
                    }
                }
                {
                    var resource = Owned{id: 2};
                    var shared = mem.Shared<Owned>.new(move(resource))!;
                    var weak = shared.downgrade();
                    var extracted = mem.Shared<Owned>.tryUnwrap(move(shared))!;
                    if extracted.id != 2 || weak.upgrade() != null { return 3; }
                }
                unsafe { fail_next(); }
                var rejectedCopy = mem.Shared<Counted>.new(seed);
                if result.errorOf(rejectedCopy).unwrap() != mem.AllocationError.OutOfMemory ||
                   seed.id != 1 { return 4; }

                var resource = Owned{id: 3};
                unsafe { fail_next(); }
                var rejectedMove = mem.Shared<Owned>.new(move(resource));
                if result.errorOf(rejectedMove).unwrap() != mem.AllocationError.OutOfMemory {
                    return 5;
                }
                0
            }
            export "C" func exercise() c_int { run()! catch 6 }
        """)
        consumer = self.source("shared.c", """
            #include <stddef.h>
            void *__real_malloc(size_t);
            void *__real_aligned_alloc(size_t, size_t);
            void __real_free(void *);
            extern int exercise(void);
            static int fail, rejections, copies, drops[4], live, allocs;
            void fail_next(void) { fail = 1; }
            void copied(void) { ++copies; }
            void dropped(int id) { ++drops[id]; }
            static int reject(void) {
                if (!fail) return 0;
                fail = 0;
                ++rejections;
                return 1;
            }
            static void *track(void *address) {
                if (address) { ++live; ++allocs; }
                return address;
            }
            void *__wrap_malloc(size_t size) {
                return reject() ? NULL : track(__real_malloc(size));
            }
            void *__wrap_aligned_alloc(size_t align, size_t size) {
                return reject() ? NULL : track(__real_aligned_alloc(align, size));
            }
            void __wrap_free(void *address) {
                if (address) --live;
                __real_free(address);
            }
            int main(void) {
                int status = exercise();
                if (status) return status;
                return allocs == 3 && live == 0 && rejections == 2 && copies == 2 &&
                       drops[1] == 3 && drops[2] == 1 && drops[3] == 1 ? 0 : 7;
            }
        """)
        self.process(VAQC, source, "--emit=obj", "-O2", "-o", "shared.o")
        self.process("cc", consumer, "shared.o", "-Wl,--wrap=malloc,--wrap=aligned_alloc,--wrap=free",
                     "-o", "shared")
        self.process("./shared")
        missing_move = self.source("no_move/main.vqr", """
            import (atomic, mem)
            func f() !void {
                var state = atomic.Atomic<u8>(0);
                var shared = mem.Shared<atomic.Atomic<u8>>.new(state)!;
            }
        """)
        diagnostic = self.process(VAQC, "check", missing_move, good=False).stderr
        self.assertIn(b"move parameter requires 'move object' or an owning temporary", diagnostic)

    def test_shared_weak_ownership_and_native_transfer(self):
        self.hosted('''
            import (cell, core, mem, meta, sync, thread)
            class Probe {
                #copy: disabled
                pub var number: i32;
                deinit() { io.println(number + 100)! catch {}; }
            }
            func main() !void {
                var original = mem.Shared<Probe>.new(Probe{number: 1})!;
                var unique = original.getMut#().unwrap();
                unique.number = 7;
                var observer = original.downgrade();
                var aliased = original.getMut#();
                io.println(core.isNone<*Probe>(aliased))!;
                {
                    var duplicate = original;
                    var weakCopy = observer;
                    io.println(observer.ptrEq(raw weakCopy))!;
                    io.println(duplicate.ptrEq(raw original))!;
                    io.println(duplicate.strongCount())!;
                    io.println(duplicate.weakCount())!;
                    var upgraded = observer.upgrade();
                    io.println(original.strongCount())!;
                    var failure = mem.Shared<Probe>.tryUnwrap(move(duplicate));
                    io.println(core.isErr<Probe>(failure))!;
                }
                {
                    var final = mem.Shared<Probe>.tryUnwrap(move(original))!;
                    io.println(final.number)!;
                    var dead = observer.upgrade();
                    io.println(core.isNone<mem.Shared<Probe>>(dead))!;
                    io.println(observer.weakCount())!;
                }
                var common = mem.Shared<sync.Mutex<u32>>.new(sync.Mutex<u32>.new(5))!;
                var weak = common.downgrade();
                var job = [move weak]() !u32 => {
                    var clone = weak.upgrade();
                    var ownedValue = (move clone).unwrap();
                    var guard = ownedValue.asPtr().lock()!;
                    var value = guard.get#();
                    *value += 9;
                    *value
                };
                var handle = thread.Thread<u32>.spawn(move(job))!;
                io.println(handle.join#()!)!;
                var guard = common.asPtr().lock()!;
                io.println(*guard.get#())!;
                io.println(common.strongCount())!;
                io.println(common.weakCount())!;
                io.println(meta.isShareable<mem.Shared<sync.Mutex<cell.Cell<i32>>>>())!;
                io.println(meta.isSendable<mem.Shared<cell.Cell<i32>>>())!;
            }
        ''', 'true\ntrue\ntrue\n2\n2\n3\ntrue\n7\ntrue\n1\n107\n14\n14\n1\n0\ntrue\nfalse\n')

    def test_duration_calendar_and_monotonic_deadlines(self):
        self.hosted('''
            import (cmp, core, time)
            func main() !void {
                var negative = time.Duration.fromMillis(-1501);
                io.println(negative.seconds())!;
                io.println(negative.nanosPart())!;
                io.println(negative.isNegative())!;
                io.println(negative.abs()!.toMillis()!)!;
                io.println(negative.mul(-3)!.div(2)!.toNanos()!)!;
                var large = time.Duration.fromSeconds(9223372036854775807i64);
                var overflow = large.mul(2);
                io.println(core.isErr<time.Duration>(overflow))!;
                var underflow = time.Duration.fromSeconds(-9223372036854775807i64 - 1).abs();
                io.println(core.isErr<time.Duration>(underflow))!;
                io.println(time.Duration.fromDays(9223372036854775807i64).seconds())!;

                var epoch = time.Date.new(1970, 1, 1)!;
                io.println(epoch.toOrdinal())!;
                io.println(epoch.dayOfWeek() == time.Weekday.Thursday)!;
                var before = time.Date.fromOrdinal(-1)!;
                io.println(before.year())!;
                io.println(before.month())!;
                io.println(before.day())!;
                var leap = time.Date.new(2000, 2, 29)!;
                io.println(leap.dayOfYear())!;
                io.println(leap.isLeapYear())!;
                var skippedLeap = time.Date.new(1900, 2, 29);
                io.println(core.isErr<time.Date>(skippedLeap))!;
                var early = time.Date.new(-400, 2, 29)!;
                io.println(time.Date.fromOrdinal(early.toOrdinal())!.year())!;
                var extreme = time.Date.new(2147483647, 12, 31)!;
                var impossible = extreme.addDays(1);
                io.println(core.isErr<time.Date>(impossible))!;
                var end = time.Date.new(2023, 1, 31)!;
                io.println(end.addMonths(1, time.MonthPolicy.Clamp)!.day())!;
                io.println(end.addMonths(1, time.MonthPolicy.Carry)!.month())!;
                io.println(end.addMonths(1, time.MonthPolicy.Carry)!.day())!;

                var old = time.UtcDateTime.fromUnixSeconds(-1, 999000000)!;
                io.println(old.time().hour())!;
                io.println(old.time().minute())!;
                io.println(old.time().second())!;
                io.println(old.date().toOrdinal())!;
                var next = old.add(time.Duration.fromMillis(1))!;
                io.println(next.unixSeconds())!;
                io.println(next.nanosecond())!;
                var local = time.LocalDateTime.new(epoch, time.TimeOfDay.new(0, 0, 0, 0)!);
                io.println(local.add(time.Duration.fromNanos(-1))!.time().nanosecond())!;
                io.println(time.now()!.date().year() >= 1970)!;

                var beginning = time.Instant.now()!;
                var span = time.Duration.fromMillis(4);
                var endpoint = beginning.checkedAdd(span)!;
                var limit = time.Deadline.at(endpoint);
                time.sleepUntil(endpoint)!;
                io.println(beginning.elapsed()!.compare(span) != cmp.Ordering.Less)!;
                io.println(limit.expired()!)!;
                io.println(limit.remaining()!.isZero())!;
                var timer = time.Timer.after(time.Duration.zero())!;
                timer.cancel#();
                var cancelled = timer.wait#();
                io.println(core.isErr<void>(cancelled))!;
                timer.reset#(time.Duration.zero())!;
                timer.wait#()!;
                var ticker = time.Ticker.every(time.Duration.fromMillis(1))!;
                var first = ticker.next#()!;
                var second = ticker.next#()!;
                io.println(second.durationSince(first)!.toNanos()!)!;
            }
        ''', '-1\n-501000000\ntrue\n1501\n2251500000\ntrue\ntrue\n9223372036854775807\n0\ntrue\n'
             '1969\n12\n31\n60\ntrue\ntrue\n-400\ntrue\n28\n3\n3\n23\n59\n59\n-1\n0\n0\n999999999\n'
             'true\ntrue\ntrue\ntrue\ntrue\n1000000\n')

    def test_channel_send_modes_copy_once_and_preserve_refused_owners(self):
        self.hosted("""
            import (channel, time)
            class Counted {
                #copy: enable
                pub var id: i32;
                pub copy() Self {
                    io.println(100 + id)! catch {};
                    Counted{id: id}
                }
                deinit() { io.println(200 + id)! catch {}; }
            }
            class Owned {
                #copy: disabled
                pub var id: i32;
                deinit() { io.println(id)! catch {}; }
            }
            func main() !void {
                {
                    tx, rx := channel.bounded<Counted>(1)!;
                    var value = Counted{id: 1};
                    tx.send(value)!;
                    switch tx.trySend(value) {
                        channel.TrySendResult.Full(item) => {
                            if item.id != 1 { panic("trySend returned the wrong copy"); }
                        },
                        _ => panic("channel should be full"),
                    }
                    switch tx.sendTimeout(value, time.Duration.zero()) {
                        channel.SendResult.Cancelled(item) => {
                            if item.id != 1 { panic("sendTimeout returned the wrong copy"); }
                        },
                        _ => panic("full channel should time out"),
                    }
                    {
                        var item = rx.recv#()!.unwrap();
                        io.println(item.id)!;
                    }
                    tx.close();
                    switch tx.sendPreserving(value) {
                        channel.SendResult.Closed(item) => {
                            if item.id != 1 { panic("closed lane lost its copy"); }
                        },
                        _ => panic("closed channel should refuse a preserving send"),
                    }
                    tx.send(value)! catch (reason) {
                        if reason != channel.ChannelError.Closed { return reason; }
                        io.println(9)!;
                    };
                    if value.id != 1 { panic("send consumed the original Copyable value"); }
                }
                {
                    tx, rx := channel.bounded<Owned>(1)!;
                    var ownedValue = Owned{id: 2};
                    tx.send(move(ownedValue))!;
                    switch tx.trySend(Owned{id: 3}) {
                        channel.TrySendResult.Full(item) => {
                            if item.id != 3 { panic("trySend did not return its original owner"); }
                        },
                        _ => panic("channel should be full"),
                    }
                    var late = Owned{id: 4};
                    switch tx.sendTimeout(move(late), time.Duration.zero()) {
                        channel.SendResult.Cancelled(item) => {
                            if item.id != 4 { panic("timeout did not return its original owner"); }
                        },
                        _ => panic("full channel should time out"),
                    }
                    {
                        var item = rx.recv#()!.unwrap();
                        if item.id != 2 { panic("channel lost its buffered owner"); }
                    }
                    tx.close();
                    switch tx.sendPreserving(Owned{id: 5}) {
                        channel.SendResult.Closed(item) => {
                            if item.id != 5 { panic("closed channel returned another owner"); }
                        },
                        _ => panic("closed channel should refuse a preserving send"),
                    }
                }
            }
        """, "101\n101\n201\n101\n201\n1\n201\n101\n201\n101\n201\n9\n201\n3\n4\n2\n5\n", "-O2")
        for operation in ("send(item)!", "trySend(item)", "sendPreserving(item)",
                          "sendTimeout(item, time.Duration.zero())"):
            with self.subTest(operation=operation):
                entry = self.source(operation.split("(")[0] + "/main.vqr", """
                    import (channel, time)
                    class Owned { #copy: disabled; pub var id: i32; }
                    func f() !void {
                        tx, rx := channel.bounded<Owned>(1)!;
                        var item = Owned{id: 2};
                """ + "tx." + operation + ";\n}")
                diagnostic = self.process(VAQC, "check", entry, good=False).stderr
                self.assertIn(b"move parameter requires 'move object' or an owning temporary", diagnostic)

    def test_channel_buffered_ownership_close_and_optional_values(self):
        self.hosted('''
            import (channel, core, meta)
            class Probe {
                #copy: disabled
                pub var marker: i32;
                deinit() { io.println(marker + 100)! catch {}; }
            }
            func main() !void {
                tx, rx := channel.bounded<Probe>(2)!;
                tx.send(Probe{marker: 1})!;
                tx.send(Probe{marker: 2})!;
                switch tx.trySend(Probe{marker: 3}) {
                    channel.TrySendResult.Full(recovered) => { io.println(recovered.marker)!; },
                    _ => { panic("expected a full channel"); },
                }
                rx.close#();
                switch tx.sendPreserving(Probe{marker: 4}) {
                    channel.SendResult.Closed(recovered) => { io.println(recovered.marker)!; },
                    _ => { panic("expected a closed channel"); },
                }
                for item in rx.drain#() { io.println(item.marker)!; }
                var empty = rx.recv#()!;
                io.println(core.isNone<Probe>(empty))!;

                inner, outer := channel.Channel<?i32>.bounded(1)!;
                inner.send(null)!;
                inner.close();
                var nested = outer.recv#()!;
                var payload = nested.unwrap();
                io.println(core.isSome<?i32>(nested))!;
                io.println(core.isNone<i32>(payload))!;
                var terminal = outer.recv#()!;
                io.println(core.isNone<?i32>(terminal))!;

                fast, slow := channel.unbounded<i32>()!;
                for n in 0..4 { fast.send(n)!; }
                for n in 0..2 { if slow.recv#()!.unwrap() != n { panic("initial order"); } }
                for n in 4..100 { fast.send(n)!; }
                { var released = move(fast); }
                for n in 2..100 { if slow.recv#()!.unwrap() != n { panic("growing queue order"); } }
                var end = slow.recv#()!;
                io.println(core.isNone<i32>(end))!;
                io.println(meta.isSendable<channel.Receiver<i32>>())!;
                io.println(meta.isShareable<channel.Receiver<i32>>())!;
            }
        ''', '3\n103\n4\n104\n1\n101\n2\n102\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\nfalse\n')

    def test_channel_drain_keeps_receiver_borrow_until_loop_exit(self):
        program = """
            import (channel)
            func main() !void {
                tx, rx := channel.bounded<i32>(2)!;
                tx.send(10)!;
                tx.send(20)!;
                for n in rx.drain#() {
                    io.println(n)!;
                    break;
                }
                io.println(rx.recv#()!.unwrap())!;
                tx.send(30)!;
                tx.send(40)!;
                var first = rx.drain#();
                var second = rx.drain#();
                var handle = raw first;
                io.println(handle.next().unwrap())!;
                io.println(second.next().unwrap())!;
                rx.close#();
                io.println(first.next() == null)!;
            }
        """
        for optimization in ("-O0", "-O2"):
            with self.subTest(optimization=optimization):
                self.hosted(program, "10\n20\n30\n40\ntrue\n", optimization)
        cases = {
            "moved-owner": ("var drain = rx.drain#(); var moved = move(rx); var item = drain.next();",
                            "projected storage position was invalidated"),
            "dropped-owner": ("var drain = rx.drain#(); drop rx; var item = drain.next();",
                              "target lifetime has ended after drop"),
            "loop-back-edge": ("for item in rx.drain#() { var moved = move(rx); continue; }",
                               "loop back edge may reach an uninitialized local 'rx'"),
        }
        for name, (body, expected) in cases.items():
            with self.subTest(name=name):
                source = self.source(f"{name}/main.vqr", """
                    package main
                    import (channel)
                    func main() !void {
                        tx, rx := channel.bounded<i32>(2)!;
                """ + body + "}\n")
                diagnostic = self.process(VAQC, "check", source, good=False).stderr
                self.assertIn(expected.encode(), diagnostic, diagnostic.decode())

        source = self.source("escape/main.vqr", """
            package main
            import (channel)
            func bad() !channel.Drain<i32> {
                tx, rx := channel.bounded<i32>(2)!;
                rx.drain#()
            }
        """)
        diagnostic = self.process(VAQC, "check", source, good=False).stderr
        self.assertIn(b"the address of local storage cannot escape through a return",
                      diagnostic, diagnostic.decode())

    def test_channel_native_rendezvous_and_multiple_producers(self):
        self.hosted('''
            import (channel, core, thread)
            func receiveReady(receiver: *channel.Receiver<i32>) i32 {
                for {
                    switch receiver.tryRecv#() {
                        channel.TryRecv.Value(item) => return item,
                        channel.TryRecv.Empty => { thread.yieldNow(); },
                        channel.TryRecv.Closed => { panic("channel closed before rendezvous"); },
                    }
                }
            }
            func main() !void {
                tx, rx := channel.bounded<i32>(0)!;
                switch tx.trySend(10) {
                    channel.TrySendResult.Full(item) => { io.println(item)!; },
                    _ => { panic("without a receiver, trySend must fail"); },
                }
                var producer = [move tx]() !i32 => { tx.send(15)!; 17 };
                var worker = thread.Thread<i32>.spawn(move(producer))!;
                io.println(receiveReady(raw rx))!;
                io.println(worker.join#()!)!;
                var finished = rx.recv#()!;
                io.println(core.isNone<i32>(finished))!;

                out, incoming := channel.bounded<i32>(0)!;
                var consumer = [move incoming]() !i32 => {
                    var reader = move(incoming);
                    reader.recv#()!.unwrap()
                };
                var partner = thread.Thread<i32>.spawnOwned(move(consumer))!;
                var sent = false;
                for !sent {
                    switch out.trySend(28) {
                        channel.TrySendResult.Sent => { sent = true; },
                        channel.TrySendResult.Full(item) => { thread.yieldNow(); },
                        _ => { panic("channel closed during pairing"); },
                    }
                }
                io.println(partner.join#()!)!;

                source, sink := channel.bounded<i32>(8)!;
                var another = source;
                var putFirst = [move source]() !void => {
                    for n in 0..1000 { source.send(n)!; }
                };
                var putSecond = [move another]() !void => {
                    for n in 1000..2000 { another.send(n)!; }
                };
                var first = thread.Thread<void>.spawn(move(putFirst))!;
                var second = thread.Thread<void>.spawn(move(putSecond))!;
                var low = 0;
                var high = 1000;
                for {
                    switch sink.recv#()! {
                        some(item) => {
                            if item < 1000 {
                                if item != low { panic("first sender reordered"); }
                                low++;
                            } else {
                                if item != high { panic("second sender reordered"); }
                                high++;
                            }
                        },
                        null => break,
                    }
                }
                first.join#()!;
                second.join#()!;
                io.println(low)!;
                io.println(high)!;
            }
        ''', '10\n15\n17\ntrue\n28\n1000\n2000\n', '-O2')

    def test_channel_and_condition_deadlines(self):
        self.hosted('''
            import (channel, cmp, sync, thread, time)
            func main() !void {
                var delay = time.Duration.fromMillis(4);
                first, last := channel.bounded<i32>(0)!;
                var start = time.Instant.now()!;
                switch first.sendTimeout(57, delay) {
                    channel.SendResult.Cancelled(value) => { io.println(value)!; },
                    _ => { panic("unpaired send must time out"); },
                }
                io.println(start.elapsed()!.compare(delay) != cmp.Ordering.Less)!;
                switch last.tryRecv#() {
                    channel.TryRecv.Empty => {},
                    _ => { panic("timed out offer was retained"); },
                }
                var expired = last.recvTimeout#(delay)! catch (reason) {
                    if reason != channel.ChannelError.Timeout { return reason; }
                    io.println(1)!;
                    null
                };
                var writer = first.clone();
                var startSend = [move writer]() i32 => {
                    switch writer.sendPreserving(76) {
                        channel.SendResult.Closed(value) => value,
                        _ => { panic("closing receiver must return unsent value"); },
                    }
                };
                var handle = thread.Thread<i32>.spawn(move(startSend))!;
                last.close#();
                io.println(handle.join#()!)!;

                var mutex = sync.Mutex<i32>.new(9);
                var cv = sync.CondVar.new();
                var guard = mutex.lock()!;
                acquired, elapsed := cv.waitTimeout<i32>(move(guard), delay)!;
                io.println(elapsed)!;
                io.println(*acquired.get#())!;
            }
        ''', '57\ntrue\n1\n76\ntrue\n9\n', '-O2')

    def test_channel_preserves_value_on_queue_allocation_failure(self):
        source = self.source("allocation.vqr", '''
            import (channel)
            extern "C" func fail_next() void;
            class Probe {
                #copy: disabled
                pub var marker: c_int;
            }
            func run() !c_int {
                tx, rx := channel.unbounded<Probe>()!;
                unsafe { fail_next(); }
                var recovered = switch tx.sendPreserving(Probe{marker: 29}) {
                    channel.SendResult.OutOfMemory(item) => move(item),
                    _ => { return 1; },
                };
                unsafe { fail_next(); }
                var fromTrySend = switch tx.trySend(Probe{marker: 31}) {
                    channel.TrySendResult.OutOfMemory(item) => move(item),
                    _ => { return 2; },
                };
                switch rx.tryRecv#() { channel.TryRecv.Empty => {}, _ => { return 3; }, }
                tx.send(move(recovered))!;
                tx.send(move(fromTrySend))!;
                var first = rx.recv#()!.unwrap();
                var second = rx.recv#()!.unwrap();
                if first.marker == 29 && second.marker == 31 { 0 } else { 4 }
            }
            export "C" func exercise() c_int { run()! catch 5 }
        ''')
        client = self.source("allocation.c", '''
            #include <stddef.h>
            void *__real_malloc(size_t), *__real_aligned_alloc(size_t, size_t);
            extern int exercise(void);
            static int fail;
            void fail_next(void) { fail = 1; }
            void *__wrap_malloc(size_t size) {
                if (fail) { fail = 0; return NULL; }
                return __real_malloc(size);
            }
            void *__wrap_aligned_alloc(size_t alignment, size_t size) {
                if (fail) { fail = 0; return NULL; }
                return __real_aligned_alloc(alignment, size);
            }
            int main(void) { return exercise(); }
        ''')
        self.process(VAQC, source, "--emit=obj", "-O2", "-o", "queue.o")
        self.process("cc", client, "queue.o", "-Wl,--wrap=malloc,--wrap=aligned_alloc", "-o", "allocation")
        self.process("./allocation")

    def test_select_buffered_timeout_and_moves(self):
        self.hosted(r"""
            import (channel, time)
            class Owned {
                #copy: disabled
                pub var value: i32;
                deinit() { io.println(value)! catch {}; }
            }
            func main() !void {
                sendA, recvA := channel.bounded<i32>(1)!;
                sendB, recvB := channel.bounded<i32>(1)!;
                var count: i32 = 0;
                for round in 0..8 {
                    sendA.send(1)!;
                    sendB.send(2)!;
                    var selected = (select {
                        item := recvA.recv#() => item.unwrap(),
                        item := recvB.recv#() => item.unwrap(),
                    })!;
                    count += selected;
                    if selected == 1 { var unused = recvB.recv#()!; }
                    else { var unused = recvA.recv#()!; }
                }
                io.println(count == 12)!;
                var immediate = (select {
                    item := recvB.recv#() => 1,
                    else => 71,
                })!;
                io.println(immediate)!;
                var expired = (select {
                    item := recvA.recv#() => 1,
                    after(time.Duration.fromMillis(2)) => 72,
                })!;
                io.println(expired)!;
                sendA.close();
                io.println((select { item := recvA.recv#() => item == null })!)!;

                tx, rx := channel.bounded<Owned>(1)!;
                tx.send(Owned{value: 101})!;
                {
                    var pending = Owned{value: 102};
                    var lost = (select {
                        tx.send(move(pending)) => 0,
                        else => pending.value,
                    })!;
                    io.println(lost == 102)!;
                }
                {
                    var first = rx.recv#()!.unwrap();
                    io.println(first.value == 101)!;
                }
                {
                    var outgoing = Owned{value: 103};
                    (select { tx.send(move(outgoing)) => {} })!;
                    var received = rx.recv#()!.unwrap();
                    io.println(received.value == 103)!;
                }
            }
        """, "true\n71\n72\ntrue\ntrue\n102\ntrue\n101\ntrue\n103\n")

    def test_select_rendezvous_and_cancellation(self):
        self.hosted(r"""
            import (channel, result, task, time)
            func main() !void {
                var group = task.TaskGroup.withWorkers(1)!;
                tx, rx := channel.bounded<i32>(0)!;
                sideTx, sideRx := channel.bounded<i32>(0)!;
                var sending = [move tx, move sideTx]() !i32 => {
                    var message = 41;
                    (select {
                        tx.send(move(message)) => 7,
                        sideTx.send(move(message)) => 8,
                    })!
                };
                var listening = [move rx]() !i32 => {
                    var reader = move(rx);
                    (select { item := reader.recv#() => item.unwrap() })!
                };
                var a = group.spawn#<i32>(move(sending))!;
                var b = group.spawnOwned#<i32>(move(listening))!;
                io.println(a.join#()! + b.join#()!)!;

                ordinaryTx, selectedRx := channel.bounded<i32>(0)!;
                var received = [move selectedRx]() !i32 => {
                    var reader = move(selectedRx);
                    (select { item := reader.recv#() => item.unwrap() })!
                };
                var observe = group.spawnOwned#<i32>(move(received))!;
                ordinaryTx.send(52)!;
                io.println(observe.join#()!)!;

                selectedTx, ordinaryRx := channel.bounded<i32>(0)!;
                var output = [move selectedTx]() !void => {
                    (select { selectedTx.send(63) => {} })!;
                };
                var sendingJob = group.spawn#<void>(move(output))!;
                io.println(ordinaryRx.recv#()!.unwrap())!;
                sendingJob.join#()!;

                waitingTx, waitingRx := channel.bounded<i32>(0)!;
                var both = [move waitingTx, move waitingRx]() !i32 => {
                    var reader = move(waitingRx);
                    var value = 1;
                    (select {
                        waitingTx.send(move(value)) => 2,
                        got := reader.recv#() => 3,
                    })!
                };
                var waiting = group.spawnOwned#<i32>(move(both))!;
                var checkpoint = () !void => {};
                var fence = group.spawn#<void>(move(checkpoint))!;
                fence.join#()!;
                waiting.cancel();
                var outcome = waiting.join#();
                io.println(result.errorOf(outcome).unwrap() == channel.ChannelError.Cancelled)!;
            }
        """, "48\n52\n63\ntrue\n")

    def test_channel_helpers_borrow_their_endpoints(self):
        source = self.source("channel.vqr", """
            import (channel)
            func main() !i32 {
                tx, rx := channel.bounded<i32>(1)!;
                channel.send(tx, 12)!;
                if channel.recv(mut rx)!.unwrap() != 12 { return 1; }
                switch channel.trySend(tx, 30) {
                    channel.TrySendResult.Sent => {},
                    _ => { return 2; },
                }
                switch channel.tryRecv(mut rx) {
                    channel.TryRecv.Value(item) => if item == 30 { 0 } else { 3 },
                    _ => 4,
                }
            }
        """)
        self.process(VAQC, "run", source)

        raw = self.source("raw.vqr", """
            import (channel)
            func main() !void {
                tx, rx := channel.bounded<i32>(1)!;
                var item = unsafe { channel.tryRecv(raw rx) };
            }
        """)
        rejected = self.process(VAQC, "check", raw, good=False)
        self.assertIn(b"no accessible overload matches", rejected.stderr)

    def test_task_channel_single_worker(self):
        self.hosted(r"""
            import (channel, task, time)
            func exchange(capacity: usize, receiveFirst: bool) !void {
                var group = task.TaskGroup.withWorkers(1)!;
                tx, rx := channel.bounded<i32>(capacity)!;
                var put = [move tx]() !void => {
                    tx.send(41)!;
                    tx.send(42)!;
                    tx.close();
                };
                var get = [move rx]() !i32 => {
                    var reader = move(rx);
                    var first = reader.recv#()!.unwrap();
                    var next = reader.recv#()!.unwrap();
                    if reader.recv#()! != null { panic("receiver did not close"); }
                    first + next
                };
                if receiveFirst {
                    var reader = group.spawnOwned#<i32>(move(get))!;
                    var writer = group.spawn#<void>(move(put))!;
                    io.println(reader.join#()!)!;
                    writer.join#()!;
                } else {
                    var writer = group.spawn#<void>(move(put))!;
                    var reader = group.spawnOwned#<i32>(move(get))!;
                    io.println(reader.join#()!)!;
                    writer.join#()!;
                }
            }
            func main() !void {
                exchange(1, true)!;
                exchange(1, false)!;
                exchange(0, true)!;
                exchange(0, false)!;

                var group = task.TaskGroup.withWorkers(1)!;
                tx, rx := channel.bounded<i32>(0)!;
                var waitReceiver = [move rx]() !bool => {
                    var reader = move(rx);
                    reader.recv#()! catch (reason) { return reason == channel.ChannelError.Cancelled; };
                    false
                };
                var receiver = group.spawnOwned#<bool>(move(waitReceiver))!;
                var marker = () bool => true;
                var parked = group.spawn#<bool>(marker)!;
                if !parked.join#()! { panic("worker did not make progress"); }
                receiver.cancel();
                io.println(receiver.join#()!)!;

                delayed, sink := channel.bounded<i32>(0)!;
                var waitSender = [move delayed]() !i32 => {
                    switch delayed.sendPreserving(73) {
                        channel.SendResult.Cancelled(value) => value,
                        _ => -1,
                    }
                };
                var sender = group.spawn#<i32>(move(waitSender))!;
                var checkpoint = group.spawn#<bool>(marker)!;
                if !checkpoint.join#()! { panic("worker did not make progress"); }
                sender.cancel();
                io.println(sender.join#()!)!;
                switch sink.tryRecv#() {
                    channel.TryRecv.Closed => {},
                    _ => panic("cancelled offer is still present"),
                }

                timeoutTx, timeoutRx := channel.bounded<i32>(0)!;
                var timeout = [move timeoutRx]() !bool => {
                    var reader = move(timeoutRx);
                    reader.recvTimeout#(time.Duration.fromMillis(5))! catch (reason) {
                        return reason == channel.ChannelError.Timeout;
                    };
                    false
                };
                var timer = group.spawnOwned#<bool>(move(timeout))!;
                io.println(timer.join#()!)!;

                timedTx, timedRx := channel.bounded<i32>(1)!;
                timedTx.send(7)!;
                var sendWithDeadline = [move timedTx]() !i32 => {
                    switch timedTx.sendTimeout(11, time.Duration.fromMillis(5)) {
                        channel.SendResult.Cancelled(value) => value,
                        _ => -1,
                    }
                };
                var expired = group.spawn#<i32>(move(sendWithDeadline))!;
                io.println(expired.join#()!)!;
                io.println(timedRx.recv#()!.unwrap())!;
            }
        """, "83\n" * 4 + "true\n73\ntrue\n11\n7\n", "-O2")

    def test_spec_standalone_and_project_examples(self):
        spec = (REPOSITORY / "docs/language-spec-v0.1.5.md").read_text(encoding="utf-8")

        def blocks(section):
            return re.findall(r"```cpp\n(.*?)```", section, flags=re.S)

        section = spec.split("### 4.1", 1)[1].split("### 4.2", 1)[0]
        examples = [block for block in blocks(section) if "func main()" in block]
        self.assertEqual(len(examples), 2)
        for index, (example, expected) in enumerate(zip(examples, ("Hello", "single file"))):
            source = self.source(f"standalone{index}.vqr", example)
            self.process(VAQC, "build", source, "-o", "standalone")
            self.assertEqual(self.process("./standalone").stdout.decode().strip(), expected)

        # The v0.1.5 appendix illustrates legacy anonymous/file-path project syntax.
        # Exercise the migrated shipped package layout instead.
        project = REPOSITORY / "examples/projects/local_import"
        self.process(VAQC, "build", project, "-o", "example")
        self.assertEqual(self.process("./example").stdout, b"42\n")

    def test_shipped_task_channel_example(self):
        source = REPOSITORY / "examples/stdlib/task_channel.vqr"
        self.process(VAQC, "build", source, "-o", "spec")
        self.assertEqual(self.process("./spec").stdout.decode(), "".join(f"{i*i}\n" for i in range(10)))

    def test_task_submission_copies_only_copyable_and_reclaims_rejected_owners(self):
        self.hosted("""
            import (task, time)
            class Counted {
                #copy: enable
                pub var id: i32;
                pub copy() Self {
                    io.println(100 + id)! catch {};
                    Counted{id: id}
                }
                deinit() { io.println(200 + id)! catch {}; }
            }
            class Owned {
                #copy: disabled
                pub var id: i32;
                deinit() { io.println(id)! catch {}; }
            }
            func typed() i32 { 5 }
            func main() !void {
                var group = task.TaskGroup.withWorkers(1)!;
                var ordinary = task.spawn<i32, func() i32>(mut group, typed)!;
                io.println(ordinary.join#()!)!;
                {
                    var seed = Counted{id: 3};
                    var callback = [seed]() i32 => seed.id;
                    io.println(8)!;
                    var copied = group.spawn#<i32>(callback)!;
                    io.println(copied.join#()!)!;
                    var forwarded = task.spawn<i32>(mut group, callback)!;
                    io.println(forwarded.join#()!)!;
                    io.println(callback())!;
                }
                {
                    var ownedValue = Owned{id: 31};
                    var callback = [move ownedValue]() i32 => ownedValue.id;
                    var submitted = group.spawnOwned#<i32>(move(callback))!;
                    io.println(submitted.join#()!)!;
                }
                {
                    var ownedValue = Owned{id: 32};
                    var callback = [move ownedValue]() i32 => ownedValue.id;
                    var submitted = group.spawnOwned#<i32>({ move(callback) })!;
                    io.println(submitted.join#()!)!;
                }
                {
                    var ownedValue = Owned{id: 33};
                    var callback = [move ownedValue]() !i32 => {
                        task.sleep(time.Duration.fromSeconds(30))!;
                        ownedValue.id
                    };
                    var sleeper = group.spawnOwned#<i32>(move(callback))!;
                    sleeper.cancel();
                    io.println(sleeper.join#()! catch (reason) {
                        if reason != task.TaskError.Cancelled { return reason; }
                        34
                    })!;
                }
                group.close#()!;
                var ownedValue = Owned{id: 41};
                var callback = [move ownedValue]() void => { io.println(999)! catch {}; };
                group.spawnOwned#<void>(move(callback))! catch (reason) {
                    if reason != task.TaskError.GroupClosed { return reason; }
                    io.println(51)!;
                    return;
                };
                panic("a closed group accepted work");
            }
        """, "5\n103\n8\n103\n203\n3\n103\n203\n3\n3\n203\n203\n31\n31\n32\n32\n33\n34\n41\n51\n", "-O2")
        for name, body, expected in (
            ("named_owner", "group.spawnOwned#<i32>(callback);", b"move parameter requires 'move object'"),
            ("value_owner", "group.spawn#<i32>(move(callback));", b"no accessible overload"),
            ("named_copyable", "var repeatable = plain; group.spawnOwned#<i32>(repeatable);",
             b"move parameter requires 'move object'"),
        ):
            with self.subTest(name=name):
                source = self.source(name + "/main.vqr", """
                    import (task)
                    class Transfer {
                        #copy: disabled
                        pub var id: i32;
                    }
                    func plain() i32 { 5 }
                    func f() !void {
                        var group = task.TaskGroup();
                        var owner = Transfer{id: 6};
                        var callback = [move owner]() i32 => owner.id;
                """ + body + "\n}")
                diagnostic = self.process(VAQC, "check", source, good=False).stderr
                self.assertIn(expected, diagnostic)

    def test_lightweight_tasks_yield_sleep_cancel_and_join(self):
        self.hosted('''
            import (atomic, core, mem, task, time)
            class Resource {
                #copy: disabled
                pub var code: i32;
                deinit() { io.println(code)! catch {}; }
            }
            func main() !void {
                var group = task.TaskGroup.withWorkers(1)!;
                var definite = mem.Shared<atomic.Atomic<u8>>.new(atomic.Atomic<u8>(0))!;
                var other = definite.clone();
                var waitForOther = [move other]() !i32 => {
                    var id = task.currentId();
                    if core.isNone<task.TaskId>(id) { panic("missing task ID"); }
                    for other.asPtr().load(atomic.Order.Acquire) < 1 { task.yieldNow()!; }
                    44
                };
                var first = group.spawn#<i32>(move(waitForOther))!;
                var source = [move definite]() !void => {
                    var moved = move(definite);
                    var flag = moved.asPtr();
                    // This fixture has a unique writer and the cell operations are atomic.
                    unsafe { constCast<*atomic.Atomic<u8>>(flag).store#(1, atomic.Order.Release); }
                };
                var signal = group.spawn#<void>(move(source))!;
                io.println(first.join#()!)!;
                signal.join#()!;
                io.println(first.join#()! catch (reason) {
                    if reason == task.TaskError.AlreadyJoined { 1 } else { -1 }
                })!;

                var waiting = () !i32 => { task.sleep(time.Duration.fromSeconds(30))!; 0 };
                var sleeper = group.spawn#<i32>(waiting)!;
                var available = sleeper.tryJoin#()!;
                io.println(core.isNone<i32>(available))!;
                sleeper.cancel();
                io.println(sleeper.join#()! catch (reason) {
                    if reason == task.TaskError.Cancelled { 2 } else { -2 }
                })!;
                var timer = () !i32 => { task.sleep(time.Duration.fromMillis(3))!; 8 };
                var tick = group.spawn#<i32>(timer)!;
                io.println(tick.join#()!)!;
                var carried = Resource{code: 71};
                var make = [move carried]() Resource => move(carried);
                var unclaimed = group.spawnOwned#<Resource>(move(make))!;
                group.joinAll#()!;
                io.println(group.activeCount())!;
                group.close#()!;
                var ignored = unclaimed.join#()! catch (reason) {
                    if reason == task.TaskError.GroupClosed { io.println(3)!; }
                    return;
                };
            }
        ''', '44\n1\ntrue\n2\n8\n0\n71\n3\n', '-O2')

    def test_build_artifacts(self):
        source = self.source("math.vqr", '''
            package math
            export "C" func square(x: i32) i32 { x*x }
            func main() void {}
        ''')
        for kind, name in [("llvm-ir", "math.ll"), ("bc", "math.bc"), ("asm", "math.s"), ("obj", "math.o"),
                           ("staticlib", "libmath.a"), ("sharedlib", "libmath.so"), ("exe", "math")]:
            self.process(VAQC, source, f"--emit={kind}", "-o", name)
            self.assertTrue((self.root / name).stat().st_size)
        self.process("llvm-as", "math.ll", "-o", "checked.bc")
        self.process("llvm-dis", "math.bc", "-o", "checked.ll")
        self.process("./math")
        consumer = self.source("consumer.c", "extern int square(int); int main(void) { return square(7)!=49; }")
        for library in ("libmath.a", "libmath.so"):
            self.process("cc", consumer, f"./{library}", "-o", "consumer")
            self.process("./consumer")
        bad = self.source("bad.vqr", "package bad func oops() i32 { false }")
        previous = (self.root / "math").read_bytes()
        self.process(VAQC, bad, "-o", "math", good=False)
        self.assertEqual((self.root / "math").read_bytes(), previous)


if __name__ == "__main__":
    unittest.main()
