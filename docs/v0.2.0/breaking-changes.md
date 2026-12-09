# v0.2.0 迁移对照

下表记录目标变更，分支的实际验收状态见 [实施记录](implementation-plan.md)。

| v0.1.x | v0.2.0 | 迁移要点 |
| --- | --- | --- |
| `in &const T` | `in T` | 整体目标传参显式解引用；固定别名可直接借用其位置 |
| 用指针参数修改调用者对象 | `mut T` 或 `*T` | 安全借用用前者，ABI 和底层存储使用后者 |
| `opt.take(raw slot)`、`opt.replace(raw slot, value)` | `opt.take(slot)`、`opt.Storage<T>.replace(slot, value)` | 传入可写的可选槽；不可复制的具名替换值须显式 `move`。仅持有裸指针时，`opt.takeRaw` 须在 `unsafe` 中满足独占、有效且已初始化的存储约定 |
| `opt.filter`、`opt.inspect`、`result.inspect` 接收裸指针载荷回调 | 回调参数写作 `item: in T` | 载荷通过共享借用传入，可直接读取 `item`。需要借用具名观察回调环境时使用 `inspectMut` |
| `core.replace<T>(raw place, value)`、`mem.replace<T>(raw place, value)` | `core.Exchange<T>.replace(place, value)` | 删除旧的普通指针接口。替换目标须可写；不可复制的具名替换值须显式 `move` |
| `iter.once(value)`、`iter.onceOptional(value)` | `iter.OnceIter<T>(value)`、`iter.OnceOptional<T>(value)` | 可复制元素按值传入，不可复制的具名元素或可选对象须显式 `move` |
| `opt.toVec(value)`、`opt.intoIter(value)` | `opt.Collection<T>.toVec(value)`、`opt.Collection<T>.intoIter(value)` | 在类型上选择唯一的 Copy 或 Move 签名；可选载荷的嵌套层数保持不变 |
| 非 Copy 形参写 `T` | `move T` | 移动具名对象须写 `move(expr)` |
| `&T`、`&const T` | `*T`、`*const T` 或 `in`/`mut` 参数 | 固定局部别名用 `ref r = place`、`ref# r = place`，无引用数据类型 |
| `&place` | `raw place` | 仅获取原始地址。普通裸指针解引用无需 `unsafe` |
| `var &x = p`、`[&x]` | `ref x = place`、`[ref x]` 或 `[ref# x]` | 只读与可写访问需显式区分；不承诺排他。 |
| `some(&x)` | 引用载荷用 `some(x)`；Box 用 `some(ref box)`，再显式访问 `*box`；裸指针用 `some(pointer)`，保持裸指针的访问规则 | `some(ref x)` 借用载荷槽，不会自动借用指针指向的对象。可写槽位用 `some(ref# x)`；非 Copyable 载荷的按值绑定需要消费判别式。 |
| `for &x in items`、`for i, &x in enumerate(items)` | 有效集合用 `for ref x` / `for ref# x`；需要索引时可按索引调用 `getMut`。裸指针迭代按值绑定指针，再显式使用 `*pointer`。 | 循环不再自动解引用迭代元素。 |
| `#return_borrow`、`borrow(index)`、`from name` | 删除 | API 说明有效性；内部来源分析仍保留 |
| `T: A & B` | `T: A + B` | Trait 交集与位与分开 |
| `public:`、`private:` | 声明级 `pub` | 成员默认私有 |
| 单表达式 `if`、历史 `while condition` | 块式 `if`、`for condition` | 所有循环统一用 for |
| 类值构造 | `T(args)`、`T{fields}`、已知具体类类型时的 `{fields}` | 有 `init` 时走构造器；无 `init` 时按 ADR-010 逐字段初始化。堆构造仍为 `new T(args)!` |
| 直接写连续的 `!` / `?` 类型包装 | 任意有限层数直接组合，别名可选 | 包装层级保留，后缀传播顺序不变 |
| 窄整数隐式提升、饱和算符 | 原位宽与显式饱和方法 | 跨位宽计算显式转换 |
| 匿名目录查找、文件路径入口选择 | 显式导入、包入口 | 单文件实验使用 `vaqc run` |

