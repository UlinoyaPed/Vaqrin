# Cloneable：显式可失败克隆与迁移（ADR-030-18）

> [ADR-030-19 简化提案（待确认）](simplification.md)　§2–4 的隐式派生和组合规则有修订提案。旧容器 API 保留兼容行为。

状态：v0.3.0 设计目标，Pending 实施和验收。本文件不修改 v0.2.0 的 Copyable / Movable 语义，也不宣称当前工具链支持 Cloneable。基线 feature/v0.3.0 78ebf88e2a0f7d758ca023bbf982a47e3f425925（继承 dev adad2c3）。

## 1. 问题与决定

现行 Vec<T: Movable> 使用 #copy: disabled、独占 data/length/reserved/allocator，deinit 释放元素及缓冲。普通复制不可失败；Vec 深复制可能分配失败，因此不能通过隐式 copy 实现。现有 Vec.clone() !Self 仅在 meta.isCopyable<T>() 时提供，导致 Vec<Vec<i32>> 和持有 Vec 的 Student 无法通用克隆。保留现有 copy()/clone() 特殊成员（v0.2.0 specification-draft.md 的“特殊成员与生命周期操作”），新增静态内建能力 Cloneable，不引入虚表、动态类型擦除、GC、隐式 COW 或隐式分配。

- Copyable 保证普通值复制不可恢复失败；Cloneable 保证可从只读源显式构造等价的新值/所有者，允许返回错误；Movable 保证合法重定位。Copyable 蕴含 Cloneable，反向不成立。Movable 独立；克隆不额外授予移动、修改源或跨线程资格。
- Cloneable 的“独立”指新值拥有正确的资源所有权，源仍有效；不保证递归复制所有可达地址、不保证全局副作用回滚或物理存储不同。裸指针/视图复制地址/描述符且不延长寿命，string 复制共享不可变存储，Shared/Weak 复制共享引用计数。Vec 拥有独立元素槽。类型可定义更具体的显式 clone 合同。
- 不新增 clone 参数模式、隐式 clone 或 clone 失败转 panic 的默认路径。赋值、参数、容器 push、for、swap、move、copy 和解包规则保持原义。拥有值交付仍遵守 owned/in/mut/move/Value 规则；不能用 Cloneable 代替 Copyable 的隐式复制约束。
- Cloneable 与 Copyable/Movable 一样由编译器验证；不能靠 #implements: Cloneable 声称满足。无需为普通用户类增加重复标注。

| 类型 | Copyable | Cloneable | Movable |
| --- | --- | --- | --- |
| i32、string | yes | yes | yes |
| Vec<i32> | no | yes | yes |
| Vec<Vec<i32>> | no | yes | yes |
| Student（下面的普通聚合） | no | yes | yes |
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

分别位于 core、meta。core.clone 的选择：有效的公开安全显式 clone 优先（Self 正常提升为成功 !T，!Self 原样返回）；否则 Copyable 使用正常复制；否则使用合法的自动结构克隆。普通泛型代码不需要通过反射枚举成员，也不需要知道 concrete clone 的返回类型。选择在语义/实例化阶段确定；接收者及其表达式只求值一次、以 in 借用，不隐式 move。即使选定实现不可失败，core.clone 的静态返回类型仍为 !T。T 不必额外是 Movable；对于合法但不可移动的返回值，应按既有直接结果构造合同处理，不凭空引入 move；若现有结果 ABI 有限制，先验收该边界，不扩大移动权限或虚报支持。

```vaqrin
import (core, meta, coll)

func duplicate<T: Cloneable>(value: in T) !T {
    core.clone(value)
}

var v = coll.Vec<i32>(1, 2, 3)!;
var other = duplicate(v)!;
var number = core.clone(42)!;
```

具体类型的现有 .clone() 调用不经过强制结果包装，原来的 Self/!Self 保持不变。自动合成的非 Copyable 数据类提供 pub clone() !Self；Copyable 标量/类无显式 clone 时，使用 core.clone 即可，不给每个类型强行注入普通 .clone() 成员。仅 T: Cloneable 的泛型体首版使用 core.clone(value)，不承诺 T.clone() 或 value.clone() 的具体返回类型推导；泛型能力与普通方法查找独立，避免用现有 clone 返回签名制造不合法的伪接口。

## 3. 自动结构克隆

