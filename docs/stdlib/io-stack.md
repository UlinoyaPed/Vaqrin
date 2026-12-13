# Vaqrin I/O stack

## Scope and platform contract

The synchronous POSIX backend supports hosted GNU/Linux and macOS on x86-64 and
AArch64. The native implementation in compiler/runtime/io_posix.cpp exposes
only fixed-width scalars, size_t, byte pointers, and opaque directory handles through
a C ABI. POSIX descriptors and structs do not appear in public Vaqrin signatures.

Type checking enforces the hosted target contract for native runtime calls.
The epoll reactor requires GNU/Linux. Portable stream adapters and memory streams
can be used separately from the POSIX runtime.

## Packages

- io: Reader, Writer, Seeker, Closer, SeekOrigin, IoError, IoProgress, memory streams, positional ReaderAt/WriterAt, LimitedReader, CountingReader/Writer, MultiReader/Writer, TeeReader, exact reads,
  full writes, bounded reads, copying, standard streams and host handles.
- path: owned UTF-8 Path, PathBuf alias, lexical parent/name/extension/stem,
  component iteration, joining, normalization and extension replacement.
- fs: File, OpenOptions, FileType, Metadata, Permissions, Directory and DirectoryEntry; File supports seek and positional readAt/writeAt,
  file helpers, metadata, rename/remove, mkdir/rmdir and directory reads.
- bufio: BufferedReader, BufferedWriter, Token, Scanner, peek/unreadByte,
  readUntil/readString/readLine, flush and finish.
- fmt: FormatOptions, FormatArg, integer and floating formatting, string/character/
  boolean formatting, width/alignment/fill, radix/precision, escaped braces and Writer output.

## Error representation

Named language errors retain normal ErrorId values. A native errno is encoded with marker bits 01 in bits 31..30 and the native
error number in bits 0..29. This avoids collisions with the compiler's reserved
high-valued error IDs for allocation, numeric conversion and legacy output errors. Use io.isSystemError and
io.systemErrorCode to inspect it. This encoding is process-local and must not be
serialized as a stable error number. Native EINTR and EAGAIN are recognized by the
progress helpers. The POSIX open/read/write boundary retries EINTR. Abstract
stream adapters report interruptions and would-block without an indefinite retry.
Other errno values retain their original number.

## Ownership and buffering

HostFile and HostDirectory are non-copyable RAII owners. Explicit close reports an OS
error; deinit performs best-effort cleanup. Standard descriptors are borrowed and
are never closed by their wrapper.

BufferedReader preserves unread bytes when compacting its buffer. Use
`preparePeek(count)!` to fill without consuming input, then `peekBuffered(count)`
to obtain a checked view tied to the reader. The view prevents mutating or moving
the reader while it is live. `peekBuffered` returns null for insufficient buffered
bytes or a pending delimiter read. The legacy `peek` slice can be invalidated by
the next mutating reader operation. A `ByteToken.bytes()` view borrows its token.
BufferedWriter
retains only the unwritten suffix after a short write or an error; already committed
bytes are never replayed by a later flush.

## Known limitations

- Path currently models POSIX-style UTF-8 paths; arbitrary non-UTF-8 directory names
  are reported as UTF-8 errors. Windows UTF-16 paths are not implemented.
- Metadata exposes size, file type, device/inode identity, mode bits and modified Unix seconds. Creation time
  and richer ACL/security descriptors are not exposed.
- Recursive traversal follows directory descriptors and skips symbolic links.
- Scanner supports ASCII whitespace and byte-delimiter splitting. Unicode whitespace
  and custom callbacks remain future extensions.
- Formatter supports a small brace-format subset; user-defined Display/DebugFormat
  dispatch, locale-aware formatting and cached FormatPlan are not implemented.
- File I/O is synchronous. Task-aware TCP and readiness use Linux epoll.


## Public API inventory

The following is the first implemented API surface. It is intentionally narrower than
the full package-matrix proposal; items listed here correspond to declarations in the
current source files.

### io

Interfaces: Reader, Writer, Seeker, ReaderAt, WriterAt, Closer.

