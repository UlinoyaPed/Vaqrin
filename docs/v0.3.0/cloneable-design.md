# Cloneable：显式可失败克隆与迁移（ADR-030-18）

> [R14 错误处理修订](readability/errors.md) 更新了默认分配、显式分配器、克隆和输出的目标签名。下文保留旧方案供迁移对照，冲突处以 R14 提案为准。

> [ADR-030-19 首版范围](simplification.md)。第一批只交付能力、显式派生和 Vec；其余容器保持原行为。

状态：v0.3.0 设计目标，Pending 实施和验收。本文件不修改 v0.2.0 的 Copyable / Movable 语义，也不宣称当前工具链支持 Cloneable。基线 feature/v0.3.0 78ebf88e2a0f7d758ca023bbf982a47e3f425925（继承 dev adad2c3）。

## 1. 问题与决定

现行 Vec<T: Movable> 使用 #copy: disabled、独占 data/length/reserved/allocator，deinit 释放元素及缓冲。普通复制不可失败；Vec 深复制可能分配失败，因此不能通过隐式 copy 实现。现有 Vec.clone() !Self 仅在 meta.isCopyable<T>() 时提供，导致 Vec<Vec<i32>> 和持有 Vec 的 Student 无法通用克隆。保留现有 copy()/clone() 特殊成员（v0.2.0 specification-draft.md 的“特殊成员与生命周期操作”），新增静态内建能力 Cloneable，不引入虚表、动态类型擦除、GC、隐式 COW 或隐式分配。

- Copyable 保证普通值复制不可恢复失败；Cloneable 保证可从只读源显式构造等价的新值/所有者，允许返回错误；Movable 保证合法重定位。Copyable 蕴含 Cloneable，反向不成立。Movable 独立；克隆不额外授予移动、修改源或跨线程资格。
- Cloneable 的“独立”指新值拥有正确的资源所有权，源仍有效；不保证递归复制所有可达地址、不保证全局副作用回滚或物理存储不同。裸指针/视图复制地址/描述符且不延长寿命，string 复制共享不可变存储，Shared/Weak 复制共享引用计数。Vec 拥有独立元素槽。类型可定义更具体的显式 clone 合同。
- 不新增 clone 参数模式、隐式 clone 或 clone 失败转 panic 的默认路径。赋值、参数、容器 push、for、swap、move、copy 和解包规则保持原义。拥有值交付仍遵守 owned/in/mut/move/Value 规则；不能用 Cloneable 代替 Copyable 的隐式复制约束。
- Cloneable 与 Copyable/Movable 一样由编译器验证；不能靠 #implements: Cloneable 声称满足。Copyable 和公开安全的手写 clone 无需标注；首批结构派生必须显式申请，P2 的受限自动派生单列于 §7。

| 类型 | Copyable | Cloneable | Movable |
| --- | --- | --- | --- |
| i32、string | yes | yes | yes |
| Vec<i32> | no | yes | yes |
| Vec<Vec<i32>> | no | yes | yes |
| Student（显式派生） | no | yes | yes |
| GPIO 独占句柄、文件所有者 | no | no（除非明确安全的克隆合同） | 按原类型 |
| Shared<T> | yes | yes（共享，不是深拷贝 T） | 按原类型 |

## 2. 公共接口与选择规则

保留现有显式特殊成员的精确返回类型：

```vaqrin
pub clone() Self { ... }
pub clone() !Self { ... }
```

它必须是可访问的安全只读特殊成员，零普通参数，返回同一具体 Self 或 !Self；不能是 mut/move 接收者、普通同名 method/static func 或仅凭名称/返回类型匹配的接口。公开泛型能力要求可公开安全调用；private/unsafe clone 保留其自身的可见性与危险调用合同，不能据此获得公共 Cloneable。Copyable 类型即使存在非公开/unsafe clone，仍可通过正常 copy 满足 Cloneable，不能绕过隐藏成员。

新增统一入口（目标公共签名，实际 compiler intrinsic 使用内部名称）：

```vaqrin
pub func clone<T: Cloneable>(value: in T) !T
pub comptime func isCloneable<T>() bool
```

分别位于 core、meta。core.clone 的选择：有效的公开安全显式 clone 优先（Self 正常提升为成功 !T，!Self 原样返回）；否则 Copyable 使用正常复制；否则使用显式申请且验证通过的结构克隆。普通泛型代码不需要通过反射枚举成员，也不需要知道 concrete clone 的返回类型。选择在语义/实例化阶段确定；接收者及其表达式只求值一次、以 in 借用，不隐式 move。即使选定实现不可失败，core.clone 的静态返回类型仍为 !T。T 不必额外是 Movable；对于合法但不可移动的返回值，应按既有直接结果构造合同处理，不凭空引入 move；若现有结果 ABI 有限制，先验收该边界，不扩大移动权限或虚报支持。

