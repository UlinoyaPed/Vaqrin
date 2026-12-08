# v0.2.0 组合语义独立审计与测试矩阵

**状态：设计已定案，测试待实现/执行。** 基线 [`1038dc3`](https://github.com/UlinoyaPed/Vaqrin/commit/1038dc36f95e2910ab25688738efbe6e5e23fc71)。以下是验收要求，不是实测记录。以 [规范](specification-draft.md) 与 [EBNF](grammar.ebnf) 为准。片段须分别补足合法构造器、外围签名、导入，包装为独立最小程序；风险例不执行潜在 UB。

## 2026-12-08 语义复核补充（不改变原矩阵 ID）

| 场景 | 预期 |
| --- | --- |
| 内建 unwrap/len/byteLen/asBytes/panic/some/ok 接收额外类型实参 | 编译拒绝，正确无泛型实参的对照合法；自定义同名泛型方法合法 |
| Optional unwrap 正常值、嵌套包装、空值、带 copy/deinit 的载荷 | 一次求值、只解一层、普通复制/所有权、空值 InvalidUnwrap trap；无隐式缺失信号 |
| 只读/可写引用遍历数组字段、裸地址目标、固定别名 | 合法位置接受；只读写入与确知失效仍拒绝；不要求完整局部所有者 |
| raw/ref/mut/let 等保留字用于绑定或形参 | 语法拒绝，改名对照合法；保留合法 raw/ref/mut/let 操作 |
| ADR-011 core.Tuple/core.tuple 构造、标准包别名与类型身份 | 一元、多元、泛型别名、move 成员与元数检查；不将标量与一元元组折叠 |
| Vec 现有下标及 stdlib receiver marker | Vec 下标读写真实位置、mut swap、只读拒绝；io/fmt 的 flush、bufio.readString 可正常通过公开 API；显式和推导 println 等价 |
| 新 formatter | 既有 golden、幂等与语义校验；额外以真实项目和 CI 结果核查 |

详见 [复核报告](semantic-usability-review.md) 与 `compiler/tests/tdd/review_cases.py`、`semantic_audit.py`。未执行的条目保持待验收，提案测试单列。

## ADR-011：非空元组专项（待验收）

| 场景 | 预期 |
| --- | --- |
| `(T,)`、`(x,)`、`(p,)`；`(x)` 分组 | 单元素结构类型，.0 合法，模式匹配一项；分组仍为标量 |
| `core.Tuple<T>(x)`、`core.tuple(x)`、多元素构造、导入别名 | 与字面量同一规范化类型，按模块身份解析，不按变量或文件拼写特判 |
| `()`、标量/单元素元组隐式转换、错误元组模式元数、.1 | 拒绝，独立合法对照 |
| 非 Copyable 成员、显式 move、借用、Result/Optional、泛型、析构 | 与多元素元组相同的权限、布局和 RAII；不得隐式复制、部分移动、泄漏或重复清理 |
| LSP 类型显示、formatter 往返、缓存冷/热 | 必须保留 singleton 逗号及同一 AST |

高级 I/O 的专项验收矩阵见 [提案](typed-io-proposal.md)，未获批准的语法不得伪装成既有行为。

## 类聚合初始化专项（ADR-010，不改变原 74 个矩阵 ID）

| 场景 | 预期 |
| --- | --- |
| 无 init 的 class，含方法、接口、copy/clone/deinit | 保持聚合资格，不引入 struct |
| T{...}、限定名/泛型/别名；有目标的 { ... } | 同名义类型；绑定、赋值、返回、参数、嵌套字段 |
| 默认字段、尾逗号、空列表 | 全字段可默认初始化且可访问或无字段时合法；无类目标空块保持 |
| 无明确目标、模糊重载、未定泛型、包装或指针目标 | 拒绝非空无类型列表，不猜测名义类型 |
| init、未知/重复/缺少/不可访问字段 | 拒绝，合法对照必须通过 |
| 逆序书写、默认表达式、副作用 | 按声明顺序各求值一次 |
| 不可移动对象、拥有字段、提前传播 | 最终位置构造，逆序清理成功字段，未完成外层不析构 |
| 赋值右侧失败、mut 临时、控制头与空块 | 原对象保留；不放宽位置权限；维持控制结构解析 |

## 最新基础语法专项（补充，不改变原 74 个矩阵 ID）

| 场景 | 预期 |
| --- | --- |
| Copyable + Movable 标量、指针、聚合、闭包、自定义复制对象显式 move | 完整位置合法；无 copy/clone；源未初始化；同位置自移动仍为空操作 |
| Copyable 但不可 Movable，或从借用/普通字段移出 | 拒绝；unsafe 不豁免 |
| 任意有限层直接 ?/! 参数、返回、字段、枚举、Lambda、别名 | 合法，与透明别名的包装身份及逐层传播等价 |
| `(move box).intoInner()` / `box.intoInner()` | 前者交付完整载荷且只清理一次；后者具名 Box 隐式消费拒绝 |
| `for let some(x) = next()` | 每次求值一次，匹配失败退出；continue 先清理再重新匹配；绑定不逃出迭代 |
| `switch x { 0 => ..., value => ... }` | 裸名穷尽且绑定；`_` 穷尽但不绑定；已覆盖臂仍按普通不可达规则处理 |
| `comptime const` / `comptime var` | 前者允许；后者全局和局部均拒绝 |

## 最新成员选择与循环专项（补充，不改变原 74 个矩阵 ID）

| 场景 | 预期 |
| --- | --- |
| `p.field`、`p.get()`、`p.edit#()` 对照 `(*p)` | 同位置、同权限、同输出；每个 base 一次求值 |
| `pp.field`、`(*pp).field`（pp: **T） | 前者拒绝，后者合法；多个点号各处理一层 |
| Box 自身与载荷同名方法 | 自身优先；自身参数/权限不匹配直接拒绝；`(*box).name` 显式消歧 |
| const 指针槽、*const T、const Box | 独立可写目标允许；只读指针目标与只读 Box 载荷拒绝写入 |
| raw/ref#/mut 指针或 Box 的字段、整体参数与 move | 字段位置合法时接受；整体值不自动转换，非法部分移动拒绝 |
| 条件 `for`、分组条件、三段式、迭代、无限循环 | 合法；旧 while 循环与三段式外层括号拒绝；非 bool 条件拒绝 |
| continue、标签、defer、空头三段式 | 步进/再判条件与清理保持顺序，不引入循环返回值 |

## 位置、泛型、传参与实参求值

| ID | 场景 | 预期 |
| --- | --- | --- |
| S01 | `var x = Resource(1); ref# r = x; var p = raw x; x = Resource(2);` 后读取 r、*p | 都访问新对象 2；旧值析构一次 |
| S02 | move x 后读旧 r / p | 确定未初始化访问拒绝 |
| S03 | move x 后 `x = Resource(3);` 再读 r / p | 原槽恢复，读 3，不跟随移动目标 |
| S04 | `drop x; var x = Resource(4);` 后访问旧 r / p | 拒绝旧存储身份复活 |
| S05 | `ref# slot = p; ref# item = *p;` 重定向 slot | p 改变，item 不变 |
| S06 | `var q = raw *box; var other = move box;` 后使用 q | 堆载荷仍有效，合法 |
| S07 | 借 Optional 活动载荷，置 null 后置 some | 旧载荷地址失效，不复活 |
| S08 | 借字段槽后直接替换该字段；另测替换外层对象 | 直接槽保持；外层替换结束旧内嵌子位置，除非稳定契约 |
| S09 | move x 后用旧 ref# 或 *p 赋值重建 | 拒绝，仅原拥有绑定可重建 |
| G01 | `func identity<T>(x: T) T { x }` | 隐含 Copyable，i32 实例通过 |
| G02 | `func forward<T>(x: move T) T { move x }` | 隐含 Move 资格，^Resource 实例通过 |
| G03 | G02 实例化 i32；声明 `T: Copyable` 且 `x: move T` | 均合法，Move 只要求 Movable；明确不可移动类型及移动后使用拒绝 |
| G04 | 无 Copyable 约束的普通 `copySwapExample<T>(a: mut T, b: mut T)` 复制目标（不是 core.swap） | 声明拒绝；加 Copyable 后成功 |
| G05 | `F: func() void`、`f: move F` 后重复 `f()` | Movable 的只读闭包可重复调用，Copyable 实例同样合法 |
| G06 | Value/Move 依赖透明别名、聚合及嵌套签名 | 完整形参约束检查，按结构规则才推出内部能力 |
| C01 | `observe(in p, mut p, raw y)`：a: in *const i32，b: mut *i32，先修改 b 再读 *a | p 初指 x=10，y=20，返回 10，转换临时 |
| C02 | C01 中 a 为 in *i32 | 返回 20，精确借同槽 |
| C03 | mut *const T 形参收到 mut p（p: *T） | 拒绝异型可写槽 |
| C04 | 六种指针参数、const 指针槽、ref p、*const *T 逐层访问 | 槽权限与目标权限独立，无递归权限收窄 |
| C05 | `modify(mut n, mut n)`：先 a=10 再 b+=a | n=20，O0/O2 一致，无 noalias |
| C06 | `process(mut x, move x)` | 前序槽未初始化，拒绝 |
| C07 | `process(mut *box, move box)`，分别借载荷与接收 Box | 堆地址未失效，合法 |
| C08 | 先借元素地址，后续实参可能 reserve/rehash | 未知失效风险诊断；确定失效拒绝 |
| C09 | 先借 mut *p，后借 mut p 并重定向 | 前者地址固定，后者改槽 |

## 受控消费、赋值与清理

| ID | 场景 | 预期 |
| --- | --- | --- |
| M01 | 无自定义 deinit 的 Holder：`move method take() ^Resource { move self.value }` | 消费整个接收者，交付字段，剩余活跃成员逆序清理 |
| M02 | M01 加自定义 deinit | 字段移出拒绝 |
| M03 | 移出字段后 raw self、调用普通方法、读/写/再次移动已移出字段 | 分别拒绝 |
| M04 | 不同分支移出不同字段，正常返回/传播 | 每条路径剩余字段恰好清理一次 |
| M05 | 普通 move obj.field、move *p、move *box、消费内嵌套投影移动 | 拒绝一般部分移动 |
| M06 | 消费 Lambda 移出拥有捕获，或先移动完整包装再解包 | 合法交付，剩余成员仅清理一次；原非拥有包装部分移动拒绝 |
| A01 | Copyable 资源 `x=x`、`r=s` 同槽、`*p=*q` 动态同槽 | 合法时不调用 copy/deinit，动态投影求值一次 |
| A02 | `ref# r = x; r = move x;`，合法 Movable | 空操作，x Alive；move r 拒绝 |
| A03 | 不可复制对象复制自赋值、只读槽自赋值、已移出对象自赋值 | 拒绝，不能绕过契约 |
| A04 | `x = transform(move x)` | 正常返回重建 x；传播失败保持未初始化；副作用不回滚 |
| A05 | 不同但重叠的位置、copy 钩子观察旧值 | 先取得新值再析构旧值，不能误判自赋值 |
| A06 | `result! = 10`、`result!=10`、`result!! = 10` | lexer 区分赋值与比较；formatter 不合并成 != token |
| D01 | `defer print(in r); defer { print(in r); } drop r; n=20;`，r 指 n | 均读 20，原别名结束不影响捕获 |
| D02 | `defer print(n); defer { print(n); } n=20;`，print Value，初值 10 | 逆序输出 20、10 |
| D03 | `defer print(in array[i]); defer { print(in array[i]); } i=1;`，初始 i=0 | 逆序访问 array[1]、array[0] |
| D04 | `defer inspect(in Resource());` 或转换 in 临时 | 拒绝短命借用 |
| D05 | `defer consume(move x);` | 登记时移出，退出时交付，清理一次 |
| D06 | 延迟块捕获实际目标后 drop target | 确定失效拒绝；drop 原非拥有别名不误判 |
| D07 | 分支 drop、同名重声明、生成器 drop 后 yield/close | 全路径 Ended 才可重声明；旧身份不复活、析构一次 |

## 传播、Lambda、重载

| ID | 场景 | 预期 |
| --- | --- | --- |
| E01 | `some(10)? orelse 0`、`false && optionalBool? orelse true`、`true || optionalBool? orelse false` | 词法路由合法，后备不执行，可警告不可达 |
| E02 | `optionalBool? && false orelse true` | null 返回 true，some 返回 false |
| E03 | `optional orelse 0`、`read() catch 0`、`optional? catch 0` | 无同类词法路由点，拒绝 |
| E04 | `(a? orelse b?) orelse c` | a 有值返 a；否则 b 有值返 b；都空才返 c |
| E05 | `(a? orelse 1) orelse 2` | 内层接收全部 Missing，外层拒绝 |
| E06 | `a!? orelse 0 catch -1`、`a? orelse b! catch c` | 最近同类路由跨异类处理器，正常包装不额外解包 |
| E07 | 外层 handler 左侧独立 Lambda/生成器/defer 内存在后缀 | 外层不能接收内部信号 |
| E08 | `var result = (move resource, optional?) orelse { return; };` | 缺失清理已取得的元组成员，原资源不重复析构；成功时元组拥有成员 |
| E09 | `*p?`、`(*p)?`、`raw p?`、`(move x)?`、`move x?`、`x???`、`obj.update#<T>()!` | 后缀顺序、前缀优先级与位置类别一致，禁止普通载荷部分移动，formatter 往返一致 |
| L01 | `[ref# n] () i32 => n`、`[ref# n] () void => { n++; }` | 分别 func、func# |
| L02 | `[ref# n] () => raw n`、`[ref n] () => raw n` | 分别 func#() *i32、func() *const i32 |
| L03 | `[ref# n] () *const i32 => raw n` | func#，返回收窄不改变权限 |
| L04 | `[p] () => raw p`、`[p] () => raw *p`、`[p] () void => { *p += 1; }` | 分别 func#() **i32、func() *i32、func() void；第一种地址依赖环境 |
| L05 | 捕获 ref r 后 drop 原别名 r | 实际目标活跃时合法，目标结束后确定访问拒绝 |
| R01 | 同类 `method get() *const i32` 与 `method# get() *i32` | get()/get#() 选对应候选 |
| R02 | 只有只读 get 却 get#()；只有可写 get 却 get()；const obj 调 get#() | 均拒绝 |
| R03 | 普通函数仅参数模式不同；同签名方法仅消费权限不同 | 声明拒绝 |
| R04 | 接口同时声明 get/get#；多个 embed 提升同名方法 | 分接收者契约匹配与派发；同权限等优候选须消歧 |
| R05 | 泛型 F: func#() R 实例化只读闭包 | 在可写 F 路径 f#() 合法，直接调用规则不变 |

## 通用存储交换

| ID | 场景 | 预期 |
| --- | --- | --- |
| SW01 | i32、裸指针、Copyable Movable 聚合 | 成功交换；普通 `move p` 也合法，源指针槽未初始化 |
| SW02 | 非 Copyable Movable 资源及有自定义 deinit 的对象 | 所有权互换；交换期间零析构，最终各资源恰好一次 |
| SW03 | 自定义 copy/clone 计数类型、内联大数组 | 无 copy/clone/deinit 调用；内容交换 |
| SW04 | Copyable 但不可 Movable、不可复制且不可移动，含自交换 | 编译拒绝，无复制回退 |
| SW05 | 同槽直接/别名/动态下标/裸指针 | 空操作，子位置保持有效，投影各求值一次 |
| SW06 | 独立字段、数组元素、固定别名、指针目标 | 交换真实目标，两直接槽地址保持；旧子位置按规则失效 |
| SW07 | swap 指针槽与 swap 指针目标分别测试 | 前者地址互换，后者目标值互换 |
| SW08 | Box 句柄交换、Box 载荷交换、独立容器存储 | 句柄交换保持堆载荷地址；载荷交换结束旧内嵌子位置；容器按自身契约 |
| SW09 | 只读、临时、异型、未初始化或前序实参确定失效 | 分别编译拒绝 |
| SW10 | 不同但重叠的位置；动态未知重叠/失效 | 确定非法拒绝；未知可警告/检查，不执行潜在 UB |
| SW11 | 直接调用内部交换原语、普通 mut 参数或解引用移出 | 普通用户源码拒绝；不放宽 Move 规则 |
| SW12 | O0/O2、Debug/Release；大内联对象与固定大小句柄性能/IR | 语义一致，无用户钩子或额外资源构造；无错误 noalias/别名优化；检查搬运和临时存储开销 |

## 实测要求

每个 ID 分离正反最小源码；`vaqc check` 验证静态语义，合法且定义良好的程序再运行。用自定义 copy/deinit 计数、地址相等性、固定输出验证清理及别名语义。Debug/Release、O0/O2 对照，必要时 sanitizer、LLVM IR、ABI、formatter AST 往返及 LSP 检查。负例仅保留一个主要错误，不把前序语法错误当预期通过；风险诊断与确定拒绝分开。记录最终提交、工具链、命令、退出码、输出和诊断；执行前所有 ID 均为 Pending。