"""Run I/O v2 failure injection, file identity, and resumable I/O cases."""
import errno
import os
import resource
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor

from acceptance import CompilerCase, VAQC


class IoV2Acceptance(CompilerCase):
    def test_token_text_borrows_its_actual_owning_storage(self):
        self.hosted("""
            import (bufio, parse);
            func main() !void {
                var source = io.MemoryReader("true 42 1.5 done".asBytes());
                var scanner = bufio.newScanner(raw source)!;
                io.println(parse.parseBool(scanner.next#()!.unwrap().text())!)!;
                io.println(scanner.readInt#<i32>()!)!;
                io.println(scanner.readFloat#<f64>()! == 1.5)!;
                io.println(scanner.nextString#()!.unwrap())!;
            }
        """, "true\n42\ntrue\ndone\n")
        source = self.source("temporary/main.vqr", """
            package main; import (bufio, io);
            func main() !void {
                var scanner = bufio.newScanner(io.stdin())!;
                var view = scanner.next#()!.unwrap().text();
            }
        """)
        self.assertIn(b"borrow from a temporary", self.process(VAQC, "check", source, good=False).stderr)

    def test_ordinary_text_view_tracks_the_proven_backing_storage(self):
        prelude = "package main; import (bufio, io);"
        self.hosted("""
            import (bufio)
            func forward(item: in bufio.Token) str { item.text() }
            func main() !void {
                var item = bufio.Token("word", 0, 4);
                var view = forward(item);
                io.println(view.asBytes()[0] == 119)!;
                var other = bufio.Token("new", 0, 3);
                var unusedView = other.text();
                other = bufio.Token("next", 0, 4);
                io.println(other.text())!;
            }
        """, "true\nnext\n")
        cases = {
            "escape": ('func leak() str { var token = bufio.Token("word", 0, 4); token.text() } '
                       'func main() void { var text = leak(); }', "local storage cannot escape"),
            "moved": ('func main() void { var item = bufio.Token("word", 0, 4); '
                      'var view = item.text(); var moved = move item; var byte = view.asBytes()[0]; }',
                      "projected storage position was invalidated"),
            "replaced": ('func main() void { var item = bufio.Token("word", 0, 4); '
                         'var view = item.text(); item = bufio.Token("other", 0, 5); '
                         'var byte = view.asBytes()[0]; }', "projected storage position was invalidated"),
        }
        for name, (body, diagnostic) in cases.items():
            with self.subTest(case=name):
                source = self.source(name + "/main.vqr", prelude + body)
                self.assertIn(diagnostic.encode(), self.process(VAQC, "check", source, good=False).stderr)

    def test_copy_uses_open_file_identity_and_reports_failures(self):
        original = self.root / "source"
        original.write_bytes(b"binary\x00payload")
        os.link(original, self.root / "hard")
        (self.root / "soft").symlink_to("source")
        (self.root / "missing-link").symlink_to("absent")
        (self.root / "loop-a").symlink_to("loop-b")
        (self.root / "loop-b").symlink_to("loop-a")
        (self.root / "target").write_bytes(b"x" * 64)
        (self.root / "empty").touch()
        denied = self.root / "denied"
        denied.mkdir()
        (denied / "file").write_bytes(b"hidden")
        denied.chmod(0)
        full_device = ""
        if sys.platform == "linux":
            full_device = f'''
                    var disk = fs.copy("source", "/dev/full");
                    io.println(result.errorOf(disk).unwrap() == io.systemError({errno.ENOSPC}))!;
            '''
        try:
            self.hosted(f"""
                import (fs, result)
                func main() !void {{
                    var aliases = [3]str{{"source", "hard", "soft"}};
                    for alias in aliases[:] {{
                        var copy = fs.copy("source", alias);
                        io.println(result.errorOf(copy).unwrap() == fs.FsError.SameFile)!;
                        io.println(fs.sameFile("source", alias)!)!;
                    }}
                    io.println(fs.copy("source", "target")! == 14)!;
                    io.println(fs.copy("empty", "new-empty")! == 0)!;
                    io.println(!fs.sameFile("source", "target")!)!;
                    io.println(!fs.tryExists("missing-link")!)!;
                    io.println(!fs.tryExists("source/absent")!)!;
                    var loop = fs.tryExists("loop-a");
                    io.println(result.errorOf(loop).unwrap() == io.systemError({errno.ELOOP}))!;
                    var denied = fs.tryExists("denied/file");
                    io.println(result.errorOf(denied).unwrap() == io.systemError({errno.EACCES}))!;
                    var permission = fs.copy("source", "denied/rejected");
                    io.println(result.errorOf(permission).unwrap() == io.systemError({errno.EACCES}))!;
                    {full_device}
                }}
            """, "true\n" * (15 if full_device else 14))
        finally:
            denied.chmod(0o700)
        self.assertEqual(original.read_bytes(), b"binary\x00payload")
        self.assertEqual((self.root / "target").read_bytes(), original.read_bytes())
        self.assertEqual((self.root / "new-empty").read_bytes(), b"")
        self.assertFalse((denied / "rejected").exists())

    def test_body_and_scanner_preserve_partial_progress(self):
        self.hosted(r"""
            import (bufio, bytes, http, result)
            class SplitWriter {
                #implements: io.Writer
                pub var sink: io.MemoryWriter;
                pub var calls: i32;
                pub method# write(src: []const u8) !usize {
                    calls++;
                    switch calls {
                        1 => sink.write#(src[0..2]),
                        2 => io.IoError.WouldBlock,
                        _ => sink.write#(src),
                    }
                }
                pub method# flush() !void {calls++;}
            }
            class SplitReader {
                #implements: io.Reader
                pub var source: io.MemoryReader;
                pub var calls: i32;
                pub method# read(dst: []u8) !usize {
                    calls++;
                    switch calls {
                        1 => source.read#(dst[0..2]),
                        2 => io.IoError.WouldBlock,
                        _ => source.read#(dst),
                    }
                }
            }
            func main() !void {
                var writer = SplitWriter{sink: io.MemoryWriter(), calls: 0};
                var body = http.Body.fromBytes("payload".asBytes())!;
                var interrupted = body.writeTo#(raw writer);
                io.println(result.errorOf(interrupted).unwrap() == io.IoError.WouldBlock)!;
                io.println(body.len() == 5 && body.writeTo#(raw writer)! == 5 && body.isComplete())!;
                io.println(bytes.equal(writer.sink.asSlice(), "payload".asBytes()))!;

                var input = SplitReader{source: io.MemoryReader(" payload rest".asBytes()), calls: 0};
                var scanner = bufio.Scanner(raw input)!;
                var partial = scanner.next#();
                io.println(result.errorOf(partial).unwrap() == io.IoError.WouldBlock)!;
                var token = scanner.next#()!.unwrap();
                io.println(token.text() == "payload" && token.start() == 1 && token.end() == 8)!;
                io.println(scanner.next#()!.unwrap().text() == "rest")!;

                var lines = SplitReader{source: io.MemoryReader("payload\nsecond".asBytes()), calls: 0};
                var buffered = bufio.BufferedReader(raw lines, 4)!;
                var interruptedLine = buffered.readLine#(7);
                io.println(result.errorOf(interruptedLine).unwrap() == io.IoError.WouldBlock)!;
                io.println(buffered.readLine#(7)!.unwrap() == "payload")!;
                io.println(buffered.readLine#(7)!.unwrap() == "second")!;

                var first = io.MemoryWriter();
                var second = SplitWriter{sink: io.MemoryWriter(), calls: 0};
                var targets = [2]*io.Writer{raw first, raw second};
                var fanout = io.MultiWriter(targets[:]);
                var payload = "payload".asBytes();
                var interruptedWrite = fanout.write#(payload);
                io.println(result.errorOf(interruptedWrite).unwrap() == io.IoError.WouldBlock)!;
                var pendingFlush = fanout.flush#();
                io.println(result.errorOf(pendingFlush).unwrap() == io.IoError.WouldBlock && second.calls == 2)!;
                var wrong = fanout.write#("changed".asBytes());
                io.println(result.errorOf(wrong).unwrap() == io.IoError.InvalidArgument)!;
                io.println(fanout.write#(payload)! == 7)!;
                io.println(bytes.equal(first.asSlice(), payload) && bytes.equal(second.sink.asSlice(), payload))!;
                fanout.flush#()!;
                io.println(second.calls == 4)!;

                var teeInput = io.MemoryReader(payload);
                var mirror = SplitWriter{sink: io.MemoryWriter(), calls: 0};
                var tee = io.tee(raw teeInput, raw mirror);
                var dst = [7]u8{0, 0, 0, 0, 0, 0, 0};
                var interruptedRead = tee.read#(dst[:]);
                io.println(result.errorOf(interruptedRead).unwrap() == io.IoError.WouldBlock)!;
                io.println(tee.read#(dst[0..1])! == 1 && tee.read#(dst[1..7])! == 6)!;
                io.println(bytes.equal(dst[:], payload) && bytes.equal(mirror.sink.asSlice(), payload))!;
            }
        """, "true\n" * 18)

    def test_writable_library_adapters_compile(self):
        cases = {
            "net": """
                import (net)
                func f(tcp:mut net.AsyncTcpStream, listener:mut net.AsyncTcpListener,
                       udp:mut net.AsyncUdpSocket) !void {
                    tcp.shutdownRead#()!;
                    listener.close#()!;
                    udp.close#()!;
                    var hosts=net.resolveHost("localhost")!;
                }
            """,
            "http": """
                import (http)
                func f(server:mut http.Server, asyncServer:mut http.AsyncServer,
                       response:mut http.Response, headers:mut http.HeaderMap,
                       connection:mut http.AsyncConnection, pool:mut http.AsyncPool,
                       request:*http.Request, consumer:*http.ResponseConsumer) !void {
                    server.close#()!; asyncServer.close#()!; response.close#()!;
                    var values=headers.getAll("example")!; headers.clear#();
                    var query=http.decodeQuery("a=b")!;
                    connection.sendStreaming#(request, consumer)!;
                    pool.sendStreaming#("http://localhost", request, null, consumer)!;
                }
            """,
            "files-and-streams": """
                import (fs, asyncstream, log, time, url)
                func f(file:mut fs.File, one:mut asyncstream.ChannelStream<i32>,
                       both:mut asyncstream.StreamMerge<i32>, records:mut log.BufferHandler) !void {
                    var options=fs.OpenOptions(); options.read#(true);
                    var opened=fs.open("fixture",options)!;
                    file.setPermissions#(fs.Permissions(384))!;
                    var item=one.nextTimeout#(time.Duration.fromSeconds(1))!;
                    one.close#(); both.close#(); records.clear#();
                    var query=url.parseQuery("a=b&c=d")!;
                    var removed=query.remove#("a");
                    var items=[2](str,str){("a","b"),("c","d")};
                    var encoded=url.encodeQuery(items[:])!;
                }
            """,
        }
        for name, program in cases.items():
            with self.subTest(name=name):
                source = self.source(name + ".vqr", program)
                self.process(VAQC, "check", source)

    def test_async_stream_combinators_call_writable_source(self):
        program = """
            import (asyncstream, core)
            class Counter {
                #copy: disabled
                #implements: asyncstream.Stream<i32>
                var index:i32;
                pub init():index(0) {}
                pub method# next() core.ResultOptional<i32> {
                    if index == 4 { return null; }
                    index++;
                    some(index)
                }
            }
            func twice(n:move i32) !i32 { n*2 }
            func aboveTwo(n:*const i32) !bool { *n>2 }
            func show(n:move i32) !void { io.println(n) }
            func main() !void {
                var source=Counter();
                var mapped=asyncstream.map<i32,i32>(move(source),twice);
                var filtered=asyncstream.filter<i32>(move(mapped),aboveTwo);
                var limited=asyncstream.take<i32>(move(filtered),2);
                var sink=show;
                asyncstream.forEach<i32>(mut limited,mut sink)!;
                io.println(limited.next#()! == null)!;
                // COPY_CONTROL
            }
        """
        self.hosted(program, "4\n6\ntrue\n")
        self.hosted(program.replace("#copy: disabled", "#copy: enable").replace("// COPY_CONTROL", """
            var original=Counter();
            var copy=asyncstream.StreamTake<Counter,i32>(original,1);
            io.println(copy.next#()!.unwrap())!;
            io.println(original.next#()!.unwrap())!;
        """), "4\n6\ntrue\n1\n1\n")

    def test_stdout_broken_pipe_is_catchable(self):
        source = self.source("broken_pipe.vqr", f"""
            import (io)
            func main() i32 {{
                io.print("payload")! catch (reason) {{
                    return if reason == io.systemError({errno.EPIPE}) {{ 0 }} else {{ 2 }};
                }};
                1
            }}
        """)
        self.process(VAQC, "build", source, "-o", "broken_pipe")
        read_end, write_end = os.pipe()
        os.close(read_end)
        try:
            process = subprocess.run([self.root / "broken_pipe"], stdout=write_end, timeout=5)
            self.assertEqual(process.returncode, 0)
        finally:
            os.close(write_end)

    def test_progress_and_resumption(self):
        self.hosted(r"""
            import (bytes, result)

            class FaultyWriter {
                #implements: io.Writer
                pub var sink: io.MemoryWriter;
                pub var calls: i32;
                pub method# write(src: []const u8) !usize {
                    calls++;
                    switch calls {
                        1 => sink.write#(src[0..2]),
                        2 => io.IoError.WouldBlock,
                        3 => io.IoError.Interrupted,
                        4 => io.IoError.Cancelled,
                        5 => io.IoError.DeadlineExceeded,
                        6 => io.systemError(28),
                        _ => sink.write#(src),
                    }
                }
                pub method# flush() !void {}
            }

            class FaultyReader {
                #implements: io.Reader
                pub var source: io.MemoryReader;
                pub var calls: i32;
                pub method# read(dst: []u8) !usize {
                    calls++;
                    if calls == 1 { return source.read#(dst[0..2]); }
                    if calls == 2 { return io.IoError.Cancelled; }
                    source.read#(dst)
                }
            }

            func main() !void {
                var writer = FaultyWriter{sink: io.MemoryWriter(), calls: 0};
                var data = "payload".asBytes();
                var sent: usize = 0;
                var first = io.writeAll(raw writer, data, mut sent);
                io.println(sent == 2 && result.errorOf(first).unwrap() == io.IoError.WouldBlock)!;
                var second = io.writeAll(raw writer, data, mut sent);
                io.println(sent == 2 && result.errorOf(second).unwrap() == io.IoError.Interrupted)!;
                var cancelled = io.writeAll(raw writer, data, mut sent);
                io.println(sent == 2 && result.errorOf(cancelled).unwrap() == io.IoError.Cancelled)!;
                var timeout = io.writeAllProgress(raw writer, data[sent..data.len()])!;
                io.println(timeout.processed == 0 && timeout.status == io.ReadStatus.DeadlineExceeded)!;
                var disk = io.writeAll(raw writer, data, mut sent);
                io.println(sent == 2 && result.errorOf(disk).unwrap() == io.systemError(28))!;
                io.writeAll(raw writer, data, mut sent)!;
                io.println(sent == 7 && bytes.equal(writer.sink.asSlice(), data))!;

                var reader = FaultyReader{source: io.MemoryReader(data), calls: 0};
                var dst = [7]u8{0, 0, 0, 0, 0, 0, 0};
                var run = io.readExactProgress(raw reader, dst[:])!;
                io.println(run.processed == 2 && run.status == io.ReadStatus.Cancelled)!;
                var received = run.processed;
                io.readExact(raw reader, dst[:], mut received)!;
                io.println(received == 7 && bytes.equal(dst[:], data))!;
                var eof = io.readExactProgress(raw reader, dst[:])!;
                io.println(eof.processed == 0 && eof.status == io.ReadStatus.Eof)!;

                var atLeast = FaultyReader{source: io.MemoryReader(data), calls: 0};
                var offset: usize = 0;
                var partial = io.readAtLeast(raw atLeast, dst[:], 4, mut offset);
                io.println(offset == 2 && result.errorOf(partial).unwrap() == io.IoError.Cancelled)!;
                io.println(io.readAtLeast(raw atLeast, dst[:], 4, mut offset)! == 7 && offset == 7)!;
            }
        """, "true\n" * 11)

    def test_progress_requires_an_exclusive_checked_place(self):
        self.hosted("""
            import (bytes, result)
            func main() !void {
                var writer = io.MemoryWriter();
                var payload = "payload".asBytes();
                var sent: usize = 8;
                var outOfRange = io.writeAll(raw writer, payload, mut sent);
                io.println(sent == 8 && writer.asSlice().len() == 0 &&
                    result.errorOf(outOfRange).unwrap() == io.IoError.InvalidCount)!;
                sent = 0;
                {
                    ref# loan = sent;
                    io.writeAll(raw writer, payload, mut loan)!;
                    io.println(loan == payload.len())!;
                }
                io.println(sent == 7 && bytes.equal(writer.asSlice(), payload))!;

                var reader = io.MemoryReader(payload);
                var target = [2]u8{0, 0};
                var taken: usize = 3;
                var invalid = io.readExact(raw reader, target[:], mut taken);
                io.println(taken == 3 && reader.remaining() == 7 &&
                    result.errorOf(invalid).unwrap() == io.IoError.InvalidCount)!;
                var short = io.MemoryReader("x".asBytes());
                taken = 0;
                var earlyEnd = io.readExact(raw short, target[:], mut taken);
                io.println(taken == 1 && target[0] == 120 &&
                    result.errorOf(earlyEnd).unwrap() == io.IoError.UnexpectedEof)!;
            }
        """, "true\n" * 5)

        for case, declaration, argument, expected in (
            ("raw", "var sent: usize = 0;", "raw sent", b"no accessible overload"),
            ("read_only", "const sent: usize = 0;", "sent", b"read-only object mutably"),
            ("active_loan", "var sent: usize = 0; ref shared = sent;", "sent",
             b"access conflicts with active borrow"),
        ):
            with self.subTest(case=case):
                source = self.source(case + "/main.vqr", """
                    package main
                    import (io)
                    func main() !void {
                        var writer = io.MemoryWriter();
                """ + declaration + """
                        io.writeAll(raw writer, "payload".asBytes(), mut """ + argument + """)!;
                    }
                """)
                audit = ("--audit-borrows",) if b"active borrow" in expected else ()
                result = self.process(VAQC, "check", *audit, source, good=False)
                self.assertIn(expected, result.stderr)

    def test_copy_resumes_its_pending_scratch(self):
        self.hosted(r"""
            import (bytes, result)

            class Sink {
                #implements: io.Writer
                pub var output: io.MemoryWriter;
                pub var attempts: i32;
                pub method# write(data: []const u8) !usize {
                    attempts++;
                    if attempts == 1 { return output.write#(data[0..2]); }
                    if attempts == 2 { return io.IoError.Cancelled; }
                    output.write#(data)
                }
                pub method# flush() !void {}
            }

            func main() !void {
                var data = "abcdefghi".asBytes();
                var reader = io.MemoryReader(data);
                var writer = Sink{output: io.MemoryWriter(), attempts: 0};
                var scratch = [5]u8{0, 0, 0, 0, 0};
                var cursor = io.CopyCursor();
                var stopped = cursor.transfer#(raw reader, raw writer, 9, scratch[:]);
                io.println(result.errorOf(stopped).unwrap() == io.IoError.Cancelled)!;
                io.println(cursor.copied() == 2 && cursor.pending() == 3 && reader.remaining() == 4)!;
                var total = cursor.transfer#(raw reader, raw writer, 9, scratch[:])!;
                io.println(total == 9 && bytes.equal(writer.output.asSlice(), data))!;
            }
        """, "true\n" * 3)

    def test_finish_retries_pending_suffix_and_seals_writer(self):
        self.hosted(r"""
            import (bufio, bytes, result)

            class Sink {
                #implements: io.Writer
                pub var memory: io.MemoryWriter;
                pub var writes: i32;
                pub var flushes: i32;
                pub method# write(src: []const u8) !usize {
                    writes++;
                    if writes == 1 { return memory.write#(src[0..2]); }
                    if writes == 2 { return io.IoError.WouldBlock; }
                    memory.write#(src)
                }
                pub method# flush() !void {
                    flushes++;
                    if flushes == 1 { return io.IoError.WriteFailed; }
                }
            }

            func main() !void {
                var target = Sink{memory: io.MemoryWriter(), writes: 0, flushes: 0};
                var writer = bufio.BufferedWriter(raw target, 8)!;
                io.writeString(raw writer, "payload")!;
                var buffered = writer.finish#();
                io.println(writer.buffered() == 5 && result.errorOf(buffered).unwrap() == io.IoError.WouldBlock)!;
                var failed = writer.finish#();
                io.println(writer.buffered() == 0 && result.errorOf(failed).unwrap() == io.IoError.WriteFailed)!;
                writer.finish#()!;
                writer.finish#()!;
                io.println(target.flushes == 2 && bytes.equal(target.memory.asSlice(), "payload".asBytes()))!;
                var closed = writer.write#("!".asBytes());
                io.println(result.errorOf(closed).unwrap() == io.IoError.Closed)!;
                var replacement = io.MemoryWriter();
                writer.reset#(raw replacement)!;
                io.writeString(raw writer, "next")!;
                writer.finish#()!;
                io.println(bytes.equal(replacement.asSlice(), "next".asBytes()))!;
            }
        """, "true\n" * 5)

    def test_reactor_update_timeout_fd_reuse_and_close(self):
        first_read, first_write = os.pipe()
        next_read, next_write = os.pipe()
        try:
            os.write(first_write, b"x")
            source = self.source("main.vqr", f"""
                import (io, reactor, result, time)
                extern "C" func dup2(source: i32, target: i32) i32;
                extern "C" func write(fd: i32, data: *const u8, length: usize) isize;
                func main() !void {{
                    var r = reactor.Reactor.open()!;
                    var old = r.register#({first_read}, reactor.Interest.read())!;
                    io.println(unsafe {{ dup2({next_read}, {first_read}) }} == {first_read})!;
                    var replacement = r.register#({first_read}, reactor.Interest.read())!;
                    var event = r.wait#(some(time.Duration.zero()))!.unwrap();
                    io.println(event.watch.value == old.value && event.readable)!;
                    r.remove#(old)!;
                    var missing = r.update#(old, reactor.Interest.read());
                    io.println(result.errorOf(missing).unwrap() == reactor.ReactorError.UnknownWatch)!;
                    io.println(r.wait#(some(time.Duration.fromMillis(10)))! == null)!;
                    var writer = r.register#({next_write}, reactor.Interest.write())!;
                    var ready = r.wait#(some(time.Duration.zero()))!.unwrap();
                    io.println(ready.watch.value == writer.value && ready.writable)!;
                    r.update#(writer, reactor.Interest.read())!;
                    var byte: u8 = 65;
                    io.println(unsafe {{ write({next_write}, raw byte, 1) }} == 1)!;
                    var next = r.wait#(some(time.Duration.fromMillis(50)))!.unwrap();
                    io.println(next.watch.value == replacement.value && next.readable)!;
                    r.close#();
                    r.close#();
                    var closed = r.wait#(null);
                    io.println(result.errorOf(closed).unwrap() == io.IoError.Closed)!;

                    for iteration in 0..256 {{
                        var cleanup = reactor.Reactor.open()!;
                        cleanup.register#({next_read}, reactor.Interest.read())!;
                    }}
                }}
            """)
            self.process(VAQC, source, "-o", "probe")
            proc = subprocess.run(
                [self.root / "probe"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5,
                pass_fds=(first_read, next_read, next_write),
                preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64)),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout, b"true\n" * 8)
        finally:
            for fd in (first_read, first_write, next_read, next_write):
                os.close(fd)

    def test_async_udp_and_process_pipes(self):
        self.hosted(r"""
            import (bytes, net, path, process, task, time)
            func main() !void {
                var group = task.TaskGroup.withWorkers(1)!;
                var local = net.parseSocketAddr("127.0.0.1:0")!;
                var receiver = net.AsyncUdpSocket.bind(local)!;
                var address = receiver.localAddr()!;
                var collect = [move receiver]() !bool => {
                    var receiver = move(receiver);
                    var scratch = [3]u8{0, 0, 0};
                    var deadline = some(time.Deadline.after(time.Duration.fromSeconds(2))!);
                    var packet = receiver.recvFrom#(scratch[:], deadline)!;
                    packet.len == 3 && packet.truncated && bytes.equal(scratch[:], "abc".asBytes())
                };
                var deliver = [local, address]() !void => {
                    var sender = net.AsyncUdpSocket.bind(local)!;
                    var count = sender.sendTo#("abcdef".asBytes(), address, null)!;
                    if count != 6 { panic("UDP datagram was split"); }
                };
                var recv = group.spawnOwned#<bool>(move(collect))!;
                var send = group.spawn#<void>(move(deliver))!;
                io.println(recv.join#()!)!;
                send.join#()!;

                var echo = () !bool => {
                    var command = process.Command.new(path.fromString("/bin/cat")!);
                    command.stdin#(process.Stdio.Piped);
                    command.stdout#(process.Stdio.Piped);
                    var child = command.spawn()!;
                    var deadline = some(time.Deadline.after(time.Duration.fromSeconds(2))!);
                    {
                        var input = child.stdin#().unwrap();
                        if input.writeAsync#("abc".asBytes(), deadline)! != 3 { return false; }
                        input.close#()!;
                    }
                    var dst = [3]u8{0, 0, 0};
                    {
                        var output = child.stdout#().unwrap();
                        var count: usize = 0;
                        for count < dst.len() {
                            var n = output.readAsync#(dst[count..dst.len()], deadline)!;
                            if n == 0 { return false; }
                            count += n;
                        }
                        var eof = [1]u8{0};
                        if output.readAsync#(eof[:], deadline)! != 0 { return false; }
                    }
                    child.wait#()!.success() && bytes.equal(dst[:], "abc".asBytes())
                };
                var child = group.spawn#<bool>(move(echo))!;
                io.println(child.join#()!)!;
            }
        """, "true\n" * 2)

    def test_async_socket_wrappers_transfer_descriptor_owners(self):
        self.hosted(r"""
            import (net)
            extern "C" func fcntl(fd: c_int, command: c_int) c_int;

            func main() !void {
                var local = net.parseSocketAddr("127.0.0.1:0")!;
                var udpFd: i32;
                {
                    var udp = net.UdpSocket.bind(local)!;
                    udpFd = udp.systemDescriptor()!;
                    var address = udp.localAddr()!;
                    var socket = net.AsyncUdpSocket.fromUdp(move(udp))!;
                    io.println(socket.localAddr()!.port() == address.port())!;
                    io.println(unsafe { fcntl(udpFd, 1) } >= 0)!;
                }
                io.println(unsafe { fcntl(udpFd, 1) } < 0)!;

                var listener = net.TcpListener.bind(local)!;
                var tcpFd: i32;
                {
                    var tcp = net.TcpStream.connect(listener.localAddr()!)!;
                    tcpFd = tcp.systemDescriptor()!;
                    var asynchronous = net.AsyncTcpStream.fromTcp(move(tcp))!;
                    io.println(asynchronous.systemDescriptor()! == tcpFd)!;
                    var handedBack = net.AsyncTcpStream.intoTcp(move(asynchronous));
                    io.println(handedBack.systemDescriptor()! == tcpFd)!;
                }
                io.println(unsafe { fcntl(tcpFd, 1) } < 0)!;
            }
        """, "true\n" * 6)

        for kind, conversion in (
            ("UdpSocket", "net.AsyncUdpSocket.fromUdp(input)!"),
            ("TcpStream", "net.AsyncTcpStream.fromTcp(input)!"),
            ("AsyncTcpStream", "net.AsyncTcpStream.intoTcp(input)"),
        ):
            with self.subTest(kind=kind):
                source = self.source("owned_socket.vqr", f"""
                    import (net)
                    func invalid(input: move net.{kind}) !void {{
                        var wrapped = {conversion};
                    }}
                """)
                result = self.process(VAQC, "check", source, good=False)
                self.assertIn(b"move parameter requires 'move object' or an owning temporary", result.stderr)

    def test_async_tcp_one_worker_and_deadlines(self):
        self.hosted(r"""
            import (bytes, coll, net, result, task, time)

            func main() !void {
                var listener = net.AsyncTcpListener.bind(net.parseSocketAddr("127.0.0.1:0")!)!;
                var address = listener.localAddr()!;
                var group = task.TaskGroup.withWorkers(1)!;
                var serve = [move listener] () !i32 => {
                    var count: i32 = 0;
                    for index in 0..32 {
                        var deadline = time.Deadline.after(time.Duration.fromSeconds(4))!;
                        socket, _ := listener.accept#(some(deadline))!;
                        socket.setReadDeadline#(some(deadline));
                        var data = [4]u8{0, 0, 0, 0};
                        io.readExact(raw socket, data[:])!;
                        if bytes.equal(data[:], "ping".asBytes()) { count++; }
                        io.writeString(raw socket, "pong")!;
                        socket.shutdownWrite#()!;
                    }
                    count
                };
                var server = group.spawnOwned#<i32>(move(serve))!;
                var calls = coll.Vec<task.Task<bool>>();
                for index in 0..32 {
                    var call = [address] () !bool => {
                        var deadline = time.Deadline.after(time.Duration.fromSeconds(4))!;
                        var socket = net.AsyncTcpStream.connect(address, some(deadline))!;
                        socket.setReadDeadline#(some(deadline));
                        socket.setWriteDeadline#(some(deadline));
                        io.writeString(raw socket, "ping")!;
                        var result = [4]u8{0, 0, 0, 0};
                        io.readExact(raw socket, result[:])!;
                        if !bytes.equal(result[:], "pong".asBytes()) { return false; }
                        socket.read#(result[:])! == 0
                    };
                    calls.push#(group.spawn#<bool>(move(call))!)!;
                }
                var count: i32 = 0;
                for calls.len() != 0 {
                    var current = calls.pop#().unwrap();
                    if current.join#()! { count++; }
                }
                io.println(count == 32 && server.join#()! == 32)!;

                var waiting = net.AsyncTcpListener.bind(net.parseSocketAddr("127.0.0.1:0")!)!;
                var timeout = [move waiting] () !bool => {
                    var deadline = time.Deadline.after(time.Duration.fromMillis(40))!;
                    var expired = waiting.accept#(some(deadline));
                    result.errorOf(expired).unwrap() == io.IoError.DeadlineExceeded
                };
                var timer = group.spawnOwned#<bool>(move(timeout))!;
                io.println(timer.join#()!)!;

                var outside = net.AsyncTcpListener.bind(net.parseSocketAddr("127.0.0.1:0")!)!;
                var deadline = time.Deadline.after(time.Duration.fromMillis(10))!;
                var expired = outside.accept#(some(deadline));
                io.println(result.errorOf(expired).unwrap() == io.IoError.DeadlineExceeded)!;
            }
        """, "true\n" * 3)

    def test_async_tcp_idle_connections_cancel_without_fd_leaks(self):
        source = self.source("main.vqr", r"""
            import (coll, io, net, result, task, time)

            func round() !i32 {
                var listener = net.AsyncTcpListener.bind(net.parseSocketAddr("127.0.0.1:0")!)!;
                var address = listener.localAddr()!;
                var group = task.TaskGroup.withWorkers(1)!;
                var accept = [move listener] () !void => {
                    var peers = coll.Vec<net.AsyncTcpStream>();
                    for index in 0..64 {
                        var deadline = time.Deadline.after(time.Duration.fromSeconds(5))!;
                        peer, _ := listener.accept#(some(deadline))!;
                        var marker = [1]u8{0};
                        peer.setReadDeadline#(some(deadline));
                        io.readExact(raw peer, marker[:])!;
                        peers.push#(move(peer))!;
                    }
                    io.println("ready")!;
                    task.sleep(time.Duration.fromSeconds(20))! catch (reason) {
                        if reason != task.TaskError.Cancelled { return reason; }
                    };
                };
                var server = group.spawnOwned#<void>(move(accept))!;
                var clients = coll.Vec<task.Task<bool>>();
                for index in 0..64 {
                    var wait = [address] () !bool => {
                        var socket = net.AsyncTcpStream.connect(address, null)!;
                        io.writeString(raw socket, "a")!;
                        var data = [1]u8{0};
                        var cancelled = socket.read#(data[:]);
                        result.errorOf(cancelled).unwrap() == io.IoError.Cancelled
                    };
                    clients.push#(group.spawn#<bool>(move(wait))!)!;
                }
                var input = io.stdin();
                var signal = [1]u8{0};
                io.readExact(raw input, signal[:])!;
                group.cancel#();
                var count: i32 = 0;
                for clients.len() != 0 {
                    var client = clients.pop#().unwrap();
                    if client.join#()! { count++; }
                }
                server.join#()!;
                count
            }

            func main() !void {
                for iteration in 0..6 { io.println(round()! == 64)!; }
            }
        """)
        self.process(VAQC, source, "-o", "async-probe")
        with subprocess.Popen(
            [self.root / "async-probe"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256)),
        ) as app:
            try:
                with ThreadPoolExecutor(max_workers=1) as worker:
                    for _ in range(6):
                        signal = worker.submit(app.stdout.readline)
                        try:
                            self.assertEqual(signal.result(timeout=7), b"ready\n")
                        finally:
                            if not signal.done():
                                app.kill()
                        app.stdin.write(b"x")
                        app.stdin.flush()
                        self.assertEqual(worker.submit(app.stdout.readline).result(timeout=7), b"true\n")
                self.assertEqual(app.wait(timeout=5), 0, app.stderr.read())
            finally:
                if app.poll() is None:
                    app.kill()

    def test_atomic_write_walk_and_temporary_resources(self):
        old = self.root / "atomic"
        old.write_bytes(b"old")
        os.link(old, self.root / "old-link")
        (self.root / "external").mkdir()
        (self.root / "external" / "sentinel").write_bytes(b"untouched")
        (self.root / "external-link").symlink_to("external/sentinel")
        (self.root / "directory").mkdir()
        denied = self.root / "unreadable"
        denied.mkdir()
        denied.chmod(0)
        try:
            self.hosted(r"""
                import (fs, path, result)

                class Visitor {
                    #implements: fs.WalkVisitor
                    pub var count: usize;
                    pub var links: usize;
                    pub var lowest: usize;
                    pub method# visit(entry: fs.DirectoryEntry, depth: usize) !void {
                        count++;
                        if entry.fileType() == fs.FileType.Symlink { links++; }
                        if depth > lowest { lowest = depth; }
                    }
                }

                func temporaryFile() !path.Path {
                    var file = fs.TempFile.inDir(".")!;
                    io.writeString(raw file, "temp")!;
                    file.location()
                }

                func temporaryDirectory() !path.Path {
                    var dir = fs.TempDir.inDir(".")!;
                    var location = dir.location()!;
                    var child = path.join(location, path.fromString("deep/sub")!)!;
                    fs.mkdirAll(child)!;
                    var file = path.join(child, path.fromString("file")!)!;
                    fs.writeFile(file, "data".asBytes())!;
                    location
                }

                func main() !void {
                    fs.atomicWrite("atomic", "new".asBytes())!;
                    fs.atomicWrite("external-link", "replacement".asBytes())!;
                    var failed = fs.atomicWrite("directory", "invalid".asBytes());
                    io.println(result.errorOf(failed).unwrap() == io.systemError(21))!;

                    var unreadable = fs.atomicWrite("unreadable/file", "invalid".asBytes());
                    io.println(result.errorOf(unreadable).unwrap() == io.systemError(13))!;
                    var slash = fs.atomicWrite("atomic/", "invalid".asBytes());
                    io.println(result.errorOf(slash).unwrap() == fs.FsError.InvalidPath)!;
                    var file = temporaryFile()!;
                    io.println(!fs.tryExists(file)!)!;
                    var dir = temporaryDirectory()!;
                    io.println(!fs.tryExists(dir)!)!;

                    fs.mkdirAll("tree/nested/deep")!;
                    fs.mkdirAll("tree/nested/deep")!;
                    fs.writeFile("tree/nested/value", "test".asBytes())!;
                    fs.symlink("../external", "tree/out")!;
                    fs.symlink("..", "tree/nested/cycle")!;
                    var link = fs.readLink("tree/out")!;
                    io.println(link.asString() == "../external")!;

                    var visitor = Visitor{count: 0, links: 0, lowest: 0};
                    fs.walkDir("tree", fs.WalkLimits(), raw visitor)!;
                    io.println(visitor.count == 5 && visitor.links == 2 && visitor.lowest == 2)!;
                    var limits = fs.WalkLimits();
                    limits.maxEntries = 1;
                    var over = fs.walkDir("tree", limits, raw visitor);
                    io.println(result.errorOf(over).unwrap() == fs.FsError.WalkLimit)!;
                    var noAccess = fs.walkDir("unreadable", fs.WalkLimits(), raw visitor);
                    io.println(result.errorOf(noAccess).unwrap() == io.systemError(13))!;
                    fs.removeAll("tree/out/")!;
                    io.println(fs.tryExists("external/sentinel")!)!;
                    fs.removeAll("tree")!;
                    fs.removeAll("tree")!;
                    io.println(!fs.tryExists("tree")!)!;
                }
            """, "true\n" * 11)
        finally:
            denied.chmod(0o700)
        self.assertEqual(old.read_bytes(), b"new")
        self.assertEqual((self.root / "old-link").read_bytes(), b"old")
        self.assertEqual((self.root / "external-link").read_bytes(), b"replacement")
        self.assertFalse((self.root / "external-link").is_symlink())
        self.assertEqual((self.root / "external" / "sentinel").read_bytes(), b"untouched")
        self.assertFalse(list(self.root.glob(".vaqrin-*")))

    def test_cross_module_comptime_format_pattern(self):
        self.source("patterns/data.vqr", "package patterns\npub comptime const template = \"value={}\";\npub comptime const pair: (str,bool) = (\"pair={}\", true);\n")
        source = self.source("main.vqr", r"""
            import (fmt, io, patterns as p)
            func main() !void { io.println(fmt.format(p.template, 17)!)!; io.println(fmt.format(p.pair.0, 18)!)!; }
        """)
        self.process(VAQC, source, "-o", "program")
        self.assertEqual(self.process("./program").stdout, b"value=17\npair=18\n")
        shadow = self.source("shadow.vqr", r"""
            import (fmt, patterns as p)
            class Data {pub var template:str;}
            func f() !string {var p=Data{template:"{}"}; fmt.format(p.template,7)}
        """)
        self.assertIn(b"static output requires a literal format pattern",
                      self.process(VAQC, "check", shadow, good=False).stderr)

    def test_dynamic_format_entry_points(self):
        source = self.source("dynamic.vqr", r"""
            import (fmt, io, result, text)
            func run(pattern: str) !void {
                var args = [2]fmt.FormatArg{fmt.arg(23), fmt.arg("ok")};
                io.println(fmt.formatDynamic(pattern, args[:])!)!;
                var output = io.MemoryWriter();
                fmt.writeDynamicTo(raw output, "{1}:{0}", args[:])!;
                io.println(text.fromBytes(output.asSlice())!)!;
                var bad = fmt.formatDynamic("{2}", args[:]);
                io.println(result.errorOf(bad).unwrap() == fmt.FormatError.InvalidFormat)!;
                var textArg = [1]fmt.FormatArg{fmt.arg("text")};
                var badKind = fmt.formatDynamic("{:x}", textArg[:]);
                var badPrecision = fmt.formatDynamic("{:.2}", textArg[:]);
                var badSign = fmt.formatDynamic("{:+}", textArg[:]);
                io.println(result.errorOf(badKind).unwrap() == fmt.FormatError.InvalidFormat &&
                           result.errorOf(badPrecision).unwrap() == fmt.FormatError.InvalidFormat &&
                           result.errorOf(badSign).unwrap() == fmt.FormatError.InvalidFormat)!;
                fmt.printDynamic("{} {}", args[:])!;
            }
            func main() !void { run("{}-{}")!; }
        """)
        self.process(VAQC, source, "-o", "program")
        self.assertEqual(self.process("./program").stdout, b"23-ok\nok:23\ntrue\ntrue\n23 ok")

    def test_static_decimal_scan(self):
        source = self.source("main.vqr", r"""
            package main
            import (io, fmt, result)
            func main() !void {
                y,m,d := fmt.scan<i32,u8,u8>("{}-{}-{:d}")!;
                io.println(y==2026 && m==12 && d==13)!;
                io.println(io.readLine()! == " tail")!;
                io.println(fmt.scan<i32>("{{{}}}")! == -17)!;
                var a=1;
                var b=2;
                var failed=fmt.scan(" {}:{}!",mut a,mut b);
                io.println(result.errorOf(failed).unwrap()==fmt.ScanError.LiteralMismatch)!;
                io.println(a==1 && b==2)!;
                fmt.scan("?{} {}",mut a,mut a)!;
                io.println(a==45)!;
                io.println(io.read<i32>()! == 7)!;
            }
        """)
        self.process(VAQC, source, "-o", "program")
        data = b"2026-12-13 tail\r\n{-17}  3:4?12\t45 7"
        self.assertEqual(self.process("./program", input=data).stdout, b"true\n"*7)

    def test_delimited_scan_strings(self):
        source = self.source("main.vqr", r"""
            package main
            import (io, fmt, result)
            func main() !void {
                a,b := fmt.parse<string,i32>("aaab42","{:s}aab{}")!;
                io.println(a=="a" && b==42)!;
                first,second := fmt.parse<string,string>(":a b}","{}:{:s}}}")!;
                io.println(first=="" && second=="a b")!;
                var label:string="old";
                var count=0;
                fmt.scan("{}界{}",mut label,mut count)!;
                io.println(label.byteLen()==4095 && count==7)!;
                io.println(io.readLine()! == " tail")!;
                var failed=fmt.scan("{}END{}",mut label,mut count);
                io.println(result.errorOf(failed).unwrap()==io.IoError.UnexpectedEof)!;
                io.println(label.byteLen()==4095 && count==7)!;
            }
        """)
        self.process(VAQC, source, "-o", "program")
        data = ("x"*4095 + "界7 tail\nabcEN").encode()
        self.assertEqual(self.process("./program", input=data).stdout, b"true\n"*6)

    def test_mixed_scan_fields(self):
        source = self.source("main.vqr", r"""
            package main
            import (io, fmt, result)
            func main() !void {
                a,b,c := fmt.parse<f64,i32,f32>("-1.25e+2/17/+0.5","{:e}/{}/{:f}")!;
                io.println(a == -125.0 && b == 17 && c == 0.5f32)!;
                ch,label,n := fmt.parse<char,string,u8>("界🚀é17","{:c}{:2s}{}")!;
                io.println(ch=='界' && label=="🚀é" && n==17)!;
                var x:string="old";
                var y:f64=7.0;
                var failed=fmt.scan("{:s} {:g}",mut x,mut y);
                io.println(result.errorOf(failed).unwrap()==fmt.ScanError.InvalidInput)!;
                io.println(x=="old" && y==7.0)!;
                fmt.scan(" {:s} {}",mut x,mut y)!;
                io.println(x=="new" && y==1.25)!;
                io.println(io.readLine()! == " rest")!;
            }
        """)
        self.process(VAQC, source, "-o", "program")
        data = b"discard -2e+ new 1.25 rest"
        self.assertEqual(self.process("./program", input=data).stdout, b"true\n"*6)

    def test_static_parse_full_input(self):
        self.hosted(r"""
            import (fmt as f, result, parse)
            func main() !void {
                y,m,d := f.parse<i32,u8,u8>("2026-12-13","{}-{}-{}")!;
                io.println(y==2026 && m==12 && d==13)!;
                io.println(f.parse<i32>("{{-A}}","{{{{{:x}}}}}")! == -10)!;
                io.println(f.parse<u16>("1010  \t","{:b} ")! == 10)!;
                var tail=f.parse<i32>("12 ","{}");
                io.println(result.errorOf(tail).unwrap()==f.ScanError.TrailingInput)!;
                var overflow=f.parse<u8>("100","{:x}");
                io.println(result.errorOf(overflow).unwrap()==parse.ParseError.OutOfRange)!;
                var shortField=f.parse<i32>("12","{:3d}");
                io.println(result.errorOf(shortField).unwrap()==f.ScanError.FieldWidthMismatch)!;
            }
        """, "true\n" * 6)

    def test_radix_and_width_scan(self):
        source = self.source("main.vqr", r"""
            package main
            import (io, fmt, result, parse)
            func main() !void {
                y,m,d := fmt.scan<i32,u8,u8>("{:4d}{:2d}{:2d}")!;
                io.println(y==2026 && m==12 && d==13)!;
                a,b,c := fmt.scan<i32,u8,u16>(" {:b}2{:o}:{:X}")!;
                io.println(a == -5 && b == 63 && c == 43981)!;
                var x:i32=7;
                var z:i32=8;
                var bad=fmt.scan(" {:2x}{:3d}",mut x,mut z);
                io.println(result.errorOf(bad).unwrap()==fmt.ScanError.FieldWidthMismatch)!;
                io.println(x==7 && z==8)!;
                fmt.scan("!{:3d}{:2x}",mut x,mut z)!;
                io.println(x == -12 && z==255)!;
                var wide=fmt.scan<u8>(" {:x}");
                io.println(result.errorOf(wide).unwrap()==parse.ParseError.OutOfRange)!;
                io.println(io.readLine()! == " end")!;
            }
        """)
        self.process(VAQC, source, "-o", "program")
        data = b"20261213 -101277:aBcD ff12!-12ff 100 end"
        self.assertEqual(self.process("./program", input=data).stdout, b"true\n"*7)

    def test_static_decimal_scan_rejections(self):
        for pattern, reason in [
            ("{}{}", "adjacent variable-width"),
            ("{}1{}", "delimiter cannot start with a digit"),
            ("{}", "scan field count"),
            ("{}-{:f}", "unsupported integer scan field"),
            ("{:x}a{}", "delimiter cannot start with a digit"),
            ("{:o}7{}", "delimiter cannot start with a digit"),
            ("{:0d}{}", "invalid scan field width"),
            ("{:1048577x}{}", "invalid scan field width"),
        ]:
            with self.subTest(pattern=pattern):
                source = self.source("main.vqr", 'package main\nimport (fmt)\nfunc main() !void {'
                                     'var x=fmt.scan<i32,i32>("'+pattern+'")!; }')
                self.assertIn(reason, self.process(VAQC, "check", source, good=False).stderr.decode())

    def test_typed_input_commit(self):
        source = self.source("main.vqr", r"""
            package main
            import (io, result, parse)
            func index(calls:mut i32) usize { calls++; 0 }
            func main() !void {
                var name:string="initial";
                var count:u8=12;
                var bad=io.read(mut name, mut count);
                io.println(result.errorOf(bad).unwrap()==parse.ParseError.OutOfRange)!;
                io.println(name=="initial" && count==12)!;
                io.read(mut name, mut count)!;
                io.println(name=="updated" && count==23)!;
                io.read(mut name, mut name)!;
                io.println(name=="last")!;
                var calls=0;
                var values=[1]i32{0};
                io.read(mut values[index(mut calls)])!;
                io.println(calls==1 && values[0]==42)!;
                var shortRead=io.read(mut count, mut name);
                io.println(result.errorOf(shortRead).unwrap()==io.IoError.UnexpectedEof)!;
                io.println(count==23 && name=="last")!;
            }
        """)
        self.process(VAQC, source, "-o", "program")
        data = b"discard 256 updated 23 first last 42 33"
        self.assertEqual(self.process("./program", input=data).stdout, b"true\n" * 7)

    def test_typed_input_requires_live_targets(self):
        for binding, reason in [
            ("var value:i32;", "uninitialized"),
            ("const value=1;", "cannot borrow a read-only object mutably"),
            ('var value:str="a";', "owning string"),
        ]:
            with self.subTest(binding=binding):
                source = self.source("main.vqr", "package main\nimport (io)\nfunc main() !void {" +
                                     binding + " io.read(mut value)!; }")
                self.assertIn(reason, self.process(VAQC, "check", source, good=False).stderr.decode())

    def test_typed_input_tuples(self):
        source = self.source("main.vqr", r"""
            package main
            import (io, result, parse)
            func main() !void {
                a,b := io.read<i32,i32>()!;
                io.println(a+b)!;
                var row = io.read<string,bool,u8>()!;
                io.println(row.0 == "abc" && row.1 && row.2 == 9)!;
                var single: (i32,) = io.readTuple<i32>()!;
                io.println(single.0)!;
                var bad = io.read<string,u8>();
                io.println(result.errorOf(bad).unwrap() == parse.ParseError.OutOfRange)!;
                var pair = io.next<i32,string>()!.unwrap();
                io.println(pair.0 == 13 && pair.1 == "ok")!;
                var incomplete = io.next<string,bool>();
                io.println(result.errorOf(incomplete).unwrap() == io.IoError.UnexpectedEof)!;
                io.println(io.next<i32,i32>()! == null)!;
            }
        """)
        self.process(VAQC, source, "-o", "program")
        data = b"40 2\nabc true 9 11 discard 256 13 ok incomplete   "
        output = self.process("./program", input=data).stdout.decode()
        self.assertEqual(output, "42\ntrue\n11\n" + "true\n" * 4)

    def test_typed_input_collections(self):
        source = self.source("collections.vqr", r"""
            import (io, result, parse)
            func main() !void {
                var empty = io.readArray<i32, 0>()!;
                var zero = io.readVec<string>(0)!;
                var nums = io.readArray<i32, 2>()!;
                var words = io.readVec<string>(2)!;
                io.println(nums[0] == 7 && nums[1] == 9 && zero.len() == 0)!;
                io.println(words[0] == "alpha" && words[1] == "beta")!;
                var bad = io.readArray<u8, 2>();
                io.println(result.errorOf(bad).unwrap() == parse.ParseError.OutOfRange)!;
                io.println(io.read<i32>()! == 11)!;
                var incomplete = io.readVec<string>(2);
                io.println(result.errorOf(incomplete).unwrap() == io.IoError.UnexpectedEof)!;
            }
        """)
        self.process(VAQC, source, "-o", "program")
        output = self.process("./program", input=b"7 9 alpha beta 3 256 11 last").stdout
        self.assertEqual(output, b"true\n" * 5)

    def test_typed_input_shared_cursor(self):
        source = self.source("main.vqr", r"""
            package main
            import (io, result, parse)
            func main() !void {
                io.println(io.read<i32>()!)!;
                io.println(io.readLine()! == "  rest")!;
                io.println(io.next<bool>()!.unwrap())!;
                io.println(io.readLine()! == "")!;
                io.println(io.read<char>()! == '界')!;
                io.println(io.read<string>()!)!;
                io.println(io.read<f64>()! == 1.25)!;
                var bad = io.read<u8>();
                io.println(result.errorOf(bad).unwrap() == parse.ParseError.OutOfRange)!;
                io.println(io.read<u8>()! == 7)!;
                io.println(io.next<i32>()! == null)!;
                io.println(io.nextLine()! == null)!;
                var end = io.read<i32>();
                io.println(result.errorOf(end).unwrap() == io.IoError.UnexpectedEof)!;
            }
        """)
        self.process(VAQC, source, "-o", "program")
        data = " " * 4095 + "-12  rest\r\ntrue\n界 word 1.25 256 7"
        output = self.process("./program", input=data.encode()).stdout.decode()
        self.assertEqual(output, "-12\n" + "true\n" * 4 + "word\n" + "true\n" * 6)

    def test_line_limits_and_resumable_crlf(self):
        self.hosted(r"""
            import (bufio, result)
            class Split {
                #implements: io.Reader
                pub var source: io.MemoryReader;
                pub var calls: i32;
                pub method# read(dst: []u8) !usize {
                    calls++;
                    if calls == 2 { return io.IoError.WouldBlock; }
                    source.read#(dst)
                }
            }
            func main() !void {
                var split=Split{source:io.MemoryReader("a\r\n\r\nb\r".asBytes()),calls:0};
                var reader=bufio.BufferedReader(raw split,2)!;
                var partial=reader.readLine#(1);
                io.println(result.errorOf(partial).unwrap()==io.IoError.WouldBlock)!;
                var wrong=reader.readString#(10,2);
                io.println(result.errorOf(wrong).unwrap()==bufio.BufferError.PendingRead)!;
                io.println(reader.readLine#(1)!.unwrap()=="a")!;
                io.println(reader.readLine#(0)!.unwrap()=="")!;
                io.println(reader.readLine#(2)!.unwrap()=="b\r")!;
                var source=io.MemoryReader("a\r\n\r\nb\r".asBytes());
                io.println(bufio.readLine(raw source,1)!.unwrap()=="a")!;
                io.println(bufio.readLine(raw source,0)!.unwrap()=="")!;
                io.println(bufio.readLine(raw source,2)!.unwrap()=="b\r")!;
                var rawInput=io.MemoryReader("a\r\na\rb".asBytes());
                var bytes=bufio.BufferedReader(raw rawInput,1)!;
                io.println(bytes.readString#(10,2)!.unwrap()=="a\r")!;
                var overflow=bytes.readLine#(1);
                io.println(result.errorOf(overflow).unwrap()==bufio.BufferError.TokenTooLong)!;
                io.println(bytes.readByte#()!.unwrap()==98)!;
                var words=io.MemoryReader(" abc def".asBytes());
                var scanner=bufio.Scanner(raw words)!;
                io.println(scanner.nextString#()!.unwrap()=="abc" && scanner.position()==5)!;
                io.println(scanner.nextString#()!.unwrap()=="def" && scanner.nextString#()! == null)!;
            }
        """, "true\n" * 13)

    def test_buffered_lines_and_binary_scanner(self):
        self.hosted(r"""
            import (bufio, bytes, result)

            func main() !void {
                var sourceReader = io.MemoryReader("first\r\nsecond\nlast".asBytes());
                var one = bufio.readLine(raw sourceReader, 6)!.unwrap();
                io.println(one == "first")!;
                var two = bufio.readLine(raw sourceReader, 6)!.unwrap();
                io.println(two == "second")!;
                var tail = [4]u8{0, 0, 0, 0};
                io.readExact(raw sourceReader, tail[:])!;
                io.println(bytes.equal(tail[:], "last".asBytes()))!;

                var source = io.MemoryReader("abc世界\r\n\nlast".asBytes());
                var reader = bufio.BufferedReader(raw source, 4)!;
                var unicode = bufio.readLine(raw reader, 10)!.unwrap();
                var empty = reader.readLine#(0)!.unwrap();
                var line = reader.readLine#(4)!.unwrap();
                io.println(unicode == "abc世界" && empty == "" && line == "last")!;
                io.println(reader.readLine#(4)! == null)!;

                var wire = [6]u8{255, 0, 44, 44, 65, 66};
                var input = io.MemoryReader(wire[:]);
                var scanner = bufio.Scanner(raw input)!;
                scanner.setSplitMode#(bufio.SplitMode.Delimiter(44));
                var first = scanner.nextBytes#()!.unwrap();
                io.println(first.start == 0 && first.end == 2 && bytes.equal(first.bytes(), wire[0..2]))!;
                scanner.setMaxToken#(1);
                var tooLong = scanner.nextBytes#();
                io.println(result.errorOf(tooLong).unwrap() == bufio.BufferError.TokenTooLong)!;
            }
        """, "true\n" * 7)


if __name__ == "__main__":
    unittest.main()
