# Vaqrin v0.2.0 语言设计

目标规范。发布版本与实现状态见 [实施记录](implementation-plan.md)。未在本分支验收的语义以此为设计目标。

## 设计哲学与安全责任

Vaqrin 是强调显式语义、静态强类型、原生编译、值语义与 RAII 的系统编程语言。

- **签名即契约（Signature as Contract）**：公开签名表达参数类型、传递模式、访问权限、返回值、错误通道、泛型能力与回调签名；调用者不应靠阅读实现或试错才能使用 API。类型推导减少书写，不减少可见信息。
- **语义显式性（Semantic Explicitness）**：借用、移动及接收者调用点显式匹配签名；语法组合保持原义，不依赖空格或名字查找悄然改变结构。
- **程序员承担安全责任（Programmer-responsible Safety）**：程序员负责生命周期、非拥有引用的有效性、别名、资源操作及并发访问。语言提供明确的操作指示、必要的检查和诊断，不追求完整的静态内存安全证明。
- **显式语义与实用检查**：明确违反类型、权限、复制、移动、初始化或其他语言契约的操作必须诊断；仅因缺少生命周期或别名证明，不得拒绝程序。可疑逃逸、结构失效和数据竞争风险交给警告、可选静态分析及运行时检测工具。明确规定的越界、数值及其他 trap 不因本次定位调整而取消。
- **简单性与低开销**：复用现有参数模式和对象语义，不引入强制生命周期参数、全局借用排他证明或 Rust 式闭包 trait 体系。抽象尽可能在编译期消除开销。

资源自动释放与引用有效性是两件事：RAII 管理拥有资源的析构，程序员管理非拥有引用的有效期。语言应让正确代码易写、危险操作易识别、错误尽早发现。违反实际有效性等底层前提的行为仍可能是未定义行为；成功编译不承诺内存安全。

## 值、参数和存储位置

`T` 是数据类型。函数参数的模式参与源语言签名、泛型实例、接口匹配与间接调用。参数从左到右求值。

| 形参 | 调用点 | 所需实参与权限 |
| --- | --- | --- |
| `x: T` | `f(value)` | Copyable，独立可写副本；临时值直接初始化 |
| `x: in T` | `f(value)` 或 `f(in value)` | 只读借用可读位置、合法重借用或物化临时值；不可写、不可移出 |
| `x: mut T` | `f(mut value)` | 可写借用现有可写位置；可读取、修改、替换，不可移出，不保证排他 |
| `x: move T` | `f(move value)` | 完整、非 Copyable、Movable 所有者；新拥有临时值允许直接交付 |

调用点按签名检查参数传递模式，适用于函数、方法、构造器、接口、间接函数值、Lambda、泛型回调及延迟调用。`mut` 参数必须显式标记，具名 Move 必须显式移动；`in` 形参暂允许省略调用点 `in`，也允许 `f(in value)`，两者等义。显式 `in` 仅匹配 in 参数，普通 Value 不可加 `in`/`mut`。缺少必需的标记、错配标记、将引用冒充所有者或仅按模式重载必须诊断。先以 Dijkstra 回调和真实标准库代码检验是否应强制 `in`，本轮不设强制标注门槛。`in`/`mut` 是实参标记而非普通值表达式；`move` 是前缀所有权操作，统一写 `move value`、`dest = move source`、`[move resource]`、`(move callback)(args)`。`move` 是关键字前缀，不是函数调用；`move(x)` 仅按 `move (x)` 的普通分组解析，二者不因空格改变语义，formatter 对简单操作数输出 `move x`。后缀优先于 move，先移动再解包用 `(move value)!` 或 `(move value)?`。参数从左到右求值；接收者先于参数。LSP 展示签名、推导类型、参数模式与回调契约，包括省略的 `in`；不能替代源码中必需的可写借用/移动标记。formatter 不自动添加或删除显式 `in`。显式 `in` 的价值在于让借用关系及潜在引用来源可见：`maximum(in a, in b)` 可以返回指向调用者对象的地址，而按值参数的局部副本会在函数返回时销毁。只读借用本身不导致引用失效，也不证明返回引用一定来自这些参数；实际有效性及来源由 API 契约和程序员负责。

普通位置和固定别名按实际位置类型借用；指针及 Box 不自动解引用，访问目标须显式 *p 或 *box。泛型不依据地址形状猜测目标类型。

借用模式的泛型推导先看实参的目标位置类型。若形参的具体类型已经确定，则按其精确匹配规则处理。Value 模式的类型参数须有 Copyable 约束。Move 模式在实例化时验证非 Copyable 和 Movable。不同参数模式参与函数类型身份，不能用类型转换改变调用契约。仅靠参数模式差异形成的同名重载将被拒绝。

绑定可写 `var name: T`、`var name = value`、`const name = value`、`comptime const name = value` 或 `name := value`。普通 `const` 限制绑定及其拥有子对象的写入和移出（不禁止 drop），不构造新的类型、不要求编译期求值；独立指针和切片的目标访问权限由该访问路径决定。删除独立 `const T`，禁止 `var z: const i32`、`ref const T`；保留 `*const T`、`[]const T`，目标权限参与类型身份；ref/ref# 只参与位置绑定。`:=` 引入新局部，解构的非忽略项均为新绑定，不与同作用域仍存活的绑定混用；已确定 drop 的名字可按提前结束规则重新声明。元组类型、字面量和模式均至少两个元素，`(x)` 是分组，`(x,)` 非法；已含至少两项的元组允许尾逗号。单个结果用 T，无结果用 void。