规则使用实际实例化后的成员和类型能力，而不是源 AST 字段名、是否含指针或 LLVM 优化结果。

1. 对有合法公开安全 clone 的类型使用其合同；Copyable 回退为 copy，不自动改变 copy 语义。
2. 对没有显式 clone 的非 Copyable 普通数据 class，若无自定义 init/deinit/copy 特殊成员、无显式 #copy: disabled、无显式禁止移动或其它特殊拥有存储/资源合同、且每个实际拥有字段都 Cloneable，可合成 pub clone() !Self。允许普通方法、接口、私有字段；在定义类型自身权限内生成，不开放反射或调用者访问私有字段。普通字段的声明默认值不重复求值。显式 #copy: disabled 作为保守的资源所有权标记阻止这一自动派生；手写公开 clone 仍合法。不新增 #clone 属性作为首版前置。无法安全自动生成时，提供手写 clone；不得只因有可复制指针/整数就复制独占资源。实际成员查找冲突或已有私有/unsafe clone 时，不合成同名成员，也不让既有合法类声明突然报错；在 Cloneable 使用处说明原因。
3. 普通结构 record、非空 tuple、定长数组、Optional、Result、枚举的数据载荷依据组成类型递归推导；同样禁止复制未初始化槽、借用目标或运行期类型元数据。Optional 只克隆 present 载荷，Result/枚举保留原分支，只克隆活跃载荷；若原 Result 为 error，则克隆成功仍保留内层 error，不能误作外层克隆失败。零长度数组不得实际求值元素克隆；能力按元素类型保守确定，避免 N 特例改变约束。Copyable 成员沿用普通复制（见第 4 节），其余成员调用 core.clone。
4. v0.3.0 的 object 与合成普通 class 共用判定；record 使用结构规则。静态 param 不生成运行期字段，保持具体类型绑定；合法动态 param 复制现有不可重绑定的纯值而不重新运行绑定/默认表达式。若存在自定义 init、设备资源或特殊状态，则显式 clone 或拒绝，不重新 acquire 设备。包含物化借用/视图的值仍受原借用来源、逃逸、可移动性检查；clone 绝不延长借用或自动修复指向旧 self/字段的指针。已知内部自引用不能通过自动克隆绕过，未知裸指针目标仍由类型合同负责。
5. 字段按声明/存储语义顺序构造一次；发生错误，逆序释放已经成功构造的目标字段和活跃临时；未初始化字段、完整目标对象 deinit 不执行。源的所有权不改变，不保证用户 clone 的外部副作用被回滚。成功后目标按正常 RAII 管理。对于具备不变量的类，用户手写 clone 调用合法 init/构造路径；不允许通用反射绕开构造或隐私。

```vaqrin
class Student {
    pub var id: i32;
    pub var name: string;
    pub var scores: coll.Vec<i32>;
}

var backup = stus.clone()!; // stus: Vec<Student>
var single = core.clone(stus[0])!; // in 借用元素位置，不复制 Student
```

Student 自动合成的语义等价于下述手写版本（不重复执行字段默认值）：

```vaqrin
pub clone() !Self {
    Self{
        id: id,
        name: name,
        scores: core.clone(scores)!
    }
}
```

如 Student 日后引入独占文件/设备字段，则不能自动获得 Cloneable，诊断应指向 Student.scores 等实际失败路径（若 scores 合法则指向真正不满足的字段）。若需要特殊克隆，可提供手写 clone，例如复制分数但按业务合同新建独立资源，不能默认重复占用硬件。

## 4. 标准库迁移与兼容政策

不要全局把 Copyable 文本替换为 Cloneable。仅显式克隆/复制构造 API 改动，原本按值返回、读副本、隐式复制、回调/索引/比较的真实 Copyable 约束保留。复合结构的默认克隆与现有容器合同采用“可 Copyable 的成员/元素正常 copy，否则 core.clone”的规则：保留现有元素副本语义、固定容器不可失败签名以及已有 Copyable 自定义 clone 不被容器突然执行的行为。直接 core.clone(x) 仍优先显式 clone；用户需要对 Copyable 元素采用不同自定义 clone 策略时，可显式遍历调用 core.clone/具体 clone 构造新容器。类型的 clone 合同应明确这一组合语义，不宣称无条件递归深拷贝。后续若新增可指定元素克隆策略的 API，独立设计而非迁移时隐式改变。

### 第一批：Vec / VecDeque / FixedVec / FixedDeque