```vaqrin
import (core, meta, coll)

func duplicate<T: Cloneable>(value: in T) !T {
    core.clone(value)
}

var v = coll.Vec<i32>(1, 2, 3)!;
var other = duplicate(v)!;
var number = core.clone(42)!;
```

具体类型的现有 .clone() 调用不经过强制结果包装，原来的 Self/!Self 保持不变。显式派生成功的非 Copyable 数据类提供 pub clone() !Self；Copyable 标量/类无显式 clone 时，使用 core.clone 即可，不给每个类型强行注入普通 .clone() 成员。仅 T: Cloneable 的泛型体首版使用 core.clone(value)，不承诺 T.clone() 或 value.clone() 的具体返回类型推导；泛型能力与普通方法查找独立，避免用现有 clone 返回签名制造不合法的伪接口。

## 3. 显式结构派生

```vaqrin
class Student {
    #derive: Cloneable
    pub var id: i32;
    pub var name: string;
    pub var scores: coll.Vec<i32>;
}
```

P0 中，无合法手写 clone 且非 Copyable 的普通数据 class，只有显式申请才可获得结构克隆。自定义 init/deinit/copy、同名特殊成员、不可克隆字段、已知自引用、特殊资源或布局拒绝派生。单有 `#copy: disabled` 不证明不可克隆，也不证明可克隆；它仍禁止普通复制，独占资源不得靠结构复制伪造第二个所有者。手写安全的公开特殊成员是具备自定义不变量时的出口。

派生在定义类型内按字段声明顺序逐一调用 `core.clone`，包括自定义 clone 的 Copyable 字段；不重跑默认值，不读取未初始化字段。目标字段失败时已构造部分逆序析构，完整目标 deinit 不运行，源仍有效；不承诺撤销外部副作用。诊断给出实际不满足条件的字段路径。递归派生、非 Copyable tuple/array/Optional/Result/enum 的通用派生、匿名对象派生与 Box 深克隆后续独立验收；存在既有复制或公开安全 clone 的具体类型不受暂缓项影响。

## 4. Vec 与兼容性

按 ADR-030-26，首批扩展 `Vec<T>.clone() !Self` 的可用范围，不改签名或 allocator。对所有 Cloneable 元素逐项调用 `core.clone`，包括存在公开安全自定义 clone 的 Copyable 元素；和派生字段使用同一选择顺序，不宣称统一深克隆所有可达资源。v0.2.0 的普通复制路径是明确的版本差异：旧程序的副作用、失败和调用次数可能变化。旧逐项普通复制可以使用 Vec.fromSlice(v.asSlice())!（默认分配器允许时）或显式用同一 allocator 构造目标并普通 push#；首版不新增第二个克隆方法。详见 [一致性修订与语义审查](semantic-review.md)。

只处理已初始化元素；结果保有独立元素槽、源 allocator 与逻辑顺序。中途失败清理部分结果。原本按值索引、遍历或复制需要 Copyable 的接口不更改。[遍历和排序](vec-ergonomics.md) 单独验收，不给操作附加 Cloneable 条件。VecDeque、FixedVec、FixedDeque 的条件成员和 Map/Set 的键约束见[其他容器审查 §4](collections-design.md)。保留旧 API，不因新能力降低原有约束。Box 深克隆另议。

### 4.1 嵌套克隆与失败路径

```vaqrin
var rows = coll.Vec<coll.Vec<i32>>();
rows.push#(coll.Vec<i32>(1, 2)!)!;
var backup = rows.clone()!;
backup[0][0] = 9;
```

原表首项仍为 1。外层有独立的元素槽，第一行拥有独立的整数缓冲。对显式派生的 Student，`stus.clone()!` 逐项克隆 Student，name 允许共享不可变存储，修改副本的 scores 不得影响原表。排序、读写借用和消费迭代不触发 clone。

将 [Vec.clone](../../stdlib/coll/vec.vqr) 的可用条件由 isCopyable 扩展为 isCloneable。按源分配器和长度一次预留目标空间，从只读源按下标递增构造。所有元素通过 in 读取并执行 core.clone，不先按值取出；无手写 clone 的 Copyable 元素在实例化阶段选择普通复制。内层 Vec 各自保留自己的分配器。每成功放入一项才增加目标长度。第 k 项失败先清理该项的未完成构造，再逆序释放前 k−1 项和目标缓冲，保留原错误。源有效，禁止为失败重试而移动或重复克隆同一项。

