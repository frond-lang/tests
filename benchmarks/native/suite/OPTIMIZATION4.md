# 第四轮原生优化与复测

2026-12-13 · Windows 11 x86_64 · Intel Core i5-13600K · Frond O2 / LLVM 21.1.8 · Go 1.27.1 · Java HotSpot 25.0.4.1

**与[第三轮](OPTIMIZATION3.md)同机交替运行，语义检查耗时下降 12.3%，完整 O2 构建下降 1.8%。** 复制 16 MiB 加 17 字节的文件耗时从 20.37 ms 降至 5.91 ms，峰值工作集从 22.22 MiB 降至 5.10 MiB。整文件读回仍慢于 Java，这两项调用的 API 和内存要求不同。

**最终版 30 项基准中，17 项同时快于 Go 和 Java，24 项耗时同时不超过两者各自的 1.2 倍。** 仍有 6 项超出范围。早期候选版同一测试有 19 项同时领先，差距很小的项目容易随采样变化。下表和原始数据均来自最终版。

## Frond 自己做了什么

- [File.copy_to](../../../../Frond/std/io/File.frond) 在 Frond 中循环读写，使用一个私有缓冲。起始 16 KiB，当本次读满且累计复制量达到当前容量的三倍时扩为四倍，最大 256 KiB。只写入本次实际读到的数据，等写完再复用。短读仍继续，读到 0 才返回。未调用平台文件复制函数。
- [原生后端](../../../../Frond/frondc/src/backend/Back.frond)把不超过 1024 字节的 Throw 包装和逐项列出的数组字面量放入已有的线程本地 64 KiB 页。分配按 16 字节对齐。两类新增分配点调用共享函数以限制代码膨胀，热点记录构造仍允许内联。可空值、重复填充数组、大对象、可单独释放的缓冲保留原路径。没有采用未能稳定提速的数组清零消除试验。
- 参数读取在目标缓冲容量内查找终止符，失败时不写入缓冲。[依赖检查](results/optimized4/imports.json)覆盖综合基准、三角函数用例和 Map 压测。三者的优化后 IR 和 COFF 目标文件均没有外部 strlen、sin、cos、tan、sincos、sqrt、memcmp 或 bcmp。最终 PE 的 msvcrt.dll 导入表仍含 strlen。综合基准用硬件平方根指令。
- 时钟、文件读写、程序启动、基础内存和编译工具链仍有平台依赖。Windows 的 Instant.now() 仍读取性能计数器。未增加外部加速库。分配页随进程存活，当前没有通用垃圾回收。

## 自举编译器

两版处理相同的 34 份冻结源码，使用同一份第三轮标准库并关闭磁盘 AST 缓存。按相对路径排序后以换行拼接的源码共 1474183 字节。各项均为中位数，峰值不含链接器子进程。两版语义报告逐字节一致，六次完整构建各自的目标文件完全一致。

| 工作量 | 第三轮 | 第四轮 | 第三轮峰值 | 第四轮峰值 | 第四轮更快 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [语义检查](results/optimized4/paired.json) | 361.40 ms | 316.88 ms | 323.59 MiB | 302.69 MiB | 12/12 |
| [完整 O2 构建](results/optimized4/compile.json) | 11.655 s | 11.444 s | 679.40 MiB | 667.29 MiB | 6/6 |

[第三轮](results/optimized4/phases-before.json)和[第四轮](results/optimized4/phases-after.json)另用插桩副本各跑三次。各阶段单独取中位数，单位为毫秒。第四轮的 LLVM 优化与机器码生成合计约占总耗时 88.4%，按每轮占比取中位数。插桩版与相应正式版的生成目标文件相同。

| 版本 | 加载解析 | 语义 | 生成 IR | 校验及选项 | LLVM 优化 | 机器码及目标文件 | 清理 | 链接 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 第三轮 | 129.43 | 197.32 | 890.99 | 36.97 | 5750.05 | 4537.33 | 47.78 | 40.10 |
| 第四轮 | 110.09 | 173.72 | 876.33 | 38.09 | 5583.42 | 4549.04 | 46.99 | 40.95 |

