# 关联容器 API（ADR-030-24）

> [R14 错误处理修订](readability/errors.md) 更新了默认分配、显式分配器、克隆和输出的目标签名。下文保留旧方案供迁移对照，冲突处以 R14 提案为准。

状态：v0.3.0 设计提案，未实现。基线 [1e60d77](https://github.com/UlinoyaPed/Vaqrin/commit/1e60d77426d2b8f16a4f284bde97b9077bfd800c) 的实际接口见[容器审查](collections-design.md)。以下默认构造、add、getOr、update 和 insertIfAbsent 均为新目标。沿用普通方法、owned 参数、闭包和现有错误传播。无需新增关键字、隐式插入下标或公开 Entry 借用类型。

## 1. 先看调用

### 统计次数

```vaqrin
import (coll)

func histogram(keys: []const i64) !coll.HashMap<i64, i64> {
    var freq = coll.HashMap<i64, i64>()!;
    for key in keys {
        freq.add#(key, 1)!;
    }
    move freq
}
```

`freq.getOr(42, 0)` 查询次数，缺键时返回 0，不写表。`freq.get(42)` 保留“从未出现”和“已存零值”的区别。直接使用现有 `coll.i64Map<i64>()` 构造的表也可调用新增方法，不要求切换哈希策略。

### 按学号分组

ADR-030-27：简单分组优先复用当前 HashMap 的普通原位入口；需要缺键编辑成功后再提交时才使用 update#。

```vaqrin
ref# items = *groups.getOrInsertPtr#(id, coll.Vec<i32>())!;
items.push#(score)!;
```

该片段假定 groups 是可写的 HashMap<i32, coll.Vec<i32>>。命中时普通实参仍求值、清理；缺键先插入条目，后续 push 失败可以留下空组。不需要新方法。BTreeMap 对齐此入口仍待 ADR-030-23 实施。返回指针失效合同不变，短写 `groups.getOrInsertPtr#(id, coll.Vec<i32>())!.push#(score)!` 只在现有单层接收者投影验收通过后作为正例。需要惰性工厂时沿用 getOrInsertWithPtr#。

下面使用 update# 的缺键提交合同：

```vaqrin
func record(groups: mut coll.HashMap<i32, coll.Vec<i32>>,
            id: i32, score: i32) !void {
    groups.update#(
        id,
        () => coll.Vec<i32>(),
        [score] (items) => items.push#(score)
    )!;
}
```

只有缺键时才调用空组工厂。编辑器参数从上下文推导为 `mut coll.Vec<i32>`，回调直接返回 push 的 !void，外侧传播一次。捕获 score 仍需显式声明。已有分组就地改动，不复制成绩表。该写法不需要 V 具备 Copyable 或 Cloneable。

### 去重时保留首次出现的对象

```vaqrin
var seen = coll.HashSet<string>()!;
for word in words {
    if seen.insertIfAbsent#(word)! {
        fmt.println("{}", word)!;
    }
}
```

此片段假定 words 是字符串切片且已导入 fmt。输出顺序来自输入。若等价关系只比较学号，第二次出现相同学号时保留第一份记录。旧 `insert#` 仍可在返回 false 的同时替换已存对象。

## 2. 构造与策略

| 目标调用 | 结果 | 默认规则 |
| --- | --- | --- |
| `coll.HashMap<K, V>()!`、`coll.HashSet<K>()!` | 空表或空集 | 进程种子与 SipHasher，构造可能失败 |
| `coll.BTreeMap<K, V>()`、`coll.BTreeSet<K>()` | 空树 | 用严格弱序比较，首次插入才分配节点 |
| `coll.HashMap((1, 10), (2, 20))!` | 从键值对构造 | 沿用 ADR-013 目标。按源码顺序处理，等价键保留最后一对 |
| `coll.HashSet(1, 2, 3)!` | 从元素构造 | 依次执行普通 insert 语义，和 insertIfAbsent 的首次保留分开 |

空容器需要显式类型或唯一的上下文类型。空哈希表不分配桶，先通过 [processSeed](../../stdlib/hash/siphash.vqr) 取种子；失败返回原错误，禁止静默换成固定种子。已有显式 withHasher、withSeed、withComparator 和整数工厂按原签名与策略工作。不提供进程种子的目标可显式选用现有策略。保留现有构造器调用，若元素包和回调构造无法无歧义共存，优先保留旧调用，暂缓该元素包形式。

- 首批为 i32、i64、u32、u64、bool 和拥有型 string 提供库内适配。整数按声明位宽将二进制位以小端序送入哈希器，bool 用 0 或 1，string 使用完整字节序列并按字节比较。树对整数用数值序，false 在 true 前，string 用字节字典序。禁止按对象地址、结构体填充或字符串句柄身份比较。
- 自定义哈希键可通过既有 [hash.HashKey](../../stdlib/hash/hash.vqr) 的 hash 与 equals 配对适配。相等键必须给同一策略提供等价哈希输入。自定义树键先用显式比较器。自动策略仅约束请求它的构造入口，不把 HashKey 约束加在容器类上，不伪造内建类型的接口实现。浮点和未定义比较关系的类型无默认策略。
- 无默认策略时在构造处指出具体 K 和可选显式入口。Map 与 Set 共享同一套键适配。HashMap 的顺序不作保证，BTreeMap 按比较器排序，不因默认构造改变迭代合同。

## 3. 最小增量

以下为调用签名简写。Map 表示 HashMap 和 BTreeMap，Set 表示 HashSet 和 BTreeSet。已有 get、getPtr、getPtr#、containsKey、contains、insert#、remove#、removeEntry#、take# 均保持各自返回类型和前置条件。

| 新调用 | 参数 | 返回 | 缺键 | 命中 |
| --- | --- | --- | --- | --- |
| Map.getOr | key: in K, fallback: in V | V | 复制 fallback | 复制已存值 |
| Map.add# | key: owned K, delta: V | !void | 插入 delta | 原值加 delta |
| Map.update# | key: owned K, make: F, edit: G | !void | 构造候选值、编辑、成功后插入 | 只编辑已存值 |
| Map.insertIfAbsent# | key: owned K, value: owned V | !bool | 插入并返回 true | 保留原键与值，返回 false |
| Set.insertIfAbsent# | value: owned T | !bool | 插入并返回 true | 保留原元素，返回 false |

**查询。** getOr 只对 Copyable 值开放。两个实参照常各求值一次，fallback 是普通实参，命中也会求值。仅复制选中的值。若 V 自身是 ?T，已存 null 仍命中。不可复制的值用 getPtr 或 getPtr#，需要取走所有权用 remove#。不提供 getOr 的隐式克隆路径。

**累加。** add 首批仅对内建整数 V 开放。命中按 V 的普通受检加法计算后写回，不提升、不饱和、不回绕。整数溢出沿用原诊断或 trap；!void 表达可恢复的插入失败。缺键加 0 也插入，结果变为 0 不删除。命中保留原键，禁止为命中扩容或分裂节点。它不承诺线程原子性。

**按需更新。** F 与 G 的签名分别为 `func() V` 与 `func#(mut V) !void`，首批闭包自身按既有 Movable、Copyable 条件检查。调用同步完成，不保存回调。命中时以 `edit#(mut slot)` 的语义传入现有槽，缺键时传入局部候选值。不得将借用地址带出回调，或经其他路径修改同一个容器结构。按现有规则拒绝可证明的违规。暂不增加可失败工厂和多种编辑器重载。

**保留首次值。** insertIfAbsent 的参数按 owned 交付。命中仍会清理未使用的新输入，返回 false 不能恢复已移动的变量。普通插入失败同样不归还输入；必须取回失败实参时使用 insertPreserving#（HashMap 已有，树版本见 ADR-030-23）。Set 的实现复用 Map 的缺键插入路径，不能直接转发会替换等价键的旧 insert#。

## 4. 一次操作的失败边界

| update 路径 | make 调用次数 | edit 调用次数 | 最终映射 |
| --- | --- | --- | --- |
| 命中，成功 | 0 | 1 | 原键和修改后的值 |
| 命中，编辑失败 | 0 | 1 | 保留原键和已经发生的值修改，返回编辑错误 |
| 缺键，编辑失败 | 1 | 1 | 不插入，销毁候选值，返回编辑错误 |
| 缺键，编辑成功但插入失败 | 1 | 1 | 不插入，销毁候选值，返回插入错误 |
| 缺键，成功 | 1 | 1 | 交付候选值，新增一项 |

三条缺键路径都要求候选值恰好清理或交付一次。回调产生的外部副作用不回滚。命中路径的编辑错误不能触发第二次工厂或编辑调用。若要修改后失败仍保持原值，调用方需先构造独立新值再替换。

实现共享内部查找与缺键插入逻辑。先借用键判断是否命中，命中就地处理，缺键时只在需要提交后准备插入位置。编辑回调、重新散列、树节点分裂之后不得复用未经验证的旧地址或槽号。允许为保证正确性重新定位，不能重新求值用户实参或重放回调。旧 getOrInsertWithPtr# 先建立项再返回地址，不能用它直接实现缺键编辑失败不留空项的合同。低层指针入口继续提供，普通路径无需 unsafe Entry。

## 5. 独立验收

以下均为待执行用例。对 HashMap 和 BTreeMap 运行同一套逻辑断言，Set 同时覆盖哈希与有序实现。保留[现有容器测试](../../compiler/tests/coll_acceptance.py)及[源码审计](../../compiler/tests/coll_static_audit.py)。

| 测试 | 独立预期 |
| --- | --- |
| 计数 2、7、2、2，查询 9 | 2→3、7→1，getOr(9, 0) 为 0，长度 2；add#(9, 0)! 后长度 3 |
| 同键先加 4 再加 −4，i32 最大值再加 1 | 前者保留零值，后者沿用既有受检溢出验证，不能默默回绕 |
| 已存 null 与缺键 | 对可复制的 ?i32，getOr(k, some(7)) 在命中 null 时返回 null，缺键才取 some(7) |
| 学号 7 依次追加 80、91 | 仅创建一组，按输入顺序得到两项，编辑两次，Vec 复制和克隆计数均为零 |
| update 五条路径 | 分别核对 §4 的调用次数、原错误身份、键和候选值的析构、旧键身份及组数。命中后编辑先写再报错，验证已写内容可见 |
| 相等学号 A/B，姓名不同 | insertIfAbsent 第二次返回 false，Map.removeEntry 或 Set.take 取回 A；旧 insert 的对照取回 B |
| 哈希碰撞与删除标记、B 树满根 | 跨删除标记仍命中。命中 add、update 或 insertIfAbsent 时容器本身不为插入分配，不分裂满根 |
| 默认策略与显式策略 | 不同存储的相同字符串命中同一项，含零字节的键按完整长度区分；注入进程种子错误时默认构造失败，显式策略仍可用 |
| 编译负例及对照 | 不可复制 V 的 getOr、非整数 V 的 add、无策略键的默认构造和已知回调借用逃逸分别定位到违规处。对照 getPtr、显式策略和合法原位编辑 |

先验收无新语法的构造、查询、累加和保留首次插入，再验收闭包更新及故障路径。关联容器借用循环、自动派生和批量传播均不是这些 API 的依赖。O0/O2、跨包与安装库验证分开记录。

参见 [一致性修订与语义审查](semantic-review.md) 中的版本兼容性与 ADR-030-27 审查，新增测试应对照普通 getOrInsertPtr# 后追加失败留下空项与 update# 缺键编辑失败不插入的差异。
