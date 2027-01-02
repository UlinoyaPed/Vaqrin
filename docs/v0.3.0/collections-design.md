# 关联容器与序列容器审查（ADR-030-23）

> [R14 错误处理修订](readability/errors.md) 更新了默认分配、显式分配器、克隆和输出的目标签名。下文保留旧方案供迁移对照，冲突处以 R14 提案为准。

基线为 `feature/v0.3.0` 的 `fea6c440`，按源码、[ADR-013](../v0.2.0/stdlib-api-v2.md) 和[现有回归用例](../../compiler/tests/coll_acceptance.py)交叉检查。下文标明现状和候选改动。新增能力均待实现与验收，不改变 v0.2.0 的语言或发布条件。

面向调用者的新入口见 [ADR-030-24 关联容器 API](associative-api.md)。该提案沿用本文的既有操作语义，单列默认构造、计数、分组及首次保留。

## 1. HashMap 和 BTreeMap

### 现有的计数与分组

```vaqrin
import (coll)

func countKeys(keys: []const i64) !coll.HashMap<i64, i64> {
    var freq = coll.i64Map<i64>();
    for key in keys {
        ref# count = *freq.getOrInsertPtr#(key, 0)!;
        count++;
    }
    move freq
}
```

在分组函数里同样可以用 `coll.i32Map<coll.Vec<i32>>()` 分组。下面两行在每次处理一条记录时执行。先取组，再向组内追加，不复制 Vec。组内分配失败时，已经插入的新空组仍存在，两次调用不构成事务。

```vaqrin
ref# group = *groups.getOrInsertWithPtr#(id, () => coll.Vec<i32>())!;
group.push#(score)!;
```

- [HashMap](../../stdlib/coll/hash_map.vqr) 和 [BTreeMap](../../stdlib/coll/btree.vqr) 的 `get(k)` 仅在 V 可复制时返回 ?V。`getPtr(k)` 与 `getPtr#(k)` 分别返回 ?*const V 与 ?*V。K 可以是不可复制的借用实参。查询不分配默认值、不隐式插入、不触发 clone。v0.2.0 的部分迁移记录还写着 get/get# 返回指针，当前以 ADR-013 和声明为准。
- HashMap 的 `getOrInsertPtr#` 总是取得键和初始值；命中时保留表内键值并清理未用输入。`getOrInsertWithPtr#` 的工厂只在缺键时调用一次，但插入分配仍可能失败。当前在缺键时会再次计算哈希并查找。不得缓存跨工厂调用、扩容或重排的裸槽地址。优化探测次数需独立测量。
- `insert#` 取得 K 和 V 的所有权，错误、新增、替换是三种结果。替换时两个 Map 都写入新键和新值，释放旧键并返回旧值。remove# 取回值，removeEntry# 取回整对。HashMap 的 `entry#` 是 unsafe，终结操作会取走查询键，不将其包装成可任意保存和重复使用的安全句柄。
- HashMap 的 capacity 是桶数。当前 8 个桶的负载门槛为 7 项，删除标记过多时即使桶数不增长也会重建。因此不能把 `capacity() - len()` 当作不重排的保证。hash 与 equals 必须一致；BTreeMap 以严格弱序比较，两向都不小于表示等价。

### 重复键有可观察行为

用只按 id 比较的键，依次提交 (7, "A")、(7, "B")。哈希也只使用 id。

| 第二次操作 | 返回或取得 | 容器最终保留 |
| --- | --- | --- |
| Map.insert#，值从 10 改为 20 | 成功并返回旧值 10 | B 和 20 |
| HashMap.getOrInsertPtr#，初始值 20 | 指向现有 10 的地址 | A 和 10 |
| Set.insert# | 成功并返回 false | B，长度仍为 1 |
| 随后用同 id 的查询键执行 Set.take# | 取出 B | 空集 |

保留这些既有行为，不能把重复 Set 插入当成没有副作用。若应用需要保留首次提交的代表值，使用 ADR-030-24 提议的 insertIfAbsent#。不可通过可写指针改变键或 Set 元素中参与哈希、相等、排序的内容。

### 建议补齐的入口

