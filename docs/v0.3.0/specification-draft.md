# v0.3.0 语言规范草案

> [ADR-030-19 简化提案（待确认）](simplification.md)　§1 自动特化、§7 自动派生改按提案评审。§2–5 分阶段，§6 先限局部表达式。

状态：设计目标，非已实现文法。未在此变更的语义沿用 v0.2.0 的目标规则；冲突处须经独立 ADR 和测试定稿。示例采用目标拼写，不构成当前编译器接受性声明。

## 1. 绑定参数 param

### 1.1 概念

类的 param 是构造时确定、在对象生命周期内不可重新绑定的配置值。每一项独立采用静态绑定或运行期绑定。静态绑定的规范化值参与具体类型身份，不要求运行期字段；运行期绑定的标记参与类型身份，具体值存储于对象中。param 是语义性的类型参数机制，不是优化提示。普通 var、const、comptime const 的既有含义不改变；不借此恢复已删除的独立 const T。

```vaqrin
class Multiplier {
    param factor: i32;

    pub method calculate(x: i32) i32 {
        x * factor
    }
}

var a = Multiplier(10);
var b = Multiplier(input()!);
```

a 推导为 Multiplier<10>，b 为 Multiplier<runtime>。二者具有相同的方法语义，不是同一具体类型。runtime 为拟议的绑定标记，仅用于类型实参位置，不是值或动态类型。

```vaqrin
class Led {
    #copy: disabled

    param pin: i32;
    param activeLow: bool = false;

    pub init(initialOn: bool = false) !void {
        // 获取资源、初始化；真实实现必须有回滚和析构。
    }
}
```

| 声明 | 对象语义 | 类型/存储 |
| --- | --- | --- |
| var | 可变状态 | 普通字段 |
| 不可变字段（具体拼写待定） | 构造后不可重新赋值 | 普通存储 |
| param | 构造时绑定，之后不能重新绑定 | 静态值或运行期绑定 |
| comptime param | 必须在编译期绑定 | 静态值进入类型 |

初期限制 param 为适合规范化、按值读取的纯值，禁止拥有硬件、可变借用、任意运行期地址和自定义析构等资源类型。不能通过字段赋值、mut 参数、ref#、raw 写地址、反射或可写别名修改绑定。首版不提供绑定字段地址或长期借用；读取静态/动态绑定遵循一致的值语义。复制、移动、析构仍由现有所有权规则决定，不能因静态参数无存储就变成 Copyable。深层不可变性不能由一个不可重绑定的指针推出，故先限制可绑定类型。

### 1.2 构造与具名参数

目标规则：声明顺序中的 param 形成构造参数前缀；构造器 init 的普通形参在其后。自动绑定在普通字段初始化和 init 执行之前完成。默认表达式、访问权限、名称冲突、重载选择及错误传播需统一。建议具名参数以 name: value 书写，允许省略有默认值的参数；同名重复、未知名、位置/具名重复交付均报错。实际参数按源代码顺序只求值一次，默认值按声明规则求值，不允许向后依赖或在类型推导时执行运行期副作用。若默认值依赖运行期数据，则运行期绑定；comptime param 不允许这种情况。具体默认值求值阶段、普通参数具名调用文法与重载排名须单独验收。

```vaqrin
var a = Led(15)!;                                // Led<15, false>
var b = Led(15, activeLow: true)!;               // Led<15, true>
var c = Led(readPin()!, activeLow: true)!;        // Led<runtime, true>
var d = Led(readPin()!, activeLow: readPolarity()!)!;
var e = Led(17, activeLow: true, initialOn: readState()!)!;
```

最后一个例子的 initialOn 是普通初始化参数，即使为常量也不参与类型身份，不需要长期保存。每个 param 独立绑定，不递归分析任意 Config 的字段。需要独立特化的配置由库作者声明为独立 param；配置值本身若为结构化类型，按整个参数处理。普通参数仍可进行常量传播，但优化不得改变语言级类型。

绑定判断采用语言定义的编译期表达式，而非优化器常量传播：字面量、合法常量运算、comptime const、可执行的 comptime func、外层静态 param 可参与。普通 var、普通运行期 const、运行期调用/读寄存器不因值恰好恒定而改变绑定。静态求值错误不得降级为运行期实例；真正依赖运行期值才可采用动态绑定。现有类型推断中的上下文只用于合法值类型/字面量检查，不反向选择静态或动态绑定。绑定模式和静态参数值均须加入 canonical key，跨优化等级稳定。

