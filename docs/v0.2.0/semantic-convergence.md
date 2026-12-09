# v0.2.0 — 统一语义、Typed HIR 与语法能力收敛

状态：2026-12-09 用户批准将语义审计及修复方案写入 feature/v0.2.0 并推送。基线 `94aee166e2ace1bc2302556da7df7670def9eac8`。ADR-014—020 为目标合同；本文不是发布公告或已实现声明。规范及 EBNF 同步确定的语法；明确标为后续设计的接口细节不作为发布语法。保持 v0.1.5 已发布规范及 main 不变。

## 1. P0：规范一致性与证据

| 项目 | 当前证据与实施要求 |
| --- | --- |
| 保留字 | source.cpp 关键字表与 parser.cpp atWord/name 分离；实行 ADR-014 唯一词法表、上下文判定，迁移所有声明/字段/形参/局部、语法高亮、formatter、LSP 和测试。 |
| 内建调用 | 94aee16 已补部分额外类型实参检查；保留正反例，统一所有参数模式、接收者、泛型、defer 和类型验证，覆盖同名用户函数及显式/推导调用。 |
| 实际位置 | 94aee16 已放宽部分数组投影迭代；剩余切片、借用元素与已知失效需逐项检查，不能恢复强制来源证明。 |
| unwrap/trap | 94aee16 已添加 Hosted InvalidUnwrap 诊断；动态 O0/O2 未证实。统一陷阱类别，保留 Debug 位置与无宿主支持。 |
| 库调用 | fmt 中 flush、io/host 中 flushStdout、bufio 中 readString 的 method# 调用点须迁移；查全库、生成代码、示例和测试。 |
| 空泛型表 | parser.cpp genericParameters/genericArguments 允许零项；声明、类型、调用的显式空尖括号全部拒绝，不误当无显式参数。 |
| 显式分组 | parser.cpp primary/expression 抹掉分组边界，导致 (a == b) == c 被拒绝、有序链错误合并。保存分组边界或等价 AST 信息；不改变链式比较一次求值与短路。 |
| select | parser.cpp selection 丢弃调用 #，select.cpp 另行验证；保留解析调用描述符并共享权限/模式检查，发送仅提交时消费。未证明一般表达式安全延迟前，不假称已支持。 |
| 资源预算 | parser.cpp 固定 Nest 256 与任意有限包装目标需区分。实现可报告资源预算耗尽；优先改迭代解析或可配置预算，不声称语言层数固定，不删除栈保护。 |
| println | 声明 Copyable 但 intrinsic 类型域更窄，且显式/推导走不同路径。采用 Display/格式化能力及统一检查，保持错误、flush 和 hosted 契约。 |

所有项目均需同一提交的正例、定位负例、O0/O2、Debug/Release 与实际使用路径验证；94aee16 为源码改动证据，不代表以上三项通过动态测试。

## 2. ADR-014：词法、分组及统一调用

raw/ref/mut/let/in/move/owned/drop/for/orelse/catch 等为保留关键字；method/init/deinit/copy/clone 是上下文关键字。在类成员头的无 func/method 前缀位置，init/deinit/copy/clone 仍为特殊成员；method 作为实例声明头。其他普通标识符位置可用这些名称（例如 package io 的 func copy、局部变量 method）。实例 method init/deinit/copy/clone 不替代特殊成员，类内裸 func 仍非法；static func 及包级 func 可用普通名称，但与特殊成员的实际查找签名冲突须诊断，绝不让普通名字触发析构或复制钩子。#copy 属性保留。不要把上下文关键字全局误标为保留字。

非结合的相等/范围运算仅禁止同级无分组链。分组可建立新的操作数边界，(a < b) < c 是普通两次比较并接受通常类型检查，不得合并成链；a < b < c 仍为一次求值、短路的有序链。显式空泛型列表永远非法；参数包长度为零由推导或具备非空固定实参的列表表达。select 保留具体调用模式，接收 recv#()、只读 send(...)；若未来定义其他接收者能力，按真实签名匹配，不能仅凭拼写豁免。普通实参按顺序验证，移动只在发送臂提交时生效。

## 3. ADR-015：增量 Typed HIR（编译器内部）

