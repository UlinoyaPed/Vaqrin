# v0.3.0 语言规范草案

> [ADR-030-19 首版范围](simplification.md)。以下是本次修订后的实施草案；§2、§3、§5 留作后续研究。

状态：设计目标，非已实现文法。未在此变更的语义沿用 v0.2.0 的目标规则；冲突处须经独立 ADR 和测试定稿。示例采用目标拼写，不构成当前编译器接受性声明。

## 1. 设备配置沿用普通构造（ADR-030-21）

本节约束设备库的设计，不增加语言文法。参照 [v0.2.0 文法](../v0.2.0/grammar.ebnf) 的 field、constructor、generic-parameter 和 [聚合初始化规则](../v0.2.0/specification-draft.md)。这些是目标合同，实际实现覆盖度需通过探针确认。

| 要表达的事实 | 写法 | 影响 |
| --- | --- | --- |
| 构造时需要一个值 | 普通 init 形参 | 按调用顺序求值一次，不自动声明字段 |
| 实例需要长期保留只读值 | 私有 const 字段，构造时初始化 | 允许来自运行期，不参与类型身份 |
| 操作会改变状态 | 私有 var 字段和 method# | 仍受接收者权限与所有权检查 |
| 值决定布局，例如定长数组长度 | 既有泛型形参 `<comptime N: usize>` | 显式类型实参，如 `Buffer<128>`；不从普通构造调用猜测 |

```vaqrin
class Multiplier {
    const factor: i32;
    pub init(x: i32) : factor(x) {}
    pub method calculate(x: i32) i32 { x * factor }
}
```

`Multiplier(10)` 与 `Multiplier(readFactor()!)` 同型。构造参数名可与字段名不同。只读限制沿既有拥有路径生效，不保证指针目标不变，也不承诺无存储。需要 move、close 的拥有者保持可写，避免把整个设备声明为 const。

`emb.Led(15)!`、`emb.Led(readPin()!)!` 和 `emb.Led(15, {activeLow: true})!` 的成功载荷均为 emb.Led。第二实参由唯一确定的选项类型提供上下文，字段名属于聚合值。禁止依靠字段形状选择重载。选项通过普通字段默认值补齐；不新增具名实参、默认形参或隐式构造槽。

同一合法调用在 O0/O2 的类型、布局合同、求值顺序、错误传播和清理一致。运行期值可在优化后成为常量，不能因而取得编译期实参资格。反过来，字面量不会自动创建新的泛型实例。设备规则见[嵌入式设计](embedded-design.md)。

## 2. 结构化编译期值

> 后续阶段草案，不是首版发布条件。

后续研究哪些标量、元组、定长数组、值类及文本适合作为编译期键。区分能在编译期存在/计算的值与可充当泛型键的稳定值（暂称 ComptimeValue 与 ComptimeKey，命名/是否公开能力待定）。临时编译期地址、任意运行期指针、带资源所有权的值不得作为键。

同名义类型、规范化后的相同字段值及相同静态绑定应形成同一类型实例。构造字段书写顺序、未初始化 padding、编译进程指针、LLVM Constant 对象地址均不得参与键。浮点 ±0、NaN、字符串、嵌套值等须定义精确相等/序列化，未定义前拒绝作为键。泛型键与普通运行期相等运算分离。

## 3. 类型值与编译期类型计算

> 后续阶段草案，不是首版发布条件。

### 3.1 type 元类型

type 只存在于编译期；类型值可比较、放入编译期聚合、传递、返回、查询和构造，不进入运行期存储/外部 ABI，不将编译器地址当作目标指针。

```vaqrin
comptime const T: type = i32;
comptime const U: type = [16]T;

comptime func Array(T: type, n: usize) type {
    [n]T
}

type Buffer = Array(u8, 128);

comptime func Pointer(T: type, writable: bool) type {
    if writable { *T } else { *const T }
}
```

T: type 自然要求编译期存在，不需要重复标记。类型表达式中的函数调用、类型值表达式、类型/值名称解析和依赖式返回类型的文法需定稿。所有实例最终具有编译期确定的具体布局；禁止未知运行期值进入类型表达式。现有泛型仍保留。

### 3.2 类型构造与匿名记录