### 1.3 显式绑定及统一类型

```vaqrin
var a = Led<15, true>()!;
var b = Led<runtime, true>(16)!;
var c = Led<runtime, runtime>(17, false)!;

type ActiveLowLed = Led<runtime, true>;
var lights = [_]ActiveLowLed{
    ActiveLowLed(15)!,
    ActiveLowLed(16)!,
    ActiveLowLed(17)!,
};
```

显式静态实参已完成绑定，不再次作为运行期参数传入；动态标记对应的参数仍由构造器接收。显式 runtime 不因实际传入常量而改变类型。普通泛型参数和 param 的实参顺序、默认值、命名实参、部分显式实参应有唯一解析规则，暂建议先普通类型/值泛型再按 param 声明顺序。裸类名在类型位置是否自动表示全 runtime 的具体类型尚待定稿；禁止将裸类型族误当作无布局的运行期类型，comptime param 必须提供静态实参。首版使用明确的全/部分 runtime 绑定或普通类型别名解决统一存储问题。

同一类型族的不同绑定实例不能任意赋值，使用泛型/接口、异构元组或显式 runtime 实例。若日后提供 intoRuntime 类消费型转换，必须证明能合法转移所有权及相关借用和析构义务，不重新占用或初始化硬件；不得自动为任意 param 类生成转换（可能改变内部成员类型、布局或自引用）。首版不依赖这种转换。禁止通过赋值目标悄悄改变推导策略。类型推导、显式绑定、类型族与接口匹配应各自独立可解释。

```vaqrin
class FixedBuffer<T> {
    comptime param capacity: usize;

    var data: [capacity]T;
    var length: usize = 0;
}

var buffer = FixedBuffer<u8>(128);
```

普通 param 可能动态，不能无条件作为数组长度、字段类型或类型实参中的值；只能在静态实例或静态分支中使用。comptime param 是强制静态绑定的语义糖，运行期 n 必须拒绝。

### 1.4 组合与类初始化

```vaqrin
class TrafficLight {
    #copy: disabled

    param redPin: i32;
    param yellowPin: i32;
    param greenPin: i32;

    var red = emb.Led(redPin)!;
    var yellow = emb.Led(yellowPin)!;
    var green = emb.Led(greenPin)!;

    pub method# stop() !void {
        red.on#()!;
        yellow.off#()!;
        green.off#()!;
    }

    pub method# go() !void {
        red.off#()!;
        yellow.off#()!;
        green.on#()!;
    }
}
```

目标为字段类型推导、绑定传播和可失败字段初始化：TrafficLight(15, 16, 17)! 生成已绑定字段类型；动态外层 param 则生成相应动态成员。实际运行期字段初始化必须在构造时执行，顺序确定，失败时逆序清理已取得资源，不得提前执行硬件操作。自动生成 fallible init、字段默认值、继承既有初始化器语义需专门规范；禁止把示例误认为 v0.2.0 已支持。类型求值只分析初始化表达式类型，不执行它。参数和成员命名遮蔽遵循既有 self 规则。

### 1.5 实现模型

隐式泛型绑定的概念 lowering：

```vaqrin
enum Binding<T> {
    Static(T),
    Runtime,
}

class Multiplier<comptime Factor: Binding<i32>> {
    comptime if Factor.isRuntime() {
        var storedFactor: i32;
    }

    method getFactor() i32 {
        comptime if Factor.isStatic() {
            Factor.value()
        } else {
            storedFactor
        }
    }

    pub method calculate(x: i32) i32 {
        x * getFactor()
    }
}
```

此为语义示意，Binding 可以为编译器内部表示，不要求用户可构造标记。复用现有 canonical 类型池、泛型实例、comptime if、构造推导、错误清理。为静态值移除配置字段，保留必要状态与 SDK 句柄。零大小类型及其地址、析构、ABI 规则须单独验证，不保证对象必然无内存或没有调用开销。按规范化值复用实例、限制预算并诊断；不能因编译预算或优化级别偷偷退化为另一类型。跨包缓存和 mangling 必须使用稳定类型身份。现阶段不引入 comptime?、meta.runtime、meta.storageType/store 以及任意聚合的逐字段部分求值，避免类型随任意表达式的细节变化。