Types: SeekOrigin(Start, Current, End), ReadStatus(Bytes, Eof, WouldBlock, Interrupted),
IoProgress(processed, status), IoError(WriteFailed, UnexpectedEof, NoProgress,
WouldBlock, Interrupted, InvalidCount, PositionOutOfRange, LimitExceeded, Closed,
InvalidArgument, Unsupported), MemoryReader, MemoryWriter, FixedWriter, LimitedReader,
CountingReader, CountingWriter, MultiReader, MultiWriter, HostFile,
HostMetadata, HostDirEntry, HostDirectory, TeeReader.

Functions:
- read(reader, dst), write(writer, src)
- readExact(reader, dst), readExactProgress(reader, dst), readAtLeast(reader, dst, min)
- readAt(reader, offset, dst), writeAt(writer, offset, src), readExactAt(reader, offset, dst), writeAllAt(writer, offset, src)
- writeAll(writer, src), writeAllProgress(writer, src), writeString(writer, value)
- readToEnd(reader, limit), readToEnd(reader), readToString(reader, limit), readToString(reader)
- copy(reader, writer), copy(reader, writer, scratch), copyN(reader, writer, n, scratch),
  copyAll(reader, writer), discard(reader, n, scratch)
- limit(reader, n), tee(reader, writer)
- stdin(), stdout(), stderr(), print(str), println<T>(value), eprint(str), eprintln(str),
  flushStdout()
- systemError(errno), systemErrorCode(error), isSystemError(error),
  isInterrupted(error), isWouldBlock(error)
- hostStat(pathBytes, follow), hostMkdir(pathBytes, mode), hostRemove(pathBytes),
  hostRemoveDir(pathBytes), hostRename(fromBytes, toBytes), hostChmod(pathBytes, mode),
  currentDir(), setCurrentDir(pathBytes)

HostFile methods: open(pathBytes, flags, mode), read, write, readAt, writeAt, seek,
flush, syncAll, syncData, truncate, metadata, setMode, close. Standard descriptor
constructors are exposed through stdin/stdout/stderr. readAt/writeAt do not change the
shared file cursor; writeAt rejects append-mode handles.

### path

Types: Path, PathBuf (alias of Path), PathComponents, Component(Root, Current, Parent,
Normal(str)), PathError(Empty, InvalidComponent, Capacity).

Construct with `Path(string)` or `Path.fromString(str) !Path`. Path methods include
asString, isAbsolute, isRelative, filename, parent, extension, stem, components,
normalize and withExtension. The `parent() !?Path` method can allocate. Filename,
stem and extension return borrowed text. Components hold a shared owning string.

Package functions include fromString, join, normalize, isAbsolute, isRelative,
components and withExtension. The filename, parent, extension and stem wrappers
take a pointer to the path owner.

### fs

Types: File, OpenOptions, FileType(File, Directory, Symlink, Device, Socket, Other),
Metadata, Permissions, Directory, DirectoryEntry, FsError(InvalidOptions, NotFound,
NotDirectory, IsDirectory).

OpenOptions methods: read, write, append, create, createNew, truncate, mode, open.
File methods: read, write, readAt, writeAt, seek, flush, close, syncAll, syncData,
truncate, metadata, setPermissions.
Metadata methods: len, isFile, isDir, isSymlink, fileType, permissions,
modifiedUnixSeconds. Permissions methods: mode, readonly, setReadonly.
Directory methods: next, close. DirectoryEntry methods: name, fileType, path, metadata.

Functions: open(path, options), create(path), openRead(path), openWrite(path),
readFile(path, limit), readText(path, limit), writeFile(path, bytes), appendFile(path,
bytes), copy(source, destination), exists(path), stat(path), lstat(path), chmod(path,
permissions), mkdir(path), remove(path), removeDir(path), rename(from, to), readDir(path),
currentDir(), setCurrentDir(path).

### bufio

Types: BufferedReader, BufferedWriter, Scanner, Token, ByteToken, BufferError(InvalidCapacity,
BufferFull, UnreadUnavailable, TokenTooLong, PendingRead).

BufferedReader methods: init(reader, capacity), fill, read, readByte, unreadByte, preparePeek, peekBuffered, peek,
discard, readUntil(delimiter, maxBytes), readString(delimiter, maxBytes), readLine(maxBytes),
bufferLen, reset.
BufferedWriter methods: init(writer, capacity), write, writeByte, writeString, buffered,
available, flush, finish, reset.
Scanner methods: init(reader), setMaxToken, next, nextBytes, nextString, position, reset.
Token methods: text, start, end.
Functions: newReader(reader, capacity), newWriter(writer, capacity), newScanner(reader),
readLine(reader, maxBytes).