1. BTreeMap 增加与 HashMap 同签名的 `insertPreserving#`，复用 InsertResult 的 Inserted、Replaced(oldValue)、Failed(reason, key, value)。普通 insert# 的返回类型保持原状。B 树沿途可能已分裂节点，错误时要求映射内容和长度不变、输入所有权可回收，不保证节点地址或树形不变。
2. BTreeMap 补齐 `getOrInsertPtr#` 与 `getOrInsertWithPtr#`。先查命中再规划缺键插入，禁止为已有键分裂满根或执行工厂。比较器决定等价，返回最终槽位。工厂采用现有非失败签名，回调不可重入修改容器。
3. HashMap 目前只有只读条目迭代和 keys/values 投影；BTreeMap 已有 iterMut#。补齐 HashMap 的可写值迭代，键仍为 *const K。两个 Set 只提供只读元素遍历。保留现有迭代入口的错误包装，不能因当前实现没有分配就移除调用点的 !。

## 2. 借用遍历提案

目标是在循环体内使用原值。以下为已导入 fmt 的函数体片段，采用候选语法，未修改稳定文法。

```vaqrin
for ref key, ref value in freq {
    fmt.println("{} {}", key, value)!;
}

for ref key, ref# value in freq {
    value += 1;
}

for ref key in seen {
    fmt.println("{}", key)!;
}
```

作为 [Vec 遍历](vec-ergonomics.md) 的独立扩展，仅向 iteration-binding 增加 map-binding 备选。保持既有单元素 ref/ref# 与普通元组解构不变。

```ebnf
map-binding = "ref", identifier, ",", "ref", [ "#" ], identifier ;
```

- 每个绑定对应实际槽位。先确定集合位置，再按已解析的能力选择适配，不靠类型拼写和方法同名猜测。只对可直接提供合法位置的容器开放。一般 next 返回的临时二元组不能为元素提供稳定位置。
- 借用循环使用无分配、不可失败的内部桶扫描或树游标。不能静默解包 `iterRef()!`；如果目标实现无法满足此前提，继续用显式迭代器。保留显式指针迭代器的原元素类型。HashMap 遍历顺序不保证，跳过空桶和删除标记；BTreeMap 按比较器次序，range 的上下界为左闭右开。
- 集合只求值一次。只读来源不能取得可写值，任何来源都不能取得可写键或可写 Set 元素。每轮仅允许原位写回当前值。遍历中禁止结构性修改、整体替换或移动源，已知冲突定位到修改处。别名不延长容器寿命。未知指针来源沿用既有责任，不引入全局排他检查。
- 不为 Map 增加缺键自动插入的下标，不把可失败访问伪装成位置。消费遍历单独验收。BTreeMap 已有 intoIter，HashMap 不能靠复制键值对伪造消费迭代。

## 3. 其他容器的边界

| 当前类型 | 源码观察 | 迁移目标或限制 |
| --- | --- | --- |
| [FixedVec](../../stdlib/coll/fixed.vqr) | 已有 asConstSlice 与 asSlice#，push 返回 PushResult | 复用 ADR-030-25 连续来源接口并验证借用来源；补只读 asSlice，保留 asConstSlice。满容量归还原值，不要求堆分配 |
| [VecDeque、FixedDeque](../../stdlib/coll/deque.vqr) | 环形槽位，已有双向迭代器。动态版两端有 Preserving，定长版返回 PushResult | 按逻辑顺序借用，不为连续切片而搬移。容量 0、绕回、交错取首尾均须验证 |
| [LinkedList](../../stdlib/coll/linked_list.vqr) | 按位置查找要走节点。append 还需转交所有权表并更新节点索引 | 遍历沿链接单次前进，禁止按下标反复读取造成平方级开销。拼接不承诺常数时间 |
| [Stack、Queue](../../stdlib/coll/adapters.vqr) | 栈用 push/pop，队列用 enqueue/dequeue。均有保留输入的追加写法 | 保留旧调用。若落实 ADR-013 的 Queue.push/pop，转发同一 FIFO 实现，连同 preserving 成对补齐 |
| [BinaryHeap / PriorityQueue](../../stdlib/coll/adapters.vqr) | peekPtr 只读。replaceTop 会恢复堆序。intoSortedVec# 会排空原堆，原对象仍可用 | 禁止可写堆顶和可写遍历。保留旧签名，区分排空与消费；最小堆升序、最大堆降序 |
| [PersistentVec / Map / Set](../../stdlib/persistent/persistent.vqr) | 更新构造新版本，旧迭代器保留快照。Map.getPtr、containsKey 等仍用指针键，get 按 in 查询 | 保留版本共享和原有 Copyable 边界。键查询向 in 迁移前审计原指针实参，不让指针类型的键产生歧义 |

