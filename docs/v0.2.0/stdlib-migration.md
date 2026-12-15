# v0.2.0 标准库符合性与迁移

## 2026-12-08 API 易用性复核（后续迁移）

按 [复核报告](semantic-usability-review.md) 处理同义的只读/可写查询、现有 `opt.take`、`core.Exchange<T>.replace`、`opt.expect` / `result.expect`、`io.println` 支持域和高级 I/O。已有函数不重复建设；先确认边界、Copy/Move、错误及地址失效契约，再收敛名称。新增位置下标、模式声明、泛型能力等为独立提案，不以 API 便利为理由取消显式 `mut`、`move`、受检越界或错误传播。

## 高级文本 I/O（后续设计）

保留现有 Reader/Writer、bufio.Scanner、parse 与 fmt.FormatArg 动态路径，不把已有字符串输出重新解释为模板。拟新增静态类型安全参数包、fmt 格式化、f-string 与共享输入游标；分阶段 API 及兼容策略见 [专项提案](typed-io-proposal.md)。现有实现未因文档更新而自动获得新接口。

## 新安全定位下的迁移要求

**当前迁移目标（覆盖下方全部历史进度/旧 API 示例）：** `move` 仅要求 Movable，允许显式移动 Copyable 但不自动改变既有按值 API 的复制契约；Box 具名提取统一 `(move box).intoInner()`，消除隐式消费。允许任意有限层直接 ?/! 包装，别名可选。所有循环统一 for，含 for let；裸指针/Box 点号单层自动解引用，整体值不自动解引用。switch 裸名绑定或 `_` 都可穷尽，引用只保留固定位置绑定，删除 from/toRaw。按调用点逐项迁移，不把非 Copyable 的历史实现记录当作新 Move 资格。以下未明确标记目标的旧记录均为历史，不新增语言限制。

本轮语义显式性修订要求按新版 [规范](specification-draft.md) 和 [EBNF](grammar.ebnf) 迁移 API：`mut` 实参强制标记、`in` 实参可选标记、前缀 `move`、`ref#`、`method` / `method#` / `move method` 实例及接口接收者、`method#<T>()` 调用、删除 `from`、普通裸指针解引用不强制 unsafe、危险函数值契约、透明 `core.Optional<T>`/`core.Result<T>`、词法 `orelse`/`catch` 处理器（仅捕获显式后缀产生的同类信号，不隐式解包正常结果），删除二元 `??`及新的 `?` 加 `.` 组合。旧 `?.`、`??` 与隐式解包的 catch 必须按原意和左侧正常结果类型审查迁移，不能自动改变控制流或重复解包；下方已实现记录与示例属于旧开发快照。

[新版设计](design.md)要求库签名明确表达所有权、访问权限、回调能力及危险调用权限，文档明确返回来源、引用/视图/迭代器失效条件和并发前提。`mut` 不默认排他，必要的排他性由单独的 API 契约规定；不能因无法追踪区域而拒绝合法引用传递。既有受检借用可用于明确错误诊断或可选分析。迁移优先检查容器结构修改、视图、守卫、闭包与异步任务，并把未约束的泛型回调改为显式可调用约束：只读回调使用 `F: func(...) R`，修改环境的回调使用 `F: func#(...) R`，消费环境的回调使用 `F: move func(...) R`；参数传递模式单独表达；可写调用用 `f#(...)`，接收者和显式 `mut` 实参独立。先完成统一调用检查，再单独验收传播机制，最后迁移全库。可重复调用的 API 不得只声明消费能力；消费入口沿用 Move 资格并显式移动闭包（`(move f)(args)`）。完善 LSP 和验收。下方为旧路线的历史核对与迁移记录，不作为要求完整生命周期证明的依据。

最新迁移补充（尚未完成）：保留 method 系列、独立 init/deinit/copy/clone、#copy 及现有所有权契约。删除独立引用类型、引用表达式与引用专用 toRaw()；ref/ref# 仅为固定别名、捕获、模式及位置遍历。非拥有地址返回、字段、泛型及聚合使用指针，借用参数使用 in/mut；raw alias 取址，显式 *p 访问整体目标（成员选择允许单层自动解引用）。保留守卫、视图、失效、并发及 RAII 契约。

### 非拥有地址 API 合并目标（待迁移）

