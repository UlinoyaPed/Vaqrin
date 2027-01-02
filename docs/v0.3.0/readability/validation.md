# 验证、迁移和实施顺序

[总方案](README.md) · [语言](language.md) · [库](library.md) · [候选源码](cases.md)

## 本轮能复核的证据

[review.py](review.py) 从 [examples 索引](../../../examples/README.md) 取所有直接链接的 .vqr，按路径去重。不递归进入只列出目录的项目。对 23 个文件逐行去首尾空白，剔除空行和以 // 开头的行，余 521 行。保留内联注释、字符串和花括号。以下为文本模式命中的**行数**，不等于 AST 节点数。样本含刻意展示高级特性的代码，不能代表所有用户。

| 现象 | 命中行 | 设计影响 |
| --- | ---: | --- |
| 行首单名 `var x =` | 112 | 大量日常绑定已有类型来源。先让编辑器显示它们 |
| 行首单名 `var x:` | 10 | 保留显式位宽和类型上下文 |
| 行首 `:=` 短声明（含多名） | 1 | 有短语法却很少在入门示例使用，无需再加关键字 |
| 含连续 `!?` | 8 | 3 行以缺失退出循环，2 行把缺失转为 UnexpectedEof，另 3 行在 optional 示例 |
| 含 `.unwrap()` | 5 | 区分测试断言、已知前提和普通错误处理，不统一替换成传播 |

四组脚本的字符数按上述保留行的 Unicode 码点相加，换行及缩进不计。对照的是本分支中的原样例与 [cases.md](cases.md) 里的候选，未把计划中的库接口算进去。

| 程序 | 行数 | 字符数 | 读代码应能回答的问题 |
| --- | ---: | ---: | --- |
| stdin | 10 → 9 | 191 → 175 | 坏整数会悄悄结束累加吗 |
| files | 11 → 10 | 293 → 274 | 空行会结束循环吗，谁持有文件 |
| P1918 | 18 → 16 | 442 → 386 | 缺键取零会改变表吗，输出失败到哪里 |
| P1102 | 20 → 16 | 400 → 330 | 读到的键是指针还是值，计数是否用 64 位 |
| 合计 | 59 → 51 | 1326 → 1165 | 源码长度约减 12.1%，未测阅读速度 |

四组只选了存在明确替代写法的程序，缩短量不能外推。下一步用未参与设计的多文件配置解析、生成器提前关闭和设备初始化作保留样本。为避免只测熟悉程度，随机平衡新旧写法的阅读顺序，先不显示提示再打开提示。记录首次回答、答题时间、跳转次数、是否漏报错误或移动。按题报告分母、失败原因与配对结果。若短版更常把失败当缺失或漏判所有权转移，优先保留长版。当前没有真人阅读实验数据。

### 已执行与未执行

