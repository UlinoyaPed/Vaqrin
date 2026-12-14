# v0.2.0：类型安全的高级文本 I/O 与参数包

状态：2026-12-09 更新，ADR-017/020 批准参数包、静态 I/O 和显式传播的 f-string 目标；未定格式细节仍为设计提案。需求：编译期类型检查的异构可变参数格式化、便捷多值输入、格式化输入、f-string。ADR-011 已批准非空元组（包括单元素）和两种显式构造；其余具体格式规格、ABI 与输入边界以明确批准的 [统一合同](semantic-convergence.md) 为准，未定细节继续原型验证；不宣称实现。现有 parser、fmt、bufio、parse 和 io 是迁移基线。

## 1. 用户侧接口

```vaqrin
import (io, fmt)

func main() !void {
    a, b := io.read<i32, i32>()!;
    fmt.println("{} + {} = {}", a, b, a + b)!;
    fmt.println(f"{a} + {b} = {a + b}"!)!;
    year, month, day := fmt.scan<i32, i32, i32>("{}-{}-{}")!;
}
```

采用当前可解析的 a,b := 解构；ADR-019 另将不可失败 var/const 元组模式声明纳入目标，尚待实现。单元素用 .0 或元组模式。io.read<T>() 返回 !T；多类型返回 !(T1,T2,...)；io.readTuple<Ts...>() 始终返回 !core.Tuple<Ts...>，且类型包非空。可变目标使用 io.read(mut a, mut b)!；目标须已初始化且精确匹配 mut。另提供 io.next<Ts...>()（!?结果）、readLine/nextLine、readArray<T,N>、readVec<T>(count)；零长度数组/向量不读输入。集合读取共享标准输入游标，在整个操作期间持锁；中途解析失败或遇到 EOF 会清理已经读取的元素，已消费的输入不回退。

## 2. 参数包与元组（ADR-011）

ADR-017 确定 `<Ts...: Constraint>` 声明末尾唯一的类型包；空包可推导，但显式空尖括号拒绝，core.Tuple/读取目标要求非空。同构尾包如 `values: owned T...`；异构展开 `args: in Ts...`、`in args...`（另有 Value、mut、move、owned），保留每元素静态类型、权限及左到右参数求值规则。模式转发逐项验证，move 不得从借用移出；普通元组不是借用参数包。运行时不要求数组或类型擦除。comptime for 可逐项展开，泛型声明时基于逐元素显式能力检查，实例化验证数量/类型及可延迟义务；不依赖实参形状猜测约束。不增加任意运行时异构数组。首阶段只允许尾包，不开放多包拆分、任意表达式拼接、空元组、普通元组实参展开（后者另做位置/所有权设计）。

core.Tuple<Ts...> 按真实 std/core 模块身份解析（含合法 import alias，不吞掉同名局部或第三方模块）；与 (T,) / (T,U) canonical identity 相同。core.Tuple<Ts...>(args...) 和 core.Tuple(args...) 复用元组值构造 AST/语义，而非 class wrapper 或 C varargs。显式类型构造要求相同元数，普通上下文转换及 Copy/Move 规则适用；不默许非 Copyable 具名值复制。类型显示、LSP、缓存、泛型推导和模式都保留单元素逗号。零包不映射到 void；void 不是元组成员的隐式占位。

## 3. 编译期输出

fmt.format/print/println/eprint/eprintln/writeTo 使用 comptime pattern: str 和异构 in 参数包。单个 str/string 输入始终原样输出，不解析花括号；有额外格式参数时必须静态模板。若需要零参数模板转义，另设明确的静态模板入口（名称待定），避免重载随模板内容改变。运行时模板走显式 formatDynamic/printDynamic/writeDynamicTo，保留 FormatArg（现有数组重载迁移期间保留，最终标注弃用，不改变行为）。静态模板支持字符串字面量、comptime const 以及可证明的 CTFE 字符串；当前 CTFE 字符串支持范围须独立验收，不能把普通 const 当 comptime。编译期检查索引、参数个数（每个参数至少被引用一次）、类型、格式选项；自动与显式索引不混用；重复索引允许且不重复求值实参。

