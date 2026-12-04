# iter

## 拥有型迭代源

生成器和其他不可复制的拥有型迭代器可传入以下入口。已有绑定使用 `move(source)`，工厂返回的临时值可以直接传入。原有复制型入口仍可用于 Copyable 源。

| 入口 | 结果 |
| --- | --- |
| `mapOwned<Item, Output>(source, callback)` | 回调接收一个完整元素，元组作为单参数。不可复制的 Item 使用回调的 `move` 参数 |
| `takeOwned<Item>(source, count)` | 最多产出指定数量。到达限额后，适配器仍拥有上游直到析构 |
| `enumerateOwned<Item>(source)` | 元素为 `(usize, Item)` |
| `zipOwned<A, B>(left, right)` | 元素为 `(A, B)`，两侧各自保持元组嵌套 |
| `Vec<Item>.fromIterOwned(source)` 与 `vec.extendOwned(source)` | 消费迭代器，将完整元素转移到容器 |
| `result.collectOwned<Item>(source)` | 消费产出 `!Item` 的迭代器并收集成功值。遇到首个错误即返回，清理已收集的元素及剩余迭代状态 |

源类型和回调类型由调用推导。除 fromFnOwned 和 mapWithOwnedCallback 外，回调须可复制。生成器帧内联保存。`Vec` 按原有容器规则分配元素空间。

## 更多拥有入口

filterOwned<Item>、filterMapOwned<Item, Output>、tryMapOwned<Item, Output>、tryFilterOwned<Item>、mapWhileOwned<Item, Output> 和 inspectOwned<Item> 支持不可复制源及可复制回调。筛选和观察通过 `item: in Item` 读取当前元素。元素仍由迭代器管理，借用只在本次回调期间有效。

skipOwned<Item> 跳过前缀，fuseOwned<Item> 将首次空值固定为结束，chainOwned<Item> 顺序消费两个源，revOwned<Item> 消费提供 nextBack() 的源。fromFnOwned<Item> 接管不可复制的 `mut func() ?Item` 回调，可以重复调用它以取得下一项。mapWithOwnedCallback<Item, Output> 同时接收不可复制源和回调。

拥有入口的 move 参数要求不可复制类型。zipOwned 和 chainOwned 两侧均使用该模式。混合可复制源时，可在泛型消费者内构造 ZipIter<I, J, A, B> 或 ChainIter<I, J, T>，构造器按各侧的 Copyable 属性分别选择按值或 move 参数。具名的不可复制源和回调须显式 move，工厂临时对象可直接传入。

错误适配器的单次错误不自动耗尽源，mapWhileOwned 首次遇到空值后永久结束。适配器持有的源与回调在适配器析构时释放。