## 文件复制与反复读回

[复制程序](file_copy/Main.frond)仅计时 copy_to，打开和关闭文件在计时区间外。每种大小交替运行 16 对，校验返回长度和输出的每个字节。峰值为整个进程的工作集。测试使用本机缓存，不强制刷盘。[全部 256 条记录](results/optimized4/copy.json)由[复制测试脚本](check_copy.py)生成。

| 字节 | 第三轮 ms | 第四轮 ms | 提速 | 第三轮 MiB | 第四轮 MiB | 第四轮更快 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 4,095 | 0.07990 | 0.06615 | 1.21× | 4.79 | 4.79 | 13/16 |
| 16,384 | 0.08805 | 0.06450 | 1.37× | 4.80 | 4.79 | 15/16 |
| 32,768 | 0.11615 | 0.08675 | 1.34× | 4.82 | 4.79 | 16/16 |
| 49,152 | 0.12190 | 0.11065 | 1.10× | 4.83 | 4.85 | 13/16 |
| 81,937 | 0.19100 | 0.13205 | 1.45× | 4.88 | 4.85 | 14/16 |
| 245,760 | 0.33635 | 0.22320 | 1.51× | 5.03 | 5.10 | 15/16 |
| 1,048,576 | 1.19940 | 0.47570 | 2.52× | 5.95 | 5.11 | 16/16 |
| 16,777,233 | 20.37350 | 5.90940 | 3.45× | 22.22 | 5.10 | 16/16 |

临界点仍有额外内存成本。例如 245760 字节恰好触发扩容，下一次读取即遇到 EOF。第四轮此项峰值略高。早期方案在 16 KiB 就扩到 128 KiB，复制 16 KiB 的耗时约为 0.109 ms。本版减少了短文件的大块预分配。

[重复读回测试](results/optimized4/repeated-io.json)让每种语言各启动 12 个进程，每进程连续写入并读回 8 MiB 共 9 次。核对每轮校验和与最后一次输出的全部字节。Frond 首轮和第九轮为 5.835 和 6.382 ms，Go 为 6.161 和 5.579 ms，Java 为 3.593 和 3.647 ms。进程峰值中位数分别为 149.20、32.96 和 205.13 MiB。Fs.read_file_bytes 返回可独立修改的数组，不能直接复用调用方仍持有的内容。连续读回的内存增长仍需解决。

## 三方运行时对比

