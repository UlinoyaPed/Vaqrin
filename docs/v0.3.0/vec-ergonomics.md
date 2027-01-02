# Vec 与标准包的日常操作（ADR-030-22）

> [R14 错误处理修订](readability/errors.md) 更新了默认分配、显式分配器、克隆和输出的目标签名。下文保留旧方案供迁移对照，冲突处以 R14 提案为准。

状态：v0.3.0 修订草案，Pending。基线为 `7fc2f400`。以下代码是验收目标。原始接口见 [Vec](../../stdlib/coll/vec.vqr)、[排序](../../stdlib/algo/order.vqr)、[迭代器](../../stdlib/iter/adapters.vqr)、[输入](../../stdlib/io/input.vqr) 和 [格式化](../../stdlib/fmt/fmt.vqr)。

目标是让包含动态成绩表的 Student 能直接读入、排序、编号和输出。源表只在明确请求副本时才需要 Cloneable。以下示例故意不派生克隆能力。

## 1. 用同一个程序验收

输入由人数和每位学生的学号、单词姓名、三项整数成绩组成。按总分从高到低排序，同分按学号递增。三项成绩等权，排序用 i64 累加以避免 i32 加法溢出。平均分仅在需要展示时计算。这里保留动态 Vec 以检验非 Copyable 元素。

```vaqrin
package main
import (io, fmt, coll)

class Student {
    pub var id: i32;
    pub var name: string;
    pub var scores: coll.Vec<i32>;

    pub method total() i64 {
        scores.sum<i64>()
    }
}

func main() !void {
    n := io.read<usize>()!;
    var stus = coll.Vec<Student>.withCapacity(n)!;
    for _ in usize(0)..n {
        id, name := io.read<i32, string>()!;
        stus.push#({id, name, scores: io.readVec<i32>(3)!})!;
    }

    stus.sortBy#((a, b) => {
        left := a.total();
        right := b.total();
        left > right || (left == right && a.id < b.id)
    });

    var rank = usize(0);
    for ref stu in stus {
        rank++;
        fmt.println("{} {} {} {}", rank, stu.id, stu.name, stu.total())!;
    }
}
```

输入

```text
3
9 Qiu 70 70 70
7 Lin 80 90 100
2 Yu 100 90 80
```

标准输出

```text
1 2 Yu 270
2 7 Lin 270
3 9 Qiu 210
```

在 sum<R>()（P1）、字段简写和 Lambda 推导落地前，P0 的 total 使用 i64 局部累加循环，其他部分的同一程序使用 `stus.push#({id: id, name: name, scores: io.readVec<i32>(3)!})!` 和 `(a, b: in Student) bool => { ... }`，保留同一比较逻辑。对照旧接口时把方法排序换为 `algo.sortBy(stus.asSlice#(), cmp)`，对切片执行对应的循环。

人数为零时没有输出。最后一项成绩缺失时读入失败，不提交该学生，已构造的学生正常清理。格式化或写入失败沿原错误通道返回，已输出的行不回滚。若业务保证固定三科，可把字段改为 `[3]i32`，读入改为 `io.readArray<i32, 3>()!`，消除每人的动态成绩缓冲。两种版本排序和输出应一致。

## 2. 已有调用和新增目标

| 操作 | 基线已有 | v0.3.0 目标 |
| --- | --- | --- |
| 追加 | `push#(value)!`，形参 owned T | 保留签名，支持 §5 的字段简写与定位诊断 |
| 读写元素 | atPtr、getPtr、位置下标合同 | `ref s = v[i]`、`ref# s = v[i]` 直接借用 |
| 逐项处理 | asSlice、asSlice#、iterRef、iterMut#、intoIter | §3 直接遍历，保留原有显式路径 |
| 排序 | algo.sort、algo.sortBy 接受可写切片 | §4 直接在 Vec 上调用，保留自由函数 |
| 输入输出 | read、readVec、readArray、fmt.println | 验收跨包推导、错误定位和失败清理，不更改签名 |
| 副本 | Vec.clone 仅支持 Copyable 元素 | [ADR-030-18](cloneable-design.md) 扩展到非 Copyable 且 Cloneable 的元素 |

`push#(Student{...})!` 和 `push#({ ... })!` 都交付新鲜拥有值。已有非 Copyable 局部需写 `push#(move s)!`。若要求保留原件，可在具备能力时写 `push#(core.clone(s)!)!`。普通 push 失败不恢复已经移动的源；需要回收未插入的值时使用现有 `pushPreserving#`。不因预留了容量而省略错误检查。

位置下标按原合同处理越界。只读借用不复制对象，写借用要求可写位置。按值的 `v.get(i)` 仍要求 Copyable，非复制类型需要检查越界时可用 `v.getPtr(i)`。不改变指针或切片的有效期。

## 3. 直接遍历（P0）

