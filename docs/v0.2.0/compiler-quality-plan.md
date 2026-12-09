# v0.2.0 编译器质量整改与独立语义验收

**后续定案说明：** 单层裸指针/Box 点号选择现已规定为合法；旧 `positions.no-implicit-deref` 错误接受记录仅属此前规范。保留多层拒绝并增加单层正例，独立审计现在定义 82 项，以下 81 项及结果为历史基线，不代表本次测试已执行。统一 `for` 的迁移亦按最新规范实施。

审计基线：10b9bfb3034643cd1b266bfc536d2cb74c0e1ca3；接入时开发分支已推进至 7ae4961a74f0932a9369e47f655b49be85723107（开始分离内部槽位重定位与源码 move）。本文是**实施约束及分阶段整改计划**，不新增用户侧文法，也不宣称下面的编译器重构已经实现。语言行为以 [规范](specification-draft.md)、[文法](grammar.ebnf) 和 [语义矩阵](semantic-edge-cases.md) 为准。旧测试通过不能覆盖目标规范的失败。

## 审计证据与现状

10b9bfb 的 GitHub Actions 传统 CI 47611030979 成功；目标 TDD 47611030978 三个 LLVM/构建组合失败。LLVM 20 Release 为 530 PASS、4 FAIL：positions.no-implicit-deref、parameters.move-pointer、parameters.move-copyable-int、boundary.generic-missing-callable-unused。失败是错误接受，不能称为 100% 符合性。此数据只对应审计基线，不可外推到后续提交。源码审计还发现独立 ref 类型和表达式仍可解析，旧 from/toRaw 与旧借用检查仍存在；泛型声明检查只覆盖特定 AST 形状；不同裸地址来源汇合时可能清除来源；聚合中的 Box 转移需要验证。没有证据表明存在按测试文件名或输出硬编码；不得将尚未执行的反例当成已确认动态缺陷。

## P0：先确定共同语义契约

最新基础语法决议：Move 类型资格仅 Movable、可复制值真实移动；允许任意有限层直接包装；统一 Box 消费接收者；实现 for let 和裸名穷尽匹配；保留禁止一般部分移动。解析、语义、工具、库、测试共同以规范为准。历史基线中的拒绝可复制 Move、强制别名和禁止单层点号不再是目标。

### 1. 从文法删除废弃引用，而非限制某些 initializer

ref/ref# 仅允许固定局部绑定、匹配模式、遍历、捕获。删除所有独立类型和表达式构造入口，包含 type alias、字段、泛型参数、元组、数组、包装、返回值、Lambda、块/if/switch/orelse/catch 内部。删除 from 返回来源语法与引用专用 toRaw 内置转换；普通用户自定义同名方法按正常成员规则，不得任意禁名。内部 Kind::Reference/隐藏地址可暂时保留实现 in/mut 与固定位置绑定，不具有可公开声明的类型身份。先迁移旧标准库/验收/例程/生成器，再关闭兼容入口；若分阶段须明确未完成且目标测试保持红。禁止用显式 ref T 初始化绕过新限制。语法变更同步 AST cache 版本、formatter、Zed grammar、LSP、文档和生成代码。

### 2. 泛型声明期使用抽象类型环境

采用符号身份而非名字/AST 根形状。抽象类型具有未实例化的身份及结构，可在没有 LLVM 布局时解析表达式、局部、返回、控制流、Lambda、重载和泛型调用。能力至少区分 Proven / Disproven / Unknown；依签名的公开能力和结构规则推导，而非扫描函数体反向推导公开约束。Value 保证完整参数类型 Copyable；Move 和 owned 保证 Movable（不要求非 Copyable），owned 的普通复制实参须在调用点单独证明 Copyable；in/mut 不增添 Copyable。Copyable(*T) 不推出 Copyable(T)，Copyable((T,i32)) 可推出 Copyable(T)，名义类型按实际布局/显式契约及条件成员验证。所有分支的操作需满足能力；真正依赖布局/编译期分支的证明可延迟实例化并记录义务，不得静默略过缺失约束。无约束泛型回调即使未实例化、经别名、嵌套块、捕获或传给其他泛型函数均拒绝。遮蔽的具体局部调用合法。实例化、接口、函数值、回调重新验证契约；LSP 展示隐含能力。迁移顺序：公共能力求解器、符号/表达式检查、声明期抽象检查、具体实例化、删除旧 AST 专项扫描。测试：generic.* 与 G01–G06、CALL.CONTRACT、CALL.UNSAFE。

### 3. 区分普通 move 与受控 relocation

共享类型资格、位置权限、已初始化/存活和拥有身份的检查。普通 move 要求完整可写拥有绑定、Movable；别名、借用参数、指针/Box 解引用、普通部分位置不能移出。消费方法的受控直接字段是独立的许可场景；仍检查 deinit、字段资格与清理状态。将验证与提交转移分开，验证完成才改变状态，合法同位置直接自移动在提交前识别为空操作；右侧复杂变换不得被短路。core.swap 与内部 replace/take 使用受控重定位，不因为允许 Copyable + Movable 而扩大普通 move。不可移动即使 Copyable 也不能 swap。不新增 swapCopy 或其他语言 API。先核对 takeOwnedLocal 与 validMoveParameter 的职责、调用点及新提交是否已处理，不重复实现。测试：move.*、M01–M06、A01–A06、SW01–SW12，O0/O2 copy/deinit 次数及求值顺序。

