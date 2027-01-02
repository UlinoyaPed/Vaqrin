# Vaqrin 文档

- [语言规范 v0.1.5](language-spec-v0.1.5.md) 定义现行语言。
- v0.2.0 开发中：[规范草案](v0.2.0/specification-draft.md)、[EBNF](v0.2.0/grammar.ebnf)、[迁移对照](v0.2.0/breaking-changes.md)、[标准库符合性与迁移](v0.2.0/stdlib-migration.md)及[实施记录](v0.2.0/implementation-plan.md)。
- [v0.2.0 编译器质量整改及独立审计](v0.2.0/compiler-quality-plan.md) 记录编译器语义重构、测试纪律与阶段性验收门槛。
- [v0.2.0 最新语义、Typed HIR 与语法收敛决策](v0.2.0/semantic-convergence.md)（ADR-014—020）及 [ADR 决策记录](v0.2.0/decisions.md)。目标规则和实施/验收状态分开。
- [简洁性与明确性评审](v0.3.0/readability/README.md)从四个真实程序比较写法，列出 14 项建议和可执行的对照检查。涉及破坏性变更的条目均待评审。
- [v0.3.0 设计提案](v0.3.0/README.md)涵盖容器、克隆、普通设备构造及后续语言研究。早期绑定参数方案已经撤下，提案与已实现功能分开记录。
- [语言规范 v0.1.4](language-spec-v0.1.4.md) 为历史版本。
- [v0.1.4 引用实现](reference-implementation-v0.1.4.md) 说明编译器降低及实现边界。
- [语言规范 v0.1.3](language-spec-v0.1.3.md) 为历史版本。
- [标准包 API 设计清单](stdlib/Vaqrin-stdlib-API-complete-draft.md) 与[逐项清单](stdlib/Vaqrin-stdlib-API-manifest.json)是 v0.1.3 的历史设计归档，记录 59 个包的目标接口，不是当前实现手册。
- [历史语言规范 v0.1.2](language-spec-v0.1.2.md) 定义 Vaqrin 的语法、类型、所有权、错误和并发语义。
- [编译器与运行时实现设计 v0.1.2](language-implementation-v0.1.2.md) 说明前端、LLVM 后端、运行时 ABI、构建及目标平台的设计。
- [编译器使用说明](../compiler/README.md) 记录当前实现范围、构建、安装、Zed 任务和固件链接方式。
- [标准包说明](../stdlib/README.md) 列出当前可导入的接口和使用示例。

遇到版本冲突时以 v0.1.5 为准。当前可运行的语言功能和目标支持以使用说明和验收测试为准。
