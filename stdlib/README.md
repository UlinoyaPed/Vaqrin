# Vaqrin 标准包

本文对应 v0.2.0 开发分支。用 `import (coll, io)` 按包名导入。CMake 在构建和安装时准备 `share/vaqrin/stdlib`，编译器按使用情况实例化泛型声明。当前有 64 个公开标准包。各包的实现范围见[实现矩阵](../docs/stdlib/Vaqrin-stdlib-package-matrix.md)。所有权迁移、平台验收及发布缺口见 [v0.2.0 标准库符合性核对](../docs/v0.2.0/stdlib-migration.md)。[标准包 API 草案](../docs/stdlib/Vaqrin-stdlib-API-complete-draft.md)保留历史设计。

| 包 | 当前接口 |
| --- | --- |
| `core` | `Box<T>`、通过 `in` 借用可空值及结果的状态查询、`unwrapOr`、`identity`、`drop`、`swap`、`Exchange<T>.replace`、`unreachable`、`unreachableUnchecked` |
| `coll` | `Vec<T>`、`FixedVec<T,N>`、`VecDeque<T>`、`FixedDeque<T,N>`、`LinkedList<T>`、`Stack<T>`、`Queue<T>`、`BinaryHeap<T>` / `PriorityQueue<T>`、`HashMap<K,V>` / `HashSet<T>`、`BTreeMap<K,V>` / `BTreeSet<T>` |
| `iter` | 切片游标、映射、过滤、枚举、组合、反向及截取。拥有型入口支持同步生成器 |
| `opt` | 可空值的组合、访问、原地替换、容器转换和外层交换。`okOr` 与 `okOrElse` 显式将缺失映射为错误 |
| `result` | 错误结果的组合、恢复、观察和只读载荷访问。`isOk/isErr/errorOf` 借用结果。`collectOwned<T>` 消费不可复制的结果迭代器 |
| `convert` | 检查转换、整数与浮点舍入、位转换及 Unicode 标量验证 |
| `cmp` | 标量比较、部分序、浮点总序和上下界助手 |
| `hash` | Hasher / HashKey 协议、FNV-1a 32 位、SipHash-2-4、进程随机种子及常用整数回调 |
| `num` | 定宽整数边界与检查/回绕/饱和运算、BigUint、BigInt、有理数 |
| `math` | IEEE 754 分类、f32/f64 数学函数、复数与基础区间运算 |
| `random` | PCG64、xoshiro256**、系统随机源、均匀分布、洗牌与抽样 |
| `json` | JSON DOM、指针、严格数字词法、浮点转换、键排序、非 ASCII 转义和 Codec |
| `csv` | 引号、换行、带表头的记录读写 |
| `toml` | 多行字符串、数组、表数组、嵌套表、浮点转换和 Codec |
| `serde` | 显式序列化协议、Codec 和 `#derive: serde` |
| `cbor` | 二进制 serde Codec，支持有界解码、定长或不定长容器及文本键 |
| `unicode` | Unicode 17 属性、规范化和字素簇 |
| `regex` | Thompson NFA、编号与命名捕获、有界执行 |
| `url` | URI 解析、解析相对引用、百分号编码及重复查询键 |
| `log` | 级别、结构化属性、JSON Lines、同步 Handler 和 GNU/Linux 有界异步队列 |
| `errors` | 错误报告、上下文和多原因聚合 |
| `meta` | 目标布局、类型名称、数组长度、复制、移动、析构、接口实现及线程间移交和共享特性 |
| `mem` | 布局、字节操作、原始槽、手动析构、作用域守卫、强弱共享所有权和默认或固定缓冲分配器 |
| `mmio` | 带边界和对齐检查的寄存器、宽度受限的 volatile 访问、编译器屏障及 ARM 指令屏障 |
| `bits` | 定宽整数位操作、对齐及可指定顺序的位流读写 |
| `algo` | 查找、排序、堆及切片操作，含稳定排序、相邻有序段归并、稳定分区和分界二分 |
| `atomic` | 原生标量、可空指针、原子标志、比较交换、读改写和内存栅栏 |
| `binary` | 定宽端序转换、带位置的读写游标、VarUint 和 ZigZag |
| `bytes` | 切片查找、预处理字节模式、分割及可增长缓冲区 |
| `cell` | 内部可变值、运行时借用守卫、惰性及单次初始化、跨线程单次发布 |
| `encoding` | Hex、Base64、百分号编码、ASCII、Latin-1、UTF-8 和 UTF-16，含跨块 UTF 校验与解码 |
| `simd` | 定宽标量通道、掩码、载入与存储、重排和归约 |
| `text` | UTF-8 字节相等比较 `equal`、`byteLen`、`scalarCount`、`chars`、`fromBytes`、`StringBuilder` |
| `parse` | 整串及前缀整数和浮点解析、布尔值、Unicode 标量、UTF-8 字节偏移游标和空白分词 |
| `io` | Reader/Writer/Seeker/Closer、内存流、组合适配器、标准流、宿主文件描述符及原生错误码 |
| `path` | UTF-8 词法路径、父目录/文件名/扩展名、组件迭代与规范化 |
| `fs` | 文件身份、原子写入、目录遍历与清理、符号链接、临时文件和临时目录 |
| `env` | 读写进程环境、独立的环境快照、当前目录与可执行文件路径 |
| `process` | POSIX 命令、子进程句柄、环境与标准流配置、有字节上限和截止时间的输出捕获 |
| `http` | [HTTP/1.x 报文读写、带证书验证的 HTTPS 客户端、单连接 HTTP 服务端](http/README.md) |
| `tls` | [通用 TLS 客户端与服务端、证书校验、ALPN 和加密流](tls/README.md) |
| `protobuf` | [Protobuf Wire Format、标量和嵌套消息、Packed 字段与 Codec](protobuf/README.md) |
| `http2` | [nghttp2 支持的 HTTP/2 连接、HPACK、流及流量控制](http2/README.md) |
| `grpc` | [gRPC Unary 和三种流式 RPC、元数据、状态、截止时间与取消](grpc/README.md) |
| `linalg` | 稠密向量与矩阵、矩阵积、范数、带主元 LU、Householder QR、线性求解和最小二乘 |
| `net` | IPv4/IPv6 地址、系统名称解析、TCP 流与监听、UDP 数据报和超时 |
| `reactor` | [Linux epoll 就绪监听、注册和描述符生命周期](reactor/README.md) |
| `bufio` | BufferedReader/Writer、Scanner、Token、peek/unread、按行和分隔符读取 |
| `fmt` | Writer 格式化、整数/浮点/布尔/字符/字符串、宽度/精度/进制/填充 |
| `thread` | GNU/Linux、macOS 和 Windows MSVC 原生线程、一次性领取结果、分离、协作停止、当前线程 ID 及 CPU 数 |
| `sync` | 互斥锁、可投影的 RAII 守卫、条件变量、等待组及单次初始化 |
| `time` | 纳秒时长、单调时钟和定时器、公历日期、日内时间及 UTC 墙钟 |
| `channel` | 多发送端、单接收端的有界、无界及零容量通道，含关闭、定时等候和保留未交付值 |
| `context` | [请求取消、父级传播、截止时间和任务取消检查](context/README.md) |
| `task` | 轻量任务组、让出执行线程、定时等待、协作取消和一次性领取结果 |
| `units` | SI 量纲及量纲运算、前缀、有理比例、精确整数换算和格式化 |
| `parallel` | GNU/Linux 任务组上的静态、动态和引导分块，保序映射、过滤、归约、查询、前缀扫描及稳定或非稳定排序 |
| `debug` | 断言、构建模式检查、断点、调用点源码位置、带位置的 panic 和本机栈回溯 |
| `testing` | 显式测试与基准清单、逆序清理、性质测试、确定性字节模糊测试、快照比较与有界并行进程隔离 |
| `compress` | GNU/Linux、macOS zlib 后端，提供流式编码和解码、级联 gzip 成员、累计输出上限和成员前缀扩张比上限 |
| `crypto` | GNU/Linux OpenSSL 后端提供增量 SHA-256/512、HMAC-SHA256、AES-GCM、HKDF、PBKDF2 和敏感字节清零，系统熵源与 random 相同 |
| `asyncstream` | 通道适配、映射、过滤、截取、GNU/Linux 上拥有型上游公平合并和限时等候，支持复制型上游的有界预取与限时等候 |
| `persistent` | 路径复制的持久向量、可选哈希索引的持久映射和集合、共享快照的迭代和批量编辑 |
| `ffi` | C 字符串、C 兼容类型布局与字段偏移、原生 errno 和动态库句柄 |

