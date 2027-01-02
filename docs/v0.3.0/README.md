# Vaqrin v0.3.0 设计提案

> [R14 错误处理修订](readability/errors.md) 更新了默认分配、显式分配器、克隆和输出的目标签名。下文保留旧方案供迁移对照，冲突处以 R14 提案为准。

> **待评审修订**　[简洁性与明确性](readability/README.md) 对照了输入、计数、排序与设备控制，逐项列出保留、替换及后移的理由。[验证记录](readability/validation.md)区分源码检查与待运行的验收。下文仍保留修订前的设计，方便比较。

> [ADR-030-19 首版范围](simplification.md)。ESP32-S3 设备与标准包易用性独立推进。

状态：已修订的实施草案；未实现、未编译验证、未发布。基线为 dev / feature/v0.2.0 的 adad2c34353b3057c730e1ca8a0b7c0b9d4bc3d6（2026-12-15）。未替换 v0.2.0 规范或更改现行工具链。

## 文档导航

- [一致性修订与语义审查](semantic-review.md)：ADR-030-25～030-30，连续存储接口、统一克隆、Map 分工、object 传播、累加类型与排序方向；包含兼容性审查及验收矩阵。

- [语言规范草案](specification-draft.md)：普通构造与编译期参数的边界、局部 object、数值后缀及 Cloneable；后续研究章节单独标记。
- [嵌入式框架与平台](embedded-design.md)：直接 OOP 设备构造、SDK 后端、静态优先、资源所有权、驱动接口、平台移植及示例。
- [Vec 与标准包的日常操作](vec-ergonomics.md)：从学生成绩排序看遍历、借用、Lambda、聚合简写与错误诊断。
- [关联容器 API](associative-api.md)：默认键策略、计数、按需更新、保留首次值与失败边界。
- [哈希表、树、集合与其他容器](collections-design.md)：查询副本与借用、重复键、插入失败、遍历和克隆资格。
- [Cloneable 与标准库迁移](cloneable-design.md)：显式可失败克隆、聚合派生、兼容迁移与验收。
- [决策记录](decisions.md)：讨论中采纳、替换、推迟的设计与尚待定稿的问题。
- [实施与验收计划](implementation-plan.md)：可并行工作流、正反例、质量门槛及实施边界。

## 核心方向

本轮收敛方案：连续序列通过名义 SliceSource/MutableSliceSource 及借用来源校验参与循环；Vec 显式克隆每项调用 core.clone（v0.3.0 行为迁移）；object 字段传播直达既有词法边界；sum<R>() 显式指定累加类型；排序方向用 algo.SortOrder，Map 复用已有原位访问 API。

[ADR-030-21](decisions.md) 从两行代码出发。固定接线和现场读取的引脚都交给同一个构造器，成功后得到同一个类型。

```vaqrin
import (emb)

func driveOnce(pin: i32) !void {
    var light = emb.Led(pin)!;
    light.on#()!;
    light.off#()!;
}
```

调用方可以写 `driveOnce(15)!` 或 `driveOnce(readPin()!)!`。成功读取引脚后，两种调用都遵循相同的申请与释放流程。能否把 15 直接传到 SDK，用目标固件反汇编验证。首版不增加配置关键字、自动类型特化、强制 Plan 或两套 Led 类。ESP-IDF 负责硬件操作，设备库负责所有权与失败恢复。

下面展示多设备组合。花括号传入普通选项值，数值后缀独立验收。首条点灯路径不依赖后缀或局部 object。

```vaqrin
import (emb, time)
import suffix (time.ms, units.Hz, units.deg)

func main() !void {
    var light = emb.Led(15, {activeLow: true})!;
    var key = emb.Button(16, {debounce: 20ms})!;
    var motor = emb.Servo(17, {frequency: 50Hz})!;

    for {
        key.waitForPress#()!;
        light.toggle#()!;
        motor.setAngle#(90deg)!;
        key.waitForRelease#()!;
    }
}
```

本目录采用设计草案而非实现记录；所有示例的精确文法、平台引脚与设备参数、SDK 错误路径需独立验收。不修改 v0.2.0 的功能、发布门槛和 CI。实施应保留既有 TDD、独立审计与验收 oracle。
