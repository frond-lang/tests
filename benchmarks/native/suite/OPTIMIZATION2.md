# 第二轮原生优化复测

2026-12-13 · Windows 11 x86_64 · i5-13600K · Frond O2 / LLVM 21.1.8 · Go 1.27.1 · HotSpot 25.0.4.1

**矩阵乘法、双字段对象创建和读取已快于这台机器上的 Go 和 Java，f64 数组更新与 Java 持平。** 字符串查询在前后配对测试中提速约 3 倍，和另外两门语言仍有约 2.4 倍差距。编译器自身的语义检查耗时下降 11.4%，完整 O2 构建耗时增加 3.0%。

## 生成的程序

用[第一轮编译器](OPTIMIZATION.md)和本轮编译器各自搭配对应的标准库，每项交替运行 10 对独立进程。每对输入相同，核对校验值，表内取进程内耗时中位数。提速倍数为前一列耗时除以后者。详见[配对数据](results/optimized2/paired.json)。

| 测试 | 第一轮 ms | 第二轮 ms | 提速 |
| --- | ---: | ---: | ---: |
| 52 万个双字段记录创建 | 11.985 | 2.321 | 5.16× |
| f32 数组更新 | 10.878 | 2.793 | 3.89× |
| f64 数组更新 | 11.794 | 9.360 | 1.26× |
| 256 阶矩阵乘法 | 7.530 | 2.304 | 3.27× |
| 131072 次 i64 键查询 | 2.149 | 0.775 | 2.77× |
| 65536 个字符串键插入 | 10.320 | 7.120 | 1.45× |
| 建表后查询 | 38.745 | 13.556 | 2.86× |
| 先测存在性和未命中，再查原键 | 46.156 | 15.327 | 3.01× |
| 字符串键存在性 | 47.175 | 15.508 | 3.04× |
| 字符串键未命中 | 45.123 | 15.285 | 2.95× |
| 查询内容相同的字符串副本 | 41.371 | 23.010 | 1.80× |
| 统计源码标识符频次 | 12.687 | 8.928 | 1.42× |

字符串查询均为 524288 次。[副本组](copies/Main.frond)在计时前把原键转成字节数组再转回字符串，单独测量不同引用的查询。相同引用的优化不能代表全部实际输入。混合访问组的峰值工作集从 21.32 降到 16.76 MiB。将命中查询增加至 4194304 次后，第二轮仍为 16.76 MiB。容器组的峰值从 32.39 降到 24.25 MiB。

10 对样本中列表跨步读从 0.885 变为 1.012 ms。取相同目标文件[额外交替运行 30 对](results/optimized2/containers.json)，中位数为 0.915 和 0.926 ms，差距缩至约 1%。其中 baseline 表示第一轮，final 表示第二轮。两次测试都保留了原始记录。

## 和 Go、Java 同轮对比

另行运行 9 轮，Java 每个进程预热 8 次并记录末轮。三种语言均验证结果。下表单位为毫秒。全部 30 项见[中位数和四分位数](results/optimized2/summary.csv)，另有 [342 条进程记录](results/optimized2/runs.csv)和[运行环境](results/optimized2/machine.json)。

| 测试 | Frond | Go | Java |
| --- | ---: | ---: | ---: |
| f32 数组更新 | 2.773 | 11.021 | 2.239 |
| f64 数组更新 | 9.319 | 12.231 | 9.319 |
| 矩阵乘法 | 2.381 | 5.207 | 3.744 |
| 双字段记录创建 | 2.281 | 5.360 | 2.608 |
| 双字段记录读取 | 2.982 | 3.660 | 4.208 |
| i64 键查询 | 0.747 | 0.518 | 0.858 |
| 混合访问后的字符串查询 | 14.348 | 6.137 | 5.925 |
| 标识符频次 | 8.833 | 6.212 | 5.651 |
| 正弦 | 16.410 | 2.684 | 3.116 |
| StringBuilder | 14.979 | 3.149 | 3.165 |
| 读取 8 MiB 文件 | 15.235 | 5.672 | 3.607 |

沿用[最初报告](README.md)的粗略界线，Frond 耗时同时不超过 Go 和 Java 各自 1.2 倍的项目从第一轮的 11 项增加到 15 项，均含启动测试。7 项耗时仍超过两者各自的 2 倍。测试仅覆盖这台 Windows 机器的单线程任务，未固定 CPU 核心或频率。各项权重随应用而变。

## 编译器自身

两版分别检查、编译同一份冻结源码及第一轮标准库，关闭 AST 磁盘缓存。源码共 34 个文件、1474183 字节。语义报告逐字节一致，8 次完整构建均能运行，每版内部的目标文件 SHA-256 一致。各版后端生成的目标文件可以不同。峰值工作集不含链接器子进程。

| 操作 | 第一轮耗时 | 第二轮耗时 | 第一轮峰值 | 第二轮峰值 |
| --- | ---: | ---: | ---: | ---: |
| [语义检查，6 对](results/optimized2/paired.json) | 456.56 ms | 404.61 ms | 366.96 MiB | 343.60 MiB |
| [完整 O2 构建，4 对](results/optimized2/compile.json) | 11.708 s | 12.059 s | 755.54 MiB | 735.46 MiB |