目标流水线：Source/Lexer -> Parser/AST -> Resolution/Type Inference -> Semantic Analysis -> Typed HIR -> LLVM Lowering。先修 P0 并抽取共同语义服务，再逐模块迁移；不一次性重写 body.cpp/expressions.cpp，不要求先实现完整 MIR，也不把 HIR 当源码语法或公开 ABI。

- Place 描述存储身份（局部/参数/全局/临时/解引用产生的位置）、类型、投影、权限、地址来源和是否拥有完整对象；与 SSA/rvalue 区分。动态投影用符号值或未知来源，不伪造精确证明；选择目标地址及投影副作用只求值一次。统一 raw/ref/in/mut/赋值/下标/迭代/成员/包装投影。
- ResolvedCall 记录已决议符号（含 intrinsic identity）、实例化类型参数及常量、接收者、每个实参的转换、传递模式、求值顺序、结果类型、unsafe/信号/清理契约。重载筛选及合法性不在 LLVM 特殊分支重新猜测；select 持有带延迟提交语义的已检查描述符。
- Typed HIR 使用 TypeId/SymbolId/StorageId 等稳定编译内部标识及源码 span，显式 Copy/Move/Borrow/BorrowMut/Load/Store/Replace/Relocate/Drop/Convert/Call/Propagate/Trap/Cleanup。内部 relocation 不能扩大源码 move 资格；所有权检查保留 Alive/Uninitialized/Ended、确定失效、路径合并、完整表达式临时、构造中途清理及 defer 顺序。unknown provenance 只做风险诊断；不得生成基于 mut 的 noalias。
- 先抽取类型/能力、位置/调用、ownership/dataflow/诊断服务；引入 HIR 的类型/验证器及 dump（调试用，不承诺序列化 ABI）；逐类 lowering 迁移，优先简单调用、位置/算术、构造/泛型，再传播/分支/循环/清理、Lambda/接口/select/generator。CFG 数据流可作为 HIR 附属分析；若必要再建立 MIR。缓存与 LSP 使用同一解析/类型结果，版本化缓存、保留源码映射。
- 每步用新旧路径对照合法行为、IR 契约、诊断身份/span、ABI、缓存冷/热和性能；迁移完成后删除对应旧校验，不留下双重权威。单纯移动文件不算架构完成。

## 4. ADR-016：owned 参数

新增 `x: owned T`，为第五种参数模式而非数据类型或独立实参前缀。形参保证 Movable(T)，不保证 Copyable(T)，函数体取得正常独立拥有槽。无标记的具名/借用位置实参按 Value 复制，要求 Copyable；显式 `move x` 按现有完整可写拥有者 Move 契约转移；新鲜拥有临时可直接交付，即使非 Copyable。const/借用/一般部分位置不能被 move；不能偷偷消耗具名对象。类型匹配/合法转换沿用对应 copy/move 路径，不能转换绕过所有权。无 `owned x` 调用语法；`in`/`mut` 标记不匹配 owned。

例：
```vaqrin
func forward<T>(value: owned T) T { move value }
var a = forward(x);
var b = forward(move x);
var c = forward(Resource());
```
此例为目标片段。显式 move 的源必须在随后读取前重建；复制调用不改变源状态。内部拥有值按 RAII 在调用失败、提前传播或退出时清理一次。多个参数从左到右，后续实参失效检查仍有效；defer 注册时按实际选定 copy/move 路径交付值。签名、泛型、接口与固定原生函数类型保留 owned 模式身份，禁止仅凭模式重载或把 owned 当 value/move 签名互转。无运行时复制/移动选择位；C extern/export 不接受 owned（先不引入 C ABI 变化）。不改变既有四种模式与 swap 契约。

## 5. ADR-017：参数包、构造推导与 Tuple