### fmt

Types: Alignment(Left, Right, Center), FloatStyle(General, Fixed, Scientific),
FormatOptions(radix, width, precision, fill, alignment, uppercase, showSign, floatStyle),
FormatArg(Text, OwnedText, Signed, Unsigned, Float, Boolean, Character), FormatError(InvalidRadix,
InvalidPrecision, WidthTooLarge, UnsupportedType, InvalidFormat).

Functions: formatInt(i8/i16/i32/i64/i128, radix), formatUint(u8/u16/u32/u64/u128,
radix), formatFloat(value, style, precision), arg(value), writeString(writer, value,
options), writeBool, writeChar, writeFloat, writeSigned, writeUnsigned, writeInt,
writeUint, writeHex, writeTo(writer, value), writeTo(writer, pattern, args),
format(value), format(pattern, args), print, println, eprint, eprintln.

The brace formatter supports automatic or explicitly indexed positional placeholders,
escaped braces, integer radices b/o/d/x/X, float styles f/e/g, sign, width, alignment
and precision. A format uses one indexing mode throughout. OwnedText holds the
string until the argument is destroyed. Float conversion uses the C numeric locale.
The FormatOptions value can also specify an arbitrary Unicode fill character.


## Local acceptance

The host suite executes binaries for standard streams, positional file I/O, directory
operations, short progress, path ownership and formatting. It also links an I/O
static archive from C to count descriptor closures and links both bundled runtimes
in one executable. x86-64 is the executed host target in this integration.

`Scanner.nextInt<T>() !?T` 以十进制读取下一个完整 Token，EOF 返回空。
`Scanner.readInt<T>() !T` 把 EOF 转换为 `io.IoError.UnexpectedEof`。
两者原样传播输入错误和溢出。包级 `bufio.readLine` 每次只消费一行；
连续高吞吐读取可复用同一 `BufferedReader`。

宿主程序可以直接使用 `var scan = bufio.newScanner(io.stdin())!;`。
这个重载按值接收 `io.HostFile`。传入已有文件时写 `bufio.newScanner(move(file))!`。
扫描器销毁或改用 `reset(raw reader)` 时释放所持文件，标准输入的系统描述符仍由进程持有。
传入 `raw reader` 的重载继续借用输入流，调用方负责保证它在扫描期间有效。

## Recoverable transfers and file identity

`readExactProgress` and `writeAllProgress` report the confirmed byte count
and the stop reason together, including cancellation, deadline expiry,
interruption, would-block, EOF, and other errors. Start again at the
first unprocessed byte. The overloads of `readExact` and `writeAll` that
take `*usize` update the cursor before returning any error. Pass the
same original slice and cursor for each retry. The two-argument overloads
are convenient for operations where the caller discards the stream or
has another way to recover its position on failure.

`BufferedWriter.flush()` drains the buffer and flushes the underlying
writer. If a write fails, it retains the uncommitted suffix. If only the
underlying flush fails, retrying does not resend bytes. `finish()` seals
the writer on success and can be retried after failure. Destruction
attempts to finish and has no error return. Successful flush and finish
do not imply disk synchronization. A file can be synced separately.
`reset` drains the current target before switching to the next one.

`fs.sameFile` compares device and inode, following symbolic links.
`fs.copy` checks the identities of the open descriptors before truncating
the destination. An alias returns `FsError.SameFile`. A separate
destination can contain partial data after a later I/O failure.
`fs.tryExists` returns false on absent paths and propagates other system
errors. `fs.exists` is the best-effort boolean convenience wrapper.

## Atomic replacement and directory operations

`fs.atomicWrite` opens the destination's parent once, creates a private
temporary file in that directory, writes and syncs it, closes it, and
replaces the destination using a same-directory rename. It then syncs
the parent directory. A failed write or rename leaves the existing
destination in place and attempts to remove the temporary file.
If syncing the directory fails after rename, the new file is already
visible and an error reports that durable publication could not be
confirmed. Successful guarantees depend on the file system honoring
file and directory synchronization. New files use mode 0600 before
the process umask. An existing destination symlink is replaced as an
entry. Its target is unaffected.