允许数组、指针、Box、Optional、Result、普通泛型实例、元组与受控的记录构造；函数类型构造后续完善。不开放任意 AST 注入、类方法生成或运行期类型对象。

```vaqrin
var point = .{x: 10, y: 20};

type Point = record {
    x: i32,
    y: i32,
};
```

拟议 .{...} 推导匿名结构记录，与已知目标类的 {...} 聚合初始化区分。记录类型身份由规范化字段名、顺序及类型确定；重复字段错误，字段顺序影响布局、初始化和逆序清理。class 保留名义类型身份；tuple 保留位置与元素类型身份。记录可持有不可复制资源，能力递归推导。无需自定义构造器、类方法或运行期元数据。空记录、ABI 表示、布局对齐和权限细节待定。

```vaqrin
comptime const PointType = meta.record(
    [_]meta.Field{
        {name: "x", type: i32},
        {name: "y", type: f64},
    }
);
var p: PointType = {x: 10, y: 3.14};
```

meta.record、meta.fields、meta.field、meta.construct 等为拟定受控接口；元数据字段类型和 FieldList 编译期存储机制待定。构造器、字段访问、move/drop/初始化和私有字段访问不得因反射而被绕过。meta.typeOf(expr) 是不执行表达式的静态查询，仍要求表达式合法。已有 meta.sizeOf<T>()、alignOf<T>()、isCopyable<T>()、isMovable<T>() 等可复用。依赖式返回类型须先完成编译期实参绑定与类型求值，再确定运行期 ABI。

### 3.3 实现架构

原 v0.2.0 CTFE 通过临时 LLVM IR 与解释器获得 LLVM Constant；类型由前端 Type 对象和 canonical cache 管理。此前审查的源码基线为 467a8ee03dfb03eaba44996688055c57ebad4e9e，最新分支需要重新定位后实施。建议逐步引入语义层/Typed HIR 的元求值器，MetaValue 支持标量、聚合、文本、编译期地址和规范化 TypeId；类型值不直接降低为 LLVM 整数。普通数值 CTFE 可暂保留现路径，语义必须与新路径一致（溢出、错误传播、初始化、析构、求值顺序）。按需类型构造、缓存、依赖环、递归深度和 fuel 预算；记录类型构造仍使用统一布局、有限大小、所有权能力检查。禁止编译期访问硬件、外部 I/O 或任意宿主 FFI，编译期内部暂存分配不等价于目标运行期分配。

## 4. 用户可扩展字面量后缀

引入拟议 suffix 声明，后缀转换强制编译期执行，只生成可安全嵌入目标程序的值。独立后缀名字空间、pub 可见性、显式导入、as 重命名、冲突拒绝；不由预期返回类型隐式消歧。保留 iN、uN、f32/f64 等既有数字类型后缀。

```vaqrin
pub suffix ms(n: meta.NumberLiteral) !time.Duration {
    time.Duration.fromNanos(n.scaledInt<i64>(1000000)!)
}

import suffix (time.ms, units.kHz, units.deg)

var period = 500ms;
var frequency = 5kHz;
var angle = 90deg;
```

上面采用可失败后缀声明的候选拼写：成功的字面量类型为结果载荷 T，失败产生编译诊断，不在运行期生成 Result；无失败转换可返回 T。精确文法和错误信息待专门 ADR，不能把现有 ! 传播规则静默改为编译错误。NumberLiteral 为编译期精确值，保留进制、有效数字、指数，提供显式整数/浮点转换、精确缩放与舍入接口。0.1ms 精确转换为 100000ns；0.1ns 在首版整数纳秒表示下拒绝。溢出不得回退运行期。负号按一元运算处理，验证负数及最小整数边界。

| 写法 | 规则 |
| --- | --- |
| 10ms、2.5GHz、1e3Hz | 紧邻数字与后缀 |
| 10 ms | 非后缀 |
| 10u32 | 内置 |
| 10u32ms | 不叠加后缀 |
| -10ms | 先构造后缀值；仅当结果类型原本支持一元负号才合法 |
| 0xFFms | 首版不支持自定义非十进制数字后缀 |