## 类聚合初始化迁移

- 保留无 `init` 类的 `T{field: value}`。当绑定、参数、返回或外层字段已经给出唯一具体类类型时，可以省略类型名。重载有多个可能目标时写显式类型。
- `T{}` 和有类目标的 `{}` 要求类无字段，或省略的字段都有可访问的默认表达式。无字段无 `init` 的 `T()` 仍可用；函数体、控制流块和没有类目标的空块沿用原义。
- 默认表达式在字段声明所在模块解析，显式字段在构造处解析。两者均按字段声明顺序求值。可访问性检查也适用于省略的字段。

可运行的[单文件示例](../../examples/language/aggregates.vqr)展示类型上下文。[跨包示例](../../examples/projects/aggregate_init/README.md)展示默认作用域和直接可失败返回。不可移动返回的已实现范围见[实施记录](implementation-plan.md#类聚合初始化adr-010)。

## 当前 v0.2.0 目标：语义显式性与仅绑定的引用

本节覆盖所有与之冲突的历史规则。

| 旧目标/拼写 | 当前目标 |
| --- | --- |
| 强制 `(*p).field` / `(*box).method()` | `p.field` / `box.method()` 支持每个点号最多一层解引用，显式形式保留；Box 自身同名成员优先，不因匹配失败回退 |
| `while condition {}` | `for condition {}`；保留迭代、三段式、无限循环、标签；条件括号可分组，禁止整个三段式头加括号 |

不恢复整体值隐式解引用、隐式参数转换或一般部分移动。新增定案：

| 旧限制 | 当前目标 |
| --- | --- |
| Move 要求非 Copyable | 只要求 Movable；源仍未初始化，不调用复制钩子 |
| 包装必须用具名别名、最多直写两层 | 所有类型位置任意有限层直写，别名可选 |
| `box.intoInner()` 隐式消费 | `(move box).intoInner()`，与普通消费接收者一致 |
| 仅 if let | 增加 `for let pattern = expression { ... }`，每轮重新求值匹配 |
| `_` 是唯一通配 | `_` 与裸绑定均覆盖剩余值；只有裸绑定引入名称 |
| 全局可写 `comptime var` 的文法遗漏 | 与局部规则一致，仅 `comptime const`；普通全局 var 保留 |

一般部分移动暂不放开。

| 旧目标/拼写 | 当前目标 |
| --- | --- |
| `var z: const i32`、任意独立 `const T` | 禁止；const 只用于绑定、编译期常量和明确的只读目标构造 |
| `(x,)` | ADR-011 恢复单元素元组；`(x)` 分组不变，`(x,)` 与元素类型不隐式互转。显式 `core.Tuple<T>(x)` / `core.Tuple(x)` 为目标接口；空元组仍禁止 |
| 隐式借用实参 | `f(mut x)` 强制可写借用标记；`f(in x)` 或 `f(x)` 均匹配 in 参数，暂不强制 in；普通值传递无标记 |
| 函数式 `move(x)`、`[move(x)]` | 前缀 `move x`、`[move x]`；`(move x)!`、`(move f)(args)` 明确先移动；普通分组不因空格改变语义 |
| 旧 ref/ref# 类型、表达式及绑定 | 仅保留 `ref r = place` / `ref# r = place`、捕获、模式和实际位置遍历；删除引用类型与表达式 |
| 实例 `func`、`const func`、`mut func`、`func#`、`move func` | 实例与接口用 `method` / `method#` / `move method`；包级、静态函数及可调用约束保留各自 `func` 拼写 |
| `func init/deinit/copy/clone`（含普通 method 前缀） | 独立 `init`、`deinit`、`copy`、`clone` 特殊成员；构造及析构调用机制不变，`copy` 不可失败，`clone` 显式且可失败 |
| `var r: ref# T`、`var r = ref# x`、引用返回/字段/泛型 | 固定别名用 `ref# r = x`；保存或返回地址用 `raw x` 与 `*T` / `*const T`；显式 `*p` 访问目标 |
| 引用句柄 Copyable、嵌套与聚合特判、toRaw() | 删除独立引用类型；指针为 Copyable 普通值，raw alias 取得目标地址。swap(mut p, mut q) 交换地址，swap(mut r, mut s) 交换目标值 |
| 以 move 或人工析构模拟提前结束生命周期 | `drop name;` 立即结束 Alive 局部绑定并按所有权清理；不可复活，与 move 后可重新初始化区分；仅确定 Ended 后可同名重新声明 |
| 前缀 `mut obj.method()`、`mut f(args)` | `obj.method#()`、`f#(args)`、`obj.method#<T>()`；普通实参 `mut` 不变，消费调用继续 `(move obj).method()` / `(move f)(args)` |
| 上下文关键字 raw/ref | 保留关键字；`raw(*p)` 与 `raw (*p)` 等义 |
| 普通裸指针解引用必须 unsafe | 普通显式解引用无需 unsafe；越过类型、初始化、所有权契约或危险调用仍须授权 |
| 危险函数不携带函数类型权限 | `unsafe func(...) R`、`F: unsafe func#(...) R`，危险契约不丢失 |
| `from name` / `from self` | 删除（包括函数类型、Lambda、接口）；API 文档说明有效性 |
| 独立条件访问 `?.` | 删除 token，`user?.name` 为 `(user?).name`；成功不重新包装 |
| 二元 `??`、隐式解包的 `catch` | 删除 `??` 运算符及 token；`x? orelse y`、`r! catch y` 显式解包，处理器只捕获同类信号，正常包装原样保留；`x??` 表示连续两次解包；无局部处理器则传播至相容返回通道 |
| 复杂包装堆叠 | `!?T`、`???T` 等直写合法；完整透明别名同样合法 |
| `switch` 中 `else` | `_` 不绑定地匹配剩余值，裸名绑定所有剩余值；具名常量模式 `=LIMIT` |
| 位运算低于比较 | 位运算高于范围、比较；保留 AND 高于 OR |
| 泛型与比较按名称解析回退 | 按完整语法提交，不因名字查找回退 |
| 循环表达式 | 循环只作语句，非正常完成为 never 路径 |
| 宽松属性或隐式选择 embed 方法 | 严格登记及诊断、确定性提升与显式消歧 |

**不能静默迁移旧 `?.`**：旧结果为局部 Optional，新结果为解包后的值或缺失信号；旧代码若需保留局部 Optional，用 `opt.map` 或显式匹配，若使用默认值则按显式 `?` / `orelse` 语义审查。**不能机械迁移旧 `??` 或 `catch`**：旧左侧正常结果为对应包装时，迁移为 `(left)? orelse right` 或 `(left)! catch right`；若正常结果不是对应包装且已有信号，仅把 `??` 改为 `orelse` 或保留 `catch`，不再追加后缀。容器 ?ref T/?ref# T 返回改为 ?*const T/?*T，借用参数改 in/mut。ref# r = p 绑定指针槽，ref# r = *p 绑定目标。调用点按实际签名迁移，不能机械替换。标准库、示例、生成代码与工具链通过新版正反例验收后才可宣称支持。

### 组合语义定案（新增迁移要求）

| 范围 | 当前规则 |
| --- | --- |
| 位置 | 完整槽位赋值保持地址；move 后原拥有绑定可重建；drop 永久结束位置；Box 移动保持堆载荷 |
| 泛型 | Value 隐含 Copyable，move 隐含 Movable（与 Copyable 独立）；矛盾声明拒绝，in/mut 不保证额外能力 |
| 传参 | 精确 in 直接借用；转换 in 借转换临时；mut 精确类型 |
| 消费 | 无自定义 deinit 的消费方法可移出直接拥有字段；一般部分移动仍禁止 |
| 调用 | 确定前序实参失效拒绝，独立存储未失效允许，未知风险诊断 |
| 信号 | 无词法同类路由点拒绝；运行时不可达合法，可警告 |
| 赋值 | 合法直接同位置自复制/自移动为空操作；先取新值再清理旧值 |
| 捕获 | raw 可写捕获槽要求 func#；指针目标浅层权限；返回收窄不改变推导 |
| defer | 块固定位置捕获、调用登记时求值；拒绝借短命临时；drop 原别名不影响捕获 |
| 方法 | `method get()` 与 `method# get()` 可同名，调用 get()/get#()；消费权限、普通参数模式不能单独区分重载 |

该历史组合决策本身无新增关键字；ADR-016 后续增加 owned。formatter 保持 `result! = 10` 与 `result!=10` 的词法区别。详见 [组合语义测试矩阵](semantic-edge-cases.md)。

### 通用交换接口（待迁移）

| 旧接口 | 新目标 | 迁移要点 |
| --- | --- | --- |
| `core.swap<T: Movable>(a: *T, b: *T)` | `core.swap<T: Movable>(a: mut T, b: mut T)` | 交换位置使用 `swap(mut a, mut b)`；旧地址实参须按实际意图写 `swap(mut *p, mut *q)`，而交换指针值须写 `swap(mut p, mut q)`。 |
| Copyable 赋值式交换 | 移动/重定位交换 | 不调用 copy/deinit，不自动回退；不可移动类型拒绝。暂不新增 swapCopy、swapOrCopy 或 Swappable。 |

详见 [设计](design.md#通用存储交换coreswap)。旧标准库实现尚待迁移。

## 相对旧 v0.2.0 开发草案的调整（历史）

以下旧调整及前面的 v0.1.x 迁移表用于历史追踪；有冲突时以上述当前目标为准。

- `in`/`mut` 和 `ref`/`ref mut` 表达只读/可写权限，不建立全局排他借用。已有依赖排他性的库 API 需单独注明前提，编译器不得凭参数模式推断 noalias。
- 生命周期和引用有效性由程序员负责；确定的所有权与权限错误仍拒绝，证明不足改为风险诊断。保留 `from` 来源契约、RAII 和显式移动。
- 泛型回调通过 `F: func(item: in T) R`、`F: mut func(item: in T) R` 或 `F: move func(item: in T) R` 声明只读、可写或消费调用能力；对应的闭包参数传递模式独立指定。Lambda 从签名推导参数类型和模式，并按实际捕获操作推导最低调用权限。消费具名闭包显式 `move(f)(args)`，沿用 Move 和 RAII 规则。此为已定稿的目标语法，当前实现状态见实施记录。

## ADR-014—020 最新迁移补充

- method/init/deinit/copy/clone 改为上下文关键字；包级 `io.copy` 等普通名称合法，类特殊成员仍使用独立声明，不恢复旧实例 func 拼写。raw/ref/mut/let/owned 等保留。
- `x: owned T` 可统一有条件 copy/move 的重复 API，已有 Value/in/mut/move 不变；原来模式依赖 Copyable 的调用迁移须验证显式 move 与析构次数。
- `coll.Vec(1,2,3)!`、`core.Tuple(1,true)`、尾参数包、通用位置下标与 var/const 元组模式均为新目标，不等于已运行功能。
- f-string 是 !string，`fmt.println(f"{x}"!)!`；不允许把省略内部 ! 的旧提案当兼容语法。Optional/Result unwrap/expect 失败 trap，显式消费具名所有者。完整目标和暂缓项见 [统一合同](semantic-convergence.md)。
