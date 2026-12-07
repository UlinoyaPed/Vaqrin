# 跨包聚合初始化与失败后备

从仓库根目录构建并运行：

```sh
vaqc build examples/projects/aggregate_init -o /tmp/vaqrin-aggregate-init
/tmp/vaqrin-aggregate-init
```

- `shapes.Segment{start: {x: defaultEnd()}}` 中的显式字段表达式调用当前包的 `defaultEnd`，得到 `8`。省略的 `end` 使用 `shapes` 中的声明处默认表达式，得到 `5`。
- `make(false)!` 构造两个字段，跳过后备。读取输出 `7`、`8`，离开作用域时依次析构外层、第二个字段、第一个字段，输出 `50`、`108`、`107`。
- `make(true)!` 构造第二个字段时传播错误。先析构已经完成的第一个字段，输出 `107`。`catch` 随后在同一位置构造后备值；读取和析构输出 `9`、`10`、`50`、`110`、`109`。

```text
8
5
7
8
50
108
107
107
9
10
50
110
109
```
