# Vaqrin for VS Code

为 `.vqr` 提供语法着色、诊断、补全、参数签名、悬停、类型提示、格式化、定义与声明跳转、类型定义、实现、引用查找和重命名。VS Code 与 Zed 使用同一套语言服务器和 LLDB 调试桥。编译器提供语义诊断与符号索引，补全还可使用尚未保存的编辑内容。

## 使用

- 着色随扩展启用。语言服务器需要 Python 3.10+，完整分析和格式化还需要与源码版本一致的 `vaqc`。打开仓库时默认查找 `build/host/vaqc`。其他工程可以通过 `vaqrin.compilerPath`、`VAQC` 或 `PATH` 指定编译器。
- 将光标放在符号上使用 F12 跳转到定义，或从编辑器右键菜单查找引用、声明和实现。使用 Ctrl+Space 主动触发补全，Ctrl+Shift+Space 显示参数签名。
- 在仓库打开一个 `.vqr` 文件，执行 `build and run` 运行当前文件。已绑定该任务的 F4 可继续使用。首次运行会构建编译器，后续使用与 Zed 相同的运行缓存。
- 选择 **Debug Current Vaqrin File** 并按 F5。预启动任务生成带调试信息的可执行文件，`lldb-dap` 在集成终端启动程序。若工具不在 `PATH`，设置 `vaqrin.lldbDapPath`。仓库内的构建和启动任务依赖 Bash、CMake、Ninja、LLVM 和现有 POSIX 运行脚本。
- 扩展只在受信任的工作区启动外部工具。语言服务器日志位于 **输出 → Vaqrin Language Server**。

## 打包

在本仓库中使用 Node.js 22+。

```sh
cd editors/vscode
npm ci
npm run package -- --out ../../build/vaqrin.vsix
code --install-extension ../../build/vaqrin.vsix --profile 'C++ (Vaqrin)'
```

打包命令会从 `editors/zed/src` 生成所需的 Python 入口。修改语言服务或调试桥后重新打包即可。

`npm test` 使用 VS Code 的 TextMate 分词库验证着色。在仓库根目录执行 `bash editors/vscode/test/run-host.sh` 可验证打包后的插件、工作区任务和集成终端调试。该脚本使用 Xvfb 和独立的 VS Code 数据目录，日志位于 `build/vscode-smoke.*/host.log`。