```cpp
package main
import (coll, iter, io)

func main() !void {
    var values = coll.Vec<i32>();
    values.push(42)!;
    values.push(7)!;
    for index, value in iter.enumerate<iter.SliceIter<i32>, i32>(values.iter()) {
        io.println(index)!;
        io.println(value)!;
    }
}
```

Vec 的 owned 形参可按值复制 Copyable 元素。不可复制的具名元素用 `move value` 交付，新构造的拥有值可直接传入。其 `reserve` 先分配，再搬迁已有元素，分配失败时保留原缓冲区和元素。Vec 还提供 `insert`、`remove`、`swapRemove`、`replace`、`retain`、`append`、`splitOff`、容量收缩和显式 `clone`。`pushPreserving` 与 `insertPreserving` 在失败时归还输入值。`asSlice()` 的只读视图可追踪已知的 Vec 来源，甚至跨直接函数调用；已知的所有者销毁、整体替换和局部逃逸会被拒绝。重分配或相关元素移动后视图会失效，这类缓冲区操作仍需调用者避免。

`VecDeque` 使用循环缓冲槽数组，支持两端插入、移除和随机访问；`FixedDeque<T,N>` 使用内联固定槽，容量不足时以 `PushResult.Full(value)` 归还元素。两者均提供正反向借用迭代。Stack 以 Vec 尾部实现 LIFO，Queue 以 VecDeque 实现 FIFO，当前方法为 `enqueue#` 和 `dequeue#`。BinaryHeap 通过显式比较回调和 `HeapOrder.Min/Max` 构造最小堆或最大堆，也提供 `min()` / `max()` 使用 `<` 运算符；PriorityQueue 是同一实现的别名。堆顶指针只读。`intoSortedVec#()` 按弹出顺序排空堆，最大堆降序、最小堆升序。

