# Vaqrin v0.2.0 发布检查表

本页用于区分开发分支、候选 CI 和正式版本。v0.2.0 尚未发布；验收期间，编译器版本仍以 `compiler/VERSION` 为准。新语法以[规范](specification-draft.md)和[文法](grammar.ebnf)为准，不以历史迁移记录替代。

## 候选证据（2026-12-15）

| 提交与环境 | 已验证 | 尚未验证或未通过 |
| --- | --- | --- |
| [ae44331 / dev CI #215](https://github.com/UlinoyaPed/Vaqrin/actions/runs/49382793837)，LLVM 20 Release | 构建、原生 I/O 检查、安装与安装后验收通过；独立语义审计 102/102 | 规范 1217/1218、CTest 8/11；Unicode 和 TOML 独立一致性步骤未执行。 |
| [9c66a12 / feature 修复](https://github.com/UlinoyaPed/Vaqrin/commit/9c66a125fa798b143e919faae0c2aac5be15e2e8)，LLVM 20 Debug 本地 | 重跑并通过上述 CI 暴露的失败项：嵌套重载、包装载荷方法调用、迁移后的所有权用例、Windows 对象文件符号及示例。4 项定向 TDD、6 项传统测试通过。 | 不是 Release 或全量 CI 结果；Windows 对象检查不是 Windows 机器运行。 |
| [a1d9a9f / dev CI #216](https://github.com/UlinoyaPed/Vaqrin/actions/runs/49423174461)，LLVM 20 Release | 构建、原生 I/O、安装后验收、规范 1222/1222、独立审计 102/102。 | CTest 10/11：`channel.drain()` 的两项接收端生命周期负例误通过。Unicode 和 TOML 步骤未执行。 |
| [adad2c3 / dev CI #217](https://github.com/UlinoyaPed/Vaqrin/actions/runs/49447217728)，LLVM 20.1.8 Release | CTest 11/11（含 channel 生命周期回归和协议）、规范 1226/1226、独立审计 102/102；安装验收、Unicode 17 的 20,800 项和 TOML 1.0 的 717 项通过。 | 此次 CI 仍使用 0.1.5 版本号；未执行 Zed、sanitizer 或六平台发布打包，不是正式归档验收。 |

本轮已完成直接调用的静态 fmt 模板、f-string 字段、scan/parse 执行计划和共用 `bufio.BufferedReader` 的 `scanFrom`。使用方法见[高级文本 I/O](typed-io-proposal.md)。尚未批准的命名/默认实参、扩展方法等不计为实现或发布保证；Typed HIR 按计划渐进迁移，不能用它的计划代替行为验收。

本地版本化候选仅改动版本元数据与本页。Linux x86-64 / LLVM 20.1.8 Debug 安装版已核对 `vaqc --version`、发布脚本的格式化、语法与对象/可执行程序检查、本机 I/O 和解包后版本。该试包使用共享 LLVM，不等同正式静态 LLVM 构建或六平台发布验收。

## 提交与发布门槛

1. 锁定一个待验收的完整提交 SHA。在同一代码版本验证规范测试、独立审计、传统 CTest 和安装后的基础与协议包；记录真实运行结果，未执行的步骤不记为通过。普通 `dev` CI 仅覆盖 LLVM 20 Release，不能代替 Debug、LLVM 22、编辑器/调试器、已生成源码、正式示例、缓存与性能验收。
2. 检查[破坏性变更](breaking-changes.md)是否和规范及候选行为一致。记录每个已知的失败、平台限制、未执行项以及能够复核的测试命令和运行链接。
3. 确认发布后再更改 `compiler/VERSION`。用最终提交重新核对安装编译器的 `--version`。标签的数字部分必须等于该文件所写版本；预发布后缀（如 `-rc.1`）不进入 CMake 的数字版本。例如：`python3 compiler/tools/release.py check-tag v0.2.0-rc.1`。
4. 正式标签必须指向 `main` 已包含的提交。工作流在启动六平台矩阵前校验版本和提交来源，上传前再次核对。手动运行只打包验证，不发布。仅在全部必需的平台压缩包及校验和无误后发布；不将快进 `dev` 或单次 CI 当作发布。
