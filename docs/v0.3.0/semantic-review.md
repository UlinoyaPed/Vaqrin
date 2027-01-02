# v0.3.0 一致性修订与语义审查（ADR-030-25～030-30）

> [R14 错误处理修订](readability/errors.md) 更新了默认分配、显式分配器、克隆和输出的目标签名。下文保留旧方案供迁移对照，冲突处以 R14 提案为准。

状态：设计修订，Pending 实现、编译和验收。审查基线为 feature/v0.3.0 的 01fe456456e1c7c86c0cc9103ac6b26b25cf467f；v0.2.0 规范、实际源码及测试仍为旧版本依据。本文仅修改 v0.3.0 目标，不回溯修改已经发布的合同。专题正文同步修订；如早期 ADR 的历史叙述不同，以本次修订为准。

## ADR-030-25：公开切片来源合同

参考 [v0.2.0 循环与位置规范](../v0.2.0/specification-draft.md)、[core.Indexable](../../stdlib/core/core.vqr)、[Vec](../../stdlib/coll/vec.vqr)。当前普通 next# 返回值并非元素位置；不能把指针迭代器产出的地址或临时值自动当作位置。Vec 专用识别改为按已解析的名义接口及具体实例匹配连续存储能力。

```vaqrin
package core

pub interface SliceSource<T> {
    method asSlice() []const T;
}

pub interface MutableSliceSource<T> {
    method asSlice() []const T;
    method# asSlice() []T;
}
```

沿用现有 Indexable/MutableIndexable 的成对设计，不引入接口继承。MutableSliceSource 单独提供两个借用合同，同时满足循环的只读、可写适配；不自动宣称它实现 SliceSource，也不改变普通泛型接口约束。若同时声明两个接口，按同一方法身份合并只读候选；冲突或存在多个能适配的元素类型时诊断，要求显式取切片。无需关联类型、动态派发、隐式结构化接口匹配。已有 Vec 的 asSlice/asSlice# 签名保持。

```vaqrin
class Measurements {
    #implements: core.MutableSliceSource<f64>
    var values: [4]f64 = [4]f64{0.0, 0.0, 0.0, 0.0};

    pub method asSlice() []const f64 { values[0..4] }
    pub method# asSlice() []f64 { values[0..4] }
}

var samples = Measurements();
for ref# x in samples { x = 3.14; }
for x in samples { fmt.println("{}", x)!; }
```

示例是目标 ABI 和语法探针，尚未编译。实现先验 Vec 与内联数组字段自定义类，再适配 FixedVec。只读 asSlice、可写 asSlice# 必须提供同一逻辑序列的真实有效元素槽，不允许新分配、复制元素、隐式移动、返回局部/临时缓冲、切片寿命超过接收者或者借用只读存储为可写。接口声明只能验证签名；在允许直接循环前，还须验证返回视图来源、权限及已知失效合同。现有编译器若不能证明普通用户实现来源，应拒绝直接借用遍历并允许明确取切片或现有指针 API；不以签名存在或 unsafe 标记假装证明。库中已审计的 Vec 等声明可使用内部可信来源摘要，跨包缓存需随定义变化失效。无全程序别名/外部指针保证。

循环按实际模式只求值一次集合并调用一次切片方法，不能复制接收者。for x 复制元素（Copyable）；for ref x 只读位置；for ref# x 要求可写来源。过程维护原容器来源；结构性失效操作可证明时拒绝。保留数组、切片和普通迭代规则。显式消费 for x in move v 首批仍走既有 Vec.intoIter，不从切片接口推导所有权或隐式消费。非连续 VecDeque、LinkedList、Map/Set 不强制实现切片接口；后续位置迭代器、IntoIterable 等均待独立合同，不增加首版前置。

## ADR-030-26：统一显式克隆选择

详见 [Cloneable](cloneable-design.md)。core.clone 的公开安全特殊成员 → 普通复制 → 合格结构派生顺序不变。Vec<T>.clone 在 T: Cloneable 时对每个元素执行 core.clone，以 in 读取；即使 T 同时 Copyable，也优先采用公开安全手写 clone。显式派生与 Vec 调用使用一套规则；不意味着任意 client 自定义 clone 都必须递归、不意味着裸指针/Shared 指向资源深拷贝。

