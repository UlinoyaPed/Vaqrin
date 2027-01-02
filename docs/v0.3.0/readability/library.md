# 用库接口减少调用者必须管理的状态

[总方案](README.md) · [候选程序](cases.md) · [验证](validation.md)

以下接口均为评审目标，引用的行号对应本次基线。优先替换已经能观察到误解的操作，不按其他语言的方法清单扩充标准库。

## R05　从名字判断读到结尾会发生什么

[io/input](../../../stdlib/io/input.vqr#L45-L121) 已区分 next 与 read。[Scanner](../../../stdlib/bufio/bufio.vqr#L366-L392) 也有 nextInt 和 readInt。但 [BufferedReader](../../../stdlib/bufio/bufio.vqr#L187-L200) 的 readLine 仍返回可缺失的结果。同样叫 readLine，调用者必须读声明才能决定使用一个还是两个后缀。

原则限定在“读取一个逻辑单元”。`nextX` 在单元开始前正常结束，`readX` 要求必须取得一个单元。两者都可能报告 I/O 或解析错误。原始块读取 `read(dst) !usize` 允许短读、0 字节及目标缓冲区长度约束，不套用这条命名规则。

| 入口 | 能正常读完的版本 | 必须读到的版本 |
| --- | --- | --- |
| 进程标准输入，原有 | `io.next<T>() !?T` | `io.read<T>() !T` |
| 数值扫描，原有 | `s.nextInt#<T>() !?T` | `s.readInt#<T>() !T` |
| 按行读取，拟议 | `r.nextLine#(limit) !?string` | `r.readLine#(limit) !string` |
| 逐字节，拟议 | `r.nextByte#() !?u8` | `r.readByte#() !u8` |
| 按分隔符，拟议 | `nextUntil#` 返回 `!?coll.Vec<u8>`，`nextString#` 返回 `!?string` | `readUntil#` 与 `readString#` 返回相应的 !T，允许长度为零 |

表内 `!?` 是类型嵌套顺序，和 `core.ResultOptional<T>` 同一类型。这里“必需”仅排除外层缺失。换行符可以结束一个长度为零的正常字符串。二进制 0 不是 EOF。

### 只有一个实际读取实现

将原有可结束版本改名为 next 族。必需版本只调用一次对应 next 操作，遇到缺失再构造 UnexpectedEof。方法体候选如下。

```vaqrin
pub method# readLine(maxBytes: usize) !string {
    nextLine#(maxBytes)!? orelse { return io.IoError.UnexpectedEof; }
}
```

- [两个 bufio.readLine 自由函数](../../../stdlib/bufio/bufio.vqr#L411-L435)同步迁移，保留参数和借用合同。包装 BufferedReader 的版本委托其游标，直接接受裸 Reader 的版本仍不越过分隔符预读，不能在短命缓冲区中吞掉下一行。
- [Scanner.nextBytes#](../../../stdlib/bufio/bufio.vqr#L330-L365) 的内部 readByte 要改成 nextByte。保留 EOF 时提交末尾待处理 token、读取失败时保留原错误以及未读回退。BufferedReader 内部的 readUntil、测试替身、模板和生成代码都按解析到的声明迁移。
- 多字段 `io.next<i32,string>()` 在首字段前遇 EOF 返回成功缺失；读到第一项以后缺第二项必须报 UnexpectedEof。沿用最外层一次加锁的实现，不循环调用会重新加锁的公开 read。写多个 mut 目标时全部解析成功才提交；已消耗的输入不倒退。
- [files](../../../examples/stdlib/files.vqr)改为 `for let some(line) = reader.nextLine#(80)! { ... }`。[file_operations](../../../examples/stdlib/file_operations.vqr) 的第一行必须存在，直接 `line := reader.readLine#(64)!;`。该文件还读取一个目录项，目录迭代器保持 next，不因为相同的 EOF 处理就把目录 API 一并改名。

**迁移危险**。原 `readLine#(n)!` 可能作为未使用的表达式继续编译却在 EOF 改变行为。先用旧编译器导出调用点、符号和返回形状，所有旧调用默认迁到 next 族，保持原行为。仅当外层恰好把该层缺失转成相同错误、没有其他缺失来源、无额外处理动作时，再改用必需读取。检查函数值、间接调用、defer 和用户包装；无法解析的外部消费者列入人工迁移清单。不要通过重载返回类型猜旧意图。直接切换版本，不保留新旧同名双义。

## R06　计数、查询和分组各解决一件事

### 计数复用插入时的定位结果

普通表和显式分配器表的失败合同见 [R14](errors.md)。沿用 [030-24](../associative-api.md) 的 `add#` 方向。首批限 HashMap 的内建整数值类型，键按原表的 owned K 合同交付。BTreeMap 可有同名操作，但必须独立验证命中时不分裂节点。无需新增“计数运算符”。

```vaqrin
freq.add#(key, 1);
matches := freq.get(other)? orelse 0;
```

实现复用 [insertionPlan# 与 insertAt#](../../../stdlib/coll/hash_map.vqr#L382-L418) 取得的哈希、命中标记及槽号。命中时对现有整数执行一次受检加法后写回，保留表中原键，释放交付的新键。缺键在必要扩容成功后插入 delta，零也插入；扩容后用新布局对应的槽。不要先 `containsKey` 再 `insert`，后者会替换已有等价键。不要保存跨重哈希的地址，也不承诺对外部回调或线程原子。

| 输入或事件 | 后置条件 |
| --- | --- |
| 缺键，加 0 | 长度增加，键存在且值为 0 |
| 已有 4，加 −4 | 长度不变，键仍存在 |
| 命中但分配器拒绝下一次分配 | 无扩容、无新分配；已交付的等价键按约定清理 |
| 普通表缺键且扩容耗尽默认堆 | 进入 OOM 终止路径，不能由 catch 恢复 |
| 显式分配器表缺键且扩容失败 | 原条目和长度不变，错误原样返回。已交付的参数由被调用方清理，不保证返还 |
| 最大整数加 1 | 按既有受检整数规则诊断或 trap。不能把溢出误当成可由 catch 恢复的分配错误 |
| 不可复制的具名键 | 需要 `move key`，命中也不会把该绑定自动还给调用者 |

允许实现使用现有 `getOrInsertPtr#` 加零再累加作为整数原型，但禁止在其返回后再触发本表结构操作。对照零键、等价键和失败路径后再以测量决定是否专门复用 insertionPlan。基线的 [get 和 getPtr](../../../stdlib/coll/hash_map.vqr#L441-L485) 已能区分缺键和存在，不能把丢失信息的默认值逻辑塞进 get。

### 查询保留一种默认值机制

撤下通用 `getOr(key, fallback)`。在原提案中它会立即求值 fallback，而 `get(key)? orelse fallback` 延迟求值。多一个名称会造成有副作用的默认值到底执行几次的疑问。现有惯用法对字面量足够短。明确需要提前执行时把 fallback 存为独立局部，再传入纯值。若获取键或接收者有副作用，先绑定它们，保持接收者、键、后备的原求值顺序。

值为 `?i32` 时，`map.get(k)` 是 `??i32`。用 `map.get(k)? orelse some(7)` 只处理缺键，命中 null 保持 null。只有确实要合并两种缺失才写两个后缀。当键表达式自身也发出缺失时，先在外层绑定键，再决定取值，否则同一处理器也会捕获键的缺失。不可复制的值用只读 `getPtr` 或显式借用，避免摘取所有权。

### 分组何时提交

| 任务 | 接口 | 编辑失败后 |
| --- | --- | --- |
| 允许出现空组 | `getOrInsertPtr#` 再 `push#` | 可能已插入空组。初值即使命中也求值 |
| 初值构造昂贵，缺键才求值 | `getOrInsertWithPtr#` | 原签名的工厂返回 V，不假装支持可失败工厂 |
| 缺键时仅在编辑成功后插入 | 030-24 的 `update#` 单独排期 | 新键不出现；命中已有值时编辑的副作用不回滚 |
| 去重且保留第一个对象 | 保留拟议 `insertIfAbsent#` | 不能用现有 Set.insert# 的 false 推断原对象仍在 |

延迟提交时先完成查询，缺键才构造临时值，编辑成功后重新定位再提交，所有路径清理一次。命中后若回调持有可写值位置，禁止在其有效期内重入并改变同表结构。可证明的失效由编译器拒绝，其余按调用者前提和可选审计处理。若公共安全合同暂不能可靠表达，就后移该接口，保留显式流程。

## R07　删除一个有证据支持的错误包装

[HashMap.iterRef](../../../stdlib/coll/hash_map.vqr#L543-L549) 当前直接从桶切片和长度构造游标。同文件的 keys、values 用相同构造器却不返回 Result。[MapIterRef](../../../stdlib/coll/hash_map.vqr#L80-L106) 也能接管已建好的指针快照。两条构造路径不应混在一起推断失败性。[静态审计](../../../compiler/tests/coll_static_audit.py#L217-L221) 目前通过匹配带 `!` 的签名来要求能报告指针索引分配失败。

**决定的是今后的实现承诺。** 将 HashMap 的借用游标固定为 O(1) 构造、不申请堆空间、不调用哈希或相等回调。扫描成本为 O(桶数)，不保证键序。HashSet 转发同一合同。其他需要建立索引或分配快照的操作必须独立命名并保留真实错误。不要把今日实现碰巧没有分配当成所有容器的永久承诺。

| 基线 | 拟议 |
| --- | --- |
| `HashMap.iterRef() !MapIterRef<K,V>` | `HashMap.iterRef() MapIterRef<K,V>` |
| `HashSet.iterRef() !SetIterRef<T>` | `HashSet.iterRef() SetIterRef<T>`，移除内部转发的 `!` |
| `for entry in freq.iterRef()! { ... }` | `for key, count in freq.iterRef() { ... }`，元素仍为两个只读指针 |
| BTree、其他有序容器 | 本轮不改。对树高、遍历栈容量、溢出路径独立审查再定 |

修改门槛为先把分配器切到“建表后拒绝分配并计数”，覆盖构造、正反向交替、空表、删除留下的槽、投影、提前结束和析构。另用运行时分配跟踪检查绕过表分配器的默认堆调用。保存建表次数作为正对照，禁止把计数器未接线当作零分配。对手工构造快照保留原有移动、剩余长度和清理断言。任何一项需要隐式分配，就保留旧签名，撤回本项。

验证完成后才替换旧签名断言，同时新增契约和运行回归。不能仅把审计脚本中的字符串删掉。[现有游标投影回归](../../../compiler/tests/coll_acceptance.py#L815-L905) 包含移动已消费部分的游标和移动后拒绝使用，迁移必须保持这些意图。遍历中修改表结构仍使原游标失效。

## R08　按数据访问方式组织 Vec

直接遍历落地之前，先保留可用的短路径。以下三组访问有实际差别。

| 目的 | 基线写法 | 后续写法与门槛 |
| --- | --- | --- |
| 借用每名学生 | `for ref s in rows.asSlice() { ... }` | `for ref s in rows`，需要真实连续位置和有效来源 |
| 修改每项 | `for ref# s in rows.asSlice#() { ... }` | `for ref# s in rows`，仅限可写来源；循环头已有明确可写标记 |
| 取得每一项的所有权 | `for s in coll.Vec<Student>.intoIter(move rows) { ... }` | `for s in move rows`，仅在消费路径已证明后支持 |

普通 `for s in rows` 保留按值语义，切片路径需要 Copyable。不能在不可复制时自动改成借用。既有 `iter/next#` 协议若与新的切片来源并存，应先判定原有按值遍历路径；有显式 iter 的按值循环继续使用原迭代器。借用模式只允许已验证的 SliceSource，不能把临时 next 返回值冒充元素。消费表达式先验证是否存在对应的消费合同，不能因为 Vec 同时有 iter 就降级为读取。其他自定义有意接管自身的迭代器仍遵照原来的 `for x in move cursor`。有歧义时指出显式适配方法。

[现有 Vec](../../../stdlib/coll/vec.vqr#L397-L453) 具有有条件的 iter、指针迭代和静态 intoIter。[Body::loop](../../../compiler/src/body.cpp#L3221-L3252) 区分借用与按值；[迭代分支](../../../compiler/src/body.cpp#L3347-L3370) 会构造隐藏调用。接入 030-25 要在选择调用前先确定模式、真实位置和清理责任。隐藏调用仍核对解析后的权限；用户手写方法仍要求 `#`。集合表达式一次，切片视图一次。展开后的 break、continue、错误传播和正常结束各释放正确的剩余项，禁止额外复制或隐式 clone。

### 以学生排序验证简写

[原提案](../vec-ergonomics.md) 的动态成绩表用于验证非 Copyable 元素。保留它。下面给出同一题的目标代码，按总分降序、同分学号升序。多次比较的代价也应看得见。

```vaqrin
class Student {
    pub var id: i32;
    pub var name: string;
    pub var scores: coll.Vec<i32>;
    pub method total() i64 { scores.sum<i64>() }
}

stus.sortBy#((a, b) => {
    left := a.total();
    right := b.total();
    left > right || (left == right && a.id < b.id)
});
```

`sortBy#` 转发 [algo.sortBy](../../../stdlib/algo/order.vqr#L70-L83) 的原地算法。比较两个 in T，比较器对象本身沿用可写调用及其复制与移动约束。不得因两个学生不可复制而克隆整行。这里不保证稳定排序。只按总分倒序的 sortByKey 无法实现同分按学号升序。逆序用交换左右实参，不能写成否定“小于”。谓词、比较器不隐式传播返回的包装。

三门成绩时重复求和代价有界。课程数可变时建议在读入后显式算一次总分，用于不可变快照，分数修改后重算，不默认缓存任意有副作用的取键回调。动态 Vec 是能力测试；固定三科的业务补一版 `io.readArray<i32, 3>()!` 对照，不能用它替换非复制测试。

`sum()` 固定使用 T，`sum<R>()` 显式使用 R。先转换每个元素再加，不能先在 i32 相加最后扩宽。保留 [030-29 的完整范围条件](../semantic-review.md#L94-L105)，包括 i32→i64、i32→f64 可行，i64→f64 拒绝。禁止通过赋值左侧类型悄悄选择累加器。若通用重载机制做不到，后备设计用不同名 `sumAs<R>()` 另审，不能在编译器里按 sum 这个名字分叉。

## R09　克隆能力必须能解释来源

保留 [030-26](../cloneable-design.md) 的明确顺序。公开安全手写 clone 优先，然后是普通 Copyable 复制，再是显式请求且验证成功的结构派生。具有 Copyable 的类型仍满足 Cloneable。撤下“未声明派生，仅凭所有字段都能克隆就自动取得新能力”的后续目标。设备类只有一个整数句柄也可能代表唯一资源，持有者仍须禁止普通复制，字段形状不能证明复制该句柄就能取得一份资源。

克隆的静态结果分类见 [R14](errors.md)。普通赋值、for、排序、聚合简写都不能调用 clone。显式 Vec 克隆统一通过 core.clone 处理每一项，即使该项可复制也优先其公开手写 clone；这改变了[旧实现](../../../stdlib/coll/vec.vqr#L402-L411)的可观察行为。保持源分配器策略。第 k 项失败只清理成功前缀和正在构造的局部，源保持有效，错误原样返回。另测复制钩子和克隆钩子分别计数、嵌套 Vec 独立性、循环能力求解、不可移动结果原位构造。没有通过的组合显式列为未支持。不能把裸指针指向的外部对象承诺为深拷贝。

## R10　设备库先验证一次真实使用

[原驱动设计](../embedded-design.md)中的一个 Led 类型、普通选项和薄 SDK 桥都保留。第一阶段按如下接口方向做最小探针，代码是设计示意，未指定可直接接线的引脚。

```vaqrin
func signal(pin: i32) !void {
    light := emb.Led(pin, {activeLow: true})!;
    light.on#()!;
    light.off#()!;
}
```

初始化失败时谁释放已申请资源、关闭失败时还能否再申请，必须由驱动明确回答。区分申请前失败、SDK 部分生效、确认停机、停机失败隔离。仅在确认安全释放后才能重新申请，未确认时保留依赖并报告 Busy，提供显式恢复路径。析构只能做兜底清理，不能吞掉应用要求确认的停机失败。按钮、定时器和 PWM 另测共享资源。写入目标角度成功不等于舵机已经达到目标角度。

先提供带单位的普通构造并显式校验精度、范围和转换失败。后缀独立评审，`50Hz`、`90deg` 和 `20ms` 需要显式导入，不能依靠同名整数混用。禁止单位名重叠时按 import 顺序选取。用 0.1ms 和不可精确表示的 0.1ns 作为纳秒表示的对照。固定及动态引脚共用一个类型，是否消除加载要看同配置的固件与汇编。

局部 object 后移。普通绑定已经能组合固定接线，同一种装置需要复用时使用命名类或函数。只有实际应用显示命名类无法合理表达短生命周期的独立状态时再启动 030-17。保留 030-28 的既有失败与逆序清理研究，不新增隐式 self 捕获、隐式 Result、第二套 RAII 或特有的设备入口。
