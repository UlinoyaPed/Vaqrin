# ADR-030-19　收紧 v0.3.0 首版范围

状态为待评审，基线 dc6ad501。本文给出一套可独立验收的候选规则。原草案保留作比较，采纳前不改变 v0.2.0 合同。以下均为目标示例。

## 固定配置与类型身份

普通 param 构成构造参数前缀，按值保存，构造后不可重绑、取写地址或移出。首版限整数、布尔和无载荷枚举。字面量、普通 const 和运行期表达式使用相同布局和类型。编译器可消除冗余存储，但不得依靠优化改变类型或 ABI。只有 comptime param 强制静态并进入现有值泛型键。普通参数不能用作数组长度。删除首版的 runtime 标记、混合自动绑定和隐式表示转换。

```vaqrin
class Multiplier {
    param factor: i32;
    pub method calculate(x: i32) i32 { x * factor }
}

class FixedBuffer<T> {
    comptime param capacity: usize;
    var data: [capacity]T;
}

var a = Multiplier(10);
var b = Multiplier(input()!);
var buf = FixedBuffer<u8>(128);
```

显式实参按普通泛型、静态绑定的声明顺序排列。静态绑定要么全部显式给出，要么全部从构造参数推导。已给出的静态绑定不再占用构造参数。显式值按源码顺序求值一次，缺省值随后按声明顺序求值，只能依赖已绑定的前项。再按字段声明顺序初始化，最后执行 init。重复交付、前向依赖和运行期值进入静态参数均报错。

## 同一设备入口

```vaqrin
var lights = [_]emb.Led{
    emb.Led(15)!,
    emb.Led(16, activeLow: true)!,
    emb.Led(readPin()!)!,
};
```

首版 Led 的 pin 和 activeLow 都用普通 param。固定接线可用板级工厂封装。需要强制特化时，库内部可用已有值泛型实现固定引脚驱动。公开的 Led<15>() 语法暂缓，禁止假定普通 Led 支持省略静态参数。代价是普通 Led 不保证消除引脚字段。对相同 SDK 调用比较普通和固定驱动的 O0/O2 汇编、Flash、RAM 与实例数，再决定是否扩展公开入口。

引脚能力由板级库校验。所有路径共用同步的资源申请与释放，重复占用返回 Busy，静态重叠仅提示。移动转移令牌，不重复申请。SDK 长期持有的地址放在稳定存储中，注销完成前禁止释放。首版不交付异步 DMA。关闭失败且仍被占用时保留登记，禁止提前复用。

## 克隆与兼容性

保留 Copyable 蕴含 Cloneable，Movable 独立。core.clone 始终返回 !T，优先公开安全 clone，再回退普通 copy。非 Copyable 用户类显式写 #derive: Cloneable 才申请结构派生。它不改变复制权限。无派生声明的 Student 仍可手写 clone。

```vaqrin
class Student {
    #derive: Cloneable
    pub var id: i32;
    pub var name: string;
    pub var scores: coll.Vec<i32>;
}
```

派生逐字段调用 core.clone，包括有自定义 clone 的 Copyable 字段。遇到自定义 init/deinit/copy、同名 clone、特殊存储或不可克隆字段时拒绝派生并给出字段路径。#copy: disabled 只限制普通复制，不能单独证明资源可克隆。独占设备不提供克隆。合成代码不重跑默认值，失败逆序清理已构造目标，源保持有效。首版递归派生明确诊断，后续再引入递归能力求解。

保留旧 Vec.clone() 对 Copyable 元素的普通复制行为，新增非 Copyable 且 Cloneable 分支逐项调用 core.clone。需要逐项尊重自定义 clone 时使用新增 Vec.cloneElements() !Self。core.clone(vec) 仍调用 vec.clone()，这一兼容例外必须写入 API 文档。固定容器旧签名保持，扩展推迟。

## 对象与错误

局部 object 复用匿名名义 class，禁止隐式捕获。字段中的 ! 传播到合成构造器，外层按现有规则写 }! 或 }! catch。只有实际存在向构造器传播的错误路径才产生 !Self。失败时已移入字段不会归还原绑定。保留 # 和逐层 !，作用域自动传播另案讨论，避免改变嵌套 Result 的正常值。

## 首版验收与后续工作

| 工作流 | 首版正反例与证据 |
| --- | --- |
| A/B 平台 | ESP32-S3 的 C ABI、GPIO、Led、Button、PWM/Servo 上板日志。Mock 验证并发重复申请、顺序复用、失败回滚与关闭失败 |
| C 绑定 | 将字面量提取成 const 或 var 后普通实例类型不变，异引脚数组通过。不同静态容量类型不同，动态容量拒绝。替换原 C 中自动特化预期 |
| D 后缀 | 显式导入时间、频率、角度、比例、电压、电流。0.1ms 精确转换，0.1ns 在整数纳秒下拒绝，冲突与溢出报错 |
| G 对象 | 同一声明重复构造产生独立状态。第三字段失败只逆序销毁前两项，失败路径重用已移动源报错 |
| H 克隆 | Vec<Vec<i32>> 和显式派生 Student 通过。移除派生且无手写实现时拒绝。用计数器区分旧 clone 与 cloneElements，注入分配失败检查析构次数 |

E 的 type 与结构化键、F 的 NoHeap/NonBlocking 保守推导、STM32 和更多容器进入下一阶段。未知 FFI 不得获得严格保证。record、反射构造、依赖式签名、字符串后缀、通用量纲与 ISR 合同后续独立评审。保留原有 CI、跨包缓存、工具链及独立审计要求。所有验收均待执行。