`TempFile.inDir` and `TempDir.inDir` own their entries and parent
descriptors. Scope exit attempts cleanup. Explicit `close` reports
cleanup errors. `TempFile.commit` publishes the file under a single
new name in the same directory and syncs it. The temporary path
returned by `location` is informational. Cleanup stays anchored to the
original parent descriptor.

`mkdirAll` handles existing directories and reports access errors.
`walkDir` provides a visitor, depth limit, and entry limit. Walks and
recursive removal use directory-relative operations and skip symlink
recursion. Links encountered by `removeAll` are removed as entries.
The UTF-8 visitor can report a decoding error on a non-UTF-8 filename.
Native recursive removal accepts such entries. The tree may change
while it is being visited or removed. A later error can leave a
partially removed tree.

## Buffered input

Keep a `BufferedReader` across line reads for block input. It reads
directly into its fixed buffer and scans the buffered span for the
delimiter. The convenience overload taking an unbuffered Reader reads
only through the delimiter so it never consumes the next line. Scanner
defaults to ASCII whitespace. Select a byte delimiter with
`setSplitMode` and use `nextBytes` to read non-UTF-8 tokens. Both
scanner modes skip empty tokens and honor `setMaxToken`. `next`
validates UTF-8. Token offsets are byte offsets.

For a recoverable stream copy, keep an `io.CopyCursor` and its scratch
buffer. `transfer` retains the unwritten suffix of the current chunk in
that buffer after a destination error and reports committed bytes through
`copied()`. Pass the same source, destination, total limit, and scratch
buffer when resuming.

## v0.2.0 高级标准输入

在 hosted Linux 和 macOS 上，`io.read`、`io.next`、`io.readLine`、`io.nextLine` 与
`fmt.scan` 共用一个带锁的标准输入缓冲区。不要与原始 `io.stdin()` 或单独创建的
`bufio.Scanner` 混读同一个描述符，后者看不到已经预读的字节。

```vaqrin
import (io, fmt)

func main() !void {
    year, month, day := fmt.scan<i32, u8, u8>("{}-{}-{}")!;
    var label = io.readLine()!;
    fmt.println("{}-{}-{}{}", year, month, day, label)!;
}
```

- `io.read<T>()` 按 ASCII 空白分词，保留词后的分隔符。支持整数、浮点、bool、单个 Unicode 标量和拥有型 string。词和行的有效内容最多 1 MiB。
- `io.read<T,U,...>()` 返回元组，`io.readTuple<T>()` 保留单元素元组。`io.next` 仅在首字段开始前遇到 EOF 时返回 null，中途 EOF 返回错误。
- `io.read(mut a, mut b)` 要求目标已经初始化，全部解析成功才按参数顺序写回。同一位置最后一次写入生效。失败保留目标原值，输入不回滚。
- 当前 `fmt.scan` 和 `fmt.parse` 支持二、八、十、十六进制整数（`b/o/d/x/X`，`{}` 默认十进制）、转义花括号及固定文本。连续模板空白匹配至少一个 ASCII 空白。可变宽字段后要有无歧义的分隔符。整数和浮点数的精确宽度包含符号，可用 `{:4d}{:2d}{:2d}` 解析紧邻字段。可用 `fmt.scan("{}-{}", mut a, mut b)` 写回，末尾固定文本也必须匹配成功。
- `fmt.parse<i32,u8>("42-ff", "{}-{:x}")!` 从字符串读取整个输入，不触碰标准输入。未匹配的尾随内容（含空白）返回 `fmt.ScanError.TrailingInput`。
- 混合字段支持浮点数（`f/e/g`）、单个 Unicode 标量（`c`）和拥有型字符串（`s`）。省略规格时从目标类型选择。字符串定宽按 Unicode 标量计数，允许包含空白。
- 不定宽字符串后跟固定文本时，读取到该文本第一次完整出现的位置，允许空字符串。后跟模板空白或位于模板末尾时，读取非空词。例：`fmt.parse<string,i32>("red apple:3", "{}:{}")!` 得到 `("red apple", 3)`。