### 4. Place 与权限

建议内部 Place 表示类型、根位置、投影路径、访问权限和拥有/非拥有类别；不持有可能过时的初始化状态，也不依赖 LLVM Value* 或机器地址作为唯一身份。表达式产生 place 或 value；固定别名映射目标 place，普通调用、块、if/switch/orelse/catch 汇合为值（显式选指针再解引用）。? / ! 可以投影已存在的活动包装载荷，禁止一般部分移动。const/in/ref/只读 method 权限沿拥有字段、数组、元组、Box 载荷传播；独立指针/切片目标权限按句柄类型判断。ref r=p 只读借用指针槽，可通过 *r 修改 *T 的独立目标，观察 p 重定向；ref# item=*p 固定绑定旧目标。精确 in 借原槽；允许的权限收窄先产生临时指针/视图再借，mut 不转换。显式 *、raw、普通读写与借用不要求 unsafe，包括 defer；允许裸指针和 Box 每次点号最多一层自动解引用，Box 自身同名成员优先且匹配失败不回退；复用显式解引用的位置、权限和来源语义。整体值不隐式解引用。unsafe 用于整数造地址、未检查偏移/转换、去只读、接管所有权及危险调用，不绕过类型与已知生命周期错误。取消 --strict-raw-pointers 的兼容语义开关，若保留风险分析，须与正常类型检查独立。in/mut 允许别名，无排他或无依据 LLVM noalias。测试：place.*、C01–C09、S01–S09。

### 5. 存储身份、初始化数据流与地址来源

分离 BindingId（词法名称）、StorageId（实际槽）、ObjectState（当前值初始化状态）与 AllocationId（独立堆分配）；投影有自己的位置身份/有效代际，不能以数值地址相等表示所有同一位置（零大小、地址重用）。FlowState 按 CFG/路径更新 Alive、Uninitialized、Ended、Invalidated 与汇合状态，不把所有状态压进 Place；move 结束对象而非槽，原完整可写拥有绑定可重新初始化；drop 结束槽，重声明不是复活。外层对象替换或移出结束旧内嵌投影，但保留直接槽；包装失去活动载荷后重新进入不复活旧地址；Box 移动及聚合/调用/闭包转移改变分配的所有者，不移动或提前销毁堆分配。源分析记录集合、投影、聚合元素和必要的条件关联；同一或不同已知地址汇合不得一律丢弃信息。全部来源均为将失效局部时必须拒绝，全部有效时接受，混合来源依据可证明路径诊断，证据不足允许风险警告/可选检查；不要求完整跨过程借用证明或全局排他。区分可能悬垂与必然非法，不擅自扩大必拒集合。删除源 from 不删除内部来源分析。测试：lifetime.*、cleanup.*、S04/S06–S09、D01–D07，含数组/元组/包装、闭包、defer、零大小、Box 移入/移出聚合。

## P1：验证机制与真实回归

| 问题 | 实施与验收 |
| --- | --- |
| 旧验收测试为兼容旧实现修改 | AGENTS.md 约束；规范、回归、提案、独立审计分别报告；正负对照与原语义必须保存；有意改 oracle 必须引用已批准规范。传统 CI、规范 TDD 和独立审计共同作为发布/合并门槛；实际分支保护需维护者配置。 |
| 宽泛诊断 regex、整行 BAD | 增加稳定诊断 id（如 ownership.move_nonmovable、permission.readonly_write、pointer.implicit_deref、generic.missing_callable、lifetime.local_escape、syntax.removed_reference）及 phase，迁移到准确 token/span（含列和结束位置）。不得只靠 E230 或自然语言碰词。semantic_audit.py 已支持 --strict-ids；未迁移前 regex/行匹配只能视为较弱证据。removed 用例明确拆成 syntax-only 与 semantic，不能拿语义失败证明语法移除。 |
| Trap 误判 | 设计 TrapKind: IntegerOverflow/DivisionByZero/InvalidShift/IndexOutOfBounds/InvalidUnwrap 等。测试构建使用与正式构建一致的分支和检查，仅增加可观察原因通道（例如 stderr VAQRIN_TRAP:IntegerOverflow）；不要求所有目标平台输出文本。独立审计用同一二进制、相邻合法与非法输入、O0/O2、精确 stdout 和原因。仅观察信号标为 TRAP_SIGNAL_ONLY，不算完整通过；确需硬件 trap 的平台结合 IR 和变异证据另行定义验收。 |
| 对固定输入或 AST 形状过拟合 | 蜕变测试：alpha-renaming、分组、无关语句、等价块/分支、透明别名和跨函数传递，明确前提，不能改变 RAII 副作用或复制次数；属性测试：swap 两次、排序保持多重集合、序列化往返、整数/容器边界、定义良好程序 O0/O2 输出与清理轨迹一致。固定随机种子、失败最小化、保留原始及缩减反例。 |
| 变异检测 | 独立工作树按确定变异删除/反转 Copyable、权限、来源、移动状态、析构、顺序、溢出、泛型约束或隐式解引用检查。先证明基线选定测试全部通过；变异成功构建且相关测试因预期语义失败才记 killed。基线红、编译失败、超时、无匹配补丁、无关诊断均单列；非等价有效变异中的 killed 比率为 Mutation Score，不得用编译失败填高。初期对关键检查做人工可审计的变异，随后增加通用工具和定期 CI。 |
| 覆盖率不持续 | 普通 compiler/runtime/tests/stdlib 变更及 PR 触发源码覆盖率；分别统计行、分支、函数、区域、未映射源文件和改动覆盖率；先建立基线，不盲设 90/95%。覆盖率不替代语义验证。 |
| 编译器自身运行时质量 | 独立构建 ASan/UBSan 检查 vaqc（并非只检查 I/O runtime），执行语义审计、规范 TDD 和回归，报告真实异常与失败。PR/手动可运行重型工作流；定期任务、长时 fuzz、全量变异以及多平台发布矩阵作为后续可核验实施任务。GitHub schedule 仅在默认分支运行，需要同步工作流/显式 checkout 目标分支，不能假装 feature 分支 cron 已生效。 |