以 [af73be2](https://github.com/UlinoyaPed/Vaqrin/commit/af73be22f1a95c6c2d429b1a537a837ccb0d2d9b) 的源码为底本，叠加本分支的 [生成器修正](https://github.com/UlinoyaPed/Vaqrin/commit/df3ce9a35a878fd3826eb6a4584bbdd42d6c9bd8) 和 [对照脚本](https://github.com/UlinoyaPed/Vaqrin/commit/b3f6c9d9ef84d39d7ad58070139a7d33cba053ce)。另有[生成器提示修正](https://github.com/UlinoyaPed/Vaqrin/commit/f815876c9ec5420e2f54dc129ce2fd43eca26e7b)和对应的诊断测试。按路径获取脚本及所需文件，使用 Python 3.12。编译器只改变一条诊断文本，标准库源码不变。

| 本次检查 | 结果 | 不能推出 |
| --- | --- | --- |
| review.py 静态调查及候选提取 | 4 对程序、16 组输入。额外用重复标题、缺少章节、错误围栏三个破坏样本确认提取失败 | 未检查 Vaqrin 类型或行为 |
| TDD 自测和清单校验 | 10 个框架自测通过，1364 项清单映射 74 个语义 ID | 1364 个编译器用例未执行 |
| semantic_audit 自测 | 3 个框架自测通过，校验 102 项清单 | 102 项独立动态审计未执行 |
| coll_static_audit | 8 个现有容器源文件通过静态检查 | 不能证明无分配或实际可编译 |
| Python 语法检查 | review.py、stdlib_acceptance.py 和 generator_acceptance.py 可生成字节码 | 新的生成器测试仍需 vaqc |
| 编译、执行、性能和板测 | 环境没有 vaqc、LLVM 开发包及目标设备，均未执行 | 历史 CI 或框架自测不能替代 |

无编译器时，从仓库根目录执行以下命令。脚本末尾明确打印运行部分未执行。框架自测里 `test_blocked_is_red` 专门验证阻塞必须判为失败，其临时报告的 BLOCKED 计数不属于编译器用例。

```sh
python3 docs/v0.3.0/readability/review.py
python3 -m py_compile docs/v0.3.0/readability/review.py compiler/tests/stdlib_acceptance.py compiler/tests/generator_acceptance.py
python3 compiler/tests/tdd/run.py --self-test --validate --suite all
python3 compiler/tests/tdd/semantic_audit.py --self-test
python3 compiler/tests/coll_static_audit.py
```

在已配置 [LLVM 工具链](../../../compiler/README.md) 的受信任 Linux 检出中，先在**基线语言**上执行。脚本不会尝试运行语法或语义反例。使用两种优化等级，分别比较原程序、候选与独立期望；错误要求退出码 1、指定错误名以及已经提交的标准输出。不要把原程序的输出直接当作新程序的期望。

```sh
set -eu
export GITHUB_SHA="$(git rev-parse HEAD)"
cmake -S compiler -B build/review -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=clang++ -DLLVM_DIR="$(llvm-config --cmakedir)"
cmake --build build/review
v="$PWD/build/review/vaqc"
python3 docs/v0.3.0/readability/review.py --compiler "$v"
ctest --test-dir build/review --output-on-failure
cmake --install build/review --prefix "$PWD/build/review-install"
python3 compiler/tests/installed_acceptance.py --prefix "$PWD/build/review-install"
v="$PWD/build/review-install/bin/vaqc"
python3 compiler/tests/tdd/run.py --compiler "$v" --suite normative --jobs 2 --output build/review-tdd
python3 compiler/tests/tdd/semantic_audit.py --compiler "$v" --jobs 2 --output build/review-audit
```

这是一组本地复现命令，不替代 CI。发布前用独立目录重复 Debug/Release、LLVM 20.1.8 和目标支持矩阵，保存真实 SHA、工具版本、命令、缓存状态与输出。分任务运行，某项失败也保留其他项证据。参见[质量计划](../../v0.2.0/compiler-quality-plan.md)和[发布门槛](../../v0.2.0/release-checklist.md)。不要把 `--validate` 加入期望执行编译器的 TDD 命令，run.py 会在清单阶段返回。

### 脚本具体覆盖

- stdin 包含空流、普通求和、带 CRLF 且末尾无换行、坏 token。files 检查两行文本。P1918 包含普通、空表、重复号码、第二次查询缺失且第一行已经输出。
- P1102 含两种输入失败、十万项大计数和四组按有序对穷举得到的独立期望。另测生成器完整输出和提前关闭。执行计划共 16 × 2 × 2 + 2 = 66 次程序运行，不含编译与检查进程。
- 两个反例都有合法对照，先语法通过，再核对语义诊断、错误码、原因、路径和 UTF-16 完整跨度。当前 [JSON 输出](../../../compiler/src/tooling.cpp#L463-L478) 未给稳定细分 ID 与 phase，靠语法先通过区分阶段，不能宣称 strict-ids 已验证。
- 未来 R05、R07 破坏原接口后，保留基线提交及其工具链运行原对照。为新版本另建相同输入和结果的迁移组，禁止在脚本中探测失败后偷偷换一种源码重试。

## 回归矩阵

正例必须先通过，错误对照只检查不执行。对 trap 检查可识别的类别和位置，不把任意信号当作成功。下面是新增或沿用的验收要求，未标成已通过。

| ID | 正例及可观察结果 | 对照或故障注入 |
| --- | --- | --- |
| T01 · R01 | i64 累加输出 2500000000，显式标注和同类型短声明输出相同 | i32 动态输入溢出必须受检。禁止自动删掉改变位宽的类型 |
| T02 · R01 | move 后对完整可写槽重新赋值，再通过旧槽别名读取新值 | drop 后不能靠同名声明复活旧地址；已移出且未重建时拒绝读取 |
| T03 · R02 | 两个不可复制 Student 以 in 比较，显式和省略参数选择同一重载，复制钩子 0 次 | 两组不同元素类型都匹配时在 Lambda 参数区报歧义；交换声明顺序不改变结论 |
| T04 · R02 | 稀有汉字、组合字符、同名遮蔽和未保存缓冲区的提示落在原文正确位置 | 旧文档版本不得写入编辑；无法唯一确定时只列候选，不假装已选中 |
| T05 · R03 | `m.inc#()` 合法，接收者和普通实参均只求值一次 | 删 # 时首错指向调用开括号或泛型起点。只读来源不能建议加 #，只读方法多写 # 指向标记 |
| T06 · R03 | `!?T` 的成功值、成功缺失、失败分别走三个分支；嵌套 `some(null)` 保持层数 | `n: i32` 后接 ? 指向问号；无自产信号的 orelse/catch 拒绝；后备自身的错误不回到自身 |
| T07 · R03 | for let 成功匹配、失败、continue、break、传播各清理本轮对象一次 | 循环外使用绑定拒绝。失配的拥有临时仍释放；裸名字不可提示为“过滤 null” |
| T08 · R03 | 生成器前八个数为 0、1、1、2、3、5、8、13，提前关闭只输出一次 closed | 不能执行 ordinary tail。去掉 next 或 close 的 # 分别检查。select 未提交的发送不能移动 |
| T09 · R04 | `Pair{a:trace(1),b:trace(2)}` 依次输出 1、2、和 3；省略 a 且其默认值跟踪 1 时相同 | 逆序写 b 再写 a 在 a 处拒绝；重复字段仍按重复诊断。不同包的默认值始终用声明处词法环境 |
| T10 · R04 | 显式 `Point{x}`、有目标的 `{x:x}`、块 `{x}` 各自重解析不变 | 无类型 `{x,}` 拒绝，标签和解构不误判，非 Copyable 同名字段不暗中移动 |
| T11 · R04 | 第二字段失败只析构第一字段一次；旧赋值目标保持可读 | 外层未完成对象不运行 deinit；已转移的外部资源不复活 |
| T12 · R05 | EOF、空行、最后一行无换行、CRLF 跨缓冲区、恰达上限、首字段前和中途 EOF | 超长、无效 UTF-8、系统错误不得被当作 null。多目标失败不部分写入，输入已消耗量另验 |
| T13 · R06/R14 | 缺键加零插入、命中加负数归零保留、等价键不替换、命中不分配 | 默认堆耗尽在子进程验证终止原因。显式分配器失败时表可继续使用，析构各一次；检查溢出 trap 与分配错误不同 |
| T14 · R06 | `get` 命中 null 与缺键分别得到 null 与后备；副作用计数 0/1 | update 的缺键编辑失败不提交，已有项失败不回滚；跨重哈希继续访问的反例只检查 |
| T15 · R07 | 分配计数为零、双端游标不重复、快照投影保留剩余次数、提前关闭能释放 | 移动后的源游标拒绝访问。向构造代码引入一次分配，测试应变红 |
| T16 · R08 | 借用、可写、按值、消费分开，集合表达式只求值一次。空集合与提前退出清理正确 | 只读来源上 ref#、临时 next 值假冒位置、仅有同名方法而未声明接口都拒绝 |
| T17 · R08 | 20 亿两项 `sum<i64>()` 得 40 亿。成绩样例同分时 2 在 7 前，随后 9 | i64→f64 无损通用约束拒绝；交换相等键两方向均为 false；不得按结果上下文改变累加器 |
| T18 · R09 | 显式克隆按顺序调用自定义钩子，嵌套 Vec 修改副本不改原值 | 第 k 项失败清理成功前缀。未显式派生且不可复制的资源不能获得派生资格 |
| T19 · R10 | 固定和运行时 pin 走相同申请、释放顺序，0.1ms 精确可表示 | 部分启动且停机失败时保持 Busy 到恢复成功。角度与频率不能互换。Mock、固件和实板分列 |
| T20 · R11 | run 与 build 的参数、标准流、错误码一致，格式化两次文本不再变化 | `x! = n` 不与 `x!=n` 合并。未用导入可提示；未处理 Result 在两种优化下一样拒绝 |

## R12　落地顺序和退出条件

### A. 修正示例并固定独立期望

[生成器合同](../../v0.2.0/generators.md#L5-L11)和[专项测试](../../../compiler/tests/generator_acceptance.py#L45-L72)使用可写调用。基线学习示例四处漏写 #，[学习测试](../../../compiler/tests/stdlib_acceptance.py#L121-L149) 原来未包含此程序。本分支先加入整段输出期望，再修示例。待实跑确认，不能由静态阅读声称复现了编译失败。[Body::loop 的错误提示](../../../compiler/src/body.cpp#L3347-L3349)原来建议手写 g.next()，本分支将其改为 g.next#()。[新增的诊断测试](../../../compiler/tests/generator_acceptance.py#L660-L681)要求先核对手动推进及转移迭代两个合法对照，再检查裸迭代的诊断文本与源跨度。不要放宽编译器以接受旧例。

先运行四组探针。若失败，分别记录原始程序、候选、优化级别和第一条诊断；候选失败不能通过更改预期、换输入源或跳过测试解决。核对 [control.for-let 系列](../../../compiler/tests/tdd/normative.py#L1165-L1197)、[独立审计](../../../compiler/tests/tdd/semantic_audit.py#L479-L483) 与 [P1102 已有样本](../../../compiler/tests/io_acceptance.py#L58-L70)。优先把通过的改写移入示例，不把候选文档当永久平行教材。

### B. 改善诊断和类型可见性

在 [expressions.cpp](../../../compiler/src/expressions.cpp#L1724-L1735) 记录拒绝原因和最佳候选；用 [parser.cpp](../../../compiler/src/parser.cpp#L1313-L1337) 的标记跨度定位多余 #。未写 # 的泛型调用定位在 `<` 前，普通调用定位在 `(` 前；诊断覆盖相应 token，插入编辑使用其起点。最小修改后仍有模式、可见性或权限错误时禁止建议加 #。缺失通道不合法时显示原类型、已打开层和剩余通道。对 `var x = ...` 的悬停先展示最终类型与传参方式，再显示推导链。

扩展 [editor_acceptance.py](../../../compiler/tests/editor_acceptance.py) 覆盖模式和循环，统一 UTF-16 边界，区分绑定提示与诊断跨度。仅记录解析结果，不在 LSP、格式化器或后端再次选择重载。左侧是否有已路由的传播点由语义阶段记录，不靠检查文本中是否出现问号。

### C. 先加独立库操作，再切换破坏性签名

先按 [R14 实施门槛](errors.md) 分离存储路径并建立失败注入对照，再实现 R06，使用注入失败与旧计数算法作为对照。R05、R07 各开一项迁移。先扫描旧符号、函数值、生成模板和测试，再加入正反例，再改定义，再迁移所有调用方。R07 必须同时保留 [静态审计](../../../compiler/tests/coll_static_audit.py#L217-L221) 原来保护的分配失败意图，并加入动态分配观察；无法保证不分配就不删 Result。旧语法负例要确保在目标诊断前不会因未迁移的外围代码先失败。迁移完再核对文档中存储的代码、安装后的 stdlib 和缓存失效。

### D. 有条件地收紧聚合，逐个接入泛型能力

R04 拆成书写顺序和简写两个独立提交。先审计 [aggregate.declaration-order](../../../compiler/tests/tdd/normative.py#L50-L68)，其中 `b:trace(2),a:trace(1)` 是刻意的合法旧输入。保留原版本对照和 1、2、3 的输出期望，新合同下用正序重测相同行为，逆序另作明确负例。保留 default-order、partial-failure、[赋值失败仍保留目标](../../../compiler/tests/tdd/normative.py#L108-L119) 等清理断言。无获准决议前不能改掉原有测试。

在 Parser::fields 和识别无类型列表的入口记录字段标签与值来源，语义层对实例化后的字段序号检查一次。同步 EBNF、高亮、格式化、重命名、缓存序列化和模板。缓存布局或语义改变时更新 [syntax_cache.cpp 的版本键](../../../compiler/src/syntax_cache.cpp#L250-L268)。分别跑冷、热缓存，跨包更改字段次序后不可沿用旧判断。

逐次让调用、循环、工具消费相同的已解析信息。第一步共享类型、接收者模式、实参和源跨度，第二步共享实际位置、所有权动作与清理出口，最后才让 LLVM 降低使用这些结果。不为某个例子匹配标识符。保留 [select 的延迟转移](../../../compiler/src/select.cpp#L21-L35) 和 [for let 的失败退出](../../../compiler/src/parser.cpp#L940-L953)，不从“统一调用”推导出无条件执行。按 [Typed HIR 计划](../../v0.2.0/semantic-convergence.md) 增量迁移。

### E. 决定是否合入

每个决定必须附变更前后代码、独立行为期望、受影响签名、迁移清单、真实执行结果及剩余限制。负例先有合法对照，记录首错阶段、ID 和跨度。不以某一配置成功替代全部配置。性能只对同平台、相同输入和相同优化比较，至少分开冷编译、热编译、程序执行、分配和峰值内存，记录运行次数及分布。字符数和吞吐量分开报告。失败项按上述分组独立撤回；保留正确的文档、反例和测量程序。