### 参数模式与指针、别名

参数模式作用于实参的直接数据类型及访问权限。Value 复制 T（临时值直接初始化，类型仍须 Copyable）；in 只读借用或物化临时；mut 借用实际可写位置；move 交付完整非 Copyable 且 Movable 的所有者。in 标记暂可省略，mut 和具名 move 必须显式。不存在自动取址为指针值或隐式解引用的适配。

设 a 为 i32、p 为 *i32、ref# r = a。f(x: in i32) 接受 f(a)、f(r)、f(*p)，拒绝 f(p)；g(x: mut i32) 接受 g(mut a)、g(mut r)、g(mut *p)，拒绝只读别名及临时值。h(p: *i32) 接受 h(p)、h(raw r)，不接受 h(a)。

| 形参 | 本地指针槽可写 | 调用者指针槽可写 | 目标可写 |
| --- | --- | --- | --- |
| `p: *T` | 是，独立副本 | 否 | 是 |
| `p: in *T` | 否 | 否 | 是 |
| `p: mut *T` | 是 | 是 | 是 |
| `p: *const T` | 是，独立副本 | 否 | 否 |
| `p: in *const T` | 否 | 否 | 否 |
| `p: mut *const T` | 是 | 是 | 否 |

裸指针 Copyable，不具备现有非 Copyable Move 参数资格；禁止 move p。Box 可移动整个所有者，in ^T / mut ^T 借用 Box 槽，禁止 move *box 或从借用移出所有权。mut *const T 不得借用实际 *T 槽，反之亦然。


## 权限、引用与生命周期

- `ref` / `ref#` 仅建立只读/可写固定别名，不构成类型，不延长目标寿命。
- `in` 和 `mut` 分别限制当前访问路径为只读或允许写入，不表达全局只读或独占访问。不要求引用互不重叠；多个可写引用可以指向同一位置。不得仅据此生成 LLVM `noalias` 或其他排他/全局不变假设。API 可以另行声明不重叠等实际业务前提。
- `raw place` 取得原始指针，可写位置产生 `*T`，只读位置产生 `*const T`；别名直接用 `raw alias` 取得目标地址。裸指针和 Box 均须显式解引用，`(*p).member` 访问目标成员。普通取址、解引用、读写与借用不要求 `unsafe`。实际地址、对齐、初始化、生命周期、数据竞争及 API 前提由程序员负责。
- `unsafe` 标识跨越类型、初始化或所有权契约的操作：整数造地址、未检查指针转换或偏移、去除只读权限、未经验证的初始化承诺、从裸地址重新接管所有权、未检查内存访问及危险函数调用等。`unsafe func` 的主体自身授权，调用者须在授权范围内；`unsafe { ... }` 仅授权词法执行体，独立 Lambda/生成器不继承。不得绕过类型、移动、初始化、权限及规定的 trap。普通裸指针风险审计可选。
- Box 写作 `^T`，独占拥有堆分配；`*box` 显式访问载荷。禁止从引用、裸指针或 Box 的解引用结果移出所有权，消费 Box 取载荷须调用 `intoInner()`。`&` 为位与，Trait 交集用 `T: Comparable + Copyable`。
- 保留所有者的初始化与移动状态检查，明确的非法复制、已移动值读取、无权限写入，以及可直接确定的返回局部所有者地址等错误必须拒绝。不要求完整区域、贷款集合、全局别名或跨过程有效性证明。对于不能确定是否悬垂、容器操作可能使引用失效等情形，提供诊断或可选分析，而非因缺乏证明强制拒绝。
- 允许非拥有指针及视图在聚合、容器、闭包、迭代器及函数边界传递；用户须保证存储在每次实际访问时有效。移动、覆盖、扩容、删除等可能使引用失效，具体失效规则由 API 契约说明。编译器不得仅因存在别名就禁止修改或移动所有者。
- 删除 `from` 返回来源语法及其类型身份：函数、方法、接口、函数类型和 Lambda 均不要求来源标注。局部拥有者按词法作用域析构，临时对象在完整表达式结束时清理；引用不拥有、不延长目标寿命。返回明确指向即将失效的局部存储的地址或视图必须诊断；无法证明来源或有效性时允许风险警告及可选分析。API 文档说明来源、失效条件和并发前提，不能因缺少来源证明而拒绝合法程序。删除的是源语言标注，而非编译器内部的来源、投影、临时对象和逃逸追踪；保留其用于明确悬垂错误、权限检查和可选风险诊断。
- `str`、切片、Optional/Result 包装视图同样不拥有底层存储。容器、线代、输入解析、迭代及同步守卫 API 应注明所有权、来源、失效条件与并发前提；不因无法追踪底层存储而禁止传递。此前受检视图、区域分析和 `#borrowed: scoped` 的严格限制属于旧开发快照；可以转化为诊断/可选分析，或保留确有表示与实现限制的独立契约。