LinkedList 使用双向节点和独立 Box 所有权表，节点地址在插入、删除其他节点和链表拼接时保持稳定；按索引访问仍为 O(n)。HashMap/HashSet 使用开放寻址和 tombstone 删除标记，通用构造需要哈希与相等回调，`coll.i32Map<V>()` 与 `coll.i64Map<V>()` 预先选好这两个回调。`map.iterRef()!` 按桶扫描，`keys()` 和 `values()` 提供键值投影。处理不可信键时可通过 `HashMap.withSecureHasher` 使用以进程随机种子初始化的 SipHash-2-4。BTreeMap/BTreeSet 使用最小度数为 4 的 B 树，构造时传入严格弱序比较回调。树迭代器保存节点游标，`range(lower, upper)` 遍历左闭右开区间。所有借用迭代器在容器结构变更后失效。关联容器的键只能通过只读借用访问，不能原地修改。

下表对应当前 [HashMap](coll/hash_map.vqr)、[BTreeMap](coll/btree.vqr) 和 [Vec](coll/vec.vqr) 声明。缺键或索引越界时，这三种查询均返回 `null`。

| 用途 | Map | Vec | 成功时取得 |
| --- | --- | --- | --- |
| 读取副本 | `m.get(key)` | `v.get(i)` | 值，需要 Copyable |
| 读取原值 | `m.getPtr(key)` | `v.getPtr(i)` | 只读指针 |
| 修改原值 | `m.getPtr#(key)` | `v.getPtr#(i)` | 可写指针 |

Vec 的 `atPtr(i)` 和 `atPtr#(i)` 要求索引有效。借用指针不延长所有者寿命，删除、替换、扩容、节点重排或销毁可能使其失效。可用的 `iterRef()`、`iterMut#()` 也需要遵守相应容器的有效期约定。

HashMap 计数可以写 `ref# count = *freq.getOrInsertPtr#(key, 0)!;`，然后执行 `count++;`。直接传入的初始值在调用前求值，即使命中也会交付。只想在缺键时创建初始值，可用 `getOrInsertWithPtr#`。不要在持有 count 并继续使用它时改变表结构。

