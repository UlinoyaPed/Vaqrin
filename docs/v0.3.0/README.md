# Vaqrin v0.3.0 设计提案

> [ADR-030-19 简化提案（待确认）](simplification.md)　首版聚焦 ESP32-S3、统一设备类型、局部 object、数值后缀与显式克隆。

状态：设计方向已讨论确认，详细语义为实施前草案；未实现、未编译验证、未发布。基线为 dev / feature/v0.2.0 的 adad2c34353b3057c730e1ca8a0b7c0b9d4bc3d6（2026-12-15）。未替换 v0.2.0 规范或更改现行工具链。

## 文档导航

- [语言规范草案](specification-draft.md)：param 绑定参数、结构化编译期值、type、匿名记录、即时匿名类对象 object、用户后缀、简化效果分析。
- [嵌入式框架与平台](embedded-design.md)：直接 OOP 设备构造、SDK 后端、静态优先、资源所有权、驱动接口、平台移植及示例。
- [Cloneable 与标准库迁移](cloneable-design.md)：显式可失败克隆、聚合派生、兼容迁移与验收。
- [决策记录](decisions.md)：讨论中采纳、替换、推迟的设计与尚待定稿的问题。
- [实施与验收计划](implementation-plan.md)：可并行工作流、正反例、质量门槛及实施边界。

## 核心方向

程序员描述意图与必要约束，编译器负责推导与验证，库负责真实硬件行为与生命周期。编译期绑定与 SDK 后端相互独立；SDK 首发，不提前实现 Native MMIO。默认直接创建设备对象，无集中式 hw、强制 Plan、StaticLed/DynamicLed 两套接口。param 描述构造时固定的绑定，comptime param 要求静态绑定，var 描述状态；object 在定义处立即构造匿名名义类实例，用于组织具体装置及局部行为，遵循普通所有权、存储和 RAII，不是特殊单例。避免由 LLVM 优化或任意表达式的部分求值决定类型身份。普通函数不要求效果注解。

目标体验（示意，新语法尚未实现）：

```vaqrin
import (emb, time)
import suffix (time.*, units.*)

func main() !void {
    var light = emb.Led(15, activeLow: true)!;
    var key = emb.Button(16, debounce: 20ms)!;
    var motor = emb.Servo(17, frequency: 50Hz)!;

    for {
        key.waitForPress#()!;
        light.toggle#()!;
        motor.setAngle#(90deg)!;
        key.waitForRelease#()!;
    }
}
```

本目录采用设计草案而非实现记录；所有示例的精确文法、平台引脚与设备参数、SDK 错误路径需独立验收。不修改 v0.2.0 的功能、发布门槛和 CI。实施应保留既有 TDD、独立审计与验收 oracle。