```vaqrin
func modify(a: mut i32, b: mut i32) void {
    a++;
    b++;
}
func aliasExample() void {
    var n = 0;
    modify(mut n, mut n); // 允许；用户负责 API 的别名语义
}
```

### 固定别名、指针与值类别

引用只是一种非拥有的固定位置绑定，不是数据类型。删除 ref T、ref# T 类型构造、独立引用表达式及引用返回模式；ref/ref# 仅用于局部声明、模式、遍历与捕获。需要存储、复制、交换、返回非拥有对象地址时统一使用普通非空指针 *T / *const T；切片、str、动态接口视图保持独立表示。

- `ref r = place;` 建立只读别名，`ref# r = place;` 建立可写别名。源须为已初始化的实际位置，可写形式要求该位置可写；地址及动态投影只求值一次。绑定不能重定向或延迟初始化，不拥有或延长目标寿命。别名的数据类型就是目标 T；再次绑定直接指向原目标。
- `ref# slot = p` 绑定指针槽，`ref# item = *p` 绑定指针目标；Box 同理。禁止隐式解引用。var/const/:= 读取别名按 T 的 Copyable 规则复制目标；赋值写目标。`raw r` 取得目标地址，权限依当前访问路径，不暴露隐藏地址槽。删除引用专用 toRaw()。禁止 move 别名；drop 只结束该别名，其他别名和已取得的指针只要目标仍有效就可使用。
- 泛型、重载、反射和布局只处理实际数据类型。别名和参数模式没有独立 Copyable/Movable 属性。指针 Copyable，与目标是否 Copyable 无关，可用于字段、泛型、数组、元组、Optional/Result、Box、容器；赋值和复制操作地址值，改变指向使用指针，可空地址用 ?*T。
- const、in、只读 method/func、ref 限制沿拥有字段、数组、元组、Box 载荷传播。跨独立指针或切片时按该句柄自身目标权限检查；只读 *T 槽可通过 *p 写外部目标，只读方法可返回已有 *T，但不得从自身只读拥有字段取得 *T。*T 到 *const T 及切片权限缩窄仅改变该层，目标类型保持一致；保留既有接口转换。mut 槽不允许借权限转换改变类型。无全局排他或 LLVM noalias 假设。
- 普通变量、别名、合法字段、下标、显式解引用提供位置；? / ! 可投影已存在包装的活动载荷，不允许部分移动。普通调用返回值；if/switch/块/orelse/catch 汇合为值，不隐式合并位置。选择位置时先选择指针值再显式解引用。ref/ref# 与 mut 不接受普通临时值，in 可物化临时至完整表达式结束。
- raw、别名、in/mut 和解引用共享权限、初始化及内部地址来源分析。明确悬垂访问、返回即将失效的局部地址及临时逃逸必须诊断；证明不足使用风险诊断及可选分析。目标有效性由程序员负责。

```vaqrin
func swap<T: Copyable>(a: mut T, b: mut T) void {
    var temp = a;
    a = b;
    b = temp;
}
func example() void {
    var a = 10;
    var b = 20;
    var p = raw a;
    var q = raw b;
    ref# r = a;
    ref# s = b;
    ref# item = *p;
    ref# slot = p;
    swap(mut r, mut s); // T = i32，交换目标值
    swap(mut p, mut q); // T = *i32，交换地址
    swap(mut *p, mut *q); // T = i32
    slot = raw b;       // 改写 p；item 仍绑定 a
    var n = r;         // 复制 i32
    var addr = raw r;
    drop r;
    *addr += 1;
}
```

## 泛型可调用对象、Lambda 与工具

### 统一接收者权限

普通实例方法和接口方法采用 `method`（默认只读）、`method#`（可写）、`move method`（消费）；泛型可调用约束独立保留 `func`、`func#`、`move func`。三者复用同一接收者权限模型。`mut T` 和 `f(mut x)` 仍用于普通参数。旧实例 `func` / `func#` / `move func` / `mut func` / `const func` 及 `ref mut` 不再是目标语法；`static func` 和包级 `func` 无接收者。特殊成员使用独立关键字。

```vaqrin
class Counter {
    var count: i32;
    pub init(n: i32) : count(n) {}
    pub method get() i32 { count }
    pub method# increment(n: i32) void { count += n; }
}
func update(counter: mut Counter) void {
    counter.increment#(1);
}
```

调用写 `object.get()`、`object.increment#(1)`、`(move object).consume()`；闭包分别写 `f(args)`、`f#(args)`、`(move f)(args)`。`#` 只标记紧随其后的那一次可写接收者调用，位置在调用目标之后、可选泛型实参之前：`obj.update#()`、`obj.update#<T>()`。`obj.update<T>#()`、`obj.update#`（没有调用）以及旧的 `mut obj.update()` 不属于目标文法。普通包级、静态函数、构造器和只读方法没有可写接收者契约，不使用 `#`。可写标记须与静态调用契约匹配，不凭实际是否修改判断；对泛型 `F: func#(...) R`，即使实例化为最低权限只读的闭包，仍按约束接受 `f#(...)`，并检查当前 F 访问路径确实可写。