- 同构尾参数包 `values: in T...` / `values: owned T...`，静态长度，类型由 T 确定；异构类型尾包 `<Ts...: Display>` 与值尾包 `values: in Ts...`，逐项静态能力、权限及调用检查。声明尾部至多一个类型包、一个值包；零项允许，空尖括号不允许，Tuple/read 的非空目标不接受零项。value pack 可以有 Value/in/mut/move/owned 模式，不得把整个包当普通数据类型、堆数组、动态变参或普通元组；单独的类型/值包身份只在实例化中展开。
- 泛型实参末尾 `Ts...` 展开类型包；实参末尾 `args...` 或 `in args...` / `mut args...` / `move args...` 按元素转发（不能从 borrowed 元素移出），所有权/求值沿正常规则；owned pack 允许逐项不同 copy/move 选择。首版不接受任意表达式展开、普通元组展开、多包拆分或包存储。`comptime for value in values { ... }` 按索引顺序编译期逐项展开，异构类型各自独立；同构包支持普通 for，禁止用迭代绑定默许复制/移动非 Copyable 元素。包作为未展开符号不得用于任意表达式；原生静态特化首行，动态接口、函数值 ABI、捕获逃逸及异构运行时循环的表示需专门设计后开放。
- 泛型类构造与普通泛型调用共享约束求解：从实参、显式类型、独立确定的上下文求解，唯一具体实例后验证 init；不靠字段形状或重载返回类型猜测，不混合整数隐式提升，不接受未确定的空 Vec。`coll.Vec(1,2,3)!`、`coll.Vec<i32>(1,2,3)!`、`coll.Vec<i32>()` 为目标。单元素非空构造表示一个元素，capacity 另用 withCapacity；失败清理已获取值。new T(args) 仍按原堆构造契约。
- core.Tuple<Ts...>、core.Tuple<Ts...>(...)、core.Tuple(...) 按标准模块身份解析，与非空结构元组同一类型；不可复制具名值须显式 move。保留 (T,) 和 (x,)；无空元组或隐式标量转换。显式构造不包装第二层类。

## 6. ADR-018：通用位置下标

规范目标：类可以声明 canonical core.Indexable<I,T> 只读位置能力，具有 `method atPtr(index: I) *const T`；可写能力另由 core.MutableIndexable<I,T> 提供 `method# atPtr(index: I) *T`，且必须满足同一只读契约。二者通过现有接口/能力解析按真实 std/core 符号身份识别；不引入继承、引用返回或任意 operator[] 重载。能力未声明/验证时不根据偶然同名方法自动授予。I 的值传递遵从 Copyable 契约。方法返回已初始化、正确对齐、有效的元素地址；实现者保证真实存储位置、越界 trap、失效条件和只读/可写一致，确定违反时诊断，未知来源不强制证明。

`v[i]` 读取选择只读位置；写、复合赋值、ref#、mut 选择可写契约，必须是可写接收者与稳定元素位置；raw 请求当前路径允许的最大访问权限，不能通过类型收窄改变请求。只读别名/in 选择只读；普通读取仍按 Copyable/值类别检查。读写 receiver/index 各求值一次，地址在 RHS 前确定；检查可确定的失效、边界和 RAII。不得移动一般部分位置。数组/切片保留现有下标；Vec 迁移该公共协议后删除专用 lowering。类协议可用 `matrix[row, col]` 将多项下标组成结构元组 I（非多次嵌套下标）；单项 `(row,col)` 显式元组等价，原数组/切片仅支持原下标形式。不自动解引用 pointer/Box，不新增隐式 map 插入；map 的位置/缺键策略暂不开放。

## 7. ADR-019：绑定、强制提取与数值能力

- 局部 var/const 接受不可失败的结构元组模式 `var (a,b)=pair`、`const ((x,y),z)=value`、`var (x,)=singleton`，仅名字、忽略和递归非空元组；右侧求值一次，从左至右构造，普通 Copy/Move 与清理规则，失败传播只清理已初始化值，新名称全部独立且同域不得覆盖活跃名字。不可复制拥有资源从具名整体消费时走已有完整包装/元组消费拆解，不扩大部分 move。refutable 模式、ref/ref# 模式仍放在 if let 等既有上下文。`var a,b:T;` 声明多个独立未初始化槽；每个独立初始化，重复名字拒绝；暂不支持 `var a,b:T=...` 多初值，`const` 仍必须初始化。既有 `a,b:=` 保留；多位置赋值 `(a,b)=(b,a)` 暂缓，使用 core.swap。
- Optional/Result 的 `unwrap()` 及 `expect(message: str)` 强制提取一层，返回 T，失败 trap，不产生 Missing/Error 或隐式捕获；Result 失败诊断保留原 ErrorId，expect 加入用户消息。具名非 Copyable 不能隐式转移；`(move wrapper).unwrap()` 取得完整拥有包装后交付载荷，禁止重复析构；借用访问仍用显式传播/地址 API。Hosted 诊断至少有稳定 `VAQRIN_TRAP:<Reason>`，InvalidUnwrap、IndexOutOfBounds、IntegerOverflow、DivisionByZero、InvalidShift、Unreachable 分类；Debug 附加位置，freestanding 不强制文本。具体平台协议及 panic 分类需单独核定。
- Numeric/Integer/SignedInteger/UnsignedInteger/Float 以及 Equatable/Comparable/Hashable/Display/Debug 为能力方向；完整操作、适用位宽、溢出/转换规则及各能力交叉关系在实现前逐项定约，不仅按类型名或 Copyable 判断。首阶段仅标准内建数值族；不隐式整数混算、不引入整数 bool 真值。泛型声明期仅允许已保证的操作，实例化重新验证。Display/Debug 只读借用、Writer 可失败，不能要求所有 Copyable 可显示。详见 API 与 typed-io 方案。