普通插入、保留输入的插入以及定长容器的满容量返回分别验收。不能把 Full(value) 或 Failed(reason, value) 折叠成布尔值。FixedVec 与 FixedDeque 的 insert 在索引非法且同时满容量时，先报告索引错误并归还 value。动态 push 失败不自动恢复已移动的局部变量。

## 4. Cloneable 可用性审查

[Vec](../../stdlib/coll/vec.vqr) 的 clone 放在 `comptime if meta.isCopyable<T>()` 内。FixedVec、FixedDeque 和 VecDeque 在当前源码里仅用注释注明需要 Copyable，方法体仍从元素指针按值读取。不能仅看到成员签名就把所有实例报告为 Cloneable。此处是待验证的能力判定风险，尚无编译器误判的运行证据。

| 阶段 | 规则 |
| --- | --- |
| P0 核验 | 独立检查容器可实例化、成员可用、meta 查询、泛型约束和真实调用。对缺少复制能力的元素，不能因 clone 不成立而拒绝合法的 push、借用或 pop |
| P1 对齐 | 把现有仅允许复制的实现以可验证条件提供。保留 FixedVec/FixedDeque 的 Self、VecDeque 的 !Self、原有分配器和复制语义。如果旧程序依赖声明可见性，先记录兼容差异 |
| 后续扩展 | VecDeque 可对非 Copyable 且 Cloneable 元素按逻辑顺序显式克隆，失败回收已初始化部分。定长容器不能在 Self 签名内吞掉元素克隆失败，另行审定可失败入口 |

ADR-030-26 的 Vec 逐元素统一 core.clone 不改变本节其他容器已发布的复制/克隆入口；后续扩展时分别审查返回类型与版本行为。Map、Set、堆、链表和持久容器不因字段可克隆就自动获得结构派生。对 Map/Set 的新副本，必须先证明新键保持等价、哈希与排序关系，保留比较器、哈希配置和分配器，避免复制桶、裸游标或节点指针。仅凭 K 满足 Cloneable 无法证明这些性质。本轮不授予通用 Map.clone。

## 5. 验收清单（Pending）

沿用[容器运行验收](../../compiler/tests/coll_acceptance.py)和[源码审计](../../compiler/tests/coll_static_audit.py)，新增独立正反例。不得通过放宽旧断言接受新增接口。分别记录编译诊断、宿主 O0/O2 行为、安装包和分配失败证据。

| 场景 | 可独立验证的结果 |
| --- | --- |
| 计数输入 2、7、2、2 | 长度 2，键 2 为 3，键 7 为 1，查询缺键不改变长度。同编号追加两项成绩只创建一个组 |
| 强制相同哈希，依次插入 A、B，移除 A 后替换 B | 探测越过删除标记，B 只有一项且返回原值。重新散列前后以键值集合比较，不比较遍历顺序 |
| 等价键 A/B | 按 §1 表分别检查实际保留对象、返回值、旧键与未使用输入的析构次数，Set 用 take 校验 |
| 命中与未命中 | 命中时惰性工厂调用 0 次，缺键时 1 次。已有 7 项的满根树 getOrInsert 命中不申请新节点 |
| 故障注入 | HashMap 扩容和 BTreeMap 分裂各个分配点失败。保留输入路径返回键值各一次，无泄漏，原映射内容相同。禁止继续使用可能已失效的旧地址 |
| 遍历 | 空容器、混合前后迭代均无重复遗漏。只写值成功，写键、写 Set 元素、借用中删除当前键分别在违规位置拒绝。树中 1、3、5、7 在 [2, 6) 内仅输出 3、5 |
| 序列与堆 | 定长容量 0、非法索引、双端队列绕回、链表拼接。依次加入 3、1、2，栈输出 2、1、3，队列输出 3、1、2，最大堆输出 3、2、1。堆顶只读负例定位到写入 |
| 能力矩阵 | 分别以 i32、Vec<i32>、仅可移动的资源类型实例化三个受审 clone 容器。检查条件成员与能力查询一致、缺少能力时的诊断位置及合法操作不受影响 |
| 持久版本 | 先保存旧迭代器再更新映射，旧迭代器读取原值，新版本读取新值。不能把旧快照当作可写别名 |

非法借用或失效地址只做静态负例。对未知别名不虚报静态保证。P0 先修正文档和验证既有合同，P1 的新增库入口与循环文法可分开评审。