| 范围 | 目标 |
| --- | --- |
| Vec 等序列 | `method get(index: usize) ?*const T`、`method# get(index: usize) ?*T`（调用 get#）；合并等价 getPtr/getMut/getMutPtr，保留有不同边界行为的接口 |
| HashMap、BTreeMap | `method get(key: in K) ?*const V`、`method# get(key: in K) ?*V`（调用 get#）；合并等价 getMut/getPtr/getMutPtr，getOrInsert 等成功返回 *V（保留错误包装、键值复制/移动与失效契约） |
| Optional/Result | `asPtr<T>(value: in ?T) ?*const T`、`asMutPtr<T>(value: mut ?T) ?*T`，Result 同理；合并 asRef/asMutRef 与等价查询，getOrInsert 返回 *T，载荷清空/替换失效条件保留 |
| 迭代器、生成器 | next# 返回值；地址元素为指针或含指针的元组。for p in iterMut#() 后显式 *p；ref 遍历仅实际元素位置，首版数组/切片 |
| cell、I/O、线代、FFI、守卫 | 明确非拥有地址来源与失效条件，保留独立视图、锁和守卫 RAII；不得机械替换或移除真实排他业务前提 |

同名只读/可写查询先按调用标记消歧，例如 `vec.get(i)` / `vec.get#(i)`、`map.get(k)` / `map.get#(k)`；仅合并语义、边界及错误契约一致的 API，其他名称保留。自由函数仍不能仅凭参数模式重载（Optional/Result 的 asPtr/asMutPtr 分开）。库失效契约区分直接槽位替换、外层对象/载荷终止、容器重定位、Box 所有权转移。Value/move 自带隐含泛型约束，等价显式 Trait 可保留；消费拆解、延期捕获、自赋值及实参失效按新版规范迁移。

典型迁移：`ref# count = *freq.getOrInsert#(key, 0)!; count++;`。按签名逐调用点检查，禁止将 ref# r = p 误解为指针目标绑定。全库、示例、API 清单及工具待实现后迁移。

**位置下标（ADR-018）**：`Vec`、`FixedVec`、`VecDeque`、`FixedDeque` 和 `LinkedList` 通过 `core.MutableIndexable<usize, T>` 提供读写位置。索引须有效，缺失时用 `getPtr` / `getPtr#` 查询。写入、`ref#` 和 `mut` 要求可写接收者。自定义类可以使用元组索引，见 [二维示例](../../examples/language/indexing.vqr)。映射不通过下标隐式插入。

**已迁移：** HashMap、BTreeMap 的键查询使用 `get/get#`，返回普通只读/可写指针，无独占借用。编译器可拒绝已知的容器销毁、替换或局部地址外泄；键的增删、扩容和节点重排仍需调用方遵守地址失效契约。HashMap 的 `getOrInsert/getOrInsertWith` 成功返回 `*V`（返回类型为 `!*V`，错误传播不变）；旧 `getOrInsertPtr` 已合并。Vec 的索引查询也已合并成 `get/get#`；保留不同越界行为的 `at/atMut`。

线代的 `Vector.asSlice()`、`Matrix.asSlice()` 与 `Matrix.row()` 返回不拥有存储的只读切片，无需 `from`。位置仍有效时，切片可以观察原对象的写入；所有者销毁或整体替换之后不得继续读取，内部存储重分配仍由调用者按 API 契约避免。

`process.Output` 与 `testing.IsolatedResult` 的输出切片来自各自拥有的捕获缓冲，不再声明 `from`。没有捕获的测试结果使用无分配的空缓冲，`termination()` 仍返回 `null`。

JSON 数组和对象的元素查询直接使用 `get/getMut` 或 `valueAt/valueAtMut` 返回指针，删去等价的 `getRef/valueRefAt`。序列化仍按 `in` 读取原位置，不拷贝元素；容器结构变化仍可能使旧地址失效。TOML 表同样使用 `get/getMut` 和按序号的 `valueAt`，删除 `getRef/valueRefAt/valuePtrAt`。

### 通用交换迁移目标（待实现）