已实现的静态输出路径：六个标准 fmt 变参入口在选定真实重载后生成只读的字面片段及字段选项表。写入器按表执行，不在运行中重新解析模板，也不建立堆上的 FormatArg 参数包；所有实参仍按通常顺序求值一次，匹配后的字段读取对应的原 in 槽。动态模板入口继续运行时检查，复用相同的选项解释和基础类型渲染。此路径不改变写入失败、flush 或无参数字符串的行为；

格式说明符建议 [[fill]align][sign][#][0][width][.precision][type]。整数 d/b/o/x/X，浮点 f/e/g，默认显示，调试 ?；字符串宽度/精度按 Unicode 标量值，不是终端列宽。负整数按数学符号输出，补码需明确 bitCast 或合法显式转换。# 前缀、补零及符号顺序明确（-0xff、+0001，补零位于符号/前缀之后）；拒绝不适用于类型的任何选项，而非静默忽略。先支持已有选项，扩展项另列测试；宽度、精度与分配受资源限制。Display/Debug 只读借用对象，Writer 写入可失败；自定义对象宽度需有明确定义的缓存/计数策略，不调用 Display 两遍或承诺其无副作用。

## 4. f-string

提案：f"literal {expr:spec}" 语法，普通字符串的转义与 {{/}}；插值用完整表达式 parser，顶层冒号分隔规格，嵌套块、Lambda、字符串、注释、聚合和 Unicode span 均需处理，不能用 find('}')。不增加隐式捕获、隐式移动、隐式解包。类型 !string（拥有型），无插值也保持同类型，独立使用 var s = f"..."!;。插值表达式内部显式 !/? 仍遵循外层词法处理器；格式化/分配失败返回 f-string 自身的 Result，不隐式向外围发信号。每项从左至右求值一次、立即格式化；发生失败停止后续项并清理部分字符串与活跃临时。ADR-020 明确不提供接受 in !string 并隐式提取的输出重载；必须写 fmt.println(f"..."!)! 或先显式提取到 string。成功才输出。只读借用字符串不消耗它。不得无条件把 f-string 输出降成流式 stdout 写入：失败时中间字符串语义无输出，直接写可能有部分输出并提前/延后副作用。普通格式模板函数依旧先求值全部实参，in 借用可观察随后参数修改，不与插值顺序混淆。

插值字段直接复用静态输出计划。编译器不重解析字段的格式字符串，仍在每项求值之前检查是否已经失败；保留中间字符串、错误/可空的词法传播和后续表达式跳过行为。

## 5. 输入及错误边界

io.read 以 ASCII 空白分隔 Token，跨行，按目标类型完整解析，支持各整数宽度、f32/f64、bool、char（单个 Unicode 标量）、string（拥有），不返回悬垂 str。next 在首字段开始前 EOF 返回 null；中途 EOF、坏 Token、溢出均是错误。readLine 从当前位置读至行尾（不丢弃前置空白，行终止符剥除，空行返回空字符串；CRLF 作为一个行尾）；所有高级入口共享游标，混用后可读到空行剩余。限制 token/行/批量输入规模，底层 I/O 错误原样传播。mut 多目标先解析所有临时，失败时目标不变、输入不回退。成功提交按参数顺序（同槽最后赋值胜出）；不新增排他借用，不接受已知相互失效的投影。初版限制为可正常替换的内置值和 string，提交不得有可恢复失败，后续自定义 Parse 另定。不得把未初始化 mut 当输出参数。

fmt.scan<Ts...>(pattern) 与 fmt.scan(pattern, mut targets...) 从标准输入读取；fmt.scanFrom(mut cursor, pattern...) 使用共享的显式游标；fmt.parse<Ts...>(input, pattern) 匹配整个输入。输出/输入共享模板词法，规格与类型检查独立。输入默认顺序字段（不支持索引、对齐、符号填充），d/b/o/x/X 整数、f/e/g 浮点、s 字符串、c 字符。输入宽度是精确 Unicode 标量数量（例如 {:4d}{:2d}{:2d}），不是输出最小宽度。数值最长合法前缀，不进行回溯，固定文本精确匹配，模板中连续 ASCII 空白匹配至少一个；模板外不隐式跳过空白。相邻无定界可变宽字段编译拒绝；相邻固定宽字段可接受；数值后与其词法冲突的字面定界（例如十进制后的数字）拒绝或要求宽度，不能猜测切分。字符串有紧随的固定非空白文本时读至其首次出现（包括空字符串）；无定界时读取非空 Token；需要跨空白且无后续定界时指定宽度或使用 readLine。扫描消费成功的前缀，错误后游标保持实际消费位置；不承诺事务回滚或自动重试。解析整个字符串的剩余输入返回 TrailingInput（含空白，除非模板明确消费）。错误含 InvalidInput、LiteralMismatch、UnexpectedEof、Overflow、FieldWidthMismatch、TokenTooLong、TrailingInput；区分已消费字段/字节数的诊断元数据，保留底层错误码。格式不合法是编译期诊断；动态扫描另议。

直接调用标准 fmt.scan/scanFrom/parse 时，编译器生成只读的字面段、空白组和带字段宽度及进制的读取计划。执行计划时不再扫描模板，输入仍按原类型解析，固定分隔符保留跨缓冲区匹配。同一共享 stdin 锁覆盖完整模板；多目标赋值仍在最后一个字面段匹配后提交。保留运行时解析的函数体作为间接调用路径。显式游标签名使用已有的 bufio.BufferedReader：fmt.scanFrom<Ts...>(mut reader, pattern) 返回标量或元组，fmt.scanFrom(mut reader, pattern, mut targets...) 只在整次匹配成功后更新目标。readByte、下一次扫描等读取可以共用该缓冲；第一次不匹配的字节不丢失。底层错误原样返回，EOF 独立于 BufferFull。

## 6. 架构与实施

fmt 依赖 io，bufio 也依赖 io，io 不得反向直接依赖它们。先设计无循环依赖的底层游标、缓冲和 primitive parser（避免引入 io->parse->io 的间接环，审计实际包图），让 io/fmt/bufio 复用；高级 stdin 持久共享 buffer，操作级同步，原始 io.stdin() 不可与高级读无协调混用。显式游标用于文件、内存、网络；不可因每次扫描重新建立 buffer 而吞掉预读数据。输出复用 Writer，fmt.print/println flush 策略明文规定（交互提示必须可见）；底层 Writer API 保持流式语义，不承诺失败前无部分写入。

编译器阶段：解析/名字解析 -> 参数包及能力检查 -> 静态模板（源码 span，literal/field/options） -> 类型化格式/扫描计划 -> 专门化 Writer/Reader 调用。避免在 LLVM 生成中用字符串拼写替代符号解析，不需要 C varargs、堆参数包或运行时重解析；尽量由编译期标准库算法完成，必要的编译器内建只提供语法/类型元操作和 span，明确 CTFE 字符串资源预算。动态路径复用执行层。首版不承诺 format/scan 完全由普通库函数表达；先做原型验证后定内建边界。

顺序：P0 singleton literal/type/pattern 与 core.Tuple 同一性；P0 owned、参数包、展开及 CTFE 字符串；P0 静态格式化和普通输入、持久游标；P1 f-string、扫描格式和 Display/Debug；P2 动态宽度、用户 Parse、普通元组展开、性能优化。每阶段先增加独立正反用例、O0/O2 和 RAII 跟踪；未实测不得标 PASS。

## 7. 验收矩阵

- 类型：0/1/N 参数包；非空元组；显式/推导构造、别名 import、同名用户模块、泛型约束及 non-Copyable move；scalar 不隐式转换。
- 输出：格式数量、类型和索引、非法说明符、动态模板与普通字符串；UTF-8、整数极值、浮点舍入、符号/前缀补零、写错误及 Display 副作用；参数借用和 f-string 左到右的不同语义。
- 插值：嵌套块/字符串/注释/聚合、转义、非法括号、源码 span、字面量 formatter/LSP、分配失败、显式传播与部分资源清理，直接与独立输出语义。
- 输入：EOF 首字段/中途、整 Token 溢出和坏数据、空白与 CRLF、精确宽度、歧义模板、固定分隔符/字符串、多目标失败不提交、同槽及失效投影、read/readLine/scan 混读与 buffer 边界、多线程同步。
- 验证：真实构建与规范 TDD、独立语义审计、legacy CTest、安装标准库、LLVM 20/22 与 Debug/Release、O0/O2。记录确切提交、命令、输出、错误与未完成事项。