## 2. 结构化编译期值

扩展标量编译期值参数到布尔、整数、枚举、元组、定长数组、合适的值类、后续文本等。区分能在编译期存在/计算的值与可充当泛型键的稳定值（暂称 ComptimeValue 与 ComptimeKey，命名/是否公开能力待定）。临时编译期地址、任意运行期指针、带资源所有权的值不得作为键。

同名义类型、规范化后的相同字段值及相同静态绑定应形成同一类型实例。构造字段书写顺序、未初始化 padding、编译进程指针、LLVM Constant 对象地址均不得参与键。浮点 ±0、NaN、字符串、嵌套值等须定义精确相等/序列化，未定义前拒绝作为键。泛型键与普通运行期相等运算分离。

## 3. 类型值与编译期类型计算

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

pub suffix ip4(value: str) !net.Ipv4Address {
    net.parseIpv4(value)!
}

import suffix (time.ms, units.kHz, units.deg, net.ip4)

var period = 500ms;
var frequency = 5kHz;
var angle = 90deg;
var ip = "192.168.4.1"ip4;
```

上面采用可失败后缀声明的候选拼写：成功的字面量类型为结果载荷 T，失败产生编译诊断，不在运行期生成 Result；无失败转换可返回 T。精确文法和错误信息待专门 ADR，不能把现有 ! 传播规则静默改为编译错误。NumberLiteral 为编译期精确值，保留进制、有效数字、指数，提供显式整数/浮点转换、精确缩放与舍入接口。0.1ms 精确转换为 100000ns；0.1ns 在整数纳秒表示下默认拒绝或按明确转换规则舍入。溢出不得回退运行期。负号按一元运算处理，验证负数及最小整数边界。

| 写法 | 规则 |
| --- | --- |
| 10ms、2.5GHz、1e3Hz | 紧邻数字与后缀 |
| 10 ms | 非后缀 |
| 10u32 | 内置 |
| 10u32ms | 不叠加后缀 |
| -10ms | 先构造后缀值，再一元负号 |
| 0xFFms | 首版不支持自定义非十进制数字后缀 |

明确指数 e/E、数字进制、Unicode 标识符及内置位宽后缀的扫描边界；未知后缀在名称解析诊断。字符串后缀首版仅支持编译期完整字符串字面量，动态插值不适用。支持 UUID、IPv4、GPIO 标识、正则表达式等后续库应用；GPIO 后缀只产生标识，不获取资源。通用机制独立于嵌入式。

首版物理量使用名义类型与明确转换/运算符合同：Duration(ns/us/ms/s/min/h)、Frequency(Hz/kHz/MHz/GHz)、Voltage(uV/mV/V/kV)、Current(uA/mA/A)、Resistance(ohm/kohm/Mohm)、Power(mW/W/kW)、Capacitance(pF/nF/uF)、Angle(deg/rad)、AngularVelocity(rpm)、Baudrate(baud)、DataSize(B/KiB/MiB/GiB)、DataRate(bps/kbps/Mbps)、Ratio(pct)。复用既有 time.Duration；百分比不用 % 避免取模歧义。1s+500ms 合法，5V+500ms 拒绝；5V*2A 可返回 Power。将来可用 Quantity<T, comptime D: Dimension> 通用量纲计算；同量纲不等于同工程语义，Hz/baud/rpm 不隐式互换；deg/rad 的精度、比例范围、仿射单位另行规范。

## 5. 简化函数效果推导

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

拟议能力 NoHeap、NonBlocking、InterruptSafe 由编译器检查，不允许 #implements 冒充。InterruptSafe 首版应明确定义为通过已知效果与目标平台调用限制检查，并非完整 ISR 安全证明；若名字可能误导，待 ADR 确定是否使用更窄名称。IRAM、ISR ABI、可重入性、捕获生命周期、并发和硬件同步独立验证。NonBlocking 不保证终止、无自旋或硬实时。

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

class 定义命名名义类型，object 同时定义匿名名义类型和构造表达式，record 为结构化数据类型，interface 为能力合同。object 不是匿名记录的别名：支持普通成员、字段类型推导、方法及接收者权限、接口实现、class 已有的适用能力/所有权声明和自定义 deinit。成员权限沿用 class；方法只通过本对象的 self 或已合法解析的成员名访问接收者。使用已有 #implements 等声明，不新建继承或派发机制。首版不支持 param/comptime param、独立 init 或构造器重载、额外泛型形参、隐式捕获；初始化参数已经体现在字段初始化中。成员中的普通类构造仍可使用 param 特化。对象不要求有名字或全局可访问；匿名名义类型仍可作为局部类型推导、具体泛型实参和外层类的推导字段类型。

### 6.2 类型身份与实例

```vaqrin
var a = object { var value = 10; };
var b = object { var value = 10; };
```

a 与 b 的结构相同而名义类型不同。身份由包/模块、词法声明身份（同一个 object 表达式）及其外层具体泛型实例共同确定；不能按文本结构合并，也不能仅以行号或编译器内存地址作为身份。对同一表达式在相同泛型实例中的多次运行期求值，各次产生独立实例但共享一个类型。类型确定发生于编译期，类型检查不得触发运行期初始化。缓存、mangling、跨包实例化、格式化前后 AST 身份和调试名必须保持相应一致性；源码编辑后的缓存失效规则沿用编译器机制。

```vaqrin
for i = 0; i < 3; i += 1 {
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

此处循环头为语义示意，具体初始化语法以既有文法为准。无需单例限制，也不允许把同一类型的多个实例合并为全局对象。不同匿名名义类型不能仅因字段相同而直接赋值；使用普通泛型、已实现接口或显式的合法转换。

### 6.3 词法作用域、外部值及所有权

字段初始化表达式在构造点具有正常的词法值环境，允许通过显式字段初始化复制 Copyable 值或 move 转移所有权。方法体和 deinit 不隐式捕获外层运行期局部变量、借用或外层 self；它们可访问自己的成员、正常可见的包级名称和合法编译期类型/常量及外层泛型绑定。禁止因为成员初始化引用局部变量而让其他成员方法获得该局部变量的隐式访问权。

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

反例：方法直接读取未保存的外层运行期 x，或隐式读取外层 Robot 的 self；应诊断并要求显式传值、合法字段或方法参数。显式初始化不能绕过 Copyable/Movable、借用逃逸、部分移动、初始化状态检查；外层局部值一旦实际 move，构造后续失败也不会凭空恢复该所有权。失败分支中的使用合法性应由现有流分析确定。首版不增加隐式捕获列表、隐藏字段或借用存储规则。初始化器对已初始化成员的访问、遮蔽以及与外层同名变量的查找细节，须与 class 初始化语义共同定稿，不允许读取未初始化成员或泄露未完成的 self。

### 6.4 构造、失败边界及清理

将对象表达式视为一次自动合成构造；每个成员初始化按确定的声明顺序执行一次，先确定类型、权限和失败合同，再执行实际初始化。构造中的 ! 传播以该合成构造为边界；有传播失败路径时表达式结果为 !AnonymousClass，而非隐式传播到调用者。调用者使用普通 !、catch 等既有机制处理。无失败路径时直接产生 AnonymousClass 值。方法、deinit 自己的失败语义独立，不会因方法体存在 ! 而令构造变为可失败。

```vaqrin
var device = object {
    var light = emb.Led(15)!;
    var motor = emb.Servo(17)!;
    var display = emb.Display(...)!;
}!;
```

若 display 构造失败，按逆序清理已成功构造的 motor 和 light；未成功构造的字段不得析构，完整对象的自定义 deinit 只能在完成初始化后执行。各字段内部部分初始化由各自构造器负责回滚。外层 ! 再传播错误。初始化、失败清理、临时值、外层 move/借用均复用现有 class 和 full-expression 规则。类型推导及编译期检查不能重复执行运行期字段表达式。硬件构造是否可失败由 SDK/设备合同决定。

```vaqrin
var counter = object {
    var count = 0;
}; // 无需 !
```

精确的表达式文法、推导错误边界和合成构造实现需验收；首版建议每个需要值的字段均有合法初始化器，不暴露独立构造器语法。

### 6.5 存储、移动和成员组合

普通局部变量、临时值、外层类字段、包级变量以及现有合法堆分配路径决定存储与生命周期。object 不改变这些规则，不自动分配堆、不保证静态或稳定地址，也不自动不可复制/不可移动。Copyable、Movable、Sendable、Shareable 等能力由普通 class 能力推导和实际成员决定；资源所有者仍不可复制。需要稳定地址的 SDK 回调、DMA、缓冲区等须遵守借用/异步生命周期、稳定拥有存储和现有 FFI 约束；不能假定 object 或普通 Box 赋予任意地址固定保证。首版不引入专门的 new object 语法；优先使用已有合法分配路径，不能用匿名类型绕过 ABI、生命周期或布局限制。

```vaqrin
class Robot {
    var controller = object {
        var speed = 0;

        pub method# stop() void {
            speed = 0;
        }
    };
}
```

每个 Robot 实例有独立 controller，类型由其声明位置和外层实例身份确定。包级 object 完全遵守普通包级初始化规则；若现有规则禁止可失败运行期初始化，则同样禁止。应用硬件建议在 main 或明确初始化函数中创建。不引入 init Door、第一次访问懒初始化、特殊启动/销毁顺序或全局唯一对象声明。静态存储也不自动意味着线程安全。硬件资源冲突仍由 [嵌入式框架第 4 节](embedded-design.md#4-硬件资源所有权与冲突)的资源机制处理：同一个 object 表达式可求值多次，不可将类型身份误作资源独占证明。

### 6.6 接口与边界

```vaqrin
var handler = object {
    #implements: EventHandler

    var count = 0;

    pub method# onEvent(event: Event) void {
        count += 1;
    }
};
```

可作为接口实现者、泛型策略、Mock、局部服务和具体装置。方法调用、接口约束、接收者权限和效果推导沿用既有规则。泛型传递无需引入虚函数或堆分配。匿名类的返回类型、跨包公开 ABI、自动类型擦除、匿名类型别名及返回类型推导不属于首版前置；需要明确公开签名时，使用命名 class 或已有合法接口抽象，不能假定未实现的接口值表示。类型身份不是运行期反射对象。

### 6.7 前端实现和验收边界

优先 lowering 为内部匿名 class 与自动构造表达式；复用字段类型推导、泛型实例缓存、现有所有权/RAII、效果分析及 LLVM lowering。编译器必须区分字段初始化的构造点环境与方法自己的接收者/局部环境；不要直接把整个 object AST 移到包级而丢失词法类型及显式初始化外部值的语义。对于包含 move、临时值和 fallible 表达式的初始化，复用统一求值及清理路径。匿名类型、构造表达式及生成方法的调试位置、格式化、LSP、诊断、缓存需覆盖。没有特殊单例运行时，也没有自动全局初始化机制。详见 [实施计划](implementation-plan.md)。

本节明确采纳即时匿名类对象模型；成员文法、生成构造与词法查找的细节尚待定稿，不将示例视为现行编译器已实现语法。

## 7. Cloneable 显式克隆能力

对应 ADR-030-18，完整语义、兼容矩阵与验收见 [Cloneable 设计与迁移](cloneable-design.md)。Copyable 蕴含 Cloneable，Movable 独立；普通隐式复制保持不可失败，禁止自动调用 clone。新增内建静态能力 Cloneable、core.clone<T: Cloneable>(value: in T) !T 与 meta.isCloneable<T>()。已有公开安全只读特殊成员 clone() Self / clone() !Self 保持精确返回类型；通用入口优先选定公开安全 clone，否则 Copyable 回退普通 copy，否则合法自动结构克隆。普通非 Copyable 数据类在无自定义资源/初始化/复制合同、显式禁复制或名称冲突，且成员均 Cloneable 时可合成 clone() !Self；tuple、array、enum、Optional、Result、record/object 等按实际载荷与普通 class 规则推导。默认组合对 Copyable 成员沿用普通 copy，其余显式 core.clone；不复制借用指向、裸指针目标或独占硬件资源，不重新求值默认字段/绑定。失败清理遵循 RAII；效果来自实际实现与失败清理，Cloneable 不保证 NoHeap 或 ISR 安全。Vec 仍 #copy: disabled，动态容器 clone 返回 !Self，已有固定容器 Copyable 分支 clone() Self 保持；新增 Cloneable-only 分支显式返回 !Self。禁止仅为泛型能力迁移而放宽原有按值 API 的 Copyable 约束。实现/测试 Pending。
