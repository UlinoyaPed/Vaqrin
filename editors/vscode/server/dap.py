"""Local, read-only connection from language hovers to paused debug frames."""

import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import tempfile
import time


MAX_FRAME_BYTES = 128 * 1024


def debug_socket_path(worktree):
    if os.name != "posix" or not hasattr(socket, "AF_UNIX"):
        return None, ""
    directory = Path(tempfile.gettempdir()) / f"vaqrin-debug-{os.getuid()}"
    prefix = hashlib.sha256(os.fsencode(Path(worktree).resolve())).hexdigest()[:24]
    return directory, prefix


def private_debug_directory(directory):
    mode = directory.lstat()
    return stat.S_ISDIR(mode.st_mode) and mode.st_uid == os.getuid() and not mode.st_mode & 0o077


def read_frame(connection, deadline):
    data = bytearray()
    while len(data) < MAX_FRAME_BYTES:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        connection.settimeout(remaining)
        chunk = connection.recv(min(8192, MAX_FRAME_BYTES - len(data)))
        if not chunk:
            return None
        data.extend(chunk)
        if data.endswith(b"\n"):
            frame = json.loads(data.decode("utf-8"))
            if not isinstance(frame, dict):
                return None
            path, line, column, values = (frame.get(key) for key in ("path", "line", "column", "values"))
            if (isinstance(path, str) and "\0" not in path and Path(path).is_absolute()
                    and type(line) is int and line >= 0 and type(column) is int and column >= 0
                    and isinstance(values, dict)
                    and all(value is None or isinstance(value, str) for value in values.values())):
                return frame
            return None
    return None


def debug_hover_frames(worktree):
    directory, prefix = debug_socket_path(worktree)
    try:
        if directory is None or not private_debug_directory(directory):
            return
    except OSError:
        return
    deadline = time.monotonic() + 0.08
    for path in directory.glob(f"{prefix}-*.sock"):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        try:
            if not stat.S_ISSOCK(path.lstat().st_mode):
                continue
            with socket.socket(socket.AF_UNIX) as connection:
                connection.settimeout(remaining)
                connection.connect(str(path))
                frame = read_frame(connection, deadline)
                if frame:
                    yield frame
        except ConnectionRefusedError:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        except (OSError, ValueError, RecursionError):
            continue

"""Bounded Content-Length framing shared by the editor protocols."""

import json

MAX_HEADER_BYTES = 8 * 1024
MAX_MESSAGE_BYTES = 32 * 1024 * 1024


def read_packet(stream):
    remaining = MAX_HEADER_BYTES
    length = None
    while True:
        line = stream.readline(remaining + 1)
        if not line and remaining == MAX_HEADER_BYTES:
            return None
        if len(line) > remaining or not line.endswith(b"\n"):
            raise ValueError("invalid or oversized protocol header")
        remaining -= len(line)
        if line in (b"\r\n", b"\n"):
            break
        name, separator, value = line.partition(b":")
        if not separator or not name:
            raise ValueError("invalid protocol header")
        if name.lower() == b"content-length":
            value = value.strip()
            if length is not None or not value.isdigit() or len(value) > 8:
                raise ValueError("invalid protocol Content-Length")
            length = int(value)
    if length is None or not 0 < length <= MAX_MESSAGE_BYTES:
        raise ValueError("missing or oversized protocol Content-Length")
    data = stream.read(length)
    if len(data) != length:
        raise ValueError("incomplete protocol message")
    try:
        message = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ValueError("invalid protocol JSON") from None
    if not isinstance(message, dict):
        raise ValueError("protocol message must be a JSON object")
    return message

"""Forward DAP traffic to lldb-dap and publish paused locals to Vaqrin hovers."""

import itertools
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading

if "debug_socket_path" not in globals():
    from debug_hover import MAX_FRAME_BYTES, debug_socket_path, private_debug_directory
if "read_packet" not in globals():
    from protocol import read_packet


def packets(stream):
    while (message := read_packet(stream)) is not None:
        yield message


def write_packet(stream, message):
    data = json.dumps(message).encode()
    stream.write(f"Content-Length: {len(data)}\r\n\r\n".encode() + data)
    stream.flush()


