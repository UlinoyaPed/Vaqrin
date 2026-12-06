# linalg

`Vector<T>` and `Matrix<T>` own dense data. Matrices use row-major storage.
Construct them with `zeros`, `fromRows` or `fromFlat`. The package provides dot
products, matrix multiplication, transposition, norms, outer and Kronecker
products. Norms and normalization use floating-point elements.

`LU<T>` uses partial pivoting for floating-point square matrices. Use `lu` to
reuse one factorization across several right-hand sides. A zero pivot reports
`Singular`, and a non-finite input or intermediate reports `NonFinite`.
`determinant` returns zero for a singular matrix. `solve` and `inverse` return
`Singular`.

Thin Householder QR supports matrices with at least as many rows as columns.
Use `solveLeastSquares` for full-column-rank systems. It checks diagonal
magnitudes relative to the largest diagonal, scaled by the row count and
the element type’s machine epsilon.

Tensor and strided view types, SVD and eigenvalue methods remain pending.


### 元素访问

`Vector.get(i)` 和 `Matrix.get(r,c)` 返回 `?*const T`，可写版本
`getMut#` 返回 `?*T`。越界时返回 `null`；解包后用 `*p` 读取或写入，
也可以用 `ref` / `ref#` 固定绑定到该元素。对同一元素的指针可以并存；
它们不是独占借用。不要在容器被销毁、替换，或向量调整大小后继续使用旧地址。