## 5. 编译器、反射、递归及效果

- 在现有 Copyable/Movable 识别、能力约束、comptime 查询、泛型实例化、special-member 解析与缓存中加入 Cloneable。core.clone 由语义 intrinsic / canonical 特殊成员 lowering 实现，禁止名字伪造；meta.isCloneable<T>() 与泛型约束共用能力判定，避免两套规则。普通函数体不得反向推断额外公开约束。先确定特化后的 clone 签名及权限，再生成调用；不以“试编译失败再回退 copy”决定语义。显式 clone 的函数体独立类型检查，不以声明存在替代合法性。更新 LSP、诊断、文档、符号及编译/包缓存格式；旧摘要失效重建，避免混用新旧库。
- 首版检测结构能力推导环并给出依赖链诊断；不把“正在求值”当作 true。合法间接递归的通用能力求解后续处理，现有手写 clone 的签名检查与函数体检查仍分开。
- 合成结构克隆复用现有完整表达式、初始化、partial cleanup 与特殊成员 lowering；失败时不得复制或销毁源字段。禁止生成不合法的 move、读取未初始化槽或绕过不可移动返回约束。普通类型查询不执行 clone；运行期只有实际调用才复制/分配。
- 与 v0.3.0 效果推导集成：Cloneable 自身不保证 NoHeap/NonBlocking/InterruptSafe；按实际选中的 copy/clone、分配器、字段、失败回滚与析构推导。泛型仅有 Cloneable 不可假设无堆；固定容器的元素 clone 也可能分配。Copyable 保证无可恢复失败但不直接证明无堆。无需 v0.3.0 的 type 元值、record 或 SDK 先实现才能启用普通 class/Vec 克隆。

## 6. 验收

- 保留原 API 正反例。检查 i32/string、公开手写 clone、private/unsafe clone、meta 查询与泛型能力一致；不能因实例化失败再静默退回复制。
- `Vec<Vec<i32>>` 和显式派生 Student 成功；P0 未派生、无显式 clone 的非 Copyable Student 拒绝克隆，仍允许排序和借用。保留 v0.2.0 对照；v0.3.0 计数器验证 Vec 与派生 class 一致选择公开手写 clone，普通 copy/赋值/按值遍历不调用 clone；覆盖 Copyable 自定义可失败 clone 的原错误和清理。
- 在每个分配点注入错误：源仍可读，目标已构造部分恰好逆序析构一次；不改变既有 move/隐式 copy；验证嵌套 Result 的内层错误值不会误成为外层克隆错误。
- 结果 ABI 不支持直接构造的场景必须明确诊断，不偷偷授予移权。保留跨包、缓存及 O0/O2 一致性验证。

## 7. 受限自动派生（ADR-030-22，P2）

P2 扩展结构派生的准入条件，独立验收后才取代 P0 的显式申请要求。调用仍须显式写 clone，普通赋值不分配。保持手写公开安全 clone、普通 copy、结构克隆的顺序。显式 `#derive: Cloneable` 继续可用，作用是要求编译器在声明或具体实例处验证承诺。

- 自动候选限可聚合初始化的普通命名数据类，全部存储字段公开，字段类型逐一可公开安全克隆，允许普通业务方法。首批自动推导覆盖标量、string、满足条件的 Vec 和可证明满足本规则的数据类组成的有限嵌套。对泛型按完整实例检查，无证据时不反推额外公开泛型约束。
- 有自定义生命周期或 clone 声明、显式禁用 copy、私有存储、裸指针或借用视图、特殊布局、资源型字段或递归依赖时，不推导新的自动结构克隆能力。以上限制只约束新增的自动候选，不删除已有 copy 或手写 clone。不能通过自动派生绕过 private 或 unsafe 成员。
- 自动候选验证成功后获得和显式派生相同的公开 clone、能力查询与回滚路径。普通候选不合格时允许类本身存在，在请求克隆时报告字段路径。显式要求派生却不合格时必须诊断。外部包按定义包导出的能力摘要判断，不在不同调用点各自猜测。
- 对照 P0 与 P2：§3 的 Student 去掉派生标记后，P0 拒绝克隆，P2 允许；两者都允许排序。以含不可克隆设备、显式禁用 copy、含私有存储的非 Copyable 类为反例。修改字段、跨包重建、旧缓存失效、能力约束参与重载和新增同名成员冲突都需回归。若自动派生改变已有合法调用的选择，先解决兼容性，再默认启用。

未改动编译器或标准库实现，以上均待验收。