## P1/P2：渐进式前端与后端分离

ADR-015 已批准渐进演进至 Source/Lexer -> Parser/AST -> Resolution -> Semantic Analysis -> Typed HIR -> Lowering -> LLVM。先分离稳定的类型能力、位置、所有权、数据流、诊断接口，保留现有 LLVM 生成路径；后续按模块引入带类型的 HIR 与清理/求值顺序描述，而非一次性重写或仅移动文件。目标模块可按 syntax、sema(types/capabilities/generics/callable/places/ownership/lifetime)、hir、codegen、diagnostics、driver 组织。HIR 记录已经验证的操作和必要的 effect（copy、move、relocate、drop、borrow、cleanup），后端只做 lowering，不另立权限或 move 资格规则。每阶段用同一批独立测试比较现有和重构实现，验证 C ABI、LSP、formatter、标准库、真实程序、性能及缓存。不是新增语言特性或完整 Rust 式借用检查。无明确收益时避免额外运行时元数据。

## 分阶段落地清单（未验收的项不得打勾）

- [ ] Phase A：移除旧引用文法与旧来源入口、完整迁移标准库及测试、统一 Move 资格和指针语义，保留原回归 oracle。
- [ ] Phase B：公共能力求解、符号身份、泛型声明期检查、Place/StorageId/AllocationId/FlowState/Effects、聚合及控制流来源，验证合法未知来源。
- [ ] Phase C：稳定诊断 ID/span、精准 Trap、蜕变/属性、变异 runner 与可重复种子；独立审计严格模式全绿。
- [ ] Phase D：持续覆盖率与编译器 sanitizer、Typed HIR 渐进迁移、真实程序/多平台/性能验收。
- [ ] 发布：全部规范、独立审计、回归及质量门槛按同一 commit 核验，无隐式 skip/xfail；文档说明剩余提案，不以单一通过率承诺完成。

## 独立审计运行

```sh
python3 compiler/tests/tdd/semantic_audit.py --self-test
python3 compiler/tests/tdd/semantic_audit.py --list
python3 compiler/tests/tdd/semantic_audit.py --compiler /path/to/installed/vaqc --jobs 2 --output build/semantic-audit
python3 compiler/tests/tdd/semantic_audit.py --compiler /path/to/installed/vaqc --filter '^generic\.' --output build/semantic-audit
# After structured diagnostic IDs and phase are implemented:
python3 compiler/tests/tdd/semantic_audit.py --compiler /path/to/installed/vaqc --strict-ids
```

81 项：53 个拒绝用例（合法对照，语法/语义分开）、28 个执行用例（其中 3 个 Trap 多输入），覆盖泛型19、语法14、所有权16、位置14、生命周期11、清理4、数值3。独立脚本不依赖原 TDD harness 的 oracle，防止共有缺陷。负例不执行；运行前 type-check；O0/O2 独立构建；保存源码、失败输出与报告。现有 Python 自测仅验证清单和框架，不是 Vaqrin 动态验收。工作流即使目标 TDD 失败也执行独立审计，并保留两套结果；不会把 signal-only 当作 PASS。审计用例若因合法对照失败而 BLOCKED，须调查真实原因，不得直接降级预期。尚未运行的用例保持未验收。

## ADR-014—020 实施门槛

按 [semantic-convergence.md](semantic-convergence.md) A—F 阶段实施：P0 回归优先；抽出统一 Place、ResolvedCall 与能力/所有权/诊断服务，再逐模块 Typed HIR 降低，后端不另立语义。构造推导、owned 与参数包必须经过同一声明期/实例化契约，通用下标必须使用真实位置；新增测试不得靠降级既有负例通过。最新 94aee16 的 intrinsic、投影迭代、unwrap 源码改动未运行验证。HIR、语法迁移、性能与发布均 Pending。