Vec 保持类约束 T: Movable 和 #copy: disabled；仅将 clone 的条件从 meta.isCopyable<T>() 放宽为 meta.isCloneable<T>()，clone 保持 !Self。依然沿用相同 allocator（包括自定义 allocator）、预分配 length、原顺序构造独立槽；不复制整个 reserved 空间或内部指针，不读取未初始化内存。用只读切片/iterRef 避免对 T 的隐式按值遍历。每个成功的新值直接交付 owned push；中途错误由部分结果 RAII 清理。空 Vec clone 不需要分配元素缓冲，仍保留 allocator 合同。原 allocator 的寿命、目标平台可用性、错误码与失败传播不变。概念实现：

```vaqrin
comptime if meta.isCloneable<T>() {
    pub clone() !Self {
        var result = switch allocator {
            null => Vec<T>.withCapacity(length)!,
            some(owner) => Vec<T>.withCapacityAndAllocator(length, owner)!,
        };
        var source = asConstSlice();
        for i in usize(0)..source.len() {
            comptime if meta.isCopyable<T>() {
                result.push#(source[i])!;
            } else {
                result.push#(core.clone(source[i])!)!;
            }
        }
        move result
    }
}
```

VecDeque 同理，按逻辑顺序而不是物理环形位置克隆，保持 !Self。源码中 VecDeque、FixedVec、FixedDeque 的 clone 有 “Requires T: Copyable” 注释但不都由显式 comptime guard 包裹；迁移时统一加实际能力 guard，避免实例化时在函数体内才报复制错误。

FixedVec/FixedDeque 保持既有 Copyable 元素分支 pub clone() Self（不需要新增 !）；仅 Cloneable 非 Copyable 元素增加互斥 comptime 分支 pub clone() !Self。固定容量不意味着成员 clone 不分配或不失败。按有效长度/逻辑顺序克隆；容量充足由内部不变量保证，push 拒绝分支按已有 invariant 处理并正确销毁返回的元素；不可读取未初始化或空闲槽。不允许因返回类型不同进行普通重载，互斥编译期分支只暴露一个签名。core.clone(fixed)! 对两种实例返回统一的 !T。

### 第二批：其他集合和拥有包装

- LinkedList：按逻辑节点顺序新建节点，禁止复制节点链接、游标或地址；T Cloneable 时提供 !Self，保持 allocator/失败清理合同。
- HashMap/HashSet/BTreeMap/BTreeSet：当前没有通用 clone 特殊成员的实例先审计；仅 K/V 或 T Cloneable 且容器原有键/比较合同满足时提供显式 clone。复制键必须保持原抽象相等/排序/哈希合同，不重用内部桶、墓碑、节点指针、Entry 或迭代器。原 hasher/comparator、allocator 及状态按各自资源合同重建；无法合法复制策略时拒绝或暂缓。逐个插入及失败清理，覆盖重复键/碰撞/空树；不把无条件 Copyable 约束加到整个容器。
- ^T（Box）：独占资源不变；拟由编译器提供 core.clone 支持，在 T Cloneable 且现有 Box 构造/分配及目标平台合同允许时分配新的 Box，克隆载荷，失败清理；不偷偷共享指针。暂不新增语法或任意图深拷贝。
- Shared/Weak/string/裸指针/切片：保留原 Copyable 与共享/借用行为；现有 Shared/Weak clone() Self 不改。MaybeUninit、ManuallyDrop、ScopeGuard、文件/网络/任务句柄、设备、锁守卫、迭代器不因其字段可复制就自动获得 clone，除非公开安全合同明确成立。独占设备特别不得调用隐式资源获取。其它标准包按实际合同审计。
- 现有 fromSlice/filled、get/first/last、iter、splice、retain、map 取值等依靠普通 Copyable 的 API 不机械放宽。若要支持 Cloneable 元素，新增明确命名（如 fromClonedSlice/fillCloned）与显式 !，独立评审必要性，非本次迁移必需。

## 5. 编译器、反射、递归及效果