两个 Map 的 `insert#` 成功时，新键返回 `null`，等价键替换原键值对并返回旧值。HashMap 的 `insertPreserving#` 在失败时归还键和值。两个 Set 的 `insert#` 返回 false 表示已有等价元素，当前实现仍替换保存在集合里的元素。要取回实际存储的元素，用 `take#`。

文本按字节比较，`chars` 按 Unicode 标量遍历。`fromBytes` 验证 UTF-8 后复制成不可变字符串，`StringBuilder.build()` 生成可独立持有的快照，之后仍可继续追加；不再使用构建器时，可用 `(move builder).intoString()` 完成转换。两者都返回 `!string`，`intoString()` 在成功或失败后都不归还构建器，也不保证零拷贝。拥有型 `string` 的副本共享不可变存储，`str` 与字节视图遵守来源的生命周期。

`algo.partition` 将满足谓词的元素移到切片前部，返回前部长度。`stablePartition` 保持两组元素各自的原始顺序，最坏 O(n log n) 时间、O(log n) 栈空间。两者均支持仅可移动的元素，且不分配堆内存。`isPartitioned` 检查分区顺序，`partitionPoint` 在已分区的切片上二分查找分界位置。

默认堆分配器支持 GNU/Linux、macOS 和 Windows MSVC 宿主的 x86-64 与 AArch64。Vec、VecDeque、LinkedList 和 HashMap 可绑定 `mem.AllocatorRef`；FixedVec / FixedDeque 不需要堆分配。BTree 节点目前使用默认 Box 分配器。裸机上的 Vec、VecDeque、LinkedList 和 HashMap 可以用显式分配器增长。缺少默认堆且未指定分配器时，支持两种分配方式的容器返回 `AllocatorUnavailable`。Vec 可能持有借用的分配器，因而类型能力检查禁止将其跨线程移交。

位流的 `LsbFirst` 从字节低位开始，也先读写结果或参数的低位。`MsbFirst` 从字节高位开始，从读写宽度所覆盖的最高位开始。读不到足够位时，`BitReader` 返回成功的空值并保持位置。超出写入容量时，`BitWriter` 返回错误并保持缓冲区和位置。

`atomic` 在 x86-64 和 AArch64 上支持 8、16、32、64 位原子操作，在 Thumbv7-M 和 Thumbv7E-M 上支持 8、16、32 位原子操作。`Atomic<T>` 和 `CompareExchange<T>` 要求 `T: Copyable`；实际可用于原子操作的类型还受目标限制。`AtomicPtr<T>` 不要求所指的 `T` 可复制。默认内存顺序为 `SeqCst`，非法的顺序组合触发 trap。用 `Atomic<T>.intoInner(move(value))` 交付原子对象并取出其值。

`RefCell` 用借用守卫管理共享和独占访问，守卫或其映射结果释放时归还借用。`OnceCell` 检测重入，`OnceLock` 使用 Acquire/Release 发布已初始化的值，争抢初始化的线程采用自旋等待。`OnceLock.getOrInitOwned` 和 `getOrTryInitOwned` 接收不可复制的回调。失败后允许重试，已发布时交付的回调直接析构。守卫和借出的指针必须在对应容器的有效期内使用。

`binary` 支持显式小端、大端和目标本机端序。VarUint 使用最短编码，读到非最短或超出 64 位范围的值时返回错误。读取长度前缀失败时保留游标位置，写入容量不足时保留缓冲区内容。

`parseInt` 和 `parseUint` 支持 2 到 36 进制，按目标整数的取值范围检查溢出。`parseIntPrefix` 返回解析结果和消耗的字节数。`parseHex`、`parseBinary` 和 `parseOctal` 接受对应的可选进制前缀。`Cursor` 和 `splitFields` 返回借用输入的文本视图，游标位置总落在 UTF-8 标量边界。

`thread.Thread<T>.spawn` 复制回调，`spawnOwned` 接收不可复制的回调。回调及成功载荷须可跨线程移交。回调返回 `T` 或 `!T`，`join` 一次性领取 `!T`。`isFinished` 在回调捕获资源清理后才报告完成。句柄析构时分离仍持有的线程。`requestStop` 设置协作标志，回调可由 `stopRequested` 查询。原生线程支持 GNU/Linux、macOS 和 Windows MSVC 的 x86-64 与 AArch64。