接收者与实参权限独立：`collection.update#(mut buffer)`。`f(mut *obj.getPtr())` 借用返回指针所指的可写位置；`f(obj.update#())` 传递调用的结果值，`f(mut *obj.update#())` 在返回 *T 时组合调用与目标借用。调用标记不改变返回类型，也不授予返回值额外权限。链式调用逐次独立检查，如 `(*obj.getBuffer()).resize#(1024)`（前提是返回 *Buffer）、`obj.update#()!`。消费调用继续使用 `move`，不把 `#` 用于消费或普通实参。

`#` 是独立标点，统一表示相关引用/接收者的可写权限：`ref#`、`method#`、可调用约束 `func#` 和调用后缀；不表示全局不变性、排他、一定发生写入、所有权或线程安全。属性仍写 `#implements: ...` 等，由声明位置区分，不参与表达式解析。formatter 统一输出紧邻的 `ref#`、`method#`、`func#`、`method#<T>()`，普通空白不改变 token 含义。消费方法取得完整对象所有权并清理剩余资源，禁止消费借用或不具备 Move 资格的对象，不开放普通部分移动。接口方法与实现须匹配接收者权限及危险调用契约。中缀重载只允许只读接收者、按值或只读右操作数，运算符语法本身不写 `in`，禁止可写或消费操作数。

危险权限参与固定函数类型和泛型可调用契约，如 `unsafe func(i32) i32`、`F: unsafe func#(i32) i32`；普通函数可满足允许危险调用的契约，危险函数不得隐式转换为普通函数值或安全可调用约束。C ABI 与危险权限分别表达，外部声明作者须如实标注调用前提，逐项审计旧 C 声明。

### 特殊成员与生命周期操作

`func` 声明无隐式接收者的普通函数；类内无接收者的函数仍写 `static func`。实例与接口方法用 `method`（默认只读）、`method#`（可写）和 `move method`（消费）。泛型可调用约束及非捕获函数类型仍使用 `func` 系列；普通方法改名不改变调用点、闭包调用契约或 `operator` 的独立形式。

`init`、`deinit`、`copy`、`clone` 是独立关键字及类特殊成员声明，不加 `func`、`method` 或 `#`：

| 声明 | 契约 |
| --- | --- |
| `pub init(args) : field(value) { ... }` | 现有构造、初始化、失败清理契约，构造写 `T(args)` 或 `new T(args)!`；不作为普通方法调用 |
| `deinit() { ... }` | 无普通参数和返回值，编译器在拥有对象清理时调用；不得直接调用或显式重复析构 |
| `pub copy() Self { ... }` | 只读接收者的不可失败复制钩子，沿用 Copyable、`#copy` 及自动复制规则；复制新对象的拥有资源，不复制借用目标，显式调用在钩子存在且可访问时写 `obj.copy()` |
| `pub clone() Self { ... }` 或 `pub clone() !Self { ... }` | 只读接收者的显式复制/独立对象构造，可分配及报告失败，不自动赋予 Copyable；复制深度与共享的非拥有目标由类型契约说明，调用写 `obj.clone()` |

特殊成员仍受访问控制、类型、所有权和危险调用契约约束；自动调用的 copy/deinit 不允许要求调用者提供显式 unsafe 授权或传播失败。`#copy` 属性保留；关键字 `copy`、`clone` 不再用于普通声明，旧同名普通 API 须按语义迁移。`copy`、`clone` 仅在相应特殊成员的显式访问位置作为成员名识别。旧 `func init/deinit/copy/clone`、`method init/deinit/copy/clone` 均不是目标语法。

```vaqrin
class Counter {
    var count: i32;
    pub init(n: i32) : count(n) {}
    pub copy() Self { Self(count) }
    pub clone() Self { Self(count) }
    pub method get() i32 { count }
    pub method# getPtr() *i32 { raw count }
}
```

### 显式可调用契约

新增目标能力：在泛型约束中使用 `F: func(edge: in Edge) f64` 表达可调用能力，而不是要求 F 等于固定函数指针类型。约束给出参数个数、类型、模式、返回类型、错误通道及危险调用权限；具名参数用于文档和补全。普通函数、闭包、其他具有相符调用能力的对象均可满足它。F 保留具体类型、捕获状态和静态特化能力；不要求类型擦除或堆分配。固定函数类型 `func(edge: in Edge) f64` 在数据类型位置继续表示已有函数值类型，两者按语境区分。

```vaqrin
func calRoute<F: func(edge: in Edge) f64>(
    map: in Map, start: NodeId, dest: NodeId, weight: in F
) ?Route {
    // Dijkstra 算法只通过 weight(in edge) 获取权重。
    // 非负、有限、搜索期间稳定的边权是额外的算法前提。
    // 此为签名示意，算法体略。
}
```

泛型声明期按显式能力检查函数体，不依赖任意具体实参才能发现缺失约束；实例化再验证实际类型与约束匹配。参数模式属于调用契约，不能通过隐式转换绕过。可调用约束可与其他 Trait 用 `+` 组合。

### Lambda 与所有权

显式捕获 `[a, ref b, ref# c, move d]` 分别复制、只读借用、可写借用、转移所有权。不默认捕获。闭包视为编译器生成的对象，捕获成员沿用普通 Copyable、Movable、RAII 和访问权限；ref/ref# 捕获使用隐藏地址和固定别名语义，不构造公开引用类型；复制整个闭包按全部捕获的 Copyable 条件。复制捕获地址不延长寿命；[x] 对别名复制目标，[ref x]/[ref# x] 绑定原位置，禁止 move 别名。可写借用不封锁外部绑定，别名与生命周期由用户负责。不引入独立 Fn/FnMut/FnOnce trait 体系。

