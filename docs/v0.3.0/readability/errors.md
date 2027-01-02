# R14　把可恢复错误留在需要决定如何处理的地方

**v0.3.0 设计分支的目标合同，待实现和验收。** 以 [d53d995](https://github.com/UlinoyaPed/Vaqrin/commit/d53d9959f92a4988c2db097b33afbfd32c4d1dff) 为审查基线。此页对默认分配、容量、克隆、输出和传播的决定优先于早期 030-18、22～27、R06～R09 及 R13 中的冲突示例。v0.2 合同和当前编译器仍按原规则工作。[现有接口对照程序](cases.md)继续作为旧基线。

## 先看最终写法

下面两段是目标代码。普通动态容器负责处理自己的默认堆分配，输入错误由调用者决定是否恢复。每段函数体各有两处显式传播。

```vaqrin
import (io, coll)

func main() !void {
    n, c := io.read<i64, i64>()!;
    freq := coll.HashMap<i64, i64>();
    for _ in 0i64..n {
        freq.add#(io.read<i64>()!, 1);
    }

    var answer: i64 = 0;
    for key, count in freq {
        answer += count * (freq.get(key - c)? orelse 0);
    }
    io.println(answer);
}
```

```vaqrin
import (fs, bufio, coll, fmt)

func main() !void {
    file := fs.open("input.txt")!;
    scanner := bufio.Scanner(raw file);
    freq := coll.HashMap<string, i64>();

    for let some(word) = scanner.nextString#()! {
        freq.add#(move word, 1);
    }

    for ref word, ref count in freq {
        fmt.println("{} {}", word, count);
    }
}
```

第二段按 ASCII 空白拆分 UTF-8 文本，区分大小写，不剥标点，哈希遍历无顺序保证。文件存活到扫描器析构之后。示例还依赖 [R13](containers.md) 的按位置迭代和新默认构造器。这里只演示单线程统计的错误边界，双线程的错误不能据此省略。

## 静态规则

1. 先确定声明、接收者权限和实参模式，再取选中声明的结果类型。禁止按调用处有没有写 !、有没有 catch、运行时所选分配器或优化级别决定返回类型。无自动传播、隐式失败作用域、`for!`、通用效果推导或整套 tryXxx 镜像方法。
2. 普通堆申请在合法非零布局上耗尽时走不可返回的 OOM 入口。默认动态容器的容量计算或布局算术溢出走独立的容量 trap，必须先检查再计算，禁止回绕、小分配后越界或假装 OOM。普通受检整数运算仍沿用数值 trap。
3. 可恢复的分配请求保留原失败原因。默认堆耗尽、显式申请失败、目标没有默认堆、零字节请求是四件事。已知无默认堆的目标在需要默认堆的入口给出能力诊断；不能用未实现的默认分配器替代。仅声明空容器类型不触发分配。零长度沿用合法空表示。
4. 只在实际申请位置处理默认堆耗尽。禁止通过捕获整个函数并比较 ErrorId 消去错误。用户 init、clone、自定义回调、解析器或驱动即使返回同名错误也按原通道传播。用户可见的可恢复失败仍执行原有 defer、RAII 和部分构造清理。
5. 普通输出失败进入专属终止路径。宿主对 OOM、容量溢出、输出失败分别保留可区分的原因。终止路径不能再次申请堆空间、重新调用失败的输出 API 或等待当前持有的锁；不保证栈展开。裸机按平台提供的不可返回处理入口执行。不能靠静默丢弃错误实现 void。

## 签名迁移表

以下为语言级结果，参数和权限未注明时保持原合同。表中的“普通”仅指默认堆路径。已有定义、旧提案和新增目标分列说明。

| 操作 | 基线 | 目标 |
| --- | --- | --- |
| [Vec](../../../stdlib/coll/vec.vqr) 空构造、带元素构造、withCapacity | 空构造已不可失败，其余可失败 | 普通构造均得到 Vec，调用点不带 ! |
| Vec.push#、reserve#、reserveAdditional# | !void | void。保留原增长策略与受检容量计算 |
| Vec.insert#、splitOff#、splice 等 | 还会检查下标或区间 | 保留原可恢复的非法下标或范围错误，不能套用 Map.insert# 的规则 |
| [HashMap](../../../stdlib/coll/hash_map.vqr) 和树表 insert# | !?V | 普通表返回 ?V。缺键为 null，替换返回原值；保留原等价键替换行为 |
| 普通 Set.insert# | !bool | bool，保持原有重复项语义 |
| Map.add#、insertIfAbsent# | 030-24 提案为 !void、!bool | void、bool。add 仍保留旧键、缺键加 0 也插入、整数溢出 trap |
| getOrInsertPtr#、getOrInsertWithPtr# | HashMap 返回 !*V | 默认表且工厂不可失败时为 *V。指针仍会失效 |
| update# | 拟议编辑回调返回 !void | 保留 !void。回调失败与内存申请分开。缺键编辑失败不提交，命中失败不回滚 |
| [FixedVec](../../../stdlib/coll/fixed.vqr) 与定长队列 | 有界写入可能归还元素 | 保留具体返回枚举，不能直接简写成 !void |
| [Scanner](../../../stdlib/bufio/bufio.vqr) 默认缓冲构造 | !void 的 init，内部固定容量 4096 | 默认已验证容量构造不可失败。显式指定非法容量仍返回 InvalidCapacity |
| [fs.open](../../../stdlib/fs/fs.vqr) | 要求 OpenOptions，另有 openRead(path.Path) | 增加只读单参 str 和 path.Path 重载，均返回 !File |
| nextString#、nextInt#、nextLine# | 读取可失败且可能结束，行名见 R05 | !?T。EOF 与坏数据继续分开 |
| 普通迭代、默认收集 | 部分游标包装为 Result | 遵循 R07/R13 无分配游标门槛。纯值管道 collectVec() 只返回 Vec；源或回调若可失败需单独明确合同 |
| [Channel](../../../stdlib/channel/channel.vqr) 与 [Thread](../../../stdlib/thread/thread.vqr) | 建立、发送、接收、启动与 join 有独立错误路径 | 保留可失败入口，逐个审计非分配失败。recv# 仍用 !?T 表达正常耗尽 |

默认 HashMap 的无参构造尚需实现键策略。按 030-24 的进程级安全种子设计，宿主在启动阶段取得一次种子，失败则报告启动失败，禁止静默降级为弱种子。仅在运行环境保证种子已就绪时暴露无参构造；其他目标显式传入哈希与相等函数，或使用有错误返回的安全工厂。保留 withSecureHasher 的可恢复初始化错误。没有完成这项前置工作时示例继续使用 i64Map，不能直接删除安全构造器的 !。

## 如何保留恢复能力

当前 [Vec.withAllocator](../../../stdlib/coll/vec.vqr#L40-L55) 与普通构造返回同一 Self，HashMap 也把分配器留在实例中。不能让同一个 Vec.push# 按实例在 void 和 !void 之间切换。

**采用共享底层存储和两种静态入口。** 普通 coll.Vec、HashMap 仅持有默认堆存储。把已有显式分配器构造迁移到独立低层包 coll/storage 中的 Vec、HashMap，调用方选一次类型，保留其原有可失败操作。该包是目标，尚不存在。只交付确有调用者的低层能力，不给所有高层算法复制一份接口，不增加泛型策略参数。

```vaqrin
import (coll, coll/storage as storage, mem)

func fill(allocator: mem.AllocatorRef) !void {
    fast := coll.Vec<i32>();
    fast.push#(7);

    bounded := storage.Vec<i32>.withAllocator(allocator);
    bounded.reserve#(64)!;
    bounded.push#(7)!;
}
```

公共代码只维护一条增长、搬移、回滚与释放实现。底层在提交前返回具名失败，默认包装只将自己的分配耗尽或容量越界转入指定终止路径。低层保留原分配器身份、释放上下文、借用寿命和线程移交限制。泛型只读算法优先接受切片或既有接口，不要求两类容器互转。禁止在扩容失败时退回全局堆。需要在失败时收回原值，用已有 pushPreserving#、insertPreserving#，不建立 tryPush/tryInsert 系列。旧保存原值的调用须先迁往可恢复存储，不能降级成默认终止。

[FixedVec.push#](../../../stdlib/coll/fixed.vqr#L45-L62) 实际返回 PushResult<T>。此前讨论的 `fixed.push#(x)!` 不成立。用 switch 分辨 Stored、Full(value)、Failed(reason, value)。容量满时归还原值。insert 同时越界且满时先报索引错误。将现有重复的 FixedVec.tryPush# 实现收进 push#，先迁移类内外使用点；保留 tryRecv、trySend 等真正表示非阻塞的接口。ESP32 可优先选择数组、FixedVec、FixedDeque 和显式缓冲区，无须为默认堆策略引入整个运行时。

## 堆构造与克隆

- [旧规范 §3](../../v0.2.0/specification-draft.md#L41) 和 [EBNF](../../v0.2.0/grammar.ebnf#L295) 保持原版本。新合同不改普通 new 的词法和产生式。选中不可失败 init 或标量初始化时，`new T(args)` 得到 ^T。选中 !void 的 init 时得到 !^T，外层 ! 只打开构造错误。参数表达式自己的 ! 不会让 new 再套一层。禁止仅按类型名决定结果。
- 显式 `unsafe { new(allocator) T(args) }` 保留 !^T 和原权限约束，分配器须在释放前有效。[mem.alloc](../../../stdlib/mem/allocator.vqr) 仍返回 !?*u8，合法空请求可能得到 null。无须新增 tryNew。保留分配、求值、初始化的相对次序。可恢复初始化失败时清理已建字段和已申请存储各一次，禁止调用未完成对象的析构。
- 显式 clone 的返回由静态声明决定。已有 `clone() Self` 不加 !，用户声明的 `clone() !Self` 不剥 !。普通 Vec 的元素若选中不可失败的复制或克隆路径，返回 Self；只要选中可失败钩子，就保留 !Self。不能把 Copyable 误作自定义 clone 不失败的证据。
- 在 030-26 的能力求解中增加“选中克隆结果为 Self 或 !Self”的静态分类，按具体类型和可见钩子缓存，条件成员二选一，不以返回类型区分重载。只知道 T: Cloneable 的泛型继续使用稳定的 `core.clone(value) !T`。嵌套 Vec 逐层计算，不能证明无失败就保留错误通道。此能力落实前，保守保留 Vec.clone 的 !Self。原有 copy 次数、失败前缀清理和分配器策略仍须验证。

## 输出与线程

普通 `io.println`、`fmt.print/println` 及标准错误流对应便捷接口对普通文本、内建 Display 和编译期验证过的格式返回 void。保留原有刷新语义。动态模板错误、可失败用户格式化、显式 Writer、writeTo、flush 和 close 仍应可恢复。不能把用户格式化失败归成写入失败。若相同签名无法静态分开，动态格式统一走显式 printDynamic 或 writeTo，禁止运行时改变返回类型。

```vaqrin
io.println("ready");

var output = io.stdout();
fmt.writeTo(raw output, "{}\n", count)!;
output.flush#()!;
```

依赖管道断开处理、日志降级或退出码的程序使用后一条路径。原来的 `io.println(x)! catch ...` 必须迁到 Writer 才能保持恢复语义。清理体里原本忽略输出失败的路径不能直接换成致命打印。

线程启动、发送至已关闭通道、等待失败都保留 !。正常关闭耗尽用 null。消费者先失败时先关闭接收端唤醒阻塞发送者，再 join，保留首个业务错误并记录次级失败。不能依赖句柄析构代替等待。普通循环不暗中吞掉接收错误，使用 `for let some(word) = rx.recv#()! { ... }`。

## 实施门槛

1. 冻结当前成功与故障注入测试，先导出分配器构造点、失败处理器、间接函数签名、宏或代码生成入口。按解析到的声明迁移，禁止全文替换 !。优先迁走要求恢复的调用，再切换默认路径。
2. 独立实现存储提取与终止入口。对默认堆在首分配和扩容时注入失败，子进程断言明确 OOM 原因；容量溢出必须在申请前触发另一原因。显式分配器同点失败时检查表仍可用、原值归还、分配释放次数，不能把进程退出算通过。
3. 同步 [expressions.cpp](../../../compiler/src/expressions.cpp#L3671-L3765) 的结果预判与实际堆构造、失败合流、清理，及 [println 内建路径](../../../compiler/src/expressions.cpp#L1660-L1719)、标准包声明、格式化检查和编辑器提示。未改变 EBNF 不代表类型缓存可以继续复用。
4. 验证不可失败 init、可失败 init、显式分配器、用户钩子返回同名错误、零尺寸、无默认堆、固定容器归还、无效 UTF-8、空输入、坏格式、断管和通道取消。对 void 后多写 !、漏处理 Result 各设独立合法对照与首错跨度。测试 O0/O2、Debug/Release、安装后包和冷热缓存。
5. 使用 [旧探针](review.py) 和匹配的旧工具链复核基线。另建新签名组保留原输入和业务结果；只允许本决议列明的终止与恢复路径差异。未能证明失败仅来自默认分配的接口保持原 Result。通过前不得宣布新写法已可编译。