[测试环境](results/optimized4/machine.json) · [540 条进程记录](results/optimized4/runs.csv) · [中位数和四分位数](results/optimized4/summary.csv) · [工作量说明](README.md#测量范围和限制)

三方轮换 15 轮，Java 常规进程每次预热 8 轮，记录第 9 轮，Frond 和 Go 每进程 1 轮。空任务测进程启动至退出。主表共 495 条进程记录，另有 45 条不同 Map 查询规模的样本。单位为毫秒。末两列为 Frond 耗时除以相应语言耗时，粗体为超出任一参考值 1.2 倍的项目。均为单机单线程，未固定核心或频率。

| 测试 | Frond | Go | Java | 对 Go | 对 Java |
| --- | ---: | ---: | ---: | ---: | ---: |
| 整数位运算 | 11.8774 | 11.9153 | 11.9835 | 0.997× | 0.991× |
| **整数数组写入与跨步读** | 1.5412 | 2.0891 | 1.1460 | 0.738× | 1.345× |
| 字符串键插入 | 1.6804 | 5.1484 | 1.5147 | 0.326× | 1.109× |
| **建表后字符串命中** | 7.7417 | 5.6395 | 6.0378 | 1.373× | 1.282× |
| f32 连续乘加 | 13.8539 | 14.2095 | 13.9617 | 0.975× | 0.992× |
| f64 连续乘加 | 13.8233 | 13.7094 | 13.9902 | 1.008× | 0.988× |
| f32 数组更新 | 2.6638 | 9.7394 | 2.2968 | 0.274× | 1.160× |
| f64 数组更新 | 9.2604 | 12.5267 | 9.2173 | 0.739× | 1.005× |
| 256 阶矩阵乘法 | 2.3108 | 5.3742 | 3.5257 | 0.430× | 0.655× |
| **平方根** | 0.6275 | 0.5163 | 0.6219 | 1.215× | 1.009× |
| 正弦 | 2.1046 | 2.5575 | 3.1308 | 0.823× | 0.672× |
| 递归 Fibonacci | 5.5102 | 11.8834 | 9.6200 | 0.464× | 0.573× |
| 归并排序 | 16.4998 | 15.9360 | 17.5385 | 1.035× | 0.941× |
| 列表追加 | 1.7898 | 3.6724 | 3.2916 | 0.487× | 0.544× |
| 列表跨步读 | 0.8811 | 1.0184 | 2.9001 | 0.865× | 0.304× |
| 双字段对象创建 | 2.2003 | 5.1168 | 2.5238 | 0.430× | 0.872× |
| 对象跨步读 | 2.4839 | 2.5848 | 3.2805 | 0.961× | 0.757× |
| 整数键插入 | 0.4046 | 1.5453 | 0.4513 | 0.262× | 0.897× |
| 整数键查询 | 0.2692 | 0.5128 | 0.8679 | 0.525× | 0.310× |
| **字符串键存在性** | 7.6135 | 5.7421 | 4.9949 | 1.326× | 1.524× |
| 字符串键未命中 | 5.2243 | 5.1650 | 6.0315 | 1.011× | 0.866× |
| **混合访问后字符串命中** | 7.3241 | 5.6057 | 5.5463 | 1.307× | 1.321× |
| StringBuilder | 2.2145 | 3.0966 | 3.1141 | 0.715× | 0.711× |
| 循环拼接 | 0.0200 | 3.6742 | 5.0945 | 0.005× | 0.004× |
| 源码扫描 | 1.8751 | 2.0570 | 2.2539 | 0.912× | 0.832× |
| 标识符词频统计 | 4.8924 | 6.1411 | 5.6184 | 0.797× | 0.871× |
| 写入 8 MiB | 2.4200 | 2.0506 | 6.5370 | 1.180× | 0.370× |
| **读回 8 MiB** | 6.7238 | 6.2694 | 3.7588 | 1.072× | 1.789× |
| 字节校验和 | 5.4288 | 6.6988 | 7.0406 | 0.810× | 0.771× |
| 空任务进程 | 9.2124 | 11.4408 | 49.6612 | 0.805× | 0.186× |

[第三轮与第四轮的配对测试](results/optimized4/paired.json)另测 24 对。平方根从 0.620 变为 0.621 ms，跨过 1.2 倍的门槛不代表平方根实现明显退步。StringBuilder 从 2.123 变为 2.185 ms，第四轮仅 6 对更快。矩阵乘法和对象创建初测分别慢约 3%，[追加 40 对](results/optimized4/followup.json)中位数分别从 2.333 降到 2.306 ms、2.290 降到 2.242 ms，变化方向不稳定。[Map 压测](results/optimized4/maps.json)另跑 10 对，峰值从 46.35 变为 46.36 MiB。

## 正确性与可复现性

- [两条自举路径](results/optimized4/bootstrap.json)分别从第三轮原生编译器、Rust 宿主生成的字节码起步。各自第二、三代以及解压源码快照重建的目标文件 SHA-256 均为 `9c9a9fe5a7f8a175dfbd5cb7ea0eb46a32bc9a4e96595bd606890b1c532ccf85`。第三代自检 0 错误。宿主构建种子时仍有 3 条已有的 Toml.frond 不可达代码警告。
- [回归记录](results/optimized4/verification.json)覆盖 84 例 × 3 个优化级别，252 次全部通过。宿主执行 71–81 号用例全部通过，另有 24 组功能测试通过。新增[复制边界](../../../fixtures/native_slice6e/cases/80_copy_to/src/Main.frond)和[跨页对象](../../../fixtures/native_slice6e/cases/81_box_pages/src/Main.frond)用例。
- [运行时专项](results/optimized4/runtime.json)验证参数索引、零容量、空参数、4095 与 4096 字节边界及错误时不写入。另核对 Throw 两种分支和 1024、1032 字节数组的分配路径。[三角函数精度](results/optimized4/trig.json)共 24576 个结果，f32 样本最大偏差 0 ULP，f64 为 1 ULP。每种精度另测 1024 个正有限数的平方根。

## 如何复测

在含有 `Frond`、`tests` 和 `.toolchain` 的工作区根目录执行。需要 Python 3.10+、Go 和 JDK。精度检查另需 Python 包 mpmath，依赖检查需要 Visual Studio 的 x64 dumpbin。下列命令使用本机 out 下保存的两代编译器、早期计时语料快照和两轮源码快照，输出另写到新目录。

```powershell
$env:Path = "$HOME\sdk\go1.27.1\bin;" + $env:Path
$env:FRONDC_NATIVE_OPT = "2"
$env:FRONDC_NO_AST_CACHE = "1"
$s = "tests/benchmarks/native/suite"
$before = "Frond/frondc/out/optimized3/fronc.exe"
$after = "Frond/frondc/out/optimized4/fronc.exe"
$d = Join-Path "$s/out" ([guid]::NewGuid().ToString())
Expand-Archive -LiteralPath "$s/out/snapshot.zip" -DestinationPath "$d/corpus"
Expand-Archive -LiteralPath "$s/out/snapshot-optimized3.zip" -DestinationPath "$d/v3"
Expand-Archive -LiteralPath "$s/out/snapshot-optimized4.zip" -DestinationPath "$d/v4"
$libs = @("--before-std", "$d/v3/std", "--after-std", "$d/v4/std")
python "$s/optimization_compare.py" $before $after @libs --src "$d/corpus/src" --runs 24 --check-runs 12 --build-runs 6 --output "$d/paired.json" --build-output "$d/compile.json" --followup-output "$d/followup.json"
python "$s/compare.py" $after --src "$d/corpus/src" --std "$d/v4/std" --runs 15 --output "$d"
python "$s/check_copy.py" $before $after @libs --runs 16 --output "$d/copy.json"
python "$s/check_runtime.py" $after --std "$d/v4/std" --output "$d/runtime.json"
python "$s/check_maps.py" $before $after @libs --runs 10 --output "$d/maps.json"
python "$s/repeated_io.py" $after --std "$d/v4/std" --runs 12 --output "$d/repeated-io.json"
python "$s/selfhost.py" $before --src "$d/v3/src" --std "$d/v3/std" --target-src "$d/corpus/src" --target-std "$d/v3/std" --output "$d/phases-before.json"
python "$s/selfhost.py" $after --src "$d/v4/src" --std "$d/v4/std" --target-src "$d/corpus/src" --target-std "$d/v3/std" --output "$d/phases-after.json"
python "$s/check_native.py" $after --std "$d/v4/std" --levels 0 1 2
python "$s/check_arrays.py" $after --std "$d/v4/std"
python "$s/check_bytes.py" $after --std "$d/v4/std"
python "$s/check_sqrt.py" $after --std "$d/v4/std"
python "$s/check_trig.py" $after --std "$d/v4/std" --output "$d/trig.json"
python "$s/check_imports.py" $after --std "$d/v4/std" --output "$d/imports.json"
```

[三代自举脚本](../../../scripts/native_selfhost.py)和宿主检查直接使用当前工作区。下列命令另建 Cargo 输出目录，避免与已有构建产物混用。要求已安装 Rust 工具链。

```powershell
$env:CARGO_TARGET_DIR = [IO.Path]::GetFullPath("$d/target")
$hostExe = Join-Path $env:CARGO_TARGET_DIR "release/frond.exe"
$seed = [IO.Path]::GetFullPath("$d/seed.fndo")
cargo build --release --locked --manifest-path Frond/core/Cargo.toml
Push-Location Frond/frondc
try { & $hostExe build -o $seed } finally { Pop-Location }
python tests/scripts/native_selfhost.py $before
python tests/scripts/native_selfhost.py $seed --host-frond $hostExe
python "$s/check_native.py" --host $hostExe --min 71 --max 81
```
