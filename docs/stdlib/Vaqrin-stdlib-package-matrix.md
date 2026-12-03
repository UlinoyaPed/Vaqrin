# Vaqrin 标准包实现与依赖矩阵

本表依据 v0.2.0 开发分支的 `1e249ef` 核对。64 个公开包的名称、直接导入及依赖顺序均与 159 个包级 `.vqr` 源文件一致。表中的签名计数来自 59 包历史设计清单，包含历史记录。「部分实现，已运行代表用例」记录代表路径的覆盖，完整签名、所有权迁移和各平台验收另见 [v0.2.0 标准库符合性核对](../v0.2.0/stdlib-migration.md)。

| 包 | 设计类型 | 设计成员 | 设计函数 | 历史移除 | 当前状态 | 已覆盖范围及主要缺口 | 源码直接导入 |
| --- | ---: | ---: | ---: | ---: | --- | --- | --- |
| `core` | 2 | 0 | 11 | 1 | 部分实现，已运行代表用例 | Box 的持有、原始部件和自定义分配，通过共享借用检查可空值与结果状态 | `meta` |
| `opt` | 0 | 0 | 27 | 0 | 部分实现，已运行代表用例 | 可空组合、原地取换、迭代与容器桥接。`asRef` 和 `asMutRef` 的运行用例已覆盖载荷借用。okOr 和 okOrElse 已验缺失转换与惰性错误回调，完整重载矩阵待验 | `coll`, `core`, `iter`, `meta` |
| `result` | 1 | 0 | 15 | 0 | 部分实现，已运行代表用例 | 错误组合及桥接。isOk、isErr、errorOf 通过共享借用读取结果。collect 与 collectOwned 收集成功值并传播首个错误，通用 tryJoin 待实现 | `coll`, `core` |
| `cmp` | 5 | 3 | 12 | 0 | 部分实现，已运行代表用例 | 标量与浮点排序辅助，通用比较协议待补 | — |
| `convert` | 2 | 0 | 12 | 0 | 部分实现，已运行代表用例 | 检查转换、舍入及 Unicode 标量，更多精度边界待验 | `core` |
| `meta` | 3 | 0 | 18 | 0 | 部分实现，已运行代表用例 | 布局、能力与接口反射，完整 TargetInfo 和字段布局查询待补 | — |
| `mem` | 20 | 97 | 15 | 0 | 部分实现，已运行代表用例 | 布局、原始槽、RAII、默认与固定缓冲分配器、Shared/Weak、Arena、Pool 和 Cow。Rc、BoxedSlice 待补 | `atomic`, `bits`, `cmp`, `core`, `meta` |
| `cell` | 8 | 35 | 0 | 0 | 部分实现，已运行代表用例 | 动态借用、惰性和单次初始化。OnceLock 支持拥有型回调与失败重试 | `atomic`, `core`, `mem`, `meta`, `opt` |
| `bits` | 3 | 11 | 22 | 0 | 部分实现，已运行代表用例 | 位运算及定宽位流，完整位宽与目标矩阵待验 | `core`, `meta` |
| `hash` | 7 | 15 | 8 | 0 | 部分实现，已运行代表用例 | FNV-1a、SipHash-2-4、进程随机种子和显式回调。稳定摘要套件待补 | `bits` |
| `num` | 6 | 31 | 26 | 0 | 部分实现，已运行代表用例 | 定宽整数检查与 Euclidean 除法、BigUint、BigInt、Rational；完整除法和跨位宽属性测试待补 | `bits`, `cmp`, `coll`, `convert`, `core`, `meta`, `text` |
| `coll` | 65 | 510 | 34 | 26 | 部分实现，已运行代表用例 | 顺序容器、堆、哈希表和 B 树。含线性消费 Vec 游标、惰性 Map 视图、Entry、Drain/Splice 与 B 树范围游标 | `core`, `hash`, `iter`, `mem`, `meta` |
| `iter` | 43 | 103 | 63 | 0 | 部分实现，已运行代表用例 | 切片、同步生成器和常用惰性适配器。拥有型入口可消费生成器和其他不可复制游标 | `core`, `meta` |
| `algo` | 0 | 0 | 96 | 0 | 部分实现，已运行代表用例 | 查找、排序、堆及切片操作，含稳定排序、相邻有序段归并、稳定分区和分界二分。其余序列算法待补 | `cmp`, `core` |
| `bytes` | 5 | 37 | 21 | 0 | 部分实现，已运行代表用例 | 字节查找、切分、模式和缓冲，完整变换与池化待补 | `algo`, `cmp`, `coll`, `core`, `mem` |
| `text` | 7 | 31 | 50 | 0 | 部分实现，已运行代表用例 | UTF-8 所有权、标量与构建器。字素分割与全文规范化由 unicode 提供，完整文本操作待补 | `coll` |
| `unicode` | 8 | 8 | 28 | 0 | 部分实现，已运行代表用例 | Unicode 17 属性、四种规范化和字素簇。通过官方规范化和字素边界向量验收，含分段流式规范化 | `coll`, `convert`, `core`, `text` |
| `encoding` | 10 | 23 | 18 | 0 | 部分实现，已运行代表用例 | Hex、Base64、百分号、ASCII、Latin-1、UTF-8、UTF-16，完整流式编码套件待补 | `bytes`, `coll`, `convert`, `core`, `meta`, `text` |
| `binary` | 3 | 34 | 22 | 0 | 部分实现，已运行代表用例 | 端序游标与 VarUint/ZigZag，其余协议和类型待补 | — |
| `parse` | 6 | 16 | 18 | 0 | 部分实现，已运行代表用例 | 整数、f32/f64 整串和前缀解析、布尔、标量和扫描。结构化解析错误和日期解析待补 | `bytes`, `convert`, `core`, `meta`, `text` |
| `fmt` | 9 | 14 | 15 | 0 | 部分实现，已运行代表用例 | Writer、字串、整数、浮点、宽度精度及位置参数。通用 Display/Debug 与编译期格式计划待补 | `coll`, `convert`, `io`, `mem`, `num`, `text` |
| `regex` | 7 | 32 | 6 | 0 | 部分实现，已运行代表用例 | Thompson NFA、编号与命名捕获、分支、重复及资源上限。环视待补 | `coll`, `convert`, `core`, `text`, `unicode` |
| `math` | 4 | 22 | 75 | 0 | 部分实现，已运行代表用例 | IEEE 754 分类、舍入、复数及 C 数学入口。f32/f64 区间乘除覆盖次正规数和错误边界，采用普通舍入 | `cmp`, `convert`, `math_ffi`, `meta` |
| `random` | 12 | 30 | 16 | 0 | 部分实现，已运行代表用例 | 可复现 PCG64、xoshiro256**、基础分布及 GNU/Linux、macOS 和 Windows MSVC 系统熵源。各分布统计验收待补 | `coll`, `convert`, `io`, `math`, `mem`, `meta`, `text` |
| `simd` | 2 | 25 | 14 | 0 | 部分实现，已运行代表用例 | 定宽标量回退，硬件向量加速和多目标验收待补 | `mem` |
| `linalg` | 8 | 64 | 18 | 0 | 部分实现，已运行代表用例 | 稠密向量、矩阵、范数、LU、Householder QR、线性求解和最小二乘。张量、步幅视图、SVD 与特征值待补 | `coll`, `math`, `num` |
| `units` | 5 | 10 | 7 | 0 | 部分实现，已运行代表用例 | 七类 SI 基本量、可自定义的量纲标签、带溢出检查的量纲运算、比例组合、精确整数换算和数值格式化 | `cmp`, `convert`, `fmt`, `meta`, `num`, `text` |
| `io` | 21 | 38 | 26 | 0 | 部分实现，已运行代表用例 | 流协议、内存流、组合流、POSIX 标准流、定位 I/O 与可恢复部分进度。GNU/Linux 就绪等待见 reactor，异步传输由各协议或进程包提供，通用异步流契约待补 | `bytes`, `coll`, `core`, `mem`, `text` |
| `bufio` | 7 | 37 | 7 | 0 | 部分实现，已运行代表用例 | 复用缓冲、按块扫描行、短写恢复、ASCII 与自定义字节分隔、UTF-8 与二进制 Token、带来源的 Token 视图与缓冲区窥读 | `coll`, `core`, `io`, `mem`, `parse`, `text` |
| `path` | 5 | 26 | 18 | 0 | 部分实现，已运行代表用例 | 拥有型 POSIX UTF-8 词法路径，原生非 UTF-8、Windows 路径和更多相对路径运算待补 | `coll`, `core`, `text` |
| `fs` | 16 | 53 | 31 | 0 | 部分实现，已运行代表用例 | POSIX 文件身份、原子替换、目录遍历与清理、符号链接和临时资源。MemFS 与其他系统端口待补 | `coll`, `core`, `io`, `path`, `text` |
| `time` | 17 | 79 | 17 | 0 | 部分实现，已运行代表用例 | 时长、公历格式化、GNU/Linux 宿主 TZif 数据库，以及 GNU/Linux、macOS、Windows MSVC 的单调时钟、UTC 和定时 | `binary`, `cmp`, `coll`, `fmt`, `fs`, `text` |
| `env` | 3 | 8 | 17 | 0 | 部分实现，已运行代表用例 | 进程环境读写、独立快照和路径查询。参数、主机信息、原生字节与变量展开待补 | `coll`, `core`, `io`, `path`, `text` |
| `process` | 6 | 31 | 10 | 0 | 部分实现，已运行代表用例 | GNU/Linux 和 macOS 同步命令执行、环境覆盖、工作目录、标准流与文件重定向、退出状态、具有字节上限和截止时间的双流捕获，以及失败时的进程组清理。异步管道支持 GNU/Linux | `coll`, `core`, `env`, `fs`, `io`, `path`, `reactor`, `task`, `text`, `time` |
| `net` | 14 | 58 | 14 | 0 | 部分实现，已运行代表用例 | GNU/Linux 和 macOS 同步 IPv4/IPv6、TCP、UDP、DNS 和超时。可挂起的 TCP、UDP 和 DNS 支持 GNU/Linux | `binary`, `coll`, `core`, `fmt`, `io`, `mem`, `parse`, `reactor`, `task`, `text`, `time` |
| `reactor` | — | — | — | 0 | 部分实现，已运行代表用例 | Linux epoll 注册、修改、注销、就绪等待与 fd 复用防护 | `coll`, `core`, `io`, `time` |
| `http` | 15 | 55 | 12 | 0 | 部分实现，已运行代表用例 | HTTP/1.x 报文读写及 GNU/Linux、macOS 同步 HTTP/HTTPS。GNU/Linux 支持异步请求、流式 Body 和有界连接池 | `bufio`, `coll`, `core`, `fmt`, `io`, `mem`, `net`, `opt`, `parse`, `text`, `time`, `tls`, `url` |
| `json` | 12 | 45 | 13 | 0 | 部分实现，已运行代表用例 | 嵌套 DOM、精确数字词法、代理对、指针及 Codec。编码支持递归键排序、非 ASCII 转义和 f64 转换；完整 RFC 向量待补 | `algo`, `bytes`, `cmp`, `coll`, `convert`, `core`, `fmt`, `io`, `iter`, `math`, `opt`, `parse`, `serde`, `text` |
| `log` | 10 | 33 | 10 | 0 | 部分实现，已运行代表用例 | 级别、结构化属性、同步多 Handler、JSON Lines 及有界异步 Handler。newOwned 将处理器转交工作任务 | `channel`, `coll`, `io`, `json`, `opt`, `task`, `text`, `time` |
| `atomic` | 5 | 23 | 7 | 0 | 部分实现，已运行代表用例 | 目标受支持位宽上的原子操作，完整硬件目标矩阵待验 | — |
| `sync` | 19 | 76 | 6 | 0 | 部分实现，已运行代表用例 | GNU/Linux、macOS 和 Windows MSVC 的互斥锁、条件变量、等待组和单次初始化 | `atomic`, `cell`, `core`, `meta`, `opt`, `time` |
| `thread` | 6 | 24 | 13 | 0 | 部分实现，已运行代表用例 | GNU/Linux、macOS 和 Windows MSVC 的原生线程、停止、join 与睡眠 | `atomic`, `core`, `opt`, `time` |
| `task` | 11 | 47 | 15 | 0 | 部分实现，已运行代表用例 | 任务组、结果领取、计时与取消。context 提供显式传递的请求取消和截止时间，调度器内的上下文携带、阻塞适配及完整调度 API 待补 | `core`, `io`, `opt`, `reactor`, `result`, `time` |
| `channel` | 12 | 38 | 9 | 0 | 部分实现，已运行代表用例 | MPSC 缓冲、rendezvous、轻量任务挂起、取消、超时和 select。Broadcast 与 Watch 待补 | `atomic`, `coll`, `core`, `mem`, `meta`, `num`, `opt`, `sync`, `time` |
| `parallel` | 3 | 6 | 14 | 0 | 部分实现，已运行代表用例 | GNU/Linux 任务组上的静态、动态和引导分块，保序映射、过滤、归约、查询、前缀扫描及稳定或非稳定排序。拥有型流水线可融合映射和过滤 | `algo`, `atomic`, `coll`, `core`, `meta`, `opt`, `task` |
| `errors` | 6 | 26 | 10 | 0 | 部分实现，已运行代表用例 | 错误身份、上下文、原因链与多错误聚合；错误名称反射与序列化待补 | `coll`, `core`, `io`, `log`, `text` |
| `debug` | 4 | 4 | 18 | 0 | 部分实现，已运行代表用例 | 断言、构建模式、trap、断点、调用点源码位置和带位置的 panic。GNU/Linux、macOS 支持本机栈回溯与符号描述，Windows MSVC 支持捕获和格式化地址。panic 钩子待补 | `coll`, `core`, `ffi`, `fmt`, `io`, `meta`, `text` |
| `testing` | 11 | 38 | 17 | 0 | 部分实现，已运行代表用例 | 显式测试与基准清单、逆序清理及子测试、定种子性质测试与有界收缩、确定性字节模糊测试和快照比较。GNU/Linux 和 macOS 上支持有界并行的逐项进程隔离，按注册顺序报告结果 | `atomic`, `binary`, `bytes`, `coll`, `convert`, `core`, `env`, `fmt`, `fs`, `io`, `opt`, `parse`, `path`, `process`, `random`, `text`, `thread`, `time` |
| `serde` | 6 | 16 | 4 | 0 | 部分实现，已运行代表用例 | 显式序列化协议、Codec、JSON/TOML 适配及记录类派生。其余编码后端待补 | `coll`, `convert`, `core`, `fmt`, `opt`, `parse`, `text` |
| `cbor` | — | — | — | 0 | 部分实现，已运行代表用例 | 二进制 serde Codec，含有界解码、定长或不定长容器和文本键 | `binary`, `coll`, `convert`, `core`, `fmt`, `parse`, `serde`, `text` |
| `csv` | 3 | 10 | 4 | 0 | 部分实现，已运行代表用例 | 带引号换行、双引号、可选表头及 Reader/Writer；更大方言组合待验 | `coll`, `core`, `io`, `text` |
| `toml` | 3 | 5 | 5 | 0 | 部分实现，已运行代表用例 | 基本值、多行字符串和数组、表数组、表定义规则、日期时间和 f64 Codec | `coll`, `convert`, `core`, `fmt`, `io`, `math`, `opt`, `parse`, `serde`, `text` |
| `url` | 4 | 27 | 9 | 0 | 部分实现，已运行代表用例 | URI 组件、百分号、IPv6 和重复查询键；IDNA、IRI、zone identifier 待补 | `coll`, `encoding`, `text` |
| `compress` | 4 | 8 | 6 | 0 | 部分实现，已运行代表用例 | GNU/Linux、macOS zlib 后端，提供流式编码和解码、级联 gzip 成员、累计输出上限和成员前缀扩张比上限。其他目标后端待补 | `coll`, `io`, `mem` |
| `crypto` | 5 | 19 | 8 | 0 | 部分实现，已运行代表用例 | GNU/Linux OpenSSL 后端提供增量 SHA-256/512、HMAC-SHA256、AES-GCM、HKDF、PBKDF2 和敏感字节清零，系统熵源与 random 相同。其他平台密码学后端待补 | `coll`, `core`, `mem`, `random` |
| `tls` | 4 | 9 | 4 | 0 | 部分实现，已运行代表用例 | GNU/Linux 和 macOS OpenSSL 同步客户端及服务端、ALPN、CA、SNI、超时与加密流。GNU/Linux 支持异步握手及读写 | `coll`, `core`, `io`, `mem`, `net`, `reactor`, `task`, `text`, `time` |
| `protobuf` | — | — | — | 0 | 部分实现，已运行代表用例 | Wire Format、标量、子消息、Packed 字段、保留未知字段及 Codec。proto3 schema 代码生成 | `binary`, `coll`, `core`, `mem`, `text` |
| `http2` | — | — | — | 0 | 部分实现，已运行代表用例 | nghttp2 支持的连接、帧、HPACK、流、窗口和退出事件。TLS ALPN 与显式 h2c | `binary`, `bytes`, `coll`, `core`, `io`, `mem`, `text`, `tls` |
| `grpc` | — | — | — | 0 | 部分实现，已运行代表用例 | 四种 RPC、元数据、状态、消息帧、Deadline 和取消。生成客户端与服务端适配器，支持 gzip 和客户端交错调用。一元和流式服务端 handler 可并发调度，流式发送支持 HTTP/2 背压。生成器提供同步和并发服务端适配器，并发连接支持 GOAWAY 和限时排空 | `binary`, `bytes`, `channel`, `cmp`, `coll`, `core`, `encoding`, `fmt`, `http2`, `io`, `mem`, `net`, `opt`, `parse`, `protobuf`, `reactor`, `task`, `text`, `time`, `tls`, `url` |
| `context` | 3 | 12 | 5 | 0 | 部分实现，已运行代表用例 | 父级取消传播、最早截止时间、跨线程取消和 GNU/Linux 任务检查。类型化元数据及唤醒待补 | `atomic`, `cmp`, `mem`, `task`, `time` |
| `asyncstream` | 5 | 10 | 9 | 0 | 部分实现，已运行代表用例 | 通道适配、映射、过滤、截取、GNU/Linux 上拥有型上游公平合并和限时等候，支持复制型上游的有界预取与限时等候。计时器不取消上游 | `channel`, `coll`, `core`, `meta`, `opt`, `task`, `time` |
| `persistent` | 5 | 28 | 0 | 0 | 部分实现，已运行代表用例 | 路径复制的持久向量、可选哈希索引的持久映射和集合、共享快照的迭代和批量编辑。原地批量更新待补 | `bits`, `core`, `mem`, `meta`, `opt` |
| `ffi` | 12 | 13 | 11 | 0 | 部分实现，已运行代表用例 | 借用 CStr、拥有 CString、C 兼容类型布局与字段偏移、原生 errno 和动态库句柄，Windows 动态库路径使用 UTF-16。C 字符串所有权移交待补 | `coll`, `convert`, `core`, `meta`, `text` |
| `mmio` | 3 | 12 | 8 | 0 | 部分实现，已运行代表用例 | 地址、对齐、volatile 读写和 ARM 屏障，其他架构与通用权限封装待补 | `meta` |

Vec、HashMap 和 BTreeMap 提供来源受检查的查询。Vec 的 borrowSlice 和线性代数中的只读切片也跟踪来源。引用来源与裸迭代器的边界见 [容器实现](coll-container-implementation.md)。

## 当前源码的依赖顺序

标准库包含 64 个公开包和 1 个内部包 `math_ffi`。每一行只依赖排在前面的包。

```text
atomic, binary, cmp, math_ffi, meta
core, mmio
algo, bits, convert, iter
hash, math, mem
coll, simd
bytes, opt, result, text
cell, encoding, ffi, io, num, parse, path, persistent, protobuf, unicode
bufio, compress, csv, env, fmt, fs, linalg, random, regex, url
crypto, debug, serde, time, units
cbor, json, reactor, sync, thread, toml
channel, task
asyncstream, context, log, net, parallel, process
errors, testing, tls
http, http2
grpc
```

容器和 I/O 的具体入口与验证边界见[容器实现](coll-container-implementation.md)和[I/O 实现](io-stack.md)。[全量 API 设计清单](Vaqrin-stdlib-API-complete-draft.md)及其 CSV/JSON 保留目标合同。
