# v0.2.0 — Standard library API convergence (ADR-013)

Approved direction: 2026-12-09, following the user's request to apply the preceding API review. This is a target contract and migration checklist. Source baseline: 5b3506dc0a8c75ea9223a33dd00cfe2cb1896615. This session used GitHub source inspection; no local LLVM build or runtime execution was available. The compatibility bridge is not proof of runtime correctness.

## Naming and ownership

- Types PascalCase; functions/methods/fields camelCase. Use type constructors, not duplicate lowercase factories distinguished only by capitalization. No coll.vec, coll.map, coll.set or core.tuple in the final API.
- asXxx is a nonowning view/representation; toXxx creates an independent result without consuming its source; intoXxx explicitly consumes an owner; fromXxx constructs from another representation; parse parses text; clone explicitly duplicates. Existing scalar accessors that cannot allocate may return independent scalar values; do not mechanically rename established discriminated-union accessors without checking their semantic contract.
- get is an optional value copy for Copyable elements; getPtr/getPtr# return optional read/write addresses. No conditional change in return ownership based on T. A non-Copyable get is rejected; no implicit clone or move. getPtr# and getPtr are the only receiver-permission overloads in this pair. getOrInsertPtr# is fallible insertion with a stable slot address on success. Use explicit Ptr for first/last/front/back/peek and other address-returning collection operations. Preserve invalidation contracts; map keys must not become mutable.
- # conveys writable receiver permission, not exclusive borrow or guaranteed mutation. Pure transformation methods produce independent values; corresponding # variants update in place. Do not change the behavior of an existing mutable spelling until all call sites are migrated. Actual shared-state synchronization may legitimately use readonly receivers.
- ! communicates recoverable failure. try is reserved for an actually distinct operation, e.g. nonblocking tryLock or optional probing. Preserve errors, don't unwrap expected conversion failures into traps.
- Prefer in/mut for synchronous borrowed operands; pointers remain for stored addresses, nullable slots, explicit address manipulation, ABI and intentional aliasing. Never turn a stored pointer into a temporary borrow just to match a naming pattern.
- Avoid duplication of the package name in functions; consolidate equivalent aliases only after checking ABI, public compatibility and actual use.

## Constructors and ownership parameters

Target examples (not all implemented):

```vaqrin
var a = coll.Vec<i32>();
var b = coll.Vec<i32>(1, 2, 3)!;
var c = coll.Vec(1, 2, 3)!;
var d = coll.Vec<i32>.filled(100, 0)!;
var e = coll.Vec<i32>.withCapacity(100)!;
var f = coll.Vec<i32>.generate(100, [](i: usize) !i32 => i32(i)!)!;
var set = coll.HashSet(1, 2, 3)!;
var map = coll.HashMap((1, "one"), (2, "two"))!;
var q = coll.Queue(1, 2, 3)!;
var tuple = core.Tuple(1, true);
```

General class constructor inference uses explicit type arguments or uniquely determined argument/context types, not implicit common numeric promotion or field-shape guessing. Default integer literal inference follows the existing numeric rules. No context-only inference from overloaded return type. Empty Vec requires an explicit or independently determined element type; empty construction never allocates. A one-element Vec(10) has one element, not capacity 10. Nonempty constructors reserve once, evaluate once in source order, and clean up acquired values on failure. Map duplicate keys use last value; provide a strict duplicate-checking constructor separately. Default key hash/order is available only under an appropriate capability; custom strategies remain possible. Existing aggregate initializer rules remain unchanged.

Implement homogeneous argument packs and explicit conditional ownership before switching constructors. ADR-016/017 ratify the native `owned T` parameter and homogeneous/heterogeneous tail packs: `values: owned T...` accepts Copyable positional copies or explicit moves of Movable owners, not mode-only overloads. Movable is guaranteed in the body; Copyable remains a call-site obligation unless independently constrained. Plain named non-Copyable operands fail; explicit move invalidates the source; no implicit moves from borrowed or const locations. Mixed copy/move arguments must preserve per-argument evaluation and cleanup. Temporary fresh owners may be directly materialized under the consuming contract. Existing four modes remain unchanged; owned adds a distinct native signature mode, with interface matching, forwarding, overload resolution and ABI checks per [semantic convergence](semantic-convergence.md). No C ABI or dynamic pack ABI extension. Do not solve this with C varargs or type erasure.

