# 第一轮原生优化复测

2026-12-13 · Windows 11 x86_64 · i5-13600K · Frond O2 / LLVM 21.1.8 · Go 1.27.1 · HotSpot 25.0.4.1

**新编译器使整数键查询提速 10.7 倍，平方根提速 20.6 倍。** 在固定 65536 个字符串键的测试中，查询次数增加到 8 倍时，峰值工作集保持在 21.32 MiB。完整自编耗时基本持平。

## 同一输入交替复测

每组 10 对独立进程，交替运行新旧版本，每对使用相同输入并核对输出。各自使用对应的标准库。测试采用[初始报告](README.md)的 34 个源码文件，保持输入不变。[原始记录](results/optimized/paired.json)包含每轮耗时、校验值和峰值工作集。以下为耗时中位数。

| 任务 | 旧版 ms | 新版 ms | 耗时下降 |
| --- | ---: | ---: | ---: |
| 插入 32768 个 i64 键 | 11.771 | 3.508 | 70.2% |
| 查询 131072 次 i64 键 | 21.810 | 2.037 | 90.7% |
| 建表后查询字符串 524288 次 | 57.957 | 32.215 | 44.4% |
| 混合访问后查询字符串 524288 次 | 60.701 | 34.876 | 42.5% |
| 统计源码标识符频次 | 15.068 | 12.379 | 17.8% |
| 计算 524288 次 f64 平方根 | 12.755 | 0.619 | 95.1% |

整数键组的进程峰值工作集从 32.46 降至 8.33 MiB。字符串组在混合访问后执行 524288 次命中查询，工作集从 37.41 降至 21.32 MiB。执行 4194304 次时，从 150.21 降至 21.32 MiB。这个结果只覆盖立即用 `??` 取值的调用方式。保存查询结果、创建对象、反复更新已有键仍可能产生堆分配，原生后端仍缺少通用对象回收机制。

## 与 Go 和 Java 同轮复测

本表来自独立的 9 轮三语言比较。取进程内时间中位数，Java 每个进程预热 8 次。不能把本表与上一张表逐项相减来估算优化收益。全部 30 项见[中位数和四分位数](results/optimized/summary.csv)，另有 [342 条进程记录](results/optimized/runs.csv)与[运行环境](results/optimized/machine.json)。

| 任务 | Frond ms | Go ms | Java ms | Frond / Go | Frond / Java |
| --- | ---: | ---: | ---: | ---: | ---: |
| f64 平方根 | 0.618 | 0.516 | 0.621 | 1.20× | 1.00× |
| i64 键查询 | 2.023 | 0.512 | 0.821 | 3.95× | 2.47× |
| 建表后字符串查询 | 31.958 | 5.816 | 5.833 | 5.49× | 5.48× |
| 混合访问后字符串查询 | 36.500 | 5.619 | 5.611 | 6.50× | 6.51× |
| 标识符统计 | 12.067 | 6.107 | 5.577 | 1.98× | 2.16× |

### 字符串哈希后续复测

检查发现，`Map<str, V>` 对 8–16 字节键使用的短键哈希会三次调用 `str.bytes()`。该方法返回可修改的独立字节数组，因此每次插入或查询会产生三份临时数组。改用 `__fnv1a_str` 后，原始 UTF-8 字节直接参与哈希。用同一编译器交替执行 20 轮，测试每组 32768 个键和每键 8 次查询。

| 键组 | 旧插入 ms | 新插入 ms | 旧查询 ms | 新查询 ms |
| --- | ---: | ---: | ---: | ---: |
| `prefix_{j}` | 4.85 | 4.48 | 14.31 | 12.65 |
| `{j}_suffix` | 4.64 | 3.07 | 14.32 | 13.29 |

[全部运行记录](results/optimized4/string-hash-followup.json)。哈希只影响 Map 内部的桶位置，公开的 `Hash.key` 摘要保持不变。剩余的字符串查询成本主要应继续拆分相等比较和桶探测。存在性、未命中、扩容与删除仍需分别测量。浮点数组循环在 `FRONDC_GC=off` 时能向量化，默认 LXR GC 的循环入口 safepoint 会阻止 LLVM 向量化。默认 GC 下恢复向量化是下一项优先级较高的性能工作。独立数学函数和一般对象分配仍有优化空间。