| 源码 | 等价操作 | 要求 |
| --- | --- | --- |
| `for x in v` | 逐项从只读切片取值 | T 可复制，仅复制当前元素 |
| `for ref x in v` | 在只读切片上建立元素别名 | 有存活的容器位置，无复制条件 |
| `for ref# x in v` | 在可写切片上建立元素别名 | 容器位置可写，修改落在原槽位 |
| `for x in move v` | 转交给已有消费迭代器，逐次取出拥有值 | 可移动的完整拥有位置，循环后 v 已移出 |

沿用 [v0.2.0 循环文法](../v0.2.0/grammar.ebnf)。ADR-030-25 的 public core.SliceSource<T>/MutableSliceSource<T> 以已解析名义接口和实例及借用来源适配连续序列，具体签名、用户自定义 Measurements 示例及拒绝条件见 [一致性修订与语义审查](semantic-review.md)。Vec、内联数组字段用户类与 FixedVec 分段验收；同名但未实现接口、仅有 asSlice 的类型、无法核验来源的实现和普通 next 迭代器不自动获得位置遍历。可写形式要求可写集合位置，维持真实借用来源。接口不赋予消费能力，for x in move v 首版仍仅走 Vec.intoIter。非连续容器和通用消费协议另议。别名、限定名、导入重命名及合法字段路径结果相同。

- 集合表达式只求值一次。借用遍历不把接收者复制到临时容器，别名仅覆盖当轮，不能逃逸到容器寿命之外。可写循环体能修改当前元素。普通按值循环接受新鲜 Vec 时，拥有临时存活到循环退出。
- 前三种路径均依赖原有存储。循环期间禁止使该存储或遍历范围失效，例如对同一容器 push、reserve、remove、clear、整体替换或移出。明确可见的冲突在操作处拒绝，包含直接别名和可证明的捕获。与当前元素无关的不同容器可修改。未知裸指针或外部调用仍遵循原有有效性责任，无全局排他保证。
- 消费路径复用 `Vec<T>.intoIter(move v)`，即使容器为空，源也已移出。每次只转交一个元素。continue 清理本轮剩余拥有值，break、return 和错误退出还要清理未取走的后缀、释放缓冲，已经交付的元素不得重复析构。拒绝对已移动源再做借用遍历。
- 排名可像 §1 一样直接计数。需要随机访问时使用 `for i in usize(0)..v.len()` 并在循环体内 `ref x = v[i]`。保留 iter.enumerate 的既有元素类型，指针迭代器产生的指针不会隐式变成引用。

## 4. Vec 方法与标准包一致性

以下是调用合同。查询用只读方法，改变顺序用 method#，不为转发创建新的堆缓冲。T 继承 Vec 的 Movable 约束。回调借用元素，不要求元素可复制或可克隆。比较器、谓词及取键函数沿用 algo.sortBy 的可调用权限和闭包自身的 Movable、Copyable 条件，与元素能力分开诊断。

| 调用 | 结果和行为 |
| --- | --- |
| `v.sort#()`、`v.sort#(algo.SortOrder.Descending)` | void，默认升序，显式枚举方向 |
| `v.sortBy#((a, b) => a.id < b.id)` | void，两个 in T，返回 bool，true 表示左项在前 |
| `v.sortByKey#(s => s.id)` | void，取键函数接受 in T，按键升序 |
| `v.sortByKey#(s => s.id, algo.SortOrder.Descending)` | void，交换比较方向，等键时两向均为 false；撤下旧草案 sortByKeyDesc# |
| `v.reverse#()` | 沿用已有原地逆序 |
| `v.find(s => s.id == 7)` | ?usize，首个满足条件的零基下标，未命中为 null |
| `v.any(predicate)`、`v.all(predicate)` | bool，从前往后短路，空表分别为 false、true |
| `v.count(predicate)` | usize，每项检查一次，空表为 0 |
| `v.sum()`、`v.sum<R>()` | 首批内建数值，默认返回 T，显式 R 先转换元素再以 R 零值累加；要求源类型全部有限值可精确表示，受检整数加法不变 |

find、any、all、count 的谓词签名为 `(in T) bool`。find 找到即停止，不把索引当作跨插入或排序仍有效的身份。sum 的空表结果为累加类型的零值；sum<R>() 可选更宽的累加器，如 scores.sum<i64>()，禁止从期望类型推导 R、隐式窄化或有损转换。泛型重载区分与转换矩阵见 ADR-030-29。不可比较或非数值 T 仍能构造、遍历 Vec，仅在请求不适用的操作时诊断。

排序复用 [algo 的排序实现](../../stdlib/algo/order.vqr) 的原地实现，经可写视图进入同一个算法。维持包依赖无环，若直接导入造成环，将共享实现下沉至无容器依赖的内部模块。algo.SortOrder 仅定义 Ascending/Descending，普通重载而非默认形参，方向枚举保持唯一类型身份；Descending 对调比较参数而非取反，要求严格弱序（NaN 需显式策略）。普通排序不承诺稳定性；要求稳定时仍可用 `algo.stableSortBy(v.asSlice#(), cmp)`。比较关系须为严格弱序，回调不得通过其他路径重排或使源容器失效。