`Mutex`、`CondVar` 和 `WaitGroup` 阻塞调用线程。GNU/Linux 使用 futex，macOS 使用按地址唤醒的 POSIX 条件变量，Windows 使用 `WaitOnAddress`。`CondVar.wait` 允许虚假唤醒，`waitUntil` 会重新检查谓词。等待开始前须为 `WaitGroup` 登记本轮工作，计数上限为 `u32` 最大值。在所有守卫释放且等待结束前，应保持锁和条件变量的位置有效。守卫释放后，其 `get()` 返回的借用视图也到期。

`Duration` 将亚秒部分归一化到与整数秒一致的方向，整数换算向零截断。可失败的算术操作报告溢出，`fromMinutes`、`fromHours` 和 `fromDays` 在超出表示范围时饱和。`Date.toOrdinal` 以 1970 年 1 月 1 日为第 0 天，公历规则向前后延伸到整个 `i32` 年份范围。`Instant`、`Deadline`、`Timer` 和 `Ticker` 在 GNU/Linux、macOS 和 Windows MSVC 上使用宿主单调时钟。睡眠阻塞调用线程，周期定时按前一次计划的到期点推进。

`channel` 的接收端排空关闭的缓冲区后返回成功的外层 `null`。零容量通道只在发送与接收配对时交付。`sendPreserving` 在关闭或内存不足时交还值，`sendTimeout` 以 `Cancelled(value)` 交还超时值，`recvTimeout` 以 `ChannelError.Timeout` 报告超时。轻量任务通过调度器挂起，可由关闭、取消和单调时钟截止唤醒。原生线程通过 futex 等待。`drain` 只迭代本次可立即取得的消息。

`Sender<T>` 的 `send`、`trySend`、`sendPreserving`、`sendTimeout` 对 Copyable 的消息按值复制一次；不可复制的具名消息用 `move(value)`，新建的临时消息可直接发送。拒绝时，保留消息的接口交还的是这次发送取得的副本或所有者。自由函数 `channel.send`、`channel.trySend` 只接收 Copyable 消息；不可复制的消息使用对应的 Sender 方法。

`new(allocator) T(...)` 借用一个实现 `mem.Allocator` 的可变位置。分配器及其缓冲区必须比所有借用它的 Box 活得更久。拆出自定义分配的 Box 时使用 `Box.intoRawParts`，恢复时传回原释放上下文。由于同一个 `^T` 类型可保存借用的分配器，当前线程能力检查保守地拒绝跨线程移交或共享 Box。

`Shared<T>` 的复制增加强引用计数，`Weak<T>` 仅延长计数块的寿命。最后一个强引用释放载荷，最后一个弱引用释放计数块。`getMut` 要求唯一强引用且没有显式弱引用，`tryUnwrap` 消费强引用，并在其唯一时移出载荷。只有可安全共享的 T 才允许将这两类拥有者跨线程移交。

当前实现范围、实际直接导入与未覆盖接口见[标准包实现矩阵](../docs/stdlib/Vaqrin-stdlib-package-matrix.md)。容器及 I/O 的接口细节见[容器实现](../docs/stdlib/coll-container-implementation.md)与[I/O 实现](../docs/stdlib/io-stack.md)。

## 数值、数学与随机数

`num` 的固定宽度整数运算面向编译器现有的最多 128 位整数类型。BigUint 使用 base-2^32 小端 limb，BigInt 使用符号-幅值表示；Rational 使用 BigInt 中间值完成约分与算术，再检查最终结果是否能装入 T。当前 `absDiff<T>` 返回 u128，因为语言尚无 `Unsigned<T>` 类型级映射。

`math` 通过内部 `math_ffi` 包调用目标 C 数学 ABI。它为 f32/f64 分别使用对应的 C 数学入口。Linux 宿主的可执行文件或共享库引用这些数学入口时，`vaqc` 通过目标链接驱动添加 `-lm`。静态库的最终链接由调用方提供数学库。`Interval<f32>` 和 `Interval<f64>` 用端点直接相除，避免极小分母先求倒数时溢出。分母包含零时返回 `MathError.Pole`，端点计算产生 NaN 时返回 `MathError.Domain`。区间运算采用普通 IEEE 舍入，严格的向外舍入仍待实现。