class DebugSession:
    def __init__(self, dap):
        self.dap = dap
        self.lock = threading.Lock()
        self.serial = itertools.count(1)
        self.pending = {}
        self.stop = None
        self.snapshot = None
        self.lines_start_at_one = True
        self.columns_start_at_one = True
        self.client_error = False

    def send(self, message, reply):
        sequence = next(self.serial)
        if reply is not None:
            self.pending[sequence] = reply
        write_packet(self.dap.stdin, {**message, "seq": sequence})

    def inspect(self, stop, command, callback, **arguments):
        def reply(message):
            if self.stop is stop and message.get("success"):
                callback(stop, message.get("body", {}))

        self.send({"type": "request", "command": command, "arguments": arguments}, reply)

    def collect_frame(self, stop, body):
        frames = body.get("stackFrames", [])
        if not frames:
            return
        frame = frames[0]
        source = frame.get("source", {}).get("path")
        if not source or not Path(source).is_absolute():
            return
        stop.update(path=source, line=frame["line"] - self.lines_start_at_one,
                    column=max(0, frame.get("column", 0) - self.columns_start_at_one), values={})
        self.inspect(stop, "scopes", self.collect_scopes, frameId=frame["id"])

    def collect_scopes(self, stop, body):
        scopes = [scope for scope in body.get("scopes", [])
                  if scope.get("presentationHint") in ("locals", "arguments")
                  or scope.get("name") in ("Locals", "Arguments")]
        stop["remaining"] = len(scopes)
        for scope in scopes:
            self.inspect(stop, "variables", self.collect_values,
                         variablesReference=scope["variablesReference"])

    def collect_values(self, stop, body):
        values = stop["values"]
        for variable in body.get("variables", []):
            name = variable.get("name", "")
            value = variable.get("value", "")
            if len(values) < 128 and len(name) <= 128 and name.isidentifier() and value and not value.startswith("<"):
                if name in values:
                    values[name] = None
                else:
                    values[name] = value[:256]
        stop["remaining"] -= 1
        if stop["remaining"] == 0:
            self.snapshot = {key: stop[key] for key in ("path", "line", "column", "values")}

    def from_client(self):
        try:
            with os.fdopen(os.dup(sys.stdin.fileno()), "rb") as client:
                for message in packets(client):
                    with self.lock:
                        command = message.get("command")
                        if command in ("continue", "next", "stepIn", "stepOut", "stepBack",
                                       "reverseContinue", "goto", "restart", "terminate", "disconnect"):
                            self.stop = self.snapshot = None
                        if command == "initialize":
                            arguments = message.get("arguments", {})
                            self.lines_start_at_one = arguments.get("linesStartAt1", True)
                            self.columns_start_at_one = arguments.get("columnsStartAt1", True)
                        reply = message["seq"] if message["type"] == "request" else None
                        self.send(message, reply)
        except BrokenPipeError:
            pass
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            self.client_error = True
            print(f"vaqrin dap: invalid client message ({type(error).__name__})", file=sys.stderr)
        finally:
            with self.lock:
                try:
                    self.dap.stdin.close()
                except BrokenPipeError:
                    pass
                if self.client_error and self.dap.poll() is None:
                    self.dap.terminate()

    def from_adapter(self):
        for message in packets(self.dap.stdout):
            with self.lock:
                if message["type"] == "response":
                    reply = self.pending.pop(message["request_seq"], None)
                    if callable(reply):
                        reply(message)
                        continue
                    if reply is None:
                        continue
                    message["request_seq"] = reply
                event = message.get("event")
                if event in ("continued", "exited", "terminated"):
                    self.stop = self.snapshot = None
                write_packet(sys.stdout.buffer, message)
                if event == "stopped":
                    self.snapshot = None
                    self.stop = {}
                    thread = message.get("body", {}).get("threadId")
                    if thread is not None:
                        self.inspect(self.stop, "stackTrace", self.collect_frame,
                                     threadId=thread, startFrame=0, levels=1)

    def serve(self, listener):
        try:
            while True:
                connection, _ = listener.accept()
                with connection:
                    connection.settimeout(0.08)
                    with self.lock:
                        data = json.dumps(self.snapshot, ensure_ascii=False).encode()
                    try:
                        connection.sendall(data + b"\n" if len(data) < MAX_FRAME_BYTES else b"null\n")
                    except OSError:
                        continue
        except OSError:
            pass


def main():
    worktree, command, *arguments = sys.argv[1:]
    # LLDB uses argv[0] to find its runInTerminal launcher. Passing only
    # the basename makes it look for that launcher in the working directory.
    executable = shutil.which(command)
    if executable:
        command = str(Path(executable).absolute())
    directory, prefix = debug_socket_path(worktree)
    if directory is None:
        return subprocess.call([command, *arguments])
    with subprocess.Popen([command, *arguments], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as dap:
        session = DebugSession(dap)
        endpoint = directory / f"{prefix}-{os.getpid()}.sock"
        with socket.socket(socket.AF_UNIX) as listener:
            bound = False
            try:
                directory.mkdir(mode=0o700, exist_ok=True)
                if private_debug_directory(directory):
                    listener.bind(str(endpoint))
                    bound = True
                    listener.listen()
                    threading.Thread(target=session.serve, args=(listener,), daemon=True).start()
            except OSError:
                pass
            threading.Thread(target=session.from_client, daemon=True).start()
            try:
                session.from_adapter()
            except BrokenPipeError:
                pass
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                print(f"vaqrin dap: invalid adapter message ({type(error).__name__})", file=sys.stderr)
                return 1
            finally:
                if bound:
                    endpoint.unlink(missing_ok=True)
                try:
                    dap.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    dap.terminate()
                    try:
                        dap.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        dap.kill()
    return 1 if session.client_error else dap.returncode


if __name__ == "__main__":
    sys.exit(main())
