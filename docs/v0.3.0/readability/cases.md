# 用实际程序比较写法

下列四段是能直接交给 [review.py](review.py) 的候选源码。程序只用基线已有的语法和 API，不依赖拟议中的容器改动。测试结果见[验收说明](validation.md)。选择相同的输入源、整数宽度和退出行为，避免用更换 I/O 库、假定输入合法或改成崩溃来缩短程序。

## stdin

[基线](../../../examples/stdlib/stdin.vqr) 的无限循环在第一个语句中决定何时退出。让循环头自己表达“还有整数就继续”。读取失败仍通过 `!` 退出，空输入输出 0。这里保留扫描器以支持局部游标、自定义分隔和长度限制。

```vaqrin
import (bufio, io)

func main() !void {
    scanner := bufio.newScanner(io.stdin())!;
    var sum: i64 = 0;
    for let some(value) = scanner.nextInt#<i64>()! {
        sum += value;
    }
    io.println(sum)!;
}
```

若需求只有进程标准输入，循环头可以写成 `for let some(value) = io.next<i64>()! {`。这会使用标准输入的共享游标及锁，不能机械替换已预读的 Scanner，也不能交错使用两个缓冲层。

## files

[基线](../../../examples/stdlib/files.vqr) 的行有长度上限，并且文件必须活到读取结束。空行是 `some("")`。文件打开失败、写入失败、行过长或字符串解码失败都不能表现成循环正常结束。

```vaqrin
import (bufio, fs, io)

func main() !void {
    file := fs.TempFile.inDir(".")!;
    io.writeString(raw file, "first line\nsecond line\n")!;
    file.seek#(0, io.SeekOrigin.Start)!;

    reader := bufio.BufferedReader(raw file, 64)!;
    for let some(line) = reader.readLine#(80)! {
        io.println(line)!;
    }
}
```

这里沿用旧名以便比较。拟议接口把这次读取拼作 `nextLine#(80)`，见[输入契约](library.md)。需要读恰好一行时使用另一个方法。

## p1918

[基线](../../../examples/contests/p1918.vqr) 的两条分支只在输出数值上有区别。先把缺失映射成题目约定的 0，再统一输出。位置从 1 开始，重复号码仍以后一次为准。保留 Scanner 及原循环范围，包括首个字段缺失时的错误。

```vaqrin
import (bufio, coll, io)

func main() !void {
    scan := bufio.newScanner(io.stdin())!;
    length := scan.readInt#<i32>()!;
    positions := coll.i32Map<i32>();
    for i in 0..length {
        number := scan.readInt#<i32>()!;
        positions.insert#(number, i + 1)!;
    }

    queries := scan.readInt#<i32>()!;
    for _ in 0..queries {
        number := scan.readInt#<i32>()!;
        position := positions.get(number)? orelse 0;
        io.println(position)!;
    }
}
```

将 `get` 和默认值放在独立语句中，明确 `?` 由哪个 `orelse` 处理。输出失败不能被当作缺键。这个版本也说明了为什么无需单独为字面量后备值引入 `getOr`。

## p1102

[基线](../../../examples/contests/p1102.vqr) 每个不同的键只访问一次，时间和空间都与原算法同阶。迭代器直接产出指针对，解构给出名字。将 `getPtr` 换成 `get` 仅因值是普通 `i64`。若值是资源或有可观察的复制操作，两者不等价。这里按题目约束保证减法可表示，缺键时乘以零不溢出。

```vaqrin
import (io, coll)

func main() !void {
    n, c := io.read<i64, i64>()!;
    freq := coll.i64Map<i64>();
    for _ in 0i64..n {
        key := io.read<i64>()!;
        ref# count = *freq.getOrInsertPtr#(key, 0)!;
        count++;
    }

    var answer: i64 = 0;
    for key, count in freq.iterRef()! {
        matches := freq.get(*key - c)? orelse 0;
        answer += *count * matches;
    }
    io.println(answer)!;
}
```

保持旧的 `iterRef()!` 和插入路径，便于把“使用现有语言”与“改库之后”分开测。迭代器临时值交给循环。查询不能插入零值项，插入可能导致重哈希并使仍在使用的桶地址失效。测试中的大输入应输出 2500000000，32 位有符号累加无法满足。

## 对照的边界

四个片段是本轮候选，不会覆盖 examples 里的原程序。脚本按小节名提取；同一节内仅有一个完整程序。测试在独立临时目录编译和执行，比较固定输出、退出状态和指定错误类别。不能由这四组结果推出所有 `for` 都能改成 `for let`，或所有查询都可以先复制再合并。