`random` 的 Pcg64 是 PCG XSL-RR 128/64，Xoshiro256 使用 xoshiro256**。两者都可复现且都不是密码学安全随机源。GNU/Linux、macOS 和 Windows MSVC 上的 `OsRng`、`fillSystem` 和 `systemSeed` 从系统读取随机字节。`newSystem()` 用系统种子初始化 PCG64，`newDefault()` 保留可复现的固定种子。随机字符串按 Unicode 标量抽样，不按字素簇抽样。

### 浮点解析

`parse.parseFloat<f32/f64>(value)` 消费整串，`parse.parseFloatPrefix<f32/f64>(value)`
返回 `Parsed<T>`，保留最长有效十进制前缀的 UTF-8 字节数。允许前导正负号、小数点
和十进制指数，例如 `+12.5e-2` 和 `.5`。前缀输入 `1e+` 消费 `1`，整串解析
返回 `TrailingInput`。空串和缺少数字的前缀返回 `InvalidSyntax`，溢出或非零值
舍入为零返回 `OutOfRange`。识别范围限于有限十进制数，输入不跳过空白。

`bufio.Token.text()` 返回来自其自有字符串的已检查视图（`str from self`）。可在完整表达式内读临时 Token 的文本，例如 `parse.parseInt<i32>(scanner.next()!.unwrap().text())!`；要保存视图，先绑定 Token。视图存活期间不能移动或覆盖 Token。`parseInt`、`parseFloat`、`parseFloatPrefix`、`parseBool` 与字节复制入口 `text.fromBytes` 接收非逃逸的只读视图。浮点解析只在同步调用中借用字节，原生实现只返回数字和字节计数。

`ByteToken.bytes()` 返回 `[]const u8 from self`。保存字节视图前先绑定令牌，视图仍存活时不能移动或覆盖令牌。`bytes.equal` 和 `text.fromBytes` 可短暂借用该视图。

用 `reader.peek(count)!` 填充并借用所需字节。也可用 `reader.preparePeek(count)!` 和 `reader.peekBuffered(count)` 分两步完成。`peekBuffered` 本身不读底层流，在缓冲数据不足或分隔符读取尚未完成时返回 `null`。视图存活期间禁止修改或移动 Reader。

`bufio.Scanner.nextFloat<T>()` 在 EOF 时返回 `null`，`readFloat<T>()` 返回
`IoError.UnexpectedEof`。十进制转换在原生链接时需要 hosted GNU/Linux x86-64
或 AArch64，以及支持浮点 charconv 的 libstdc++。链接静态库的外部程序需要链接
libstdc++。

协议验收在回环地址运行，并使用 Python 的 `grpcio-tools` 调用官方 Protobuf 编译器。运行完整 CTest 前请在 CMake 选用的 Python 环境安装该依赖和 `h2`。系统还需要 OpenSSL 3 开发头文件、`openssl` 命令与 nghttp2 开发包。

## 新增标准包的使用约定