v0.2.0 的 Vec.clone 对 Copyable 元素执行普通复制，v0.3.0 明确变更该可观察行为：自定义 clone 的调用次数、副作用及可失败结果可能变化。保留返回类型 !Self、allocator、顺序和目标清理合同。迁移旧逐项普通复制可使用 Vec.fromSlice(v.asSlice())!（默认分配器允许时），或先建立同 allocator 的 Vec 再逐项普通 push#，不可把原 allocator 悄悄替换。无需新增第二个 clone 方法。

```vaqrin
var rows = coll.Vec<coll.Vec<i32>>();
rows.push#(coll.Vec<i32>(1, 2)!)!;
var backup = rows.clone()!;
backup[0][0] = 9;
```

普通赋值、参数、按值读取、for x in v 和排序均不选择 clone。条件成员未验证、不可移动返回值 ABI、递归能力环均不得偷偷授予能力；其他容器沿各自原有 Self/!Self 合同，不统一修改 FixedVec 等不可失败成员。资源拥有者、Map 键等价性独立审查。P0 显式派生，P2 受限自动派生不提前启用。

## ADR-030-27：关联容器调用分工

保留 [ADR-030-24](associative-api.md) 的全部职责；普通分组优先复用现有 HashMap.getOrInsertPtr#，无新语法或额外方法。BTreeMap 的同名入口仍是 ADR-030-23 的目标，尚未实现。

```vaqrin
var groups = coll.HashMap<i32, coll.Vec<i32>>()!;
ref# items = *groups.getOrInsertPtr#(7, coll.Vec<i32>())!;
items.push#(91)!;
```

现有方法返回 !*V，显式 ! 解一层错误，* 取得位置；单层指针接收者自动投影的短写 groups.getOrInsertPtr#(... )!.push#(91)! 单独验收，不新增解引用规则。命中时 initial 普通实参仍求值、清理，缺键先建立条目，随后 push 失败会留下空组。需要惰性创建时使用 getOrInsertWithPtr#，需要缺键编辑成功后才提交时使用 update#。

```vaqrin
groups.update#(
    id,
    () => coll.Vec<i32>(),
    [score] (items) => items.push#(score)
)!;
```

命中 update# 就地修改，即使编辑随后失败也保留已经发生的修改；缺键失败不留下新条目。add# 受检整数累加，getOr 不插入且 fallback 正常求值，insertIfAbsent# 不替换等价键。保留 owned 交付规则：Copyable 键按正常复制能力交付，非 Copyable 需显式 move；不从 ref 位置隐式移出。保留旧 unsafe Entry 的合同，不引入新安全 Entry。

## ADR-030-28：object 不另设错误边界

修订 [规范 §6](specification-draft.md)。object 正常路径的类型始终为具体匿名名义类，而非根据字段中的 ! 推断 Result。字段初始化器的 !/? 按 v0.2.0 原有词法路由寻找 catch/orelse 或外层可传播函数；object 本身不拦截传播、不隐式解包、不引入独立可缺失或可失败类型。方法和 deinit 独立作为其原有函数边界。存储 !T/?T 字段本身不触发传播。

```vaqrin
func control() !void {
    var door = object {
        var light = emb.Led(15)!;
        var motor = emb.Servo(17)!;
    };
    // 使用 door 内公开方法操作设备。
}
```

具体设备操作应通过 object 的 pub method# 封装。正常构造和外层 catch 例见规范。每个字段求值一次并顺序提交，任何向外传播前按逆序清理已成功字段；未完成对象不运行自定义 deinit。清理发生在处理器或外层函数恢复前，源 move 不回滚。捕获整个对象初始化的 catch 后备须与左侧匿名类型相容或为 never（如 return reason）；另一词法 object 不同型。提前返回、缺失传播及错误传播遵循相同清理原则。不能仅把内部 ! 吞下自动生成 Result；需要可命名的失败结果时使用普通 class 的可失败 init。旧草案的末尾 }! 迁移为 };，而非改变 v0.2.0 catch 或 ! 合同。

## ADR-030-29：明确累加类型

保留 sum() 返回元素类型 T；新增 sum<R>() 显式指定累加类型，algo 与 Vec 使用同一规则。无默认泛型参数语法。两个入口区分泛型实参数量：无显式类型实参的 sum() 固定为 T，不从期望返回值猜 R；显式 sum<R>() 只选择泛型入口。先独立探针确认重载解析能表达此合同，若不支持，先补通用显式泛型实参数量消歧，或者独立评审替代命名；不为一个库函数加特殊推导。