调用权限复用普通对象访问语义。以下三种泛型可调用约束为 v0.2.0 的目标语法；不新增独立的闭包 trait 或生命周期系统。

| 可调用约束 | 调用所需的接收者权限 | 调用形式 | 调用后 |
| --- | --- | --- | --- |
| `F: func(A) R` | 只读 | `f(args)` | 闭包保持有效 |
| `F: func#(A) R` | 可写 | `f#(args)` | 闭包保持有效 |
| `F: move func(A) R` | 完整所有权，允许消费 | `(move f)(args)` | 原闭包绑定失去初始化状态 |

默认 `func` 为只读调用，不另写 `in func`。接收者模式与形参内部的参数模式相互独立；`func#(x: in T) R` 中的 `#` 约束闭包自身调用权限，`in T` 约束实参访问。作为类型表达式，仅泛型约束位置支持 `func#`、`move func`；数据类型位置的固定函数类型保持非捕获函数值的表示，并携带危险调用权限，不新增捕获闭包的类型擦除表示。可调用约束可与 Trait 用 `+` 组合。

编译器根据 Lambda 对捕获环境的实际操作推导最低调用权限，无需在 Lambda 字面量上添加修饰词：

- 只读取捕获成员、调用其只读操作，或不使用捕获环境，推导为 `func`。
- 修改拥有捕获成员、通过显式 `[ref# x]` 捕获修改其目标或需要可写访问捕获成员，推导为 `func#`。通过按值捕获的独立非拥有句柄访问目标按句柄自身权限检查，不因目标写入自动要求环境可写。
- 从拥有捕获移出资源或执行要求消费该拥有捕获的操作，推导为 `move func`；该操作不得移走非拥有捕获所指向的外部资源。任何可达执行路径需要更高权限时，整个闭包使用相应更高的最低调用权限。

捕获模式决定资源如何进入环境，调用模式决定执行时如何访问环境。通过 `move resource` 捕获资源但只读取它的闭包仍可重复调用；`ref#` 捕获本身不必然要求可写调用。只读调用不表示纯函数、全局不变性或线程安全；可写调用不表示排他访问，也不产生借用锁或 LLVM noalias 保证。

满足约束的规则是能够按该约束指定的接收者权限调用，并具有匹配的参数、返回和危险调用契约；不要求最低调用权限完全相同：

| 实际最低调用权限 | `func` | `func#` | `move func` |
| --- | --- | --- | --- |
| 只读 | 是 | 是 | 有条件 |
| 可写 | 否 | 是 | 有条件 |
| 消费 | 否 | 否 | 有条件 |

消费列须满足既有 Move 规则：具名完整所有者可显式移动、类型 Movable 且非 Copyable。`move func` 约束保证相应消费调用合法，因此也提供该 Move 所需的能力保证；不能仅因只读或可写调用合法就将 Copyable 或不可移动的对象当作可消费类型。只读或可写闭包满足消费约束时，使用移动取得的环境调用一次并清理它；不因此改变其平时的最低调用权限。普通 Copyable 函数值仍可通过按值、只读或适用的可写接口传递。

闭包的调用能力与 API 的参数传递方式独立。泛型函数体只能使用显式声明的能力：`f: in F` 不足以执行可写或消费调用；`f: mut F` 可执行普通或可写调用，但不取得所有权；`f: move F` 接收所有权，能否重复调用由 F 的调用约束决定。按值形参仍须满足 Copyable 并形成独立对象。只读调用写 `f(args)`，可写调用必须写 `f#(args)`，均不隐式消费；消费调用必须写 `(move f)(args)`，不得把 `f(args)` 默默解释为移动。已移动的绑定在重新初始化前不得再次调用、读取或借用。

消费调用在接收者求值时转移完整闭包的所有权；编译器将其拥有捕获作为本次调用的局部资源处理。已交付的捕获不再析构，剩余拥有捕获在正常退出、返回或错误/缺失传播时按 RAII 清理，不能重复析构。此处消费的是完整闭包，不开放对普通对象或非拥有引用的任意部分移动。明确返回已被消费环境内失效存储的地址或视图属于错误；其他引用的实际有效性仍由用户负责。

```vaqrin
func repeat<F: func#(x: i32) void>(callback: mut F) void {
    callback#(10);
    callback#(20);
}

func executeOnce<F: move func() void>(callback: move F) void {
    (move callback)();
}

func aliasCaptureExample() void {
    var count = 0;
    var callback = [ref# count] (x: i32) void => {
        count += x;
    };
    repeat(mut callback);
    count++; // 允许；没有借用锁
}
```

取得所有权不等于消费调用。例如签名 `func schedule<F: func() void + Movable>(callback: move F) void` 接收可移动、非 Copyable 的只读可调用对象；其实现可重复调用，亦可保存该对象。Move 的非 Copyable 要求仍须按原有泛型规则保证，不因可调用约束而放宽。

### 上下文类型与 LSP

