# R13　直接遍历和常用容器操作

[返回总方案](README.md) · [原容器提案](../collections-design.md) · [R06～R09](library.md)

状态：待评审，未实现。以下以 [238741a](https://github.com/UlinoyaPed/Vaqrin/commit/238741a1be9a6e056631728932970e69bc313a11) 为基线。补充 R08，替换 R07、R08 中的入门写法。低层游标仍保留。先交付普通值循环，再独立交付按位置遍历和消费。

## 希望用户第一次就能写出来

以下是目标语法。P1102 保持 i64 计数、可恢复的输入错误、[R14](errors.md) 的默认堆终止策略、查询缺失取零。

```vaqrin
import (io, coll)

func main() !void {
    n, c := io.read<i64, i64>()!;
    freq := coll.i64Map<i64>();
    for _ in 0i64..n {
        freq.add#(io.read<i64>()!, 1);
    }

    var answer: i64 = 0;
    for key, count in freq {
        matches := freq.get(key - c)? orelse 0;
        answer += count * matches;
    }
    io.println(answer);
}
```

读者只需认识表里存的两个类型。容器自己管理桶和游标，用户无须处理指针对、迭代器移动或解引用。对该表，key、count 都是 i64 局部副本。给 count 重新赋值不改变原表。需要写回时显式写 `ref#`。

## 一条规则决定有几个变量

**每次迭代产生一个明确类型的元素。逗号只解构元素，绝不凭变量个数切换遍历模式。** 单变量总是取得整个元素，索引用 enumerate。不能让同一行 `for a, b in rows` 在元素变成二元组后从“下标、对象”悄悄变成“第一项、第二项”。

| 目标写法 | 每轮类型 | 意义 |
| --- | --- | --- |
| `for x in xs` | T | 逐项 |
| `for i, x in enumerate(xs)` | (usize, T) | 从零计数，i 为本次遍历序号 |
| `for a, b in pairs` | (A, B) | 解构二元组，适用于元组数组、Vec、生成器 |
| `for key, count in freq` | (K, V) | 遍历键值对 |
| `for entry in freq` | (K, V) | 取得完整的一对，不能按变量个数自动变成 key |
| `for key in freq.keys()` | K | 仅取键，不要求 V 可复制 |
| `for count in freq.values()` | V | 仅取值，不要求 K 可复制 |
| `for key in seen` | K | 遍历集合元素 |
| `for i, entry in enumerate(freq)` | (usize, (K, V)) | 哈希表的遍历序号不具备稳定身份 |

普通容器的默认遍历从原位置复制数据，要求相应类型 Copyable。生成器等已交付拥有值的源不增加复制要求。普通解构 `for k, _ in map` 仍先创建完整元素，保留被忽略项可能发生的复制和清理；只需要键应使用 keys。单个 `_` 不触发类型推导捷径。不要因为元素大、不能复制、优化级别不同或循环体没有写入，就自动切换到借用。

### 四种需求分别怎么写

```vaqrin
for score in scores { io.println(score); }
for ref student in students { io.println(student.id); }
for ref# score in scores { score += 5; }
for job in move jobs { execute(move job); }
```

默认取得局部值，ref 指向实际元素，ref# 允许写原位置，move 消费源。最后一行假设 jobs 是支持消费的容器，execute 接受 move 参数且返回 void。循环提前退出时清理未交付元素，原绑定已移出。手动 `for let some(job) = jobs.dequeue#() { ... }` 则只拿走实际出队的元素，提前退出后剩余队列仍可继续用。

```vaqrin
for ref key, ref value in groups { inspect(key, value); }
for ref key, ref# value in groups { value.push#(0); }
for _, ref# count in freq { count += 1; }
```

沿用 030-23 的实际槽位要求，允许忽略键。支持只读键和可写值，不允许写键或 Set 元素。修改值也要遵守键的哈希与排序不变量。可写访问只针对当前值，不允许经别名修改表结构。若只想看一个不可复制的键，写 `for ref key, _ in groups`。首版不混用复制与借用的两项，避免复杂的部分移动和失败清理。

### 各类容器的顺序

| 容器 | 默认访问顺序 | 可写位置 | 取出或消费 |
| --- | --- | --- | --- |
| 数组、切片、Vec、FixedVec | 从下标 0 到长度末端 | 来源可写时允许 | Vec 系列已有 intoIter。切片不拥有来源 |
| VecDeque、FixedDeque | 从逻辑队首到队尾，跨绕回点 | 允许，不能先搬成连续数组 | 逐端弹出或已有 intoIter |
| LinkedList | 从头到尾 | 节点内的值 | 已有 intoIter，沿节点前进，禁止反复按下标找节点 |
| HashMap、HashSet | 跳过空桶和删除标记，不保证顺序 | 仅 Map 的值 | 消费需单独实现逐桶移出和剩余项清理 |
| BTreeMap、BTreeSet | 按键比较器有序 | 仅 Map 的值 | BTreeMap 已有 intoIter。区间查询保持左闭右开 |
| Stack、Queue | 下次 pop 或 dequeue 的一端先访问，默认不移除 | 首版只读 | 取走用 pop# 或 dequeue#。禁止遍历时偷偷排空 |
| BinaryHeap / PriorityQueue | 不提供容易误解的裸循环 | 不提供可写元素 | 按优先级取出用 pop#。若需只读看布局，用显式 unordered()，不承诺排序 |
| 持久化容器 | 固定本次遍历的版本，顺序继承具体容器 | 不允许原位写 | 更新返回新版本，不能改变已有快照 |

所有表项都是目标边界。禁止把链表伪装成切片，禁止为一次只读遍历偷偷分配一份排序快照。未通过无失败构造验证的源使用显式工厂和 `!`。会在下一步读取时失败的文件和网络流仍使用 `for let some(item) = stream.next#()!`，不能把错误转成循环结束。

## 遍历以外也应减少样板

以下为一致性目标，不要求每个容器实现每个方法。一个操作有一条主要路径；仅在失败、所有权、复杂度或顺序有区别时增加第二条。

| 用途 | 目标写法 | 约束 |
| --- | --- | --- |
| 创建 | `xs := coll.Vec<i32>(3, 1, 2);`、`counts := coll.HashMap<i64, i64>();` | 空容器显式给类型，非空仅在唯一可推导时省略。无参 HashMap 要求启动时已取得安全种子 |
| 成员判断 | `key in freq`、`x in seen`、`x in xs` | 返回 bool。Map 只查键，序列按相等关系线性查找，不消费或复制元素 |
| 安全读取 | `xs.get(i)? orelse 0`、`freq.get(k)? orelse 0` | 默认值延迟求值，缺键不插入；不可复制元素用 getPtr |
| 确定位置 | `xs[i] += 1;` | 序列边界检查；Map 没有缺键自动插入，不照搬 `freq[k]++` |
| 统计 | `freq.add#(k, 1);` | 按 R06 处理缺键、扩容与受检整数溢出 |
| 更新 | `old := freq.insert#(k, v);`、`removed := freq.remove#(k);` | 明确旧值类型、等价键替换及移交失败，不用布尔值模糊已存在与未写入 |
| 查询 | `xs.any(x => x < 0)`、`xs.count(x => x >= 60)` | 借用参数；any 与 all 短路，空输入分别为 false 和 true，count 返回 usize |
| 排序 | `xs.sort#();`、`rows.sortByKey#(s => s.id);` | 原地，无隐式克隆。稳定排序单独命名，取键次数不保证 |
| 求和 | `scores.sum<i64>()` | 转换后累加，类型由调用点决定 |
| 批量变换 | `ys := xs.filter(x => x > 0).map(x => x * 2).collectVec();` | 后续目标。中间惰性，终端收集使用默认堆；第一版仅支持按值的可复制输入和不可失败的回调 |

**管道的代价要可见。** 上例按源顺序先筛选当前元素再变换，不创建中间 Vec。创建管道时保存源借用或拥有游标，不能借用即将销毁的临时适配器。终端消耗管道，具名消费接收者按原规则写 `(move pipeline).collectVec()`。上表的临时链须先验证新鲜接收者的交付规则；若不能直接交付，就先绑定并显式 move。回调捕获仍按既有规则，禁止延长借用、吞掉失败或为重试重复调用。显式可恢复存储收集失败时已发生的副作用不回滚，清理已收集前缀和剩余拥有值。可失败回调、并行化和通用借用管道另审。先交付普通循环，再拿同一任务和显式循环对比，不为每种容器复制一套链式方法。

## 分阶段实现

### A　让普通 Map 直接进入现有循环

[解析器](../../../compiler/src/parser.cpp#L912-L938)已能读多个名字。[Body::loop](../../../compiler/src/body.cpp#L3347-L3372) 查找 iter，保存迭代器；[推进](../../../compiler/src/body.cpp#L3442-L3448)要求 Optional；[解构](../../../compiler/src/body.cpp#L3493-L3513) 已按元组分量绑定。首个目标不需要新关键字或按 HashMap 拼写硬编码。

给 HashMap 增加只读的条件成员 `iter() MapIter<K,V>`，要求 K、V 都可复制。复用 [MapIterRef](../../../stdlib/coll/hash_map.vqr#L80-L110) 的桶游标。把现有不分配的构造路径抽成私有方法，由 iter、keys、values 和 iterRef 共用。无需先删除旧 iterRef 的 Result，更不允许在 iter 内 unwrap 它。下列描述是降低算法，非已提交的实现。

1. 只求值一次来源。若来源为临时拥有表，维持到游标清理之后。创建游标保存只读桶视图与剩余数量，不复制整表。
2. `MapIter.next#() ?(K,V)` 推进底层游标一次。缺失立即返回 null。命中则按键、值顺序从两个槽分别普通复制一次，组成拥有的二元组再返回 some。外层 Optional 只标识有没有下一对，即便 V 自身是空值也继续本轮。
3. 循环将已经拥有的分量交给局部绑定，不再次调用 copy 或 clone。下次推进前清理本轮局部和 defer。检查 break、continue、return、传播、空表及完整耗尽。
4. 用现有 iter 路径验证，不要仅凭有同名方法即承诺位置或消费能力。HashSet 与 LinkedList 可分别包装各自的只读位置游标。Vec、FixedVec、两种 Deque 已有条件 iter，先回归再扩展。BTree 使用独立树游标验证。
5. 当前 [keys 和 values](../../../stdlib/coll/hash_map.vqr#L137-L158) 的 next 返回指针。建议把指针投影迁至 keyPtrs / valuePtrs，原名称供按值投影。迁移源码、导出签名和消费投影测试，特别检查指针键 K 本身仍是指针，不能通过数星号猜类型。不能用返回类型重载。低层显式 iterRef 始终产出指针对。

数组和切片现有循环对变量数量的检查与迭代器不同。让元组数组也能拆分须单独修改 [body.cpp](../../../compiler/src/body.cpp#L3374-L3389) 的检查和绑定路径。先按原值语义取得完整元素，再复用元组绑定逻辑，保留销毁忽略分量的行为。普通整数数组用双变量时仍拒绝并提示 enumerate。不要把全部改动归为库工作。

### B　让位置和所有权显式可选

保留普通多名绑定和已有单个 ref、ref#。相对 030-23 增加以下二元借用分支，单独并入 iteration-binding。与现有普通双忽略不重叠。

```ebnf
entry-borrow = "ref", identifier, ",", ( "ref", [ "#" ], identifier | "_" )
             | "_", ",", "ref", [ "#" ], identifier ;
```

[parser.cpp](../../../compiler/src/parser.cpp#L912-L938) 当前只记录一个 iterationBinding。改为逐项记录位置、模式、名字及忽略项跨度。语义阶段先按来源合同选择值、位置或消费，再决定元素类型，不能解析失败就尝试另一模式。键值位置由经过验证的关联容器适配器提供；普通返回两个指针的用户迭代器没有这项权利。对非连续序列提供独立的位置游标，连续来源复用 R08。确定的结构变化、使源失效、只读来源写入均拒绝。未证明的别名不宣称安全也不引入全局排他检查。

消费要求来源明确支持移出，不能把 `move` 交给普通 iter 后又逐个复制。接入缓存版本、格式化、诊断、重命名、循环变量提示。对未知来源维持原来的值协议。标记落在每个变量上，IDE 对首例应显示两个 i64，对借用例显示实际位置权限。

### C　成员测试与批处理

`in` 作为表达式是独立提案。第一阶段可先用已有 containsKey 等方法。不让它阻塞 A。建议独立的非结合比较层，置于关系比较和相等比较之间，禁用无括号混合比较链。循环头的第一个分隔 in 沿用原解析，条件循环测试成员写 `for (x in xs) { ... }`，迭代仍写 `for x in xs { ... }`。否定写 `!(x in xs)`。左右操作数各一次、从左至右，保留左值存储，右侧求值不得使之失效。仅向显式声明且验证过的成员测试能力开放，不把迭代器自动耗尽。若引入的歧义超过收益，保留普通方法调用即可。

## 最低验收

| 测试 | 预期 |
| --- | --- |
| 同一张频表分别使用旧指针循环、新值循环、独立穷举 | P1102 输入 1、1、2、2，差 1，结果 4。两组各五万份结果 2500000000。比较结果不依赖遍历顺序 |
| 单名、双名、只取键、只取值、二元组序列 | 类型与上表一致；不可复制 V 的键投影仍合法，完整按值遍历失败且建议借用 |
| 修改局部 count、改用 ref# 修改、尝试修改键 | 第一种不回写，第二种回写，第三种在键标记处拒绝 |
| 以记录复制与析构的类型作为键值 | 每条访问记录各复制一次，无额外 clone。提前终止不复制剩余条目，忽略项仍清理 |
| 空表、全删除、碰撞、扩容后再遍历、值为 null | 无遗漏或重复，null 不结束遍历。构造和推进游标本身不分配，元素自定义复制成本单列 |
| 绕回队列、链表、树、栈、优先队列 | 逐项核对顺序、取出后长度、提前退出后的剩余所有权。链表随规模线性访问 |
| 持有别名时执行已知会失效的修改 | 只编译负例，检查第一条诊断、被修改源和借用位置；未知来源单独审计 |
| 临时来源、消费中途失败、管道短路 | 来源只求值一次，游标先析构，剩余拥有项清理一次，未访问的回调计数为零 |

沿用 [验证门槛](validation.md)，新增反例各配合法对照，验证 Debug/Release 及 O0/O2。A、B、C 分开提交和验收。不把目标示例纳入现有 review.py 的基线通过数。