```vaqrin
var values = coll.Vec<i32>(2000000000, 2000000000)!;
var total = values.sum<i64>(); // 4000000000
```

逐元素转换为 R 后，按逻辑顺序从 R 的零值累加；空表为 R 零值。首批仅支持内建整数和浮点类型。T→R 必须能精确表示 T 的全部有限值：同型、整数范围完整覆盖、f32→f64，以及整数有效位在目标浮点精度及指数范围内全可表示（例如 i32→f64），允许。i64→f64、u64→f64、i32→u32、f64→i32、f64→f32 不满足该通用合同，拒绝，即使实际输入恰好能表示；f32→f64 不承诺保留 NaN payload 位身份。显式转换或舍入留给调用方。转换、受检整数加法和原浮点运算保持既有语义；累加结果仍可能溢出，! 不被引入/吞掉，空表不放宽模板约束。验证 O0/O2 不重关联有可观察溢出的整数或改变规定的浮点累加顺序。

## ADR-030-30：按键排序方向归一

```vaqrin
pub enum SortOrder {
    Ascending,
    Descending,
}
```

公共目标为 algo.SortOrder。Vec 提供 sort#()、sort#(order)、sortBy#(compare)、sortByKey#(key)、sortByKey#(key, order)，同一比较合同下的 algo 自由函数对齐。不新增 sortByKeyDesc#；该名称仅存在旧 v0.3.0 草案，不是已发布 API。无默认形参，使用普通重载。共享算法和 SortOrder 所在模块须依赖无环；若 algo 包依赖 coll，则先将共享实现和类型下沉，公开 alias 使用同一类型身份，不让双方各自定义枚举。默认 Ascending。Descending 交换比较器参数的左右顺序，不取反布尔结果、不对数值取负、不在结果上 reverse。等价键两向均 false，普通排序不保证稳定；稳定排序仍通过现有 algo.stableSortBy。比较器/取键仍须严格弱序；浮点 NaN 不能默认为合法排序关系，需调用方提供能处理 NaN 的比较器。不新增缓存键、额外缓冲或比较器隐式解包。

## 语义审查和独立验收矩阵

| 现有规则/证据 | 冲突或风险 | 修订与验收 |
| --- | --- | --- |
| v0.2.0 的 ref/ref# 只绑定真实位置，普通 next# 返回值 | 同名方法或接口声明不能证明有效性 | 25：名义接口 + 来源验证；同名未实现、局部视图、只读来源、迭代中 reserve 负例；数组字段/Vec/别名正例；未知外部别名仍是原责任 |
| Vec.intoIter 静态消费入口 | 切片能力不提供消费资格 | 25：仅现有 Vec 适配，验证 move/提前退出清理，不要求自定义类支持消费 |
| Vec.clone 对 Copyable 使用普通复制 | 可观察行为变化，尤其自定义 clone 可失败 | 26：明确版本变更，保留旧版测试预期；新版本分别核对普通 copy 计数、core.clone/Vec clone/派生调用次数及异常清理 |
| owned 参数及 Map 指针失效 | 默认值可能提前构造；借用在结构变化后失效 | 27：保留实参求值、指针责任与双操作失败差异；命中工厂零调用、缺键候选回滚、命中编辑失败不回滚 |
| v0.2.0 catch/orelse 处理词法显式信号 | 旧 object 草案创建隐式 Result 边界 | 28：正常具体类型，与外层 signal/RAII 对齐；外层 catch/orelse、内层处理、store Result、错误/缺失传播、已 move 源与 deinit 计数 |
| 原普通累加按元素类型、泛型需独立推导 | 返回上下文推导及隐式窄化歧义 | 29：按显式泛型实参数量区分；矩阵拒绝有损转换，溢出和顺序不变 |
| algo.sortBy 比较器严格弱序及包依赖 | 反向比较取反会破坏相等关系；包循环 | 30：参数对调，唯一枚举身份，同一算法；等键、无符号边界、NaN 的显式比较、非复制元素、跨包导入与 O0/O2 |
| 学生成绩样例和聚合简写 | ref 不能交付非复制拥有值，平均数空表不可用 | 专题样例固定 3 科、sum<i64>()、直接借用及明确 move；排序与 clone 能力独立 |

以上是基于文档与源码签名的静态审阅，不是运行测试。所有新 API 仍须经过编译器探针、原有回归、独立正反例、O0/O2、安装包验证和故障注入。禁止改变 v0.2.0 测试 oracle 来掩盖新旧差异。