完整构建每对都慢了约 0.35 秒。试过限制分配函数内联，试编仍慢于第一轮，运行时没有稳定的额外收益，未采用。下一步应单独测量 LLVM 优化和目标代码生成，定位新增开销。各语言的基准程序不具备编译 fronc 的相同功能，因此上表只比较两版 fronc。

## 实现及边界

- [原生后端](../../../../Frond/frondc/src/backend/Back.frond)通过 [LLVM 绑定](../../../../Frond/frondc/src/backend/Llvm.frond)给固定长度数组的长度读取加上 [LLVM invariant.load](https://releases.llvm.org/21.1.0/docs/LangRef.html#load-instruction)。切片、拼接和 List 扩容都产生新数组。元素、变量绑定和 List.count 仍可变化。保留越界陷阱，未启用快速浮点运算或本机专用 CPU 指令。若将来允许修改数组头，需要同时修订该标记。
- [Map](../../../../Frond/std/collections/Map.frond) 使用 [UTF-8 原始字节哈希](../../../../Frond/frondc/src/builtin/str/Raw.frond)，公开的 Hash.key 仍保留负零规范化。相同地址直接判等，长度不同直接判不等，其余比较全部字节。保留分桶和迭代方式，扩容阈值从 2 调至 0.5，因而可能更早扩容、改变遍历顺序，并增加部分负载下的桶空间。Set 未更改。
- 本报告对应的 2026-12-13 编译器快照中，不超过 1024 字节的普通和泛型单构造器记录使用线程私有的 64 KiB 页，按 16 字节步长对齐。大记录、可空装箱和需要单独释放的缓冲区保留原分配方式。字符串插值只释放已复制的整数格式化结果和中间拼接结果。该快照未实现通用垃圾回收，记录页会保留到进程结束。当前原生后端默认使用 LXR 托管堆；`FRONDC_GC=off` 会关闭运行期回收，长期运行仍可能持续增长。
- 修复了字符串 `===` 和 `!==` 被错误地按布尔操作数转换的问题。另发现直接读取泛型数组元素的字段 `saved[i].value` 可能被识别为未代换的 `T`。两版均能复现，跨页测试通过泛型方法读取字段。该类型推断问题仍待处理。

## 验证与复测

用重新构建的 Rust 宿主编译最终源码，再从字节码种子运行[三代自举](../../../scripts/native_selfhost.py)。第二、三代目标文件的 SHA-256 均为 `c9fa71f19fd362701f3c963dd0f3310b924697ca499d0db3eb2f1f7bba38cc7f`，与原生种子路径一致。第三代自检 0 错误、0 警告。Rust 宿主构建字节码时另有 3 条已有的 Toml.frond 不可达代码警告。

73 个带预期退出码的原生样例通过 O2。第 65 至 70 号样例还通过 O0、O1，共 85 次。其中新增[数组别名与重绑定](../../../fixtures/native_slice6e/cases/68_array_invariants/src/Main.frond)、[跨页对象与泛型记录](../../../fixtures/native_slice6e/cases/69_record_pages/src/Main.frond)、[字符串内容、引用与插值](../../../fixtures/native_slice6e/cases/70_string_keys/src/Main.frond)。[数组检查](check_arrays.py)在三个优化级别验证短输入触发越界陷阱，O2 优化后的更新函数包含 4 路 f32 和 2 路 f64 向量乘加指令序列。另有 [2048 个平方根样本](check_sqrt.py)通过。Rust 宿主的集合、哈希、字符串插值、字符串边界和字符串模块共 372 项通过。

本机保留第二轮编译器 `Frond/frondc/out/optimized2/fronc.exe` 和第一轮编译器 `Frond/frondc/out/optimized/fronc.exe`。新版标准库使用新增的内建函数，旧种子须配合原标准库编译后端，再切换到新版标准库。也可通过当前 Rust 宿主构建字节码种子。下面的命令从工作区根目录运行，本机复测快照在基准目录的 out 下。

```powershell
$env:Path = "$HOME\sdk\go1.27.1\bin;" + $env:Path
$s = "tests/benchmarks/native/suite"
$before = "Frond/frondc/out/optimized/fronc.exe"
$after = "Frond/frondc/out/optimized2/fronc.exe"
$dest = Join-Path "$s/out" ([guid]::NewGuid().ToString())
Expand-Archive -LiteralPath "$s/out/snapshot.zip" -DestinationPath "$dest/corpus"
Expand-Archive -LiteralPath "$s/out/snapshot-optimized.zip" -DestinationPath "$dest/first"
python "$s/check_arrays.py" $after
python "$s/check_sqrt.py" $after
python "$s/optimization_compare.py" $before $after --src "$dest/corpus/src" --before-std "$dest/first/std" --output "$dest/paired.json" --build-output "$dest/compile.json"
python "$s/compare.py" $after --src "$dest/corpus/src" --runs 9 --output "$dest/three-languages"
python tests/scripts/native_selfhost.py $after
```