```vaqrin
calRoute(in map, start, dest, in (edge: in Edge) f64 => edge.distance);
calRoute(in map, start, dest, in edge => edge.distance);
```

根据外层函数签名、泛型约束、已确定的类型实参和其他调用参数，双向检查 Lambda，确定参数个数、类型、模式及预期返回类型。显式标注必须匹配契约；上下文不足时要求标注，多候选无法消歧时报告歧义，不任意选择。独立 Lambda 无足够上下文时不可凭空猜测参数类型。

编译器提供语义查询作为 LSP 的权威来源，支持不完整表达式、泛型替换、重载候选和精确源位置。语言服务器在回调参数位置展示预期签名及其只读、可写或消费调用契约（含调用权限与对象传递方式的区别），生成带建议参数名、参数模式和返回类型的 Lambda snippet，支持简写、块体、参数及成员补全、悬停/内联提示和精确诊断。不能要求开发者先写一个错误 Lambda 再根据报错反推签名。验收覆盖函数、方法、泛型、带捕获 Lambda、多个参数、三种调用权限、实际与预期权限不匹配和重载歧义。LSP 不自动替用户决定捕获方式或插入所有权转移；消费调用建议须明确展示 move。

## 编译期能力与反射

泛型尖括号的语法判定不依赖名字是否已声明或具有泛型能力：在允许实例化的后缀位置，只要完整实参表符合语法且紧接调用或成员访问即提交泛型解析；之后的名字、类别及参数错误必须诊断，不回退比较解析。比较歧义用分组或拆分逻辑比较消除，复杂编译期值实参用括号。raw/ref/in/mut/move/let/while 等为保留关键字，`raw (*p)` 和 `raw(*p)` 等义；空白不改变语法结构。

优先完善显式泛型约束、声明期检查、编译期求值、类型内省、条件分支及编译期遍历/代码特化。反射以编译期查询和生成代码为主，运行时类型元数据按需保留，不强制给普通值类型增加类型指针。注解驱动生成、AST 操作、运行时动态调用的具体机制分别评估；不作为 v0.2.0 新增硬性交付门槛。未确定的语法不进入正式文法。

## 语句、清理与错误

### 提前结束绑定：drop

`drop name;` 是独立语句（非表达式），提前、永久结束一个已初始化的具名局部绑定；`drop` 为关键字，不等于 `move` 或直接调用 `deinit`。普通局部 var/const、拥有型/按值形参、引用及 in/mut 借用形参均可 drop；非拥有形参只结束当前绑定。不得 drop 隐式 self、外层捕获绑定、全局、字段、数组元素、指针解引用、临时值、调用或其他非具名局部位置。不引入部分销毁。

- 拥有型绑定立即执行该值的正常 RAII 清理（Box 释放其拥有的载荷）；普通无清理值、非拥有引用、裸指针、切片仅结束本地绑定，不销毁目标。清理记录在执行时消费，后续正常/异常传播、return、break、continue、生成器 close 或析构不能重复清理同一值。const 不妨碍结束自身生命周期。
- 区分 Alive（已初始化且有效）、Uninitialized（未初始化或 move 后）和 Ended（drop 后）。move 转移所有权而保留原绑定，可依既有规则重新初始化；drop 要求当前绑定在全部可达前驱均 Alive，进入 Ended 后禁止读、写、借用、再 drop、move、重新初始化或调用。控制流合并与循环回边必须按实际绑定身份验证，不因优化级别改变语义。
- 名字可以在原绑定已确定结束（所有可达路径均 Ended）后显式重新声明为新绑定；新声明具有新的身份和生命周期，旧引用/指针不能被视为自动指向新对象。路径状态不一致时禁止通过同作用域重声明掩盖未结束绑定；内层作用域仍按一般遮蔽规则处理。
- 结束引用 r 不会结束其目标，也不会使已取得的独立指针或再次绑定的别名失效。结束拥有对象时，编译器必须拒绝其能明确判定的后续悬垂访问（含通过引用、指针、视图、聚合、闭包及 defer）；证明不足仍按现有风险警告/可选分析规则，不恢复全局排他借用。已注册的 defer 块若仍依赖将被结束的绑定或目标，确定的无效访问必须诊断；登记时已求值并独立保存的值/句柄可继续使用，前提是目标有效。drop 只提前执行该绑定自身的清理，不提前运行其他 defer。

```vaqrin
func endExample() void {
    var a = 10;
    ref# r = a;
    ref# s = r;
    drop r;
    // r++;             // 错误：绑定已结束
    // ref# t = r;      // 错误：不能从结束绑定再借用
    s++;
    ref# r = a;         // 新的绑定
    drop r;
    drop s;
    drop a;
    var a = 20;         // 新对象，旧绑定不会复活
}
```


条件和循环体均为块。范围循环与三段式循环使用 `for`，条件循环使用 `while`，无条件循环可写 `for {}`。循环头不加外层圆括号，表达式内部仍可用圆括号分组。标签只绑定词法内的循环，带标签退出经过所有被离开的作用域。 `for ref x in items` 和 `for ref# x in items` 仅对实际元素位置建立别名，首版支持定长数组与切片；可写形式要求元素可写。普通 next#() 返回 ?Item 值，不能提供原集合位置；指针迭代用 `for p in items.iterMut#() { *p += 1; }`，不得隐式解引用或将每轮临时值冒充集合位置。自定义位置遍历需独立契约。