ADR-011 revised: core.Tuple<Ts...>(...) and core.Tuple(...) use one structural identity, nonempty, no scalar collapse. Existing literal and pattern forms unchanged. Lowercase core.tuple is removed from target tests, not added as a second factory.

## Containers

- Vec, FixedVec, VecDeque, FixedDeque, LinkedList, Stack, Queue, BinaryHeap, HashMap, BTreeMap, persistent vectors/maps and linalg vectors/matrices: copy getters only when legal; explicit pointer getters for address access; checked indexing uses existing true places. No implicit insertion on map indexing; ADR-018 approves a general position indexing protocol using canonical core.Indexable/MutableIndexable; migrate Vec off the compiler special path after validation.
- Iteration: iter copies values, iterPtr yields readonly pointers, iterPtr# yields writable pointers (map keys readonly). intoIter consumes and yields owners; use lazy adapters, no hidden cloning. Chain adapters need general iterator protocol or method extension support. Callback ownership must be explicit.
- Queue push/pop means FIFO; Stack push/pop LIFO. Deque pushFront/pushBack/popFront/popBack. Keep ordered map first/last entry semantics explicit.
- insert/remove/replace/extend/append/retain/clear have consistent meanings. append moves elements out of a mutable source; extend consumes or copies a sequence according to its input contract. Preserve fixed-capacity failure payloads and preserving APIs; do not silently discard values on error.
- filled requires Copyable; each slot independently copies; generate invokes callback once per index in ascending order, zero times for zero length. Fallible allocation/callback failure drops only live owned slots exactly once.
- asSlice/asSlice# and asPtr/asPtr# share permission pairs. All pointer/view APIs document invalidation on realloc, removal, replacement, destruction and relevant concurrent mutations.

## Text

text owns UTF-8 and scalar-level operations; unicode owns full Unicode properties, casing, normalization and graphemes. No circular text -> unicode import. Byte search positions are byte offsets. sliceBytes validates bounds and UTF-8 boundaries; sliceScalars uses half-open scalar indices. Empty find returns 0, empty findLast returns byteLen, empty count counts scalar boundaries. split with empty delimiter yields Unicode scalars (empty input gives no items); nonempty delimiter preserves all empty fields including trailing ones. splitOnce uses first match; empty delimiter splits at start. words/trim use Unicode White_Space; lines accepts LF/CRLF, retains interior empty lines, no extra trailing line. Nonempty replacement uses nonoverlapping matches; empty replacement pattern matches scalar boundaries, including both ends; replaceFirst matches once. All borrowed views require live unchanged source storage. join, repeat, replace, concat and case transformations allocate and return !string. ASCII case transformations preserve non-ASCII bytes. StringBuilder snapshot build preserves builder; intoString consumes and may reuse storage, not a guarantee of zero-copy. Writer-based formatting avoids dependency cycles.

## Numeric, binary, parsing and formatting

BigUint/BigInt.from<T: Integer> and to<T: Integer> are canonical, with inference on from. Negative to unsigned gives NegativeValue; out-of-range gives Overflow; no expected unwrap traps. Support every compiler-supported integer width, including min signed, zero and maximum values. The current compatibility implementation still uses u128 intrinsics, so wider widths and actual Integer constraints are open. Separate byte encodings, explicit radix and parsing; default radix 10. toString is readonly. For BigInt shift/negate, separate pure and in-place forms; inplace operations have no recoverable partial update. Retain existing negate# behavior until migration. Numeric constraints Integer/SignedInteger/UnsignedInteger/Float/Numeric must specify operations and use built-in types initially, with compile-time rejection of invalid types. No implicit mixed-width promotion.