- 在现有 Copyable/Movable 识别、能力约束、comptime 查询、泛型实例化、special-member 解析与缓存中加入 Cloneable。core.clone 由语义 intrinsic / canonical 特殊成员 lowering 实现，禁止名字伪造；meta.isCloneable<T>() 与泛型约束共用能力判定，避免两套规则。普通函数体不得反向推断额外公开约束。先确定特化后的 clone 签名及权限，再生成调用；不以“试编译失败再回退 copy”决定语义。显式 clone 的函数体独立类型检查，不以声明存在替代合法性。更新 LSP、诊断、文档、符号及编译/包缓存格式；旧摘要失效重建，避免混用新旧库。
- 有限的递归类型图（如 Node 含 Vec<Node>）需要区分非法无限大小布局与合法间接拥有边。对合法有限实例图的结构/容器依赖求能力 SCC 的最大不动点：满足所有非递归边、有效显式实现与结构条件，递归边只可经合法有限布局的容器/Box 等间接拥有路径；任何明确不满足的叶子传播 false。禁止用“正在求值即 true”覆盖未满足条件，禁止以泛型展开无穷或预算超限冒充能力成立。显式 clone 的签名确认和函数体检查分阶段，递归调用按普通规则检查；错误路径给出字段/容器依赖链。可先验收无环情况再实现有限递归，递归未实现时明确诊断，不伪报 Cloneable。
- 合成结构克隆复用现有完整表达式、初始化、partial cleanup 与特殊成员 lowering；失败时不得复制或销毁源字段。禁止生成不合法的 move、读取未初始化槽或绕过不可移动返回约束。普通类型查询不执行 clone；运行期只有实际调用才复制/分配。
- 与 v0.3.0 效果推导集成：Cloneable 自身不保证 NoHeap/NonBlocking/InterruptSafe；按实际选中的 copy/clone、分配器、字段、失败回滚与析构推导。泛型仅有 Cloneable 不可假设无堆；固定容器的元素 clone 也可能分配。Copyable 保证无可恢复失败但不直接证明无堆。无需 v0.3.0 的 type 元值、record 或 SDK 先实现才能启用普通 class/Vec 克隆。

## 6. 迁移顺序与验收

1. **基线审计**：冻结现有 copy/clone/移动与错误 oracle，列出所有标准库特殊成员和 Copyable 约束的实际用途；确认有效签名、可见性、条件成员、Copyable/Movable 的类型身份及原诊断。保留原调用源码与 Self/!Self 合同。
2. **能力核心**：先测试 primitive/string、Copyable + 自定义 clone、私有/unsafe clone、不可复制显式 clone、仅 Movable 资源、泛型约束/反射一致；实现 core.clone 和 meta.isCloneable，正反用例覆盖直接/间接/跨包实例、结果 ABI、名称冲突。显式 clone Self 与 !Self 的原有调用都继续通过。
3. **结构派生**：普通数据 class、tuple、array、枚举、Optional/Result，生成安全的 clone 和字段级诊断；验证 partial RAII、非 Copyable 不被隐式复制、构造器/析构器/显式 #copy disabled 不被自动绕过、默认值不重跑、借用/自引用逃逸、非 Movable 合法边界、private 字段。新增 record/object/param 在各自实现后组合测试。递归节点与不满足叶子、非法递归布局、实例化预算独立验收。
4. **核心容器**：迁移 Vec/VecDeque/FixedVec/FixedDeque；检查 Vec<Vec<i32>>、Vec<Student>、clone 后相互修改独立，原普通 copy 拒绝，move 不 clone、push 不隐式 clone、get/iter 等旧 Copyable 约束保持；自定义 allocator、空/满/环绕、失败恢复与 drop 计数，固定容器旧 clone() Self 无 ! 代码保持。
5. **第二批与审计**：逐类型迁移 LinkedList、Map/Set、Box 等，资源所有权与策略语义逐个验收；更新标准库说明、迁移指南与示例。若需新 API 单独列出，不静默改变原有按值语义。NoHeap/ISR 等效果组合在效果主线可用后验收。
6. **发布门槛**：所有旧测试 + 新正反编译、宿主 O0/O2、RAII 事件计数、逐分配点故障注入、实际 allocator、跨包/增量缓存和工具支持；比较 move/copy/clone 生成 IR，确认没有隐式分配、动态分派或额外复制。失败注入要求源保持有效、目标已构造字段恰好析构一次、无重复释放/泄漏；非 Copyable 的自赋值、借用、资源和隐式参数错误不被绕过。记录实际证据，未执行项保持 Pending。

本 ADR 只确定设计和迁移合同；尚未更改编译器、标准库实现或 CI，所有代码为目标示例。保持 v0.2.0 基线及历史规范不变。