明确指数 e/E、数字进制、Unicode 标识符及内置位宽后缀的扫描边界；未知后缀在名称解析诊断。字符串后缀（IPv4、UUID 等）留待后续。首版设备 API 必须可用显式构造；数值后缀是可独立验收的便利层，不是 SDK 前置。

首批只接时间、频率、角度和比例；电压、电流及更多单位在有实际 API 需求时加入。类型保持名义区分，如 Hz 与 baud 不隐式互换。复用现有 Duration 合同：加法用 `.add(...)!`，不承诺新 `+` 或一元负号。精确转换按目标表示校验，不经浮点近似，不静默截断或饱和。通用 Quantity、跨单位乘除与浮点舍入后续独立审查。

## 5. 简化函数效果推导

> 后续阶段草案，不是首版发布条件。

普通函数不添加 effects(...)、#noalloc、#nonblocking 等声明。编译器自动推导三个可能效果：Heap（堆分配/释放）、Block（阻塞等待）、TaskOnly（普通任务上下文要求）；另有未知外部效果状态。首版不引入效果多态、效果处理器、within、纯函数证明或执行时间证明。效果不替代 # 接收者权限、unsafe、所有权、并发安全或生命周期验证。

库在需要保证的回调接口提出能力约束（目标拼写）：

```vaqrin
func registerInterrupt<F: func() void + InterruptSafe>(
    handler: move F
) !void {
    // 由 SDK 注册合法回调
}

type Handler = func() void + InterruptSafe;
```

拟议能力 NoHeap、NonBlocking、InterruptSafe 由编译器检查，不允许 #implements 冒充。未来引入 InterruptSafe 时应明确定义为通过已知效果与目标平台调用限制检查，并非完整 ISR 安全证明；若名字可能误导，待 ADR 确定是否使用更窄名称。IRAM、ISR ABI、可重入性、捕获生命周期、并发和硬件同步独立验证。NonBlocking 不保证终止、无自旋或硬实时。

直接调用分析局部效果和传递调用，递归 SCC 不动点求解，泛型按实例推导；间接调用使用可调用类型的效果上界，无保证则按未知。强保证可放宽，反向须重新证明；接口实现检查、泛型约束、函数指针效果擦除和 callable receiver/mode 规则不得失效。构造、复制、clone、deinit、defer、赋值替换、错误传播及临时销毁等所有隐式操作计入；闭包创建、调用、销毁分别推导。分析在语义阶段完成，不依赖 LLVM DCE/优化级别；可排除语义上未选择的 comptime 分支。错误显示引入效果的完整调用路径。

FFI 为可信边界：未知默认不得满足严格约束。由平台绑定维护实际版本/目标/构建配置对应的可信合同，普通 unsafe 不消除效果。预编译包保存效果摘要，依赖变化失效重检；不得让旧摘要假装仍有效。应用层不用手写注解。首版仅实现明确有用的检查，独立于复杂实时证明。

## 6. 即时匿名类对象 object

对应 ADR-030-17。设计方向：object 是表达式，在编译期定义匿名名义类类型，在每次求值时立即构造该类型的一个实例。没有独立的单例、静态存储、全局注册、隐式堆分配或运行期对象模型；与 class 共用类型、布局、方法、接口、所有权、错误传播、析构和效果规则。

### 6.1 基本语义与成员

```vaqrin
var counter = object {
    var count = 0;

    pub method# next() i32 {
        count += 1;
        count
    }

    pub method get() i32 {
        count
    }
};
counter.next#();
counter.get();
```

class 定义命名名义类型，object 同时定义匿名名义类型和构造表达式，record 为结构化数据类型，interface 为能力合同。object 不是匿名记录的别名：首版支持初始化字段、普通方法及接收者权限、自定义 deinit；接口实现和跨包匿名实例推后。成员权限沿用 class；方法只通过本对象的 self 或已合法解析的成员名访问接收者。沿用普通 class 的权限与所有权，不新建派发机制。首版不支持独立 init 或构造器重载、额外泛型形参、隐式捕获；初始化参数已经体现在字段初始化中。字段中的设备构造沿用 §1。对象不要求有名字或全局可访问；匿名名义类型仍可作为局部类型推导、当前模块的普通泛型实参。

### 6.2 类型身份与实例