`binary.read<T>(data, endian)`, `binary.write(data, value, endian)` and `binary.toBytes(value, endian)` share the fixed-width scalar codec with cursor `read#<T>()` / `write#(value)`. Integers whose logical widths are whole bytes (8–128 bits) use their exact two’s-complement/unsigned bits without native padding; f32/f64 preserve their IEEE bit patterns. `toBytes` returns an independent fixed byte array in the result channel. Other integer widths return `BinaryError.UnsupportedWidth`; this byte codec does not assign an encoding to partial bytes. Buffer bounds failure reports `EndOfBuffer` and does not mutate bytes or advance a cursor. The canonical type is `meta.Endian`; `binary.Endian` is a transparent alias for existing callers. `Native` resolves to the compilation target’s byte order, including in UTF-16 and big-integer conversion. Width-specific wrappers remain for existing protocols; varint, zigzag and arbitrary-precision two’s-complement encodings remain separate.
`parse.int<T: Integer>` (decimal by default, with an explicit radix overload), `parse.float<T: Float>` and `parse.value<T: Numeric>` parse entire input and distinguish invalid syntax, trailing input and out-of-range errors. Their `intPrefix`, `floatPrefix` and `valuePrefix` variants return the value and the number of bytes consumed. `value` and `valuePrefix` choose decimal integer or floating-point parsing from T, not from the text. Explicit base-marker helpers (`parseHex`, `parseBinary`, `parseOctal`) keep their existing contracts. The older integer/float names forward to the same parser, and typed input, buffered scanning and formatted scanning use the canonical operations. `fmt.formatInt<T: Integer>(value, radix)`, `fmt.writeInt`, and integer `fmt.arg` accept both signs and all supported integer widths, including widths such as i1 and u24. Formatting renders the mathematical value (negative numbers use a minus sign) in radix 2 through 36. Existing unsigned-only spellings delegate to the same formatter, and template output and interpolation share the same signed/unsigned argument conversion. The format protocol, typed I/O and f-strings follow typed-io-proposal. io byte streams remain separate from fmt formatting.

`random.next<T>(mut rng)` samples integer bit patterns or an f32/f64 in
`[0, 1)`. Up to 64 bits it uses the upper bits of one RNG word; wider integers
use the first word as the high half and the second as the low half. `rangeInt`
samples `[low, highExclusive)` by rejection sampling (including wide signed
and unsigned bounds). For widths through 64 the existing word sequence is
preserved. `rangeFloat` samples finite `[low, high)` at the requested precision;
an equal finite pair returns its bound without advancing the RNG. Explicit
legacy pointer overloads remain. These deterministic `Rng` entry points do
not replace `CryptoRng` or `fillSystem`.

`serde.encode` / `decode<T>` and `encodeToBytes` / `decodeFromBytes<T>` use
`DerivedCodec<T>` when the codec argument is omitted, including for supported
primitive types. JSON and CBOR `marshal` / `unmarshal<T>` and TOML
`encode` / `decode<T>` offer the same choice. The explicit codec overloads
remain the shared wire-format paths; selecting the default does not bypass
validation, input limits or finalization.

## Source audit and implementation queue

The following is package-level inspection of representative public declarations and the stdlib tree, not a completed line-by-line semantic audit. Additional packages and call sites require checking before migration.