取键方法首批接受按值返回、可复制且支持小于比较的标量键。结果按比较需要重新计算，禁止假定每个元素只计算一次。昂贵的键可在业务层预先计算。排序不缓存键，不为元素引入额外 clone。空表和单元素排序无需调用比较器或取键函数。排序与查询的回调不自动解开 ! 或 ? 包装。

## 5. Lambda 和聚合简写（P1）

先根据接收者类型和其他独立实参确定 T，再把唯一的回调合同传给 Lambda。比较器的两个形参都按 in T 检查，返回值应为 bool。取键 Lambda 的单个形参按 in T 检查，由函数体确定唯一键类型并验证可比较性。只读闭包可用于允许可写调用的上下文，捕获、访问权限和闭包拷贝资格仍单独检查。对同一可调用合同，方法和包函数的推导一致；候选无法唯一确定时显示候选签名，允许用户补注类型。禁止为推导方便把 in 改成按值或把不可复制元素复制进闭包。

本节仅替换 [v0.2.0 EBNF](../v0.2.0/grammar.ebnf) 的以下产生式

```ebnf
field-initializer = identifier, [ ":", expression ] ;
```

保留块表达式原义。写明类型的 `Student{id, name, scores: move scores}` 按聚合解析。省略类型时仍需唯一确定的目标类型，且至少有一个顶层冒号字段或顶层逗号。裸 `{x}` 保留块尾值语义；单字段简写用 `{x,}`、`{x: x}` 或 `Type{x}`。空花括号、语句块、控制流头与分组沿用原规则。普通块中的多重赋值和嵌套调用的逗号不构成字段列表。

每个简写 `id` 等价于 `id: id`，右侧查构造点当前词法作用域。沿用完整形式的字段可见性、重复与缺失检查、求值及失败清理顺序。没有隐式 move 或 clone。已有非 Copyable 的 scores 必须写 `scores: move scores` 或显式取得副本。formatter 必须保留区分单字段聚合与块的逗号，重命名只有一侧变化时展开为完整写法。

## 6. 诊断与回归对照（P0）

| 失败用例与定位 | 诊断要点 | 必须保留的对照 |
| --- | --- | --- |
| `algo.sortBy(v.asSlice(), cmp)` 的 asSlice 调用 | 期望 []T，实际 []const T。在接收者可写且改后调用合法时提示 asSlice#() | 只读 v 不推荐加 #，提示需要可写来源；错误的 cmp 单独定位 |
| `v.push(x)` 缺可写调用标记 | 定位 push 后的插入位置，给出 push# | 若另有合法只读重载，按原规则调用 |
| `var s = v[i]`、`for s in v` 对不可复制的 Student | 指出 Student.scores → Vec 缺 Copyable，按需要提示 ref | 仅在能力可用时建议显式克隆，禁止暗示借用会产生副本 |
| `v.push#(s)!` 传已有非复制值 | 定位 s，说明 owned 取得所有权，可交付时提示 move s | 新鲜聚合无需 move；不得建议从借用或普通下标移出 |
| `for ref# x in v` 访问只读来源 | 指向 ref# 和限制权限的来源 | for ref 合法，不自动升级为可写 |
| 遍历 v 时经可确认别名清空 v | 指向清空调用并关联循环来源 | 改元素字段、改另一个容器、循环结束后清空均可 |
| 重复简写字段、未绑定的名称、单字段块 | 分别定位重复字段、右侧名字或类型不匹配 | 完整形式与简写的求值日志和析构次数一致 |
| 比较器返回整数、键不可比较、回调按值要求不可复制元素 | 显示预期参数模式和实际返回类型，定位错误表达式 | 带注解和省略注解的正确 Lambda 一致 |

仅当候选修复满足可见性、位置、所有权和剩余参数约束时提供自动修复。不得将移动、克隆、吞掉错误作为自动编辑。没有稳定诊断 ID 时记录限制，保留原因和精确位置。

正例还需覆盖空容器、相等键、首尾命中与缺失、短路次数、求和溢出、别名和跨包调用。用移动与析构计数器验证借用和排序不克隆元素，消费路径覆盖空表、正常结束、continue、break、提前返回及中途失败。对可能失效的非法代码仅做静态负例，不执行。输入、排序和打印的组合测试同时使用未派生 Student 和显式派生 Student，输出相同；另行测试克隆后的独立写入与失败清理。

ADR-030-30 可将单键排序写为 `stus.sortByKey#(s => s.total(), algo.SortOrder.Descending)`；本例同分要求学号递增，仍使用上面的双键比较器。[一致性修订与语义审查](semantic-review.md) 给出此次增量的完整合同与验收。