- `parallel.parallelMap` 与 `parallelFilter` 保持输入顺序。`parallelReduce` 和 `parallelFold` 按输入顺序合并固定逻辑块，`identity` 必须是归约的单位元。`parallelFind` 返回最低匹配索引。并行回调及其捕获必须可跨任务移交。`parallelForEachMut` 需要调用者在整个操作期间独占切片，各回调只能修改分配到的元素。并行排序也需要独占输入，`parallelStableSort` 保持等价元素的顺序。`parallelScan` 返回包含当前项的前缀结果，运算必须满足结合律。
- `asyncstream.buffer` 将上游的所有权转交给任务，容量为零时逐项交付。`bufferCopy` 和 `timeoutCopy` 允许保留可复制的上游。`mergeStreams` 公平读取两个上游，并在对应缓冲排空后报告上游错误。`timeout` 逐次限制等待时间，超时后可以继续接收。提前结束消费时调用 `close()` 关闭接收端并请求生产任务取消。上游需配合任务取消，关闭才能及时返回。
- `compress.Compressor` 借用 Writer，写完后调用 `finish()` 提交流尾。`Decompressor` 借用 Reader，默认在第一个压缩成员结束。`bufferedTail()` 返回预读的后续字节。`DecodeOptions.concatenateGzip` 读取连续成员，累计输出受 `maxOutputBytes` 限制。可用 `maxExpansion` 限制每个成员解码过程中已输出字节与已消费字节的比例。Reader 或 Writer 应在适配器的使用期内保持有效。
- `crypto.AesGcm` 使用 12 字节 nonce，并将 16 字节认证标签附在密文后。同一密钥下每次加密都需要不同的 nonce。
- `persistent` 的更新返回新版本，原版本及持有它的迭代器继续有效。`withHash` 的哈希函数必须为相等键返回相同的哈希值，`withEquality` 提供只需要相等比较的线性查询。查询返回的裸指针依赖其对应版本或迭代器的存活期。
- `ffi.DynamicLibrary.open` 在 `unsafe` 中调用。由 `symbol` 得到的地址只在库打开期间有效。`ffi.cStr` 借用外部存储，由调用者保证指定范围可读。`unsafe { view.toStr()! }` 验证 UTF-8 并借用原缓冲区，`CStr.toString()` 产生独立持有的文本。
- `testing.Property.findFailureShrunk` 返回带种子和迭代号的失败输入。收缩器按索引提供候选值，每采纳一个仍可复现失败的候选，便从该候选的第一个收缩项重试，直到用完预算或候选。`T.cleanup` 在测试退出时按后进先出执行。
- `testing.F` 先按注册顺序执行种子语料，再按固定种子连续变异候选输入，偶尔从注册语料重新开始。没有注册语料时，输入也能逐步增长至配置上限。`findFailure` 返回可独立保留的字节、种子和试次。回调在执行该测试的进程内运行，可用 `Runner.runIsolated` 隔离进程终止。
- `debug.Backtrace.symbolize()` 返回可独立保留的文本列表。本机符号可见时包含模块和符号信息，也可通过 `frames()` 获取地址。Windows 的格式化输出使用十六进制地址。
- `parallel.fromSlice`、`fromVec` 和 `fromIterator` 构造拥有型流水线。输入元素可复制并可在线程间共享，映射可以产生仅可移动的结果。`map` 和 `filter` 转交旧流水线，`collectVec` 保持输入顺序，`forEach` 并行调用回调，`reduce` 按固定分块顺序归约可复制的结果。
- 在 GNU/Linux 和 macOS 上，`IsolationOptions.maximumWorkers` 设置隔离测试的并发上限，范围为 1 到 256，默认 1。报告按测试注册顺序返回。注册测试清单后先调用 `if suite.dispatchIsolated()! { return; }`，父进程再调用 `suite.runIsolated(options)!`。每项测试无参数启动同一可执行文件，并按注册序号选择测试。退出前执行清理后才报告通过、失败或跳过，崩溃、超时、输出超限和提前退出分别记录。正常收集时保留标准输出和标准错误，超时或输出超限时回收子进程并丢弃部分输出。
- `debug.sourceLocation()` 返回直接调用处的文件、行、列和词法函数名，行与列从 1 开始，列按 Unicode 标量计数。`panicWithLocation` 在宿主目标将位置和消息写入标准错误后终止进程。
- `ffi.cLayout<T>()` 报告目标上的大小、对齐及直接字段数。`ffi.cFieldOffset<T, Index>()` 按声明顺序查询字段的字节偏移，索引从 0 开始。C 标量及 C 兼容数组的字段数为 0。
- `units.DimensionExponents` 定义自有量纲标签。量纲乘除和幂运算检查指数溢出，类型化比例在约分后检查最终分子和分母是否可表示。`formatQuantity(quantity, symbol)` 为数值附加显式单位符号，整数格式化保留完整精度。

## v0.2.0 API convergence

See [ADR-013 API contract and audit](../docs/v0.2.0/stdlib-api-v2.md). It distinguishes the current compatibility bridge from the final API. Do not rely on the target examples as implemented until the corresponding tests pass.