| Package | Source finding / next action |
|---|---|
| coll | vec, fixed, deque, linked_list, adapters, hash_map, btree: address getter families inconsistent, including missing receiver markers; add explicit addresses, migrate all pointer callers before value getter switch. |
| core/opt/result | Duplicate state helpers, Exchange.replace wrapper, asMutPtr, Owned transforms; preserve eager vs lazy fallback and wrapper nesting, unify only equivalent contracts. |
| iter/asyncstream | Owned variants and callback combinations, inconsistent pointer naming; general protocol and conditional ownership. |
| num/math/bits/convert | Copyable numeric constraints too wide, integer width-specific conversions, checkedCast returns !?; preserve distinct failure channels and rounding/overflow semantics. |
| text/unicode/bytes | Missing UTF-8 operations despite byte equivalents; add scalar-safe operations, casing and shared White_Space tests. |
| binary/protobuf/cbor | Width-specific APIs; binary cursor missing # at several call sites. Generic binary access first; protocol wire types remain explicit where semantically required. |
| parse/fmt/io/bufio | Redundant prefix, static format/input pending; shared cursor, borrow stream args where lifetime allows, no dependency cycle. |
| parallel/algo | Repeated parallel prefix; comparator pointers and callback ownership need review. Never weaken parallel Sendable requirements or ordering. |
| random | randomU64/U32/Bool and raw RNG pointer; generic next and mut, bounded sampling tests. |
| path/fs/env/process | PathBuf alias and asString borrowed view; package/method duplication; distinguish file handles, owning paths and borrowed data; path join borrowed vs consumed must be documented. |
| time/units/meta | Duration millis duplicate; distinct units remain explicit; binary.Endian vs meta.Endian conflict. |
| linalg/simd | Pointer-returning scalar getters, asMutSlice, generic numeric constraints; retain dimensions/layout and vectorized scalar fallback. |
| persistent | Copyable values yet pointer-returning get; retain persistence sharing, no mutable access to shared historical storage. |
| cell/mem/sync/atomic | get returns address in guards/cells, asConstPtr naming, new factories and stored addresses. Guard lifetime and synchronization semantics take priority over cosmetic renaming. |
| task/thread/channel/context | spawnOwned duplication; shared send/cancel semantics legitimate; stored handles, cancellation and join ownership must remain correct. |
| json/toml/csv/serde | DOM pointer access vs copied scalars, derived encode/decode ergonomics; avoid copying non-Copyable DOM; explicit codec paths retained. |
| net/http/http2/grpc/tls/reactor/url | Status.isOk# unnecessarily writable; partial IO and explicit deadlines; generated gRPC names, native callbacks and stored pointers require special review. |
| ffi/mmio | cString/CString name pair, CStr.toBytes/toStr are borrowed; keep unsafe address and volatile contracts, no cosmetic permission weakening. |
| log/errors/debug/testing | Attr.asString returns str, errors/debug duplicate SourceLocation, formatting writer pointers and callback pointers; preserve reporting/ABI and add canonical naming where equivalent. |
| encoding/compress/crypto/hash/cmp/regex | Consistent conversion names; preserve security-specific constant-time/secret storage and streaming semantics, regex borrowed Match views, explicit comparators. |
| math_ffi | Internal ABI package, exempt public ergonomics but audit ABI and ownership. |

## Acceptance and staging

Bridge stage: add explicit pointer names and constructor helpers without changing old getter result types; add text functions and generic high-precision conversion bridge; repair directly observed missing receiver markers; document Path.asStr. New code uses target names where they exist. Runtime tests for this stage are separately registered; no test result is asserted by the source commit.

Next stages: (1) finish generic constructor/pack/conditional ownership and numeric constraints; (2) audit compiler-specific fast paths, stdlib, tests, examples, generated code and docs; atomically migrate pointer calls to Ptr, then change get and remove duplicate factories; (3) apply remaining package renames/ownership contracts; (4) run normative TDD, proposal probes, independent audit, legacy and installed-library tests on exact commit, O0/O2, LLVM20/22. Test zero, one, many, overflow, move-only elements, copy-hook counts, invalid pointers, failed allocation/callback cleanup, UTF-8 invalid boundaries, Unicode whitespace, duplicate keys, signed min/max, bad generic arguments and endian cursors. A red probe is not an implemented feature.

ADR-014—020 extend the migration contract in [semantic-convergence.md](semantic-convergence.md). In particular `io.copy` remains a legitimate package function, `owned` removes conditional copy/move duplicate APIs, and f-string output explicitly extracts !string. The earlier bridge/source audit remains historical evidence; nothing here certifies a passing build.

Initial concrete Display bridge: `io.println<T: Display>(value: in T) !void` uses one checked public path for explicit/inferred calls. The current supported domain is str, string, bool, float and integers of width <=64, as provided by the existing hosted printer. No user-defined Display/Debug protocol, wide-integer formatting, or complete abstract generic Display proof is claimed. See the implementation record.

Map/set mutation now uses independent `owned K` and `owned V` acquisition in HashMap/BTreeMap and `owned T` in their sets; Entry insertion and internal owning tuple storage share those transfer rules. Copyable-only value reads, pointer getters and explicit consuming iterators retain their existing contracts. This migration preserves the existing failure recovery and lifetime regression oracles; runtime verification remains pending.
