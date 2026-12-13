"""Exercise the installed editor server's JSON-RPC entry point."""
import io
import json
import os
import subprocess
import sys
import unittest

from acceptance import CompilerCase, REPOSITORY, VAQC


class EditorAcceptance(CompilerCase):
    def test_lsp_rejects_invalid_protocol_frames(self):
        server = REPOSITORY / "editors/zed/src/server.py"
        for frame in (
            b"Content-Length: -1\r\n\r\n",
            b"Content-Length: 33554433\r\n\r\n",
            b"Content-Length: 2\r\nContent-Length: 2\r\n\r\n{}",
            b"Content-Length: 4\r\n\r\nnull",
            b"Content-Length: 20\r\n\r\n{}",
            b"Header: " + b"x" * 8192 + b"\r\n",
        ):
            with self.subTest(frame=frame[:40]):
                result = self.process(sys.executable, server, self.root, input=frame, good=False)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(b"vaqrin lsp:", result.stderr)
                self.assertNotIn(b"Traceback", result.stderr)

    def test_standard_library_sources_parse(self):
        packages = REPOSITORY / "stdlib"
        for directory in sorted(path for path in packages.iterdir() if path.is_dir()):
            sources = sorted(directory.glob("*.vqr"))
            if sources:
                with self.subTest(package=directory.name):
                    self.process(VAQC, "check", "--syntax-only", *sources)

    def test_formatter_and_syntax_only(self):
        source = self.source("tooling.vqr", "import (unavailable)\nfunc main() i32 {\n\treturn 0;  \n}\n")
        form = "import (unavailable)\n\nfunc main() i32 {\n    return 0;\n}\n"
        self.assertEqual(self.process(VAQC, "fmt", source).stdout.decode(), form)
        self.process(VAQC, "fmt", "--check", source, good=False)
        self.process(VAQC, "fmt", "--write", source)
        self.assertEqual(source.read_text(encoding="utf-8"), form)
        self.process(VAQC, "fmt", "--check", source)
        self.process(VAQC, "check", "--syntax-only", source)
        self.process(VAQC, "check", source, good=False)
        source.write_text('func f() void { var text = "📚"; @ }', encoding="utf-8")
        failure = self.process(VAQC, "check", "--syntax-only", "--diagnostics=json",
                               source, good=False)
        diagnostic = json.loads(failure.stderr)
        self.assertTrue(diagnostic["code"].startswith("E1"))
        self.assertEqual(diagnostic["path"], str(source))
        self.assertEqual(diagnostic["range"]["start"]["character"],
                         len('func f() void { var text = "📚"; '.encode("utf-16-le")) // 2)
        second = self.source("second.vqr", "func () void {}\n")
        valid = self.source("valid.vqr", "import (unavailable)\nfunc f() void {}\n")
        batch = self.process(VAQC, "check", "--syntax-only", "--diagnostics=json",
                             source, valid, second, good=False)
        self.assertEqual([json.loads(line)["path"] for line in batch.stderr.splitlines()],
                         [str(source), str(second)])
        self.process(VAQC, "check", "--syntax-only", "-", input=valid.read_bytes())
        piped = self.process(VAQC, "check", "--syntax-only", "--diagnostics=json", "-",
                             input=source.read_bytes(), good=False)
        self.assertEqual(json.loads(piped.stderr), {**diagnostic, "path": "<stdin>"})

    def test_box_and_callable_hints_use_source_names(self):
        source = self.source("own.vqr", r'''
            class Counter {
                pub var value: i32;
                pub init(start: i32) : value(start) {}
            }
            func main() !void {
                var owner = new Counter(41)!;
                var transform = (value: i32) i32 => value + 1;
            }
        ''')
        hints = self.process(VAQC, "check", "--editor-hints", source)
        self.assertEqual([entry["type"] for entry in json.loads(hints.stdout)],
                         ["^Counter", "func(i32) i32"])

    def test_v020_formatter_and_address_hints(self):
        source = self.source("ref.vqr", """package sample;
func first(a: in i32,b: in i32) *const i32 {
 raw a
}
func example() void {
 var x=1;
 var y=first(x,2);
}
""")
        self.process(VAQC, "fmt", "--write", source)
        self.process(VAQC, "fmt", "--check", source)
        self.assertIn("func first(a: in i32, b: in i32) *const i32", source.read_text())
        result = self.process(VAQC, "check", "--editor-hints", source)
        self.assertEqual([entry["type"] for entry in json.loads(result.stdout)], ["i32", "*const i32"])

    def test_compiler_reports_resolved_callable_contexts(self):
        source = self.source("callables.vqr", """
            func inspect<T, F: func(item: in T) *const T>(item: in T, f: in F) *const T {
                f(item)
            }
            func update<F: func#(item: in i32) i32>(f: mut F) i32 { f#(1) }
            func once<F: move func() i32>(f: move F) i32 { (move f)() }
            func check() !i32 {
                var number = 3;
                var a = *inspect(number, item => raw item);
                var counter = [number](item: in i32) i32 => { number += item; number };
                var b = update(mut counter);
                var box = new i32(5)!;
                var consumer = [move box]() i32 => (move box).intoInner();
                a + b + once(move(consumer))
            }
        """)
        result = self.process(VAQC, "check", "--editor-callables", source)
        contexts = [item for item in json.loads(result.stdout) if item["selected"]]
        self.assertEqual([(item["argument"], item["receiver"], item["passing"], item["result"], item["source"])
                          for item in contexts],
                         [(1, "in", "in", "*const i32", 0), (0, "mut", "mut", "i32", 0),
                          (0, "move", "move", "i32", 0)])
        self.assertEqual([item["parameters"] for item in contexts],
                         [[{"name": "item", "type": "in i32"}], [{"name": "item", "type": "in i32"}], []])

    def test_formatter_preserves_callable_receiver_and_argument_modes(self):
        source = self.source("constraints.vqr", """func read<F:func(item: in i32) *const i32+Copyable>() void {}
func write<F:func # (item: in i32) i32+Movable>() void {}
func take<F:Movable+move   func(item: move ^i32) void>() void {}
func transfer(box: move ^i32) ^i32 { move ( (box) ) }
""")
        self.process(VAQC, "fmt", "--write", source)
        self.assertEqual(source.read_text(), """func read<F: func(item: in i32) *const i32 + Copyable>() void {}

func write<F: func#(item: in i32) i32 + Movable>() void {}

func take<F: Movable + move func(item: move ^i32) void>() void {}

func transfer(box: move ^i32) ^i32 {
    move box
}
""")
        self.process(VAQC, "fmt", "--check", source)
        self.process(VAQC, "check", "--syntax-only", source)

    def test_interpolation_preserves_expression_symbols(self):
        source = self.source("main.vqr", '''func main() !void {
    var value=42;
    var label=f"界 {{value}} {value:04X} {f"{value}"!}"!;
}
''')
        self.process(VAQC, "fmt", "--write", source)
        self.process(VAQC, "fmt", "--check", source)
        data = source.read_bytes()
        symbols = json.loads(self.process(VAQC, "check", "--editor-workspace-symbols", source).stdout)
        declaration = data.index(b"value")
        uses = {item["begin"] for item in symbols if item["declaration"] == declaration}
        self.assertIn(data.index(b"value:04X"), uses)
        self.assertIn(data.rindex(b"value"), uses)
        self.assertNotIn(data.index(b"value}}"), uses)
        script = """import server, sys
code = server.masked(sys.stdin.read())
assert code.count('value') == 3 and '04X' not in code, code
assert 'value' in server.masked('f"{pick({x: value}, "}")}"')
assert 'value' in server.masked('f"{value')
"""
        self.process(sys.executable, "-c", "import sys; sys.path.insert(0, " +
                     repr(str(REPOSITORY / "editors/zed/src")) + ")\n" + script, input=data)

    def test_formatter_preserves_contextual_aggregate_fields(self):
        source = self.source("aggregate.vqr", """class Point { pub var x: i32; }
func origin() Point {
return {x :1};
}
func main() i32 { origin().x }
""")
        self.process(VAQC, "fmt", "--write", source)
        self.assertIn("    return {x: 1};", source.read_text())
        self.process(VAQC, "fmt", "--check", source)
        symbols = json.loads(self.process(VAQC, "check", "--editor-workspace-symbols", source).stdout)
        data = source.read_bytes()
        declaration = data.index(b"x: i32")
        use = data.index(b"x: 1")
        self.assertTrue(any(item["begin"] == use and item["declaration"] == declaration
                            for item in symbols), symbols)

    def test_formatter_canonicalizes_writable_references_and_preserves_explicit_in(self):
        source = self.source("markers.vqr", """func read(x: in i32) i32 { x }
func apply(x: mut i32) void {
    ref # alias = x;
    var n = read(in alias);
}
""")
        self.process(VAQC, "fmt", "--write", source)
        self.assertIn("ref# alias = x;\n    var n = read(in alias);", source.read_text())
        self.process(VAQC, "fmt", "--check", source)
        self.process(VAQC, "check", source)

    def test_generator_diagnostics_and_inferred_binding(self):
        source = self.source("generator.vqr", """
            generator pair() (i64, i64) { yield (1, 2); }
            func main() void {
                var generatorObject = pair();
                var item = generatorObject.next#();
            }
        """)
        result = self.process(VAQC, "check", "--editor-hints", source)
        types = [entry["type"] for entry in json.loads(result.stdout)]
        self.assertTrue(types[0].startswith("generator "))
        self.assertEqual(types[1], "?(i64, i64)")
        bad = self.source("yield.vqr", "func f() i64 { yield 1; }")
        result = self.process(VAQC, "check", "--syntax-only", "--diagnostics=json", bad, good=False)
        diagnostic = json.loads(result.stderr)
        self.assertEqual(diagnostic["code"], "E231")
        self.assertIn("only allowed in a generator", diagnostic["message"])

    def test_formatter_preserves_expression_roles(self):
        source = self.source("style.vqr", """func main() i32 {
var n=1+2*3;
var b=n<12&&n>0;
n+=4;
var value = target("first thirty-character argument here", "the second argument makes this call longer still", negative(-n));
var selected=generic<i32>(1,2);
n
}
""")
        expected = """func main() i32 {
    var n = 1 + 2 * 3;
    var b = n < 12 && n > 0;
    n += 4;
    var value = target("first thirty-character argument here", "the second argument makes this call longer still", negative(-n));
    var selected = generic<i32>(1, 2);
    n
}
"""
        self.assertEqual(self.process(VAQC, "fmt", source).stdout.decode(), expected)
        source.write_text(expected, encoding="utf-8")
        self.process(VAQC, "fmt", "--check", source)
        self.process(VAQC, "check", "--syntax-only", source)
        compact = "func f(a: i32 ,b: i32) i32 {\r\n a+b\r\n}\r\n"
        result = self.process(VAQC, "fmt", "--tab-size=2", "--use-tabs", "-", input=compact.encode())
        self.assertEqual(result.stdout, b"func f(a: i32, b: i32) i32 {\n    a + b\n}\n")
        failure = self.process(VAQC, "fmt", "--diagnostics=json", "-", input=b"@", good=False)
        self.assertTrue(json.loads(failure.stderr)["code"].startswith("E1"))

    def test_formatter_canonical_structure_and_idempotence(self):
        compact = """package demo;import(io);class Point{pub var x:i32;pub method value()i32{x}}
func main()i32{var p=Point{x:1};var n=0;for var i=0;i<3;i++{n+=p.value();}if n>0{n+=1;}else{n-=1;}switch n{1=>2,_=>n}}"""
        expected = """package demo;

import (io);

class Point {
    pub var x: i32;
    pub method value() i32 {
        x
    }
}

func main() i32 {
    var p = Point{x: 1};
    var n = 0;
    for var i = 0; i < 3; i++ {
        n += p.value();
    }
    if n > 0 {
        n += 1;
    } else {
        n -= 1;
    }
    switch n {
        1 => 2,
        _ => n
    }
}
"""
        messy = compact.replace(";", ";  \n  ").replace("{", " {  \n ")
        # Both layouts have identical token streams and no newline-sensitive
        # constructs; the formatter, not the original newline count, decides.
        for value in (compact, messy, expected):
            with self.subTest(value=value):
                result = self.process(VAQC, "fmt", "-", input=value.encode())
                self.assertEqual(result.stdout.decode(), expected)
        source = self.source("canonical.vqr", compact)
        self.process(VAQC, "check", "--syntax-only", source)
        self.process(VAQC, "fmt", "--write", source)
        self.process(VAQC, "check", "--syntax-only", source)
        self.process(VAQC, "fmt", "--check", source)

    def test_formatter_canonical_empty_and_type_syntax(self):
        for data in (b"", b"  \t\r\n", b"\f\v"):
            self.assertEqual(self.process(VAQC, "fmt", "-", input=data).stdout, b"")
        original = "func f(a:[]const *const(i32,),b:[2]i32) (i32,){(b[0],)}"
        expected = "func f(a: []const *const (i32,), b: [2]i32) (i32,) {\n    (b[0],)\n}\n"
        result = self.process(VAQC, "fmt", "-", input=original.encode())
        self.assertEqual(result.stdout.decode(), expected)
        self.assertEqual(self.process(VAQC, "fmt", "-", input=result.stdout).stdout, result.stdout)

    def test_formatter_comments_literals_and_token_boundaries(self):
        original = """// header
class Cell{#copy: disabled
pub var x:i32; /* member */ pub method value()i32{x}}
func f(r:mut !i32)void{r! = 10; // keep inline
var pair=(1,); var text="/* ; } //"; /* preserve
block body */ var xs=[2]i32{1,2}; var p=raw r; var a=xs[0];}
"""
        source = self.source("trivia.vqr", original)
        form = self.process(VAQC, "fmt", source).stdout.decode()
        self.assertIn("#copy: disabled\n", form)
        self.assertIn("r! = 10; // keep inline", form)
        self.assertIn('"/* ; } //"', form)
        self.assertIn("/* preserve\nblock body */", form)
        self.assertIn("(1,)", form)
        self.assertIn("[2]i32{1, 2}", form)
        self.assertIn("xs[0]", form)
        self.assertEqual(self.process(VAQC, "fmt", "-", input=form.encode()).stdout.decode(), form)
        source.write_text(form, encoding="utf-8")
        self.process(VAQC, "check", "--syntax-only", source)
        bad = self.source("broken-format.vqr", "func f( {")
        original_bad = bad.read_bytes()
        self.process(VAQC, "fmt", "--write", bad, good=False)
        self.assertEqual(bad.read_bytes(), original_bad)

    def test_multi_file_overlays_and_compiler_local_symbols(self):
        entry = self.source("app/main.vqr", "func main() void {}")
        helper_dir = self.root / "app/helper"
        helper_dir.mkdir()
        helper = helper_dir / "body.vqr"
        content = ("import (helper)\nfunc main() i32 {\n"
                   '    /* 📚 */ var n = helper.read();\n'
                   "    var call = [n]() i32 => n;\n"
                   "    call()\n"
                   "}\n")
        edited = self.source("buffers/main.vqr", content)
        new_helper = self.source("buffers/helper.vqr", "package helper\npub func read() i32 { 42 }")
        overlays = self.source("overlays.json", json.dumps({str(entry): str(edited), str(helper): str(new_helper)}))
        result = self.process(VAQC, "check", "--editor-symbols", "--overlay-map", overlays, entry)
        symbols = json.loads(result.stdout)
        data = content.encode()
        binding = data.index(b"n =")
        points = [item for item in symbols if item["declaration"] == binding]
        self.assertEqual(len(points), 3)
        self.assertEqual(sum(item["definition"] for item in points), 1)
        self.assertTrue(all(data[item["begin"]:item["end"]] == b"n" for item in points))
        self.assertFalse(helper.exists())

    def test_local_import_completion(self):
        main = self.source("main.vqr", 'package app\nimport (io, report, logic)\n'
                           'func main() !void { io.println(report.total(10, logic.count()))!; }\n')
        self.source("report/functions.vqr", "package report\npub func total(first: i32, second: i32) i32 { first + second }\n")
        self.source("package.toml", '[build]\nentry = "app::main"\n[dependencies]\n'
                    'logic = { path = "deps/logic-src" }\n')
        self.source("custom/summary.vqr", "package custom\npub func count() i32 { 1 }\n")
        self.source("deps/logic-src/main.vqr", "package logic\npub func count() i32 { 21 }\n")
        self.process(VAQC, "lock", self.root)
        self.process(VAQC, "check", main)
        uri = main.as_uri()

        def message(method, params, identifier=None):
            data = {"jsonrpc": "2.0", "method": method, "params": params}
            if identifier is not None:
                data["id"] = identifier
            body = json.dumps(data).encode()
            return f"Content-Length: {len(body)}\r\n\r\n".encode() + body

        requests = message("initialize", {}, 0)
        cases = ['import (io, "rep|", custom)',
                 'import (io, report, cus|)',
                 ('import (io, /* hidden */ report)\n'
                  'func main() !void {\n  rep|\n}'),
                 'import (io, report)\nfunc main() !void {\n  report.|\n}',
                 'import (rep|)',
                 'import (logi|)',
                 'import (logic)\nfunc f() void { logic.| }']
        for version, marked in enumerate(cases, 1):
            before, after = marked.split("|")
            source = before + after
            position = {"line": before.count("\n"), "character": len(before.rsplit("\n", 1)[-1])}
            document = {"uri": uri, "version": version}
            if version == 1:
                requests += message("textDocument/didOpen", {"textDocument": {**document, "text": source}})
            else:
                requests += message("textDocument/didChange", {"textDocument": document,
                                    "contentChanges": [{"text": source}]})
            requests += message("textDocument/completion", {"textDocument": {"uri": uri},
                                "position": position}, version)
        requests += message("shutdown", {}, len(cases) + 1) + message("exit", {})
        result = self.process(sys.executable, REPOSITORY / "editors/zed/src/server.py", self.root, input=requests)
        replies = {}
        stream = io.BytesIO(result.stdout)
        while header := stream.readline():
            length = int(header.split(b":", 1)[1])
            self.assertEqual(stream.readline(), b"\r\n")
            reply = json.loads(stream.read(length))
            if "id" in reply:
                self.assertNotIn("error", reply)
                replies[reply["id"]] = reply["result"]
        self.assertEqual(replies[1], [])
        self.assertEqual(replies[2], [{"label": "custom", "kind": 9}])
        self.assertIn({"label": "report", "kind": 9}, replies[3])
        self.assertEqual([item["label"] for item in replies[4]], ["total"])
        self.assertEqual(replies[5], [{"label": "report", "kind": 9}])
        self.assertEqual(replies[6], [{"label": "logic", "kind": 9}])
        self.assertEqual([item["label"] for item in replies[7]], ["count"])

    def test_editor_features_on_unsaved_source(self):
        original = self.source("main.vqr", "func f() void {}\n")
        source = "import (parse as reader)\nfunc f() void {\n    var value = 10;\n    reader.\n}\n"
        uri = original.as_uri()
        with subprocess.Popen(
            [sys.executable, REPOSITORY / "editors/zed/src/server.py", REPOSITORY],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**os.environ, "VAQC": str(VAQC)},
        ) as server:
            self.addCleanup(lambda: server.poll() is None and server.kill())

            def send(method, params=None, identifier=None):
                message = {"jsonrpc": "2.0", "method": method, "params": params or {}}
                if identifier is not None:
                    message["id"] = identifier
                body = json.dumps(message).encode()
                server.stdin.write(f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
                server.stdin.flush()

            def receive():
                header = server.stdout.readline()
                self.assertTrue(header)
                size = int(header.split(b":", 1)[1])
                self.assertEqual(server.stdout.readline(), b"\r\n")
                return json.loads(server.stdout.read(size))

            send("initialize", {"capabilities": {"textDocument": {
                "completion": {"completionItem": {"snippetSupport": True}},
                "signatureHelp": {"signatureInformation": {
                    "parameterInformation": {"labelOffsetSupport": True}}}}}}, identifier=1)
            capabilities = receive()["result"]["capabilities"]
            self.assertEqual(capabilities["positionEncoding"], "utf-16")
            for name in ("hover", "definition", "declaration", "implementation", "typeDefinition", "inlayHint",
                         "signatureHelp", "documentFormatting"):
                self.assertTrue(capabilities[name + "Provider"])
            doc = {"uri": uri, "version": 1, "text": source}
            send("textDocument/didOpen", {"textDocument": doc})
            send("textDocument/completion", {"textDocument": {"uri": uri},
                  "position": {"line": 3, "character": 11}}, 2)
            messages = [receive(), receive()]
            items = next(message["result"] for message in messages if message.get("id") == 2)
            completion = next(item for item in items if item["label"] == "parseInt")
            self.assertEqual(completion["insertText"], "parseInt($0)")
            self.assertEqual(completion["insertTextFormat"], 2)
            self.assertIn("func parseInt", completion["detail"])
            diagnostics = next(message["params"] for message in messages if "params" in message)
            self.assertEqual(diagnostics["version"], 1)
            self.assertTrue(diagnostics["diagnostics"][0]["code"].startswith("E1"))
            source = """import (parse as reader)
interface Greeter {
    method greet() i32;
}
class GreeterImpl {
    #implements: Greeter
    pub method greet() i32 { 42 }
}
func sample(value: i32) !i32 {
    var number = 3;
    var instance = GreeterImpl();
    var fromCall = instance.greet();
    var parsed = reader.parseInt<i32>("7")!;
    number + value + fromCall + parsed
}
"""
            source += """class Point { pub var x: i32; }
class Line { pub var start: Point; }
func total(p: in Point) i32 { p.x }
func aggregates() i32 {
    var line=Line{start:{x :1}};
    line.start.x + total({x :2})
}
"""
            send("textDocument/didChange", {"textDocument": {"uri": uri, "version": 2},
                                           "contentChanges": [{"text": source}]})
            clean = receive()["params"]
            self.assertEqual(clean["version"], 2)
            self.assertEqual(clean["diagnostics"], [])

            def position(line, word):
                return {"line": line, "character": source.splitlines()[line].index(word)}

            def request(method, **fields):
                send("textDocument/" + method, {"textDocument": {"uri": uri}, **fields}, 4)
                reply = receive()
                self.assertEqual(reply.get("id"), 4)
                self.assertNotIn("error", reply)
                return reply["result"]

            def parameter_labels(signature):
                label = signature["label"].encode("utf-16-le")
                return [label[first * 2:last * 2].decode("utf-16-le")
                        for first, last in (param["label"] for param in signature["parameters"])]

            def go(method, row, word, destination):
                found = request(method, position=position(row, word))
                self.assertEqual([(item["uri"], item["range"]["start"]["line"]) for item in found],
                                 [(uri, destination)])

            go("definition", 13, "number", 9)
            go("declaration", 13, "number", 9)
            go("typeDefinition", 11, "instance", 4)
            go("implementation", 5, "Greeter", 4)
            go("implementation", 2, "greet", 6)
            hover = request("hover", position=position(11, "greet"))
            self.assertIn("method greet() i32", hover["contents"]["value"])
            hover = request("hover", position=position(13, "parsed"))
            self.assertIn("parsed: i32", hover["contents"]["value"])
            go("definition", 19, "x :", 15)
            go("definition", 20, "x :", 15)
            go("typeDefinition", 20, "line", 16)
            imported = request("definition", position=position(12, "parseInt"))
            self.assertTrue(imported and all(item["uri"].endswith("/stdlib/parse/integer.vqr") for item in imported))
            signatures = request("signatureHelp", position=position(12, '"7"'))
            self.assertEqual(signatures["activeParameter"], 0)
            active = signatures["signatures"][signatures["activeSignature"]]
            self.assertEqual(parameter_labels(active), ["value: in str"])
            self.assertIn("parseInt<i32>(value: in str) !i32", active["label"])
            self.assertTrue(any("radix: u8" in parameter_labels(item) for item in signatures["signatures"]))
            existing_call = request("completion", position=position(12, "<i32>"))
            self.assertNotIn("insertText", next(item for item in existing_call if item["label"] == "parseInt"))
            hints = request("inlayHint", range={"start": {"line": 9, "character": 0},
                                               "end": {"line": 13, "character": 0}})
            self.assertEqual({hint["position"]["line"]: hint["label"] for hint in hints},
                             {9: ": i32", 10: ": GreeterImpl", 11: ": i32", 12: ": i32"})
            formatting = request("formatting", options={"tabSize": 2, "insertSpaces": False})
            self.assertIn("    var number = 3;", formatting[0]["newText"])
            self.assertIn("Line{start: {x: 1}}", formatting[0]["newText"])
            self.assertEqual(original.read_text(), "func f() void {}\n")

            cursor = position(9, "number")
            actions = request("codeAction", range={"start": cursor, "end": cursor},
                              context={"only": ["refactor.rewrite"], "diagnostics": []})
            action, = actions
            change, = action["edit"]["documentChanges"]
            self.assertEqual(action["kind"], "refactor.rewrite")
            self.assertEqual(change["textDocument"]["version"], 2)
            self.assertEqual(change["edits"][0]["newText"], ": i32")

            found = request("references", position=position(13, "number"),
                            context={"includeDeclaration": True})
            self.assertEqual([item["range"]["start"]["line"] for item in found], [9, 13])
            prepared = request("prepareRename", position=position(13, "number"))
            self.assertEqual(prepared["start"], position(13, "number"))
            renamed = request("rename", position=position(13, "number"), newName="totalCount")
            change, = renamed["documentChanges"]
            self.assertEqual(change["textDocument"], {"uri": uri, "version": 2})
            self.assertEqual([item["newText"] for item in change["edits"]], ["totalCount", "totalCount"])
            send("textDocument/rename", {"textDocument": {"uri": uri},
                                         "position": position(13, "number"), "newName": "value"}, 4)
            self.assertIn("error", receive())

            invalid_type = source.replace('reader.parseInt<i32>("7")!', 'reader.parseInt<i32>(true)!')
            send("textDocument/didChange", {"textDocument": {"uri": uri, "version": 3},
                                           "contentChanges": [{"text": invalid_type}]})
            failure = receive()["params"]
            self.assertEqual(failure["version"], 3)
            self.assertTrue(failure["diagnostics"][0]["code"].startswith("E2"))

            source = """func bindings() void {
    a, b := (i16(1), i64(2));
    /* 🚀 */ var total = i16(2);
    ref# alias = total;
    for i in i64(0)..b { alias += a; }
    for j := i16(0); j < a; j++ { alias += j; }
    var opt: ?*i16 = some(raw alias);
    switch opt { some(ptr) => { (*ptr)++; }, null => {}, }
    switch opt { some(ref borrowed) => { (*borrowed)++; }, null => {}, }
}
"""
            send("textDocument/didChange", {"textDocument": {"uri": uri, "version": 4},
                                           "contentChanges": [{"text": source}]})
            # An editor can ask for hints before the debounced check has finished.
            send("textDocument/inlayHint", {"textDocument": {"uri": uri}, "range": {
                "start": {"line": 0, "character": 0}, "end": {"line": 10, "character": 0}}}, 5)
            checked, result = sorted((receive(), receive()), key=lambda msg: msg.get("id", 0))
            self.assertEqual(checked["params"]["diagnostics"], [])
            self.assertEqual(result["id"], 5)
            expected = {}
            short = {1, 5}
            for row, name, hint in ((1, "a", "i16"), (1, "b", "i64"), (2, "total", "i16"),
                                    (3, "alias", "i16"), (4, "i", "i64"), (5, "j", "i16"),
                                    (7, "ptr", "*i16"), (8, "borrowed", "*i16")):
                line = source.splitlines()[row]
                end = line.index(name, 8 if row == 4 else 0) + len(name)
                label = hint if row in short else (": " if row in (2, 3) else ":") + hint
                expected[row, len(line[:end].encode("utf-16-le")) // 2] = (label, row in short)
            self.assertEqual({(hint["position"]["line"], hint["position"]["character"]):
                              (hint["label"], hint.get("paddingLeft", False))
                              for hint in result["result"]}, expected)

            source = """import (bufio, coll)
func query(scanner: *bufio.Scanner) !void {
    num := scanner.readInt#<i32>()!;
    vec := coll.Vec<i32>();
    rest := vec.splitOff#(0)!;
    for i in 0..num {}
    empty := coll.Vec<i32>.withCapacity(0)!;
    unknownName;
}
"""
            send("textDocument/didChange", {"textDocument": {"uri": uri, "version": 5},
                                           "contentChanges": [{"text": source}]})
            failure = receive()["params"]
            self.assertIn("unknownName", failure["diagnostics"][0]["message"])
            hover = request("hover", position=position(4, "splitOff"))
            self.assertIn("!coll.Vec<i32>", hover["contents"]["value"])
            self.assertNotIn("Self", hover["contents"]["value"])
            hover = request("hover", position=position(2, "readInt"))
            self.assertIn("!i32", hover["contents"]["value"])
            hover = request("hover", position=position(4, "rest"))
            self.assertIn("rest: coll.Vec<i32>", hover["contents"]["value"])
            hover = request("hover", position=position(6, "withCapacity"))
            self.assertIn("!coll.Vec<i32>", hover["contents"]["value"])
            self.assertNotIn("Self", hover["contents"]["value"])
            hints = request("inlayHint", range={"start": {"line": 2, "character": 0},
                                               "end": {"line": 6, "character": 0}})
            self.assertIn((5, ":i32"), [(item["position"]["line"], item["label"]) for item in hints])

            source = """func lookup(value: ?i32) Maybe<i32> { value }
func forward(value: ?i32) Maybe<i32> {
    var a = value?;
    var b = lookup(value)!?;
    a + b
}
type Maybe<T> = !(MaybeValue<T>);
type MaybeValue<T> = ?T;
"""
            send("textDocument/didChange", {"textDocument": {"uri": uri, "version": 6},
                                           "contentChanges": [{"text": source}]})
            self.assertEqual(receive()["params"]["diagnostics"], [])
            hints = request("inlayHint", range={"start": {"line": 2, "character": 0},
                                               "end": {"line": 4, "character": 0}})
            self.assertEqual([(item["position"]["line"], item["label"]) for item in hints],
                             [(2, ": i32"), (3, ": i32")])
            source = source.replace("    var a", "    unknownName;\n    var a")
            send("textDocument/didChange", {"textDocument": {"uri": uri, "version": 7},
                                           "contentChanges": [{"text": source}]})
            self.assertIn("unknownName", receive()["params"]["diagnostics"][0]["message"])
            hover = request("hover", position=position(5, "b"))
            self.assertIn("b: i32", hover["contents"]["value"])
            helper = self.source("helper/body.vqr", "package helper\npub func count() i32 { 4 }\n")
            source = "import (helper)\nfunc f() i32 { helper.count() }\n"
            send("textDocument/didChange", {"textDocument": {"uri": uri, "version": 8},
                                           "contentChanges": [{"text": source}]})
            self.assertEqual(receive()["params"]["diagnostics"], [])
            found = request("references", position=position(1, "count"),
                            context={"includeDeclaration": True})
            self.assertEqual({item["uri"] for item in found}, {uri, helper.as_uri()})
            rename = request("rename", position=position(1, "count"), newName="countItems")
            self.assertEqual({item["textDocument"]["uri"] for item in rename["documentChanges"]},
                             {uri, helper.as_uri()})
            self.assertTrue(all(item["edits"][0]["newText"] == "countItems"
                                for item in rename["documentChanges"]))

            helper.write_text("package helper\npub class Element { pub var value: i32; }\n", encoding="utf-8")
            source = "import (helper)\nfunc f() i32 { var x: helper.Element = helper.Element{value: 4}; x.value }\n"
            send("textDocument/didChange", {"textDocument": {"uri": uri, "version": 9},
                                           "contentChanges": [{"text": source}]})
            self.assertEqual(receive()["params"]["diagnostics"], [])
            changed = request("rename", position=position(1, "Element"), newName="Value")
            self.assertEqual({edit["textDocument"]["uri"]: len(edit["edits"])
                              for edit in changed["documentChanges"]}, {uri: 2, helper.as_uri(): 1})

            field = request("rename", position=position(1, "value"), newName="quantity")
            self.assertEqual({edit["textDocument"]["uri"]: len(edit["edits"])
                              for edit in field["documentChanges"]}, {uri: 2, helper.as_uri(): 1})

            helper.write_text("""package helper
pub class Boxed<T: Copyable> {
    pub var size: T;
    pub init(input: T) : size(input) {}
    pub method measure() T { size }
}
pub class Other { pub var size: i32; }
""", encoding="utf-8")
            source = """import (helper)
func f() i32 {
    var item = helper.Boxed<i32>(4);
    var maybe = some(item);
    var other = helper.Other{size: 5};
    item.measure() + item.size + (maybe?.size orelse 0) + other.size
}
"""
            send("textDocument/didChange", {"textDocument": {"uri": uri, "version": 10},
                                           "contentChanges": [{"text": source}]})
            self.assertEqual(receive()["params"]["diagnostics"], [])
            cursor = position(5, "size")
            found = request("references", position=cursor, context={"includeDeclaration": True})
            self.assertEqual({path: [item["range"]["start"]["line"] for item in found
                                     if item["uri"] == path] for path in (uri, helper.as_uri())},
                             {uri: [5, 5], helper.as_uri(): [2, 3, 4]})
            field = request("rename", position=cursor, newName="capacity")
            self.assertEqual({edit["textDocument"]["uri"]: len(edit["edits"])
                              for edit in field["documentChanges"]}, {uri: 2, helper.as_uri(): 3})

            source = """import (parse as reader, coll)
func 𐐀(left, right: i32) i32 { left + right }
func makePair<A: Copyable, B: Copyable>(first: A, second: B) (A, B) { (first, second) }
func invoke<T: Copyable>(call: func(T, T) T, pair: (T, T), fallback: T) T { fallback }
func test() !i32 {
    var callback: func(i32, i32) i32 = 𐐀;
    var value = invoke<i32>(callback, makePair<i32, i32>(1, 2), 3);
    var grouped = invoke<i32>(callback, (7, 8), 9);
    var n = reader.parseInt<i32>("7", 10)!;
    var vec = coll.Vec<i32>();
    var rest = vec.splitOff#(0)!;
    value + grouped + n + callback(10, 11) + 𐐀(12, 13)
}
"""
            send("textDocument/didChange", {"textDocument": {"uri": uri, "version": 11},
                                           "contentChanges": [{"text": source}]})
            self.assertEqual(receive()["params"]["diagnostics"], [])

            def signature_at(row, word):
                cursor = position(row, word)
                cursor["character"] = len(source.splitlines()[row][:cursor["character"]].encode("utf-16-le")) // 2
                help = request("signatureHelp", position=cursor)
                return help["activeParameter"], help["signatures"][help["activeSignature"]]

            active, signature = signature_at(6, "3);")
            self.assertEqual(active, 2)
            self.assertEqual(parameter_labels(signature), ["call: func(i32, i32) i32", "pair: (i32, i32)", "fallback: i32"])
            self.assertEqual(signature_at(7, "8),")[0], 1)
            active, signature = signature_at(8, '"7"')
            self.assertEqual((active, parameter_labels(signature)), (0, ["value: in str", "radix: u8"]))
            _, signature = signature_at(10, "0)!")
            self.assertIn("!coll.Vec<i32>", signature["label"])
            active, signature = signature_at(11, "11)")
            self.assertEqual((active, parameter_labels(signature)), (1, ["i32", "i32"]))
            active, signature = signature_at(11, "13)")
            self.assertEqual((active, parameter_labels(signature)), (1, ["left: i32", "right: i32"]))

            source = """func measure<T, F: func(item: in T) i32>(item: in T, callback: in F) i32 { callback(item) }
func f() i32 {
    var number = 7;
    /* 📚 */ measure(number, )
}
"""
            send("textDocument/didChange", {"textDocument": {"uri": uri, "version": 12},
                                           "contentChanges": [{"text": source}]})
            self.assertTrue(receive()["params"]["diagnostics"])
            active, signature = signature_at(3, ")")
            self.assertEqual(active, 1)
            documentation = signature["parameters"][active]["documentation"]["value"]
            self.assertIn("func(item: in i32) i32", documentation)
            self.assertIn("Parameter passing: `in`", documentation)
            column = source.splitlines()[3].split(")")[0]
            completions = request("completion", position={"line": 3,
                                                          "character": len(column.encode("utf-16-le")) // 2})
            item = next(item for item in completions if item["label"] == "Lambda")
            self.assertEqual(item["insertText"], "(item: in i32) i32 => { $0 }")

            send("shutdown", identifier=3)
            self.assertEqual(receive()["id"], 3)
            send("exit")
            self.assertEqual(server.wait(timeout=5), 0)
        self.assertEqual(original.read_text(), "func f() void {}\n")


if __name__ == "__main__":
    unittest.main()