```vaqrin
var a = object { var value = 10; };
var b = object { var value = 10; };
```

a 与 b 的结构相同而名义类型不同。身份由包/模块、词法声明身份（同一个 object 表达式）及其外层具体泛型实例共同确定；不能按文本结构合并，也不能仅以行号或编译器内存地址作为身份。对同一表达式在相同泛型实例中的多次运行期求值，各次产生独立实例但共享一个类型。类型确定发生于编译期，类型检查不得触发运行期初始化。缓存、mangling、跨包实例化、格式化前后 AST 身份和调试名必须保持相应一致性；源码编辑后的缓存失效规则沿用编译器机制。

```vaqrin
for i in 0..3 {
    var counter = object {
        var count = 0;
        pub method# next() i32 {
            count += 1;
            count
        }
    };
    counter.next#(); // 每个实例独立从 1 开始
}
```

无需单例限制，也不允许把同一类型的多个实例合并为全局对象。不同匿名名义类型不能仅因字段相同而直接赋值；使用普通泛型、已实现接口或显式的合法转换。

### 6.3 词法作用域、外部值及所有权

字段初始化表达式在构造点具有正常的词法值环境，允许通过显式字段初始化复制 Copyable 值或 move 转移所有权。首版每个实例字段必须有初始化器，方法和 deinit 不参与初始化。方法体和 deinit 不隐式捕获外层运行期局部变量、借用或外层 self；它们可访问自己的成员、正常可见的包级名称和合法编译期类型/常量及外层泛型绑定。禁止因为成员初始化引用局部变量而让其他成员方法获得该局部变量的隐式访问权。

```vaqrin
var x = 10;
var light = emb.Led(15)!;

var controller = object {
    var value = x;
    var indicator = move light;

    pub method get() i32 {
        value
    }

    pub method# enable() !void {
        indicator.on#()!
    }
};
```

反例：方法直接读取未保存的外层运行期 x，或隐式读取外层 Robot 的 self；应诊断并要求显式传值、合法字段或方法参数。显式初始化不能绕过 Copyable/Movable、借用逃逸、部分移动、初始化状态检查；外层局部值一旦实际 move，构造后续失败也不会凭空恢复该所有权。失败分支中的使用合法性应由现有流分析确定。首版不增加隐式捕获列表、隐藏字段或借用存储规则。首版字段初始化器只在构造点词法环境解析，不读取目标对象的任何字段，也不暴露未完成的 self。例如 `var x = x` 的右侧只查找外部 `x`；需要让两个字段共享计算结果时先在外层显式绑定。

### 6.4 构造、词法传播及清理（ADR-030-28）

object 正常完成时始终得到 AnonymousClass，不依字段中是否出现 !/? 推断 Result/Optional。字段初始化在构造点按声明顺序求值一次，沿用 v0.2.0 表达式的词法信号路由；object 自身不构成新错误或缺失边界。#、move、借用、初始化和 full-expression 合同不变。方法/deinit 拥有各自的函数边界。字段存储 !T 或 ?T 不触发信号。

```vaqrin
func control() !void {
    var device = object {
        var light = emb.Led(15)!;
        var motor = emb.Servo(17)!;
        pub method# enable() !void {
            light.on#()!;
            motor.setAngle#(90deg)!
        }
    };
    device.enable#()!;
}
```

若 motor 初始化失败，已成功初始化的 light 逆序清理后，错误沿现有 ! 路由到外层函数。局部处理器也可以捕获整个表达式：

```vaqrin
var device = object {
    var light = emb.Led(15)!;
    var motor = emb.Servo(17)!;
} catch (reason) {
    return reason;
};
```

此处假定外层允许返回该错误。catch 后备必须与匿名类类型相容或为 never；另一词法位置的 object 不同型。缺失传播与 orelse 同样沿既有规则。没有合法传播目的地时编译错误；不得静默生成 Result。迁移旧草案的末尾 }! 为 };。若需要可命名的失败结果，使用普通 class 的可失败 init。

未成功构造的字段不得析构，完整对象的自定义 deinit 只在构造完成后运行。向处理器传递信号或提前离开构造点前，完成先前字段的逆序清理；字段内部的部分初始化由各自构造流程负责。实际移出的源不恢复。类型检查不能额外执行初始化。实现复用完整表达式与普通 class 的清理路径，不因 lowering 为内部匿名类而引入新词法函数边界。见 [一致性修订与语义审查](semantic-review.md)。