普通循环只作语句、不产生值；可证明永不正常退出的循环是 never 控制流路径，不支持 `break value`。if、switch 和块仍可产生尾值；`if let` 的绑定仅在成功分支有效。裸标识符模式总是绑定新名字，枚举成员必须限定（`Status.Ready`），内置包装构造仍可用 `some(x)`；字面量和范围直接匹配，具名常量或其他编译期值用 `=LIMIT` / `=(expression)` 显式值模式。switch 只以 `_` 作通配，删除 switch else；保留 if/select 的 else。属性来自正式登记表，未知属性、错误目标、非法值及冲突重复必须诊断，明确 `#implements`、`#copy`、`#move`、`#repr` 等属性的默认值、类型能力及 ABI 影响。方法名称查找以局部和参数优先于字段，`self.field` 消歧并提供遮蔽警告；自身可访问方法优先于同签名 embed 方法，唯一候选可提升，多个等优候选必须显式完整成员路径，字段不隐式提升。

普通语句以分号结束，块尾表达式产生块的值，包头和导入可选分号。类成员默认私有，以声明级 `pub` 标记公开成员。值构造使用 `T(args)`，堆构造使用 `new T(args)!`。定长数组和元组仍有自己的字面量。类的字段初始化由内部 `init` 管理。 所有类均不接受空花括号 `T{}`；无字段且未声明构造器的类型可用值构造 `T()` 进行空初始化，堆构造仍要求声明 `init`。已声明的 `init` 仍参与匹配和访问检查。非空具名字段构造仍是待迁移的旧形式。

`defer call(...)` 在注册时求值函数、接收者和参数，保留至退出时执行。延迟块按登记处词法作用域捕获实际使用的绑定；按使用方式建立只读或可写访问，不封锁其他别名。捕获须已初始化；用户保证执行清理时引用有效。不能从借用移出所有权。按逆注册顺序执行清理与析构，适用于正常退出及恢复性非局部控制流。清理体显式处理错误，不得改变原返回或错误路径。trap 和进程终止不保证清理。

对返回 `!void` 的清理函数，使用延迟块显式处理错误：

```vaqrin
defer {
    file.close#()! catch (reason) { reportCloseFailure(reason); };
}
```

不要直接登记丢弃错误结果的调用。延迟体可以局部处理 `!` / `?`，不得向外逃逸；块内自己的循环仍可跳转。调用点按接收者及实参模式标注。


`!T` 是错误结果，`?T` 是可空值；`some(value)`、`ok(value)` 显式构造一层包装，不是额外类型。`expr?` 在有值时产生内部 `T`，缺失时产生缺失信号；`expr!` 成功时产生内部 `T`，失败时产生携带原错误标识的错误信号。每个后缀只解一层，操作数只求值一次；`lookup(id)!?` 从左到右先解错误通道再解缺失通道。删除独立 `?.` 运算符及 token，`user?.name` 等价于 `(user?).name`，成功得到成员值，不重新包装。

`orelse` 与 `catch` 是统一的词法信号处理器：前者只处理左侧求值时由 `?` 发出的 Missing 信号，后者只处理由 `!` 发出的 Error 信号。两者均不检查或隐式解开左侧正常结果的包装；正常结果原样返回。`catch (reason) { ... }` 绑定原错误，绑定仅在处理器内有效。没有可达的同类信号时，处理器无效，须编译期诊断。后备表达式的类型须与左侧正常结果相容（never 路径按普通控制流规则处理）。缺失和错误是独立通道；Optional 与 Result 在类型层面保持区别，编译器复用信号路由、跳转、清理和状态合并机制。

每次显式后缀 `?` / `!` 恰好解开一层相应包装。删除二元 `??` 空值合并运算符及其独立 token，不提供别名或隐式解包兼容层；`orelse` 为保留关键字，逻辑或仍用 `||`。连续后缀按从左到右解析，例如 `x??`、`x???`、`x!!`、`x!?`、`x?!` 分别为逐层解包；每一步须匹配当前类型的外层包装，空白不改变 token 含义。前缀类型包装的既有别名限制不变。`orelse` 优先级低于 `||`、高于 `catch`，两种处理器仍各自右结合；`a!? orelse 0 catch -1` 解析为 `(a!? orelse 0) catch -1`。

信号按词法范围选择最近的同类处理器，跨过另一通道的处理器；不捕获自身右侧后备表达式、普通 return/break/continue、trap 或独立函数/Lambda/生成器/延迟执行体内部的信号。后备只在左侧发出相应信号时求值；被跳过的操作数不求值。已发生的副作用和移动不回滚，离开的作用域按既有 RAII/defer 规则清理，已 drop 的绑定不可复活，汇合按所有可达路径的初始化及生命周期状态检查。后备可以是表达式、块或适用的非正常完成路径（如 `return`、`break`、`continue`）；普通 return 始终退出当前函数，循环跳转仍遵守词法目标。内层处理器后备发出的信号可由外层同类处理器接收。