## 8. ADR-020：类型安全文本 I/O 与后续便利性

批准静态参数包格式化、共享缓冲游标的多值读取/格式化扫描、拥有型 f-string：
```vaqrin
import (io, fmt)
func main() !void {
    a, b := io.read<i32, i32>()!;
    fmt.println("{} + {} = {}", a, b, a + b)!;
    var s = f"{a} + {b} = {a + b}"!;
    fmt.println(s)!;
    fmt.println(f"{a} + {b}"!)!;
    year, month, day := fmt.scan<i32, i32, i32>("{}-{}-{}")!;
}
```
f-string 自身为 !string，普通输出不增加接受 !string 并自动提取的重载。插值表达式保留显式 !/? 词法路由、左到右一次求值及失败清理；不可直接流式优化改变失败前的副作用。静态模板在编译期检查数量/类型/规格；普通无额外参数字符串原样输出，动态模板单独 API；具体格式 spec、CTFE 字符串资源、用户 Parse、游标/同步/错误元数据等按 typed-io-proposal.md 的设计和原型进一步确认。mut 多输入只接受已初始化目标，先读所有再提交；不可回滚已经消费的输入。

其他便利性纳入路线图，但尚不开放语法：命名参数（候选 name: expr）和默认参数先支持静态直接调用，待明确重载、参数组、求值顺序、API 名称稳定性、函数类型和 ABI；迭代器 map/filter/collect、扩展方法与消费迭代需要独立静态协议；out 参数待明确正常/失败路径、部分初始化、FFI 与析构；元组多位置赋值、map 下标和普通元组展开延后。继续保留 #、现有 ?. = ? 后接点号、orelse/catch、gofmt 风格，不添加隐式错误处理或一般引用类型。

## 9. 实施顺序及验收

| 阶段 | 交付与门槛 |
| --- | --- |
| A / P0 | 现有规范漏洞及 stdlib #；明确最新基线、保留旧回归，诊断身份/span 与正反例，动态验收不通过不得标完成。 |
| B / P0 | 公共能力/Place/ResolvedCall，Typed HIR 逐步迁移；保护 RAII、ABI、select、泛型声明期、LSP/formatter、缓存及性能。 |
| C / P1 | owned、参数包、构造推导、Tuple、数值能力；验证 copy/move 钩子计数、源失效、临时、const/借用/不可移动负例、0/1/N 包、嵌套类型、转发、实例化与失败清理。 |
| D / P1 | 标准库容器、数值、文本、静态 I/O、输入游标和生成器迁移；公共下标协议、不可失败绑定、强制提取；验证失效、权限、单次求值、UTF-8、EOF、格式检查和错误类别。 |
| E / P2 | f-string、迭代器组合和进一步便利性；后续未定语法先定案再实现，不以提案测试代替规范验收。 |
| F / release | 同一提交运行 manifest/self-test、独立语义审计、normative TDD、legacy CTest、安装、生成代码、示例、LSP/formatter、LLVM 20/22、Debug/Release/O0/O2 及缓存性能；公布失败和限制，未通过不得升级版本。 |

新增目标回归见 compiler/tests/tdd/convergence_cases.py；已有明确目标用例从 proposal 提升至 normative 时保留原 oracle（f-string 按新显式传播契约更新输入并增加负例）。本次只写入规范、文法、计划、迁移文档和测试源码，不修改编译器实现、不运行编译/测试，不宣称完成。