### 6.5 首版范围

仅允许在函数、方法或其局部代码块内求值；可以绑定局部变量或用于局部表达式。类字段初始化、包级声明、专用 `new object`、匿名公开 ABI、返回类型推导及隐式类型擦除不在首版。需要可公开命名的类型时使用普通 class。实例是否可复制、可移动及何时清理仍由普通 class 的字段和规则决定；不自动分配堆、不保证地址固定。资源独占由设备库运行期保证，与对象是匿名还是命名无关。

### 6.6 前端实现和验收边界

优先 lowering 为内部匿名 class 与自动构造表达式；复用字段类型推导、泛型实例缓存、现有所有权/RAII、效果分析及 LLVM lowering。编译器必须区分字段初始化的构造点环境与方法自己的接收者/局部环境；不要直接把整个 object AST 移到包级而丢失词法类型及显式初始化外部值的语义。对于包含 move、临时值和 fallible 表达式的初始化，复用统一求值及清理路径。匿名类型、构造表达式及生成方法的调试位置、格式化、LSP、诊断、缓存需覆盖。没有特殊单例运行时，也没有自动全局初始化机制。详见 [实施计划](implementation-plan.md)。

本节明确采纳即时匿名类对象模型；成员文法、生成构造与词法查找的细节尚待定稿，不将示例视为现行编译器已实现语法。

## 7. Cloneable 显式克隆能力

见 [Cloneable 设计与迁移](cloneable-design.md)。Copyable 蕴含 Cloneable，Movable 独立；参数、赋值和迭代绝不隐式 clone。统一入口 `core.clone<T: Cloneable>(value: in T) !T` 先选公开安全的显式 clone，再回退普通复制；非 Copyable 数据类可显式申请结构派生。P2 的受限自动派生条件与兼容测试见克隆设计 §7。按 ADR-030-26，Vec 对所有 Cloneable 元素逐项调用 core.clone；这明确改变 v0.2.0 对具有公开手写 clone 的 Copyable 元素的行为，迁移路径见克隆专题。首版不追加通用递归派生或额外容器克隆接口。所有示例仍待实现与验收。

## 8. 容器操作与类型推导（ADR-030-22）

[Vec 与标准包的日常操作](vec-ergonomics.md) §3–6 是本轮修订草案的配套规则。直接遍历沿用原循环语法，对应按值、只读位置、可写位置和显式消费四种语义。ADR-030-25 通过名义 SliceSource/MutableSliceSource 与可验证借用来源支持连续存储；首版消费 Vec 仍走现有 intoIter，非连续协议独立。ADR-030-29/30 使用显式 sum<R>() 累加类型和 algo.SortOrder 排序方向，详见专题。禁止为了使普通遍历成立而隐式克隆或消费。标准包方法和自由函数共享回调的参数模式、访问权限及推导规则。下标仍提供位置，读值、借用和移动分别按原有合同判断。

聚合字段简写仅扩展 field-initializer，EBNF 差异和块歧义处理见专题 §5。它不改变目标类型推导、成员查找、初始化顺序或所有权。以专题 §1 学生成绩样例和 §6 正反例作为跨包验收。原有错误与缺失传播规则保持不变。

## 9. 关联容器的键和值（ADR-030-23，独立提案）

[容器审查 §2](collections-design.md) 提出扩展双元素循环绑定，允许分别借用键和值。键及 Set 元素只读，值的可写性由可写集合位置和显式 ref# 共同决定。该候选扩展独立于 §8 的 Vec 路径，不改变普通元组迭代、指针解引用或错误传播。

## 10. 关联容器接口与本次审查（ADR-030-27）

普通分组复用 getOrInsertPtr#，惰性工厂与缺键成功后提交分别使用 getOrInsertWithPtr#、update#。不改变普通参数求值、owned 交付、指针有效性或错误传播。所有 ADR-030-25～030-30 的正文、迁移和静态审查见 [一致性修订与语义审查](semantic-review.md)；新增能力均待验收。