将 `core.swap<T: Movable>(a: *T, b: *T)` 迁移为 `core.swap<T: Movable>(a: mut T, b: mut T)`，调用点按实际位置区分交换地址值、目标值和拥有句柄，不机械去掉 raw 或隐式解引用。审计 core、mem、容器、排序等内部/公开使用及示例；调用处满足 Movable、精确类型、可写及初始化契约。通过编译器受控完整槽位交换原语实现，不调用 copy/clone/deinit，禁止普通借用移出、默认复制回退及新增复制版 API。处理同槽、动态别名、失效和非法重叠；独立分配按既有地址稳定性契约。待实现、验证并更新标准库 API 文档；详见 [设计](design.md#通用存储交换coreswap)。

本批已删除引用专用 `toRaw()` 内建转换，库调用改用 `raw`；独立引用类型和 `from` 仍在迁移，旧类型值可先绑定为固定位置别名，再用 `raw alias` 取得目标地址。用户自定义的同名方法按普通成员规则解析。

## 类聚合构造

标准库中的无 `init` 数据类可保留 `T{fields}`。已知唯一具体类类型时，可用上下文 `{fields}`。字段默认值应在声明处定义，跨包调用仍要满足构造处的字段可见性。存在 `init` 的类继续走 `T(args)` 或 `new T(args)!`。

遇到不可移动的可失败结果，已支持的迁移方式是在原生直接调用处立即写 `make()!`，直接初始化最终拥有槽。后备可在适用的 `catch` 中构造。通用容器、间接回调和外部 ABI 不应依赖这种返回槽约定。见[实现范围](implementation-plan.md#类聚合初始化adr-010)。


## 符合性核对（历史）

核对基线为 `feature/v0.2.0` 的 [`1e249ef`](https://github.com/UlinoyaPed/Vaqrin/commit/1e249ef1043085e30489ee512cca485d34bf6283)。**标准库尚未完全符合 v0.2.0 规划。** 本次依据[规范草案](specification-draft.md)及[实施记录](implementation-plan.md)核对所有权、借用、指针权限、生成代码及发布验收。开发分支仍报告 `0.1.5`。

159 个包级源码文件组成 64 个公开包和内部包 `math_ffi`，另有 4 个包内示例。公开包覆盖历史设计列出的 59 个包，并包含 `cbor`、`grpc`、`http2`、`protobuf`、`reactor`。历史设计和后续补记合计 3571 条目标 API，继续作为[历史归档](../stdlib/Vaqrin-stdlib-API-complete-draft.md)。当前 API 和平台边界见[标准包导览](../../stdlib/README.md)和[实现矩阵](../stdlib/Vaqrin-stdlib-package-matrix.md)。

| 规划要求 | 当前证据及余项 |
| --- | --- |
| 可见性、导入和旧拼写迁移 | 包级源码使用声明级 `pub`、逻辑包名及 `ref` / `ref mut`。163 个源码和示例文件中未匹配到 `public:` / `private:` 段落、`in &const`、`#return_borrow` 或 `for &`。安装版可解析全部包的导入。 |
| 复制、转移和回调 | 已解析的普通按值参数要求 Copyable。Vec、HashMap、BTreeMap 可按元素或键值能力选择复制或移动，任务和生成器有拥有型消费入口。`--audit-generic-copy` 在全包导入时通过。默认语义编译检查泛型签名、字段、别名和函数体内显式类型中可判定的约束。调用约束的保守审计需显式开启，复杂推导、条件布局和间接调用仍有覆盖边界。 |
| 引用来源与失效 | Vec、HashMap、BTreeMap 和线代容器的已迁移查询返回随所有者存活的引用。`Receiver.drain#()` 返回不持有邮箱所有权的迭代器。`Token.text()` 返回普通 `str`，其字节由 Token 持有。Bufio 字节令牌与缓冲读取器返回普通只读切片，保留已知所有者来源；缓冲重填或整理可能覆盖此前的视图。通用迭代器、可写切片、Cell/Mutex 守卫及文件和流借用仍有由调用者维护的生命周期或结构失效条件。 |
| 原始指针权限 | 普通取址、显式读写、单层点号和位置借用无需 `unsafe`。临时逃逸、已知失效及 defer 保存来源仍按相应契约检查。 |
| 生成代码、I/O 和平台 | 同步生成器的拥有型适配及 Serde、Protobuf、RPC 的代表路径已有验收。GNU/Linux 是宿主标准库参考平台，macOS 和 Windows 的支持随接口而异。跨平台范围见[平台说明](../platforms.md)。 |
| 发布记录 | 仍需从最终源码生成正式的 v0.2.0 API 记录，同步版本号与 `vaqc --version`，并针对最终提交完成 Debug/Release、原生 DAP、平台安装及冷/热性能验收。 |

### 基线验收

在 x86-64 GNU/Linux 上使用 LLVM 20.1.8 的 Release 构建。临时安装目录内的 163 个 `.vqr` 文件与工作树逐一比对路径和 SHA-256，一致。安装版的 6 项抽检通过，覆盖全包导入、可选泛型审计、非 Copyable 按值负例、原始地址借用负例、迭代来源负例、Channel 排空借用和新增标准包入口。普通裸指针访问用独立源码进行了编译探测，未执行相应程序。

构建目录的 11 套 CTest 均通过组级检查。Python 测试报告 401 项及 3 个跳过项，另有 2 项静态检查。当前环境缺少 `lldb-dap` 与 `ld.lld`，因此原生 DAP 调试用例及两个优化级别的 Thumb 链接子用例跳过。此次运行覆盖 GNU/Linux Release，Debug、原生 macOS/Windows、正式发版和性能对照沿用实施记录中的验收要求。

## 已实现的迁移

- `ParallelIterator.forEach` 和 `collectVec` 通过 `opt.asPtr` 取得源阶段的只读指针，确保源阶段存活至工作任务汇合。传给任务的地址由该只读指针派生，任务只在 `unsafe` 中读取各自索引。跨任务的借用区域仍由汇合契约保证。 并行映射、扫描、折叠与查询通过 `in` 接受受检只读切片。调度器对共享原子状态的裸指针操作显式置于 `unsafe` 中。

| 模块 | 已实现的变化 | 实现来源 |
| --- | --- | --- |
| `core.unwrapOr` | `unwrapOr` 复制可复制的可选值；`unwrapOrOwned` 消费不可复制的可选值，具名值需显式 `move`。两者仅在空值时调用原有的函数指针回退。 | [core.vqr](../../stdlib/core/core.vqr) |
| `core` 和 `result` 状态查询 | `core.isSome/isNone/isOk/isErr` 和 `result.isOk/isErr/errorOf` 通过 `in` 共享借用检查标签，可查询持有不可复制载荷的值。调用由 `core.isOk(raw value)` 改为 `core.isOk(value)`。 | [core.vqr](../../stdlib/core/core.vqr)、[result.vqr](../../stdlib/result/result.vqr) |
| `channel` 自由函数 | `send` 与 `trySend` 共享借用 Sender，`recv` 与 `tryRecv` 独占借用 Receiver。调用者直接传入端点，收发失败及队列语义沿用端点方法。 | [channel.vqr](../../stdlib/channel/channel.vqr) |
| `channel.Receiver.drain` | 返回不保留额外共享所有权的 `Drain<T>`，从原邮箱非阻塞地取出元素。多个迭代器可顺次消费同一队列，不复制消息。接收端移动、销毁或替换后，不得再用此前的迭代器读取；编译器在能证明来源和失效时给出诊断。 | [channel.vqr](../../stdlib/channel/channel.vqr) |
| `opt` | `asPtr<T>(value: in ?T) ?*const T`；`asMutPtr<T>(value: mut ?T) ?*T`。通过 `in` / `mut` 借用包装的存储。 | [opt.vqr](../../stdlib/opt/opt.vqr) |
| `opt` 查询与插入 | `isSome/isNone/contains` 通过只读路径借用输入。`insert/getOrInsert/getOrInsertWith` 通过 `mut ?T` 借用槽位，返回活动载荷的 `*T`。清空槽会使其载荷引用失效。仅空槽调用工厂。具名非 Copyable 值的转移替换可用 `Storage<T>.replace`，底层指针访问用 `asPtr/asMutPtr`。 | [opt.vqr](../../stdlib/opt/opt.vqr) |
| `opt` 映射 | 自由函数 `map`、`andThen` 复制输入和回调。`Transform<T>.map/andThen` 根据载荷 Copyable 能力选择回调载荷的 Value 或 Move 模式。`mapOwned/andThenOwned` 通过 `move func` 消费拥有型回调。空可选值跳过回调，并回收已取得的环境。 | [opt.vqr](../../stdlib/opt/opt.vqr) |
| `opt` 和 `result` 组合器 | `filter`、`inspect` 的回调契约声明 `item: in T`。按值接收回调的组合器可改动自己的副本，`inspectMut` 和 `inspectErrMut` 可改变调用者提供的 `mut F` 环境。`result.inspectErr` 和 `inspectErrMut` 保留原错误标识。 | [opt.vqr](../../stdlib/opt/opt.vqr)、[result.vqr](../../stdlib/result/result.vqr) |
| `cell` 初始化 | `OnceCell.getOrTryInitMut(factory)` 用 `mut func() !T` 借用具名工厂。初始化成功后跳过工厂，失败后可重试，递归初始化返回错误。`OnceLock` 对可复制工厂使用 `mut func`，对转移所有权的工厂使用 `move func`。只有锁的获胜者执行工厂。 | [once.vqr](../../stdlib/cell/once.vqr)、[lock.vqr](../../stdlib/cell/lock.vqr) |
| `algo` 筛选与分区 | 谓词和 `adjacentFind` 的比较回调通过 `in T` 读取元素。稳定分区的递归步骤通过 `mut F` 共享同一份谓词环境，每个元素只在本次谓词调用期间借用。 | [search.vqr](../../stdlib/algo/search.vqr)、[partition.vqr](../../stdlib/algo/partition.vqr) |
| 排序与堆 | `algo` 排序、归并和堆操作通过两个 `in T` 参数传递元素，通过 `mut F` 复用比较器环境。并行排序复制可发送的比较器，每个工作任务处理自己的区间。比较器须满足严格弱序。 | [order.vqr](../../stdlib/algo/order.vqr)、[sort.vqr](../../stdlib/parallel/sort.vqr) |
| `convert.checkedCast` 与 `math` 浮点转换辅助 | `checkedCast<T, U: Copyable>(value: U)` 只约束按值来源；内部 `toF32/toF64` 亦声明复制来源的约束。九个其他按值转换入口也只约束来源类型（包括浮点到整数取整及位转换）。目标类型参数、已有显式转换与失败处理、`fromF32/fromF64` 和常量构造器不变。 | [convert.vqr](../../stdlib/convert/convert.vqr)、[math.vqr](../../stdlib/math/math.vqr) |
| `math` 浮点舍入 | `floor`、`ceil`、`trunc`、`round`、`roundEven` 和 `fract` 的按值输入明确需要 `T: Copyable`。仍只支持走原有浮点转换路径的类型（`f32`、`f64` 及其别名）；此处不增加整数或自定义数值类型支持，不改变共享转换入口或常量构造器。 | [math.vqr](../../stdlib/math/math.vqr) |
| `bits` 字操作 | 按值接收泛型整数操作数的 19 个入口明确声明 `T: Copyable`；整数和位宽限制仍由原有内建操作检查。仅将 `T` 用作结果的 `maskLow<T>(count: usize) T` 不额外加界。位流接口未改变。 | [word.vqr](../../stdlib/bits/word.vqr) |
| `http2.HeaderBlock` 与 `Vec.fromSlice` | 请求、响应和尾部头字段通过 `in HeaderBlock` 读取，`encoded()` 返回可追踪所有者的普通只读切片，不声明 `from`。需要独立字节所有权时，`Vec.fromSlice` 可通过 `in` 读取该视图并复制元素。 | [header.vqr](../../stdlib/http2/header.vqr)、[connection.vqr](../../stdlib/http2/connection.vqr)、[vec.vqr](../../stdlib/coll/vec.vqr) |
| `grpc` 与 `http2` 发送 | `Connection.sendData` 通过 `in []const u8` 借用输入，原生队列在调用内复制数据。gRPC 从帧缓冲区借用字节，排队失败后先结束借用，再终止流。关停和唤醒使用 `opt.asMutPtr` 访问完成事件见证对象。 | [connection.vqr](../../stdlib/http2/connection.vqr)、[concurrent_stream.vqr](../../stdlib/grpc/concurrent_stream.vqr)、[server.vqr](../../stdlib/grpc/server.vqr) |
| `compress.Decompressor` 与 `crypto.SecretBytes` | `bufferedTail()` 返回普通只读切片，不声明 `from`；其存储属于解压器，只在单成员边界给出预读字节，后续读取可能覆盖内容。`SecretBytes.asSlice()` 返回可追踪所有者的普通只读切片；清除或转移密钥后不得继续使用旧切片。密钥比较通过 `in []const u8` 读取；HMAC 更新上下文前结束对密钥的借用。 | [streams.vqr](../../stdlib/compress/streams.vqr)、[crypto.vqr](../../stdlib/crypto/crypto.vqr) |
| `opt` 插入 API | `insert`、`getOrInsert` 和 `getOrInsertWith` 返回活动载荷的 `*T`，不转移所有权；覆盖、清空或移出原槽后，旧指针失效。存在值时不求值默认工厂。 移除了 `asRef`、`asMutRef`；需要别名时使用 `some(ref x)` / `some(ref# x)`，需要地址时使用 `asPtr` / `asMutPtr`。 | [opt.vqr](../../stdlib/opt/opt.vqr) |
| `process.Child` | `stdin#()`、`stdout#()`、`stderr#()` 返回可空的非拥有指针；未配置或已关闭时返回 `null`。指针指向 Child 内部字段，移动或销毁 Child 后不得再访问。可直接传给接受指针的 I/O 接口。 | [process.vqr](../../stdlib/process/process.vqr) |
| `process.Output` 和 `testing.IsolatedResult` | `stdout()`、`stderr()` 返回 `from self` 的字节视图。隔离结果通过 `some(ref output)` 查看可选的捕获输出，缺少捕获时返回同样受所有者约束的空视图。从报告 Vec 读取时用 `get(index).unwrap()` 保留借用来源。 | [process.vqr](../../stdlib/process/process.vqr)、[isolation.vqr](../../stdlib/testing/isolation.vqr) |
| `bufio` 与 `bytes.equal` | Token 的文本和字节视图都绑定到各自的所有者。BufferedReader 的 `peek#()` 在填充后返回普通视图。也可用 `preparePeek#()` 填充，再用 `peekBuffered()` 读取已缓冲的字节。请勿在 Token 移出、替换或销毁后读取旧视图；缓冲区重填也可能覆盖原字节。`bytes.equal` 可短暂借用这些视图。 | [bufio.vqr](../../stdlib/bufio/bufio.vqr)、[search.vqr](../../stdlib/bytes/search.vqr) |
| `num`、`linalg` | 大整数和有理数的迁移运算，以及已迁移的矩阵乘法、LU、QR 和求解，使用 `in` 借用只读操作数，不再让调用方为了这些操作创建裸指针。矩阵和向量的 `get/getMut` 返回随本体存活的 `?ref T` / `?ref mut T`；标量 `asSlice()` 及 Matrix 的 `row()` 已保留只读借用；`row()` 越界仍返回 `null`。可写切片尚未迁移。 | [num](../../stdlib/num)、[linalg](../../stdlib/linalg) |
| 容器 `append` | Vec、FixedVec、两种 deque 和 LinkedList 通过 `mut Self` 独占借用来源并转移元素。成功后来源清空，容量不足时保留两个容器，重叠的来源和目标在编译期拒绝。 | [coll](../../stdlib/coll)、[容器验收](../../compiler/tests/coll_acceptance.py) |
| `coll` | Vec 的追加、插入和替换，以及 HashMap、BTreeMap 的已迁移插入接口，按类型的 `Copyable` 能力选择复制或显式转移。单个实例不会仅靠参数模式区分多个同名入口。 | [coll](../../stdlib/coll)、[容器验收](../../compiler/tests/coll_acceptance.py) |
| 任务和原生线程的结果槽 | 工作线程写入和 join 后提取均在 `unsafe` 中显式解引用。原生线程的停止通知及完成标志同样使用明确的原子访问。并行调度与原生线程的定向用例通过严格裸指针模式。 | [task.vqr](../../stdlib/task/task.vqr)、[thread.vqr](../../stdlib/thread/thread.vqr) |
| `task` 提交工作 | `TaskGroup.spawn` 接收 Copyable 函数或闭包，`spawnOwned` 转移非 Copyable 且可跨任务交付的闭包；具名所有者写 `move(callback)`。这两个任务 API 不是额外参数模式。两者共用排队、取消、回收路径，不保留对调用者捕获的借用。自由函数 `task.spawn` 走复制入口，直接传入可写的组。 | [task.vqr](../../stdlib/task/task.vqr) |
| `cmp` | `partialCmp`、`compare`、`totalCmp` 和 `between` 的操作数使用 `in T`。只读借用支持变量、临时值和安全引用，调用方不再传 `raw x`。`min/max/minBy/maxBy/clamp` 按值复制操作数，`minBy/maxBy` 也按值复制比较器，均声明相应的 `Copyable` 约束。`eq`、`ne`、接口和回调形参的裸指针契约不变。 | [cmp.vqr](../../stdlib/cmp/cmp.vqr) |
| `mem` 原址初始化 | `write` 复制可复制的输入；`writeOwned` 消费不可复制的值，具名值须显式 `move`。两个入口均为 `unsafe`，只初始化对齐、有效且可独占访问的空槽，不会清理已有值。 | [layout.vqr](../../stdlib/mem/layout.vqr) |
| `mem` 和自定义容器分配器 | `AllocatorRef` 不再是 `*Allocator` 的别名，而是持有私有地址的非拥有句柄；调用者通过 `unsafe { mem.AllocatorRef.fromRaw(raw allocator) }` 明确承担地址稳定、调用序列化和分配器/后备存储的生命周期责任。已有容器及 Arena/Pool 的分配器入口接收该句柄。原始释放必须使用 `unsafe` 并提供同一分配器、原布局、未释放的分配。默认分配不变。 | [allocator.vqr](../../stdlib/mem/allocator.vqr) |
| `json` 解析 | Unicode 转义写入由解析器局部拥有的缓冲区，通过 `mut` 传递；保留最后一个重复键时，就地替换并释放旧值。编码器、借用 Reader 的入口及通用 JSON 字段指针接口不在此切片。 | [parser.vqr](../../stdlib/json/parser.vqr) |
| `json` 编码值 | `Encoder.encodeValue`、`write`、`stringify`、`stringifyPretty` 通过 `in Value` 读取输入，不再接收 `raw value`。递归访问使用绑定到数组或对象的 `getRef`、`valueRefAt`。旧索引指针接口仍供现有 Reader/Serde/迭代器使用；Writer 存储和排序回调未迁移。 | [encoder.vqr](../../stdlib/json/encoder.vqr) |
| `io` 进度计数 | `readExact/readAtLeast/writeAll` 的可恢复进度计数使用 `mut usize`，调用方传进度变量本身；错误前成功传输的字节数仍保留。Writer/Reader 的原始生命周期约定不变。 | [streams.vqr](../../stdlib/io/streams.vqr) |
| `json` 所有权转移 | `JsonArray.push/insert/replace`、`JsonObject.insert`、`pointerSet` 与 DOM 反序列化构造显式消费 `Value`。具名值需写 `move(value)`；构造所得临时值可直接交付。编码和查询仍借用输入。 | [json.vqr](../../stdlib/json/json.vqr)、[serde.vqr](../../stdlib/json/serde.vqr) |
| `io` / `bytes` 所有权提取 | `MemoryWriter.intoBytes(move(writer))` 和 `Buffer.intoVec(move(buffer))` 消费原拥有者并转交底层字节，不复制内容；具名原对象移动后须重新初始化才能使用。 | [memory.vqr](../../stdlib/io/memory.vqr)、[buffer.vqr](../../stdlib/bytes/buffer.vqr) |
| `log` / `errors` 所有权转移 | `Record.fromOwned` 消费属性向量；添加原因、入队和报告耗尽迭代器显式消费传入的报告或向量。方法 `first.join(move(second))` 借用并克隆前者，双参函数 `errors.join(move(first), move(second))` 仍消费两者。同步渲染顺序和异步/Writer 约定不变。 | [log.vqr](../../stdlib/log/log.vqr)、[errors.vqr](../../stdlib/errors/errors.vqr) |
| `toml` 表与序列化 | `Document.getRef/valueRefAt` 返回由表本体约束的 `?ref Value`；序列化通过 `in Document` 与受检查的数组/表元素及局部构建器访问。遗留游标明确使用 `valuePtrAt`，不改变其生命周期约定。该改动不为原有 `str`/切片输入附加任何来源证明。 | [toml.vqr](../../stdlib/toml/toml.vqr) |
| `toml` 扫描和字符串解码 | 语句扫描、引号跳过和字符串解码直接可变借用本地游标、缓冲区；数组、内联表和标量解析共享只读选项。嵌套表写入的现有原始游标和输入视图契约不变。 | [toml.vqr](../../stdlib/toml/toml.vqr) |

自定义分配器必须比句柄的所有副本、从中派生的容器和尚未释放的块活得更久。该契约是调用者的显式保证，不是编译器验证的引用生命周期。Box 的定制分配形式 `new(allocator) T(...)` 也要求显式 `unsafe`，若来源是原始指针，必须先显式解引用。编译器仍不追踪 Box 中的定制分配器地址，调用者必须保证分配器及后备存储一直有效，直到最后一个使用该分配器的 Box 或其拆分后的释放上下文完成释放。默认 `new T(...)` 不需 `unsafe`。

目前泛型调用不能直接从带捕获的匿名闭包字面量推导该闭包的匿名类型；先将闭包绑定到局部变量，再传给任务入口。

具体泛型实例由对应验收编译并运行。源级借用和裸指针使用约定见各包说明。

- `Complex<T>`、`Interval<T>`、线性代数范数和归一化入口，以及 MMIO 的写入和更新入口，明确声明按值操作需要的 `Copyable` 约束。区间乘除已验收 f32/f64 两种实例。
- `result.collect` 接收可复制的结果迭代器。用 `result.collectOwned<T>(move(source))` 消费产出 `!T` 的不可复制迭代器。遇到首个错误时析构已收集的元素和剩余迭代状态。[拥有型迭代入口](../../stdlib/iter/README.md)
- `OnceLock.getOrInitOwned` 和 `getOrTryInitOwned` 接收不可复制回调。用于异步日志工作任务的不可复制处理器通过 `log.AsyncHandler.newOwned` 交付。具名回调和处理器使用 `move(...)`。[单次初始化](../../stdlib/cell/lock.vqr) · [异步日志](../../stdlib/log/async.vqr)
- `context` 提供请求取消、父级状态传播和截止时间。派生带取消句柄的上下文可能分配失败，签名返回 `!(Context, CancelHandle)`。[context 使用说明](../../stdlib/context/README.md)

- TOML 的 `Document.set`、`insertUnique`、`setPath` 和 DOM 反序列化器消费 `Value`。具名输入必须用 `move(...)`，临时值直接交付；键仍按值接收可复制的 `string`。这不改变查询返回的裸指针契约。
- 正则编译器在构造时消费解析结果，连接 NFA 片段时消费两段的待回填列表；结果与捕获对象同样接收已明确转移的向量。捕获仍引用原输入，本次不改变其文本视图生命周期。

`units`、`parallel`、`debug`、`testing`、`compress`、`crypto`、`asyncstream`、`persistent` 和 `ffi` 已进入标准库。各包已实现接口和平台范围见[标准包导览](../../stdlib/README.md)与[实现矩阵](../stdlib/Vaqrin-stdlib-package-matrix.md)。

`asyncstream` 的 `forEach`、`map`、`filter` 和 `take` 通过 `next#()` 推进源流。直接构造 `StreamMap`、`StreamFilter` 或 `StreamTake` 时，`owned` 构造参数可以接收显式移动或新的拥有临时值；普通具名实参只有具备 Copyable 才复制。三个便捷函数 `map`、`filter`、`take` 仍按签名显式接收拥有源。

`iter` 的源和适配器构造器同样用 `owned` 描述要保存的值。构造 `ZipIter`、`ChainIter` 或带回调的适配器时，每个源和回调分别判定复制或移动，无需为它们的能力组合声明多套构造器。现有便捷函数（包括 `…Owned`）保留各自的入口约束。

## 2026-12-09 API direction (ADR-013)

The pointer-returning `get/get#` paragraphs above describe the migration baseline, not the final target. See [stdlib-api-v2.md](stdlib-api-v2.md) for the value-first contract, compatibility steps, constructor inference and the per-package audit. The current compatibility bridge introduces explicit pointer names before changing the existing `get` contract; do not claim that the breaking migration is complete.
