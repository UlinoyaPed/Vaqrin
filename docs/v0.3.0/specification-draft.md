# v0.3.0 语言规范草案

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