例如 `user: ?User` 且 `User.age: ?i32` 时，`user?.age? orelse 0` 的正常结果是 i32，用户缺失或年龄缺失均触发后备；`user?.age orelse null` 的正常结果仍为 ?i32，只处理用户缺失，存在用户但年龄为空时保留正常 null，不执行后备。对于 `x: core.Optional<core.Optional<i32>>`，`x? orelse some(0)` 解一层，正常 some(null) 得到 null；`x?? orelse 0` 解两层，任一层缺失均得到 0。对嵌套 Result，`r! catch ok(0)` 保留内部 Result，`r!! catch 0` 显式解两层。无显式传播的 `x orelse 0`（x 为 ?i32）和 `read() catch 0`（read 返回 !i32）均非法；仅有未处理的包装值不构成信号。不能把旧 `x ?? y` 机械改成 `x orelse y`，也不能把旧表达式内已有传播信号的写法一律追加后缀，应按旧左侧正常类型确定显式解包次数。

```vaqrin
var n = optional? orelse 0;
var name = user?.name orelse "Unknown"; // User.name: str
var age = user?.age? orelse 0; // User.age: ?i32
var city = user?.address?.city orelse "Unknown"; // city: str
var sum = (a? + b?) orelse 0;
var value = (readNumber()! + readNumber()!) catch 0;
var foundAge = findUser(1)!?.age? orelse 0 catch -1;
```

无局部处理器时，信号只能到达当前函数或 Lambda 的相容返回通道：缺失返回外层 Optional 的 null 或 ResultOptional 的成功 null；错误通过最外层 Result 返回原错误。无相容通道必须编译报错，不自动将缺失转成错误或相反。生成器及延迟执行体禁止信号逃逸，允许在自身内部完整处理。编译器以分支、跳转及 RAII 清理实现，不引入运行时异常栈展开。

简单包装使用 `?T`、`!T`。签名（含函数类型、Lambda）和字段（含枚举载荷）不得直写连续包装，括号不规避限制。别名定义最多直写两层，更深层通过具名别名或完整泛型名称组合。`core.Optional<T>`、`core.Result<T>` 是透明别名；`core.Result<core.Optional<T>>`、`core.Optional<core.Result<T>>` 明确表达顺序，保留已有 `core.ResultOptional<T>`、`core.OptionalResult<T>`、`core.NestedOptional<T>` 及业务别名。不同包装状态不得自动展平。连续后缀 `!?`、`??`、`!!` 等逐层解包，`??` 不再是二元运算符或独立 token。

## 整数

普通运算保持具体整数的位宽与符号。未定型常量可按期望类型检查并适配，两个不同的具体整数类型必须显式转换。普通加减乘在 Debug 和 Release 都检查有符号和无符号溢出，复合赋值采用相同规则。`+%`、`-%`、`*%` 显式回绕。移位计数必须非负且小于左操作数位宽。普通左移检查结果范围，`<<%` 显式舍弃移出的高位。饱和运算使用 `num.saturatingAdd`、`num.saturatingSub` 或 `num.saturatingMul`。缩窄转换返回可检查结果。需要保留低位并丢弃高位时使用 `convert.truncBits<T, U>`，目标整数必须比源整数窄。

位运算优先于范围和比较：移位、位与、异或、位或、范围、顺序比较、相等比较、逻辑与、逻辑或、`orelse`、`catch`（从高到低）；`&&` 高于 `||`，其余算术及结合规则保持。

## 模块入口

`vaqc run file.vqr` 构建并运行唯一的显式单文件入口。目录构建以目录为包，无隐式兄弟文件别名。多文件共享同一命名包，可通过导入组合其他包。多个二进制入口须由 `--entry package::main` 或项目清单 `[build].entry = "package::main"` 明确选择；导入使用逻辑包名，不接受源文件路径。C ABI 使用既有显式 ABI 标记和原始指针。

## 核心语法摘录

```ebnf
parameter        = identifier ":" [ "in" | "mut" | "move" ] type ;
raw-expression   = "raw" place ;
reference-binding = "ref" [ "#" ] identifier "=" expression ";" ;
(* Source must denote an existing initialized place; no implicit dereference. *)
result-type      = type ;
argument         = [ "in" | "mut" ] expression ;
move-expression  = "move" prefix-expression ;
instance-head    = "method" [ "#" ] | "move" "method" ;
constructor      = "init" ... ;
destructor       = "deinit" "(" ")" block ;
copy-hook        = "copy" "(" ")" type block ;
clone-hook       = "clone" "(" ")" type block ;
drop-statement   = "drop" identifier ";" ;
writable-call    = "#" [ generic-arguments ] arguments ;
constraint       = constraint-item { "+" constraint-item } ;
constraint-item  = trait | callable-constraint ;
callable-constraint = [ "unsafe" ] ( "func" [ "#" ] | "move" "func" ) signature-tail ;
(* signature-tail contains the parameter list and result type. Plain func is read-only. *)
defer-statement  = "defer" (call ";" | block) ;
missing-handler  = or-expression [ "orelse" missing-handler ] ;
error-handler    = missing-handler [ "catch" (error-binding block | error-handler) ] ;
(* Postfix ? and ! unwrap; orelse/catch handle signals only. *)
labeled-loop     = [ identifier ":" ] (for-loop | while-loop) ;
```