## 编译器自身

两版编译器均使用同一份旧源码和旧标准库作为输入，关闭 AST 磁盘缓存。6 对 `check` 的中位耗时为 437.39 和 438.65 ms，峰值工作集为 367.27 和 366.94 MiB。4 对 [O2 完整构建](results/optimized/compile.json)的中位耗时为 10.817 和 10.807 s，峰值工作集为 760.06 和 754.88 MiB。耗时差距不足以判断提速。8 个产物均可运行，语义报告完全一致，每版内部生成的目标文件一致。

从重新构建的 Rust 宿主出发，用当前源码和当前标准库自举 3 代。第二、三代目标文件 SHA-256 均为 `b7c61c98920e6423c91693ef2b24f3abffc37690da575a98ee732884ebccddcb`。第三代自检 0 错误、0 警告。Rust 宿主构建字节码时另报告 3 条已有的 Toml.frond 不可达代码警告。

## 代码和兼容性

- [Map.hash_of](../../../../Frond/std/collections/Map.frond) 对整数键使用内部混合路径，对字符串直接哈希 UTF-8 数据。公开的 `Hash.key` 摘要保持原有行为。Map 的桶位置与遍历顺序可能变化。`IntMap` 和 `HashMap<i64, V>` 通过继承使用整数路径。
- [原生后端](../../../../Frond/frondc/src/backend/Back.frond) 在单态化后折叠局部变量的类型名比较，范围限于无 else 的语句式 if。对直接作为 `??` 左操作数的显式方法调用，标量可空结果可以使用调用方的临时栈槽。方法直接返回标量时写入该槽。已有的可空对象仍可直接返回，其他调用保留原装箱路径，默认表达式依旧短路执行。字符串哈希在串尾遇到 `-0` 时也避免了越界前瞻。
- 标准库 `Power.sqrt` 的 f32、f64 具体实现使用 LLVM 内建函数，保留负零转正零的约定。正无穷直接返回正无穷，负数返回 NaN。舍入结果在某些输入上可能与旧迭代算法不同。f16 和 f128 路径保留原实现。
- [混合键](../../../fixtures/native_slice6e/cases/65_map_mixed_keys/src/Main.frond)、[短路与逃逸](../../../fixtures/native_slice6e/cases/66_nullable_result/src/Main.frond)、[平方根边界](../../../fixtures/native_slice6e/cases/67_native_sqrt/src/Main.frond)均通过 O0、O1、O2，另有 67 个既有原生样例通过 O2。Rust 宿主集合测试 97 项通过。[浮点抽样](check_sqrt.py)对每种精度各验证 1024 个正有限值，以 Python 的平方根和目标精度舍入结果为参考。只在 Windows 实机运行。

## 使用与复测

本机保留了第三代编译器 `Frond/frondc/out/optimized/fronc.exe`，原有编译器未覆盖。新版标准库的类型分支依赖新的后端。旧原生种子直接编译新版 Map 时会拒绝未选中的字符串到整数转换。可用当前 Rust 宿主构建字节码种子，再按 [native_selfhost.py](../../../scripts/native_selfhost.py) 验证自举。也可先用旧原生种子和配套旧标准库编译新版编译器，再用所得编译器切换到新版标准库。

从包含 Frond、tests 和 .toolchain 的目录执行。复测用的旧编译器和源码压缩包位于本机 Git 忽略的 out 目录。换机时请替换为对应的旧版文件。

```powershell
$env:Path = "$HOME\sdk\go1.27.1\bin;" + $env:Path
$s = "tests/benchmarks/native/suite"
$new = "Frond/frondc/out/optimized/fronc.exe"
$dest = Join-Path "$s/out" ([guid]::NewGuid().ToString())
Expand-Archive -LiteralPath "$s/out/snapshot.zip" -DestinationPath $dest
python "$s/check_sqrt.py" $new
python "$s/optimization_compare.py" "$s/out/before.exe" $new --src "$dest/src" --before-std "$dest/std" --output "$dest/paired.json" --build-output "$dest/compile.json"
python "$s/compare.py" $new --src "$dest/src" --runs 9 --output "$dest/three-languages"
```
