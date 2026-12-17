# 第三轮原生优化与复测

2026-12-13 · Windows 11 x86_64 · Intel Core i5-13600K · Frond O2 / LLVM 21.1.8 · Go 1.27.1 · Java HotSpot 25.0.4.1

**30 项中，Frond 有 18 项的耗时中位数低于 Go 和 Java，25 项同时不超过两者各自的 1.2 倍。** [第二轮](OPTIMIZATION2.md)相同口径为 15 项在 1.2 倍以内。上轮有 7 项同时超过两者各自的 2 倍，本轮为 0 项。仍有 5 项超出 20% 的范围，集中在整数数组、字符串键命中和整文件读取。

**编译器自身的语义检查快了 9.1%，完整 O2 构建时间基本持平。** 文件组进程的峰值工作集从 128.75 降到 21.11 MiB，编译器构建同一份源码时的峰值从 736.98 降到 669.33 MiB。

## 哪些工作由 Frond 完成

- [三角函数](../../../../Frond/std/math/Trig.frond)用 Frond 实现 f32 和 f64 的 sin、cos、tan。常用范围内用三段 π/2 做 Cody-Waite 归约，保留低位残差。大角度用 50 个以 2²⁴ 为基数的 2/π 数字做 Payne-Hanek 归约。sin 和 cos 用分组求值的多项式，tan 用 4/4 Padé 逼近。f32 在 f64 运算后收窄一次。f16 和 f128 保留之前的路径。
- [Map](../../../../Frond/std/collections/Map.frond)用开放寻址和线性探测。空位、删除标记、31 位哈希和探测是否越过该槽的信息都存在 u32 数组中。已使用的槽超过一半后扩容或清除删除标记。整数按值混合，长度为 8 到 16 字节的字符串混合首尾两个 64 位字，其他长度沿用 Frond 后端生成的 FNV。哈希相同时仍判断键相等。支持独立浅拷贝，遍历顺序可能变化。公开的 Hash.key 和 Set 保留原路径。
- [原生后端](../../../../Frond/frondc/src/backend/Back.frond)生成字符串比较代码，先比较引用与长度，再读非对齐的 64 位字，末尾只读剩余字节。只读的 `bytes().len()`、字节索引和部分复制直接访问字符串。可写或逃逸的数组保留独立副本。字节切片立即转成字符串时复制一次，小切片和小记录使用 Frond 管理的页。
- [StringBuilder](../../../../Frond/std/core/str/StringBuilder.frond)按字节追加。后端对可证明没有中间值逃逸的循环累计拼接使用私有倍增缓冲。存在别名或中间值可能被其他代码观察时仍生成不可变拼接。普通拼接函数单独生成，限制内联带来的代码膨胀。
- [Buffered](../../../../Frond/std/io/Buffered.frond)、[File](../../../../Frond/std/io/File.frond) 和 [Fs](../../../../Frond/std/io/Fs.frond)自行控制缓冲增长、读到 EOF、短读短写和跨块 UTF-8。已知文件长度仅用于首轮分配提示，上限 16 MiB。原生私有读缓冲跳过预清零，只暴露成功读到的字节。短文件覆盖长文件时截断旧尾部。
- 编译器用稠密标记跟踪已安排的工作，简化静态类型分派和无载荷变体比较，减少无绑定模式匹配的复制。只对没有新增字段、方法或 trait 的单构造器透明泛型子记录复用单一父类型的方法实例。修复了[上轮提到的泛型字段代换](../../../fixtures/native_slice6e/cases/75_generic_fields/src/Main.frond)、宿主无符号比较和内联实参遮蔽等问题。

### 平台依赖

[依赖检查](check_imports.py)重新编译综合基准、三角函数用例和 Map 压测，查验优化后 IR、COFF 未定义符号、PE 导入表和目标文件反汇编。[检查结果](results/optimized3/imports.json)中，这三份程序均没有导入外部 sin、cos、tan、sincos、sqrt、memcmp 或 bcmp。综合基准与 Map 压测的目标文件摘要分别与正式配对测试、压测一致。平方根通过 [LLVM sqrt](https://releases.llvm.org/21.1.0/docs/LangRef.html#llvm-sqrt-intrinsic) 生成 x64 的 `sqrtsd` 指令。

仍有底层依赖。Windows 上 `Instant.now()` 读取 QueryPerformanceCounter 和频率，文件访问、启动、标准输出和基础内存操作仍用平台接口。综合基准的 IR 中 `strlen` 用于读取命令行参数，最终链接的程序还含 C 运行时启动代码。编译器继续用 LLVM 和链接器生成程序。检查覆盖指定的三个程序及列出的符号。未引入新的外部数学库、哈希容器或 C 加速模块。

## 三种语言的 30 项结果

三方轮换运行 15 轮，单位为毫秒。Java 常规进程内预热 8 轮，记录第 9 轮。Frond、Go 每进程一轮。空任务按启动到退出计时。末两列为 Frond 耗时除以相应语言耗时，低于 1 表示 Frond 更快。**粗体**为超出任一参考值 1.2 倍的项目，按未舍入耗时判断。

| 测试 | Frond | Go | Java | 对 Go | 对 Java |
| --- | ---: | ---: | ---: | ---: | ---: |
| 整数位运算 | 11.8882 | 12.0312 | 11.8622 | 0.988× | 1.002× |
| **整数数组写入与跨步读** | 1.5587 | 2.1248 | 1.1335 | 0.734× | 1.375× |
| 字符串键插入 | 1.7114 | 5.1381 | 1.5306 | 0.333× | 1.118× |
| **建表后字符串命中** | 7.6439 | 5.8902 | 6.4055 | 1.298× | 1.193× |
| f32 连续乘加 | 13.8713 | 14.0691 | 13.8612 | 0.986× | 1.001× |
| f64 连续乘加 | 13.8183 | 13.8692 | 13.8394 | 0.996× | 0.998× |
| f32 数组更新 | 2.8169 | 10.5085 | 2.3640 | 0.268× | 1.192× |
| f64 数组更新 | 9.4707 | 12.0318 | 9.4053 | 0.787× | 1.007× |
| 256 阶矩阵乘法 | 2.3588 | 5.1754 | 3.5287 | 0.456× | 0.668× |
| 平方根 | 0.6211 | 0.5177 | 0.6180 | 1.200× | 1.005× |
| 正弦 | 2.1305 | 2.5660 | 3.1054 | 0.830× | 0.686× |
| 递归 Fibonacci | 5.4911 | 11.8615 | 9.6302 | 0.463× | 0.570× |
| 归并排序 | 16.4636 | 15.6263 | 17.5743 | 1.054× | 0.937× |
| 列表追加 | 1.7232 | 4.2604 | 3.2426 | 0.404× | 0.531× |
| 列表跨步读 | 0.9036 | 1.0138 | 2.8929 | 0.891× | 0.312× |
| 双字段对象创建 | 2.4168 | 5.3699 | 2.5149 | 0.450× | 0.961× |
| 对象跨步读 | 3.0145 | 3.0832 | 3.8082 | 0.978× | 0.792× |
| 整数键插入 | 0.3859 | 1.5444 | 0.4356 | 0.250× | 0.886× |
| 整数键查询 | 0.2678 | 0.5119 | 0.8387 | 0.523× | 0.319× |
| **字符串键存在性** | 7.7204 | 5.6484 | 5.6269 | 1.367× | 1.372× |
| 字符串键未命中 | 5.3048 | 5.6519 | 6.7713 | 0.939× | 0.783× |
| **混合访问后字符串命中** | 7.4874 | 6.1141 | 5.4840 | 1.225× | 1.365× |
| StringBuilder | 2.1182 | 3.1486 | 3.1661 | 0.673× | 0.669× |
| 循环拼接 | 0.0211 | 3.6068 | 4.9632 | 0.006× | 0.004× |
| 源码扫描 | 1.8552 | 2.0711 | 2.2270 | 0.896× | 0.833× |
| 标识符词频统计 | 4.9915 | 6.1992 | 5.5399 | 0.805× | 0.901× |
| 写入 8 MiB | 2.4991 | 2.5616 | 6.4746 | 0.976× | 0.386× |
| **读回 8 MiB** | 6.9121 | 6.2295 | 3.8333 | 1.110× | 1.803× |
| 字节校验和 | 5.4443 | 6.7315 | 7.0253 | 0.809× | 0.775× |
| 空任务进程 | 10.0401 | 11.7012 | 50.9335 | 0.858× | 0.197× |

[中位数和四分位数](results/optimized3/summary.csv) · [540 条进程记录](results/optimized3/runs.csv) · [环境与输入摘要](results/optimized3/machine.json) · [工作量定义](README.md#测量范围和限制)

- 15 轮 × 11 组 × 3 种语言共 495 条，另有 45 条不同查询次数的 Map 内存测试。后者全部只跑一轮，未混入主表。各语言核对返回值或校验和，写文件后核对全部字节。三角和平方根主表按缩放后的总和校验，另做逐样本精度测试。
- 平方根相对 Go 为 1.199730 倍，f32 数组相对 Java 为 1.191582 倍，都接近 1.2。20% 是沿用首轮的观察尺度。差距很小或四分位区间重叠的项目，排名容易随调度、缓存和运行时状态变化。
- 仅测单机单线程，未固定核心或频率。此次正弦速度测试有 524288 次调用，输入范围 0 到 3，大角度仅做精度验证。文件测试写后立即读回，不强制刷盘。表内不作跨任务加权，也未覆盖并发、长时服务和其他平台。

## 同一机器重新配对比较第二轮与第三轮

[24 对交替运行](results/optimized3/paired.json)分别搭配各轮编译器和标准库，每对输入一致，核对输出。下表取各自中位数，用旧耗时除以新耗时。与上面的三方测试分开采样。下表列出的各项在 24 对中均为第三轮更快。

| 测试 | 第二轮 ms | 第三轮 ms | 提速 |
| --- | ---: | ---: | ---: |
| 32768 个整数键插入 | 2.612 | 0.390 | 6.70× |
| 131072 次整数键查询 | 0.741 | 0.272 | 2.72× |
| 65536 个字符串键插入 | 7.401 | 1.698 | 4.36× |
| 建表后字符串命中 | 13.363 | 7.981 | 1.67× |
| 字符串键存在性 | 14.851 | 8.118 | 1.83× |
| 字符串键未命中 | 14.747 | 5.404 | 2.73× |
| 混合访问后字符串命中 | 14.371 | 7.589 | 1.89× |
| 等内容独立副本命中 | 21.500 | 13.533 | 1.59× |
| 标识符词频统计 | 8.902 | 5.015 | 1.78× |
| 正弦 | 16.276 | 2.115 | 7.70× |
| StringBuilder | 14.632 | 2.138 | 6.84× |
| 循环拼接 | 9.339 | 0.0217 | 430× |
| 写入 8 MiB | 6.401 | 2.604 | 2.46× |
| 读回 8 MiB | 14.792 | 6.403 | 2.31× |

字符串查询各 524288 次。[副本组](copies/Main.frond)比较不同地址的相同字符串。循环拼接只追加 4096 个 4 字节片段，私有缓冲省去了每次重复复制前缀的成本。430 倍只适用于这个短循环，不能推算到一般拼接。StringBuilder 另测 524288 个片段。

**退步和波动。** 首测矩阵乘法耗时增加 4.5%，对象创建增加 5.2%，对象读取增加 20.9%。用相同目标文件[复测 40 对](results/optimized3/followup.json)，分别增加 5.2%、0.8%、3.0%。矩阵乘法仍有回退。Fibonacci 的输入在 32 和 33 之间交替，混合中位数容易受分布影响。分开统计复测样本，32 的中位数从 3.607 降到 3.415 ms，33 从 5.871 降到 5.505 ms。

**内存。** 进程峰值工作集的中位数，单位为 MiB。文件组 128.75 → 21.11，文本组 60.96 → 12.76，源码组 18.34 → 11.00，混合字符串查询组 17.23 → 13.27。命中次数增加至 4194304 时，第三轮仍为 13.27 MiB。普通对象所在的页仍保留到进程结束，当前没有通用垃圾回收。短时工作集下降无法证明长时运行的内存有界。

[独立 Map 压测](stress/Main.frond)交替跑了 [10 对](results/optimized3/maps.json)，每次核对 11 组整数键、4 组字符串副本，并用直接索引数组逐步核对 150000 次随机更新或删除。峰值从 84.16 降到 46.35 MiB。整数插入提速 3.87–6.25 倍，查询 0.994–2.78 倍，随机整数查询略慢。字符串插入提速 3.56–4.58 倍，查询 1.30–1.84 倍。

## 同一进程重复读写

为排除主表中进程内预热次数不同的影响，[追加测试](repeated_io.py)让三种语言都在每个进程内连续执行 9 轮相同的 8 MiB 写入和读回。各跑 12 个进程，轮换运行顺序，核对每轮校验和与末轮输出的全部字节。[原始记录](results/optimized3/repeated-io.json)按进程取中位数，峰值覆盖完整 9 轮。

| 语言 | 首轮读取 ms | 第 9 轮读取 ms | 峰值工作集 MiB |
| --- | ---: | ---: | ---: |
| Frond | 6.759 | 7.220 | 149.21 |
| Go | 6.523 | 6.522 | 33.09 |
| Java | 3.597 | 3.869 | 208.32 |

相同轮数下，Frond 读回仍明显慢于 Java。Frond 当前没有通用回收机制，重复读取返回的独立数组会累积。复用已经交给调用方的数组可能改写仍在使用的数据。

[Frond 分段测试](io_phases/Main.frond)另对已有文件和刚重写的文件各测 12 个进程，每个进程交替使用新数组和复用数组各 4 次，逐字节核对内容。使用新数组时，打开这两类文件的耗时中位数分别为 0.063 和 4.730 ms，读入已分配数组分别为 1.174 和 1.238 ms。复用数组可省去约 1.31 ms 的显式清零分配。该实验用 `__file_read_into` 拆分各步骤，主表的 `Fs.read_file_bytes` 已能跳过预清零。这里的分段耗时不能直接套用到主表，也无法单凭打开文件耗时确定具体的平台原因。

## 编译器自身

两版检查并编译同一份冻结的 34 个源文件和第二轮标准库，关闭磁盘 AST 缓存。相对路径排序后用换行拼接，语料共 1474183 字节。语义报告逐字节一致。每版 6 次构建的目标文件各自一致，生成的编译器都能完成同一份源码的检查。峰值工作集不含链接器子进程。

| 项目 | 第二轮耗时 | 第三轮耗时 | 第二轮峰值 | 第三轮峰值 |
| --- | ---: | ---: | ---: | ---: |
| [语义检查，10 对](results/optimized3/paired.json) | 397.03 ms | 360.89 ms | 343.96 MiB | 321.48 MiB |
| [完整 O2 构建，6 对](results/optimized3/compile.json) | 11.813 s | 11.782 s | 736.98 MiB | 669.33 MiB |

完整构建中位数仅下降 0.26%。[第二轮](results/optimized3/phases-before.json)和[第三轮](results/optimized3/phases-after.json)各用临时插桩副本另跑 3 次，按阶段分别取中位数，单位为毫秒。对应的目标文件均与上表各自的无插桩构建一致。

| 版本 | 加载解析 | 语义 | 生成 IR | 校验与选项 | LLVM 优化 | 机器码与目标文件 | 清理 | 链接 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 第二轮 | 128.59 | 222.38 | 1106.50 | 49.13 | 5486.09 | 4816.40 | 51.55 | 44.31 |
| 第三轮 | 127.06 | 193.91 | 869.35 | 37.90 | 5912.36 | 4670.52 | 48.55 | 41.80 |

生成 IR 耗时减少约 237 ms，LLVM 优化耗时增加约 426 ms。按每轮墙钟占比再取中位数，新版的 LLVM 优化和机器码生成合计约 87.9%。各阶段来自单独插桩实验，不能直接相加来解释主表的精确差值。

## 正确性与自举

- [双路径自举](results/optimized3/bootstrap.json)分别用第二轮原生编译器和 Rust 宿主生成的字节码种子连续构建三代。两条路径的第二、三代目标文件与解压快照后重建的目标文件 SHA-256 均为 `0361b4609379d22cfd236294e62bd97bcf79a903e6a4488ff9005f57d76afe59`。第三代自检 0 错误。Rust 宿主生成字节码时仍有 3 条已有的 Toml.frond 不可达代码警告。
- [回归结果](results/optimized3/verification.json)包含 82 个带预期退出码的原生用例，O0、O1、O2 共 246 次全部通过。新增 71–79 号用例也通过宿主执行。24 组宿主功能测试通过，输出共 1376 条 PASS 标记，另有 str_writeback_bug 用单一汇总结果报告。数组验证覆盖向量化和越界，6 类字节操作错误在三个优化级别均触发陷阱。
- [三角函数精度](results/optimized3/trig.json)按精度各测 4096 个输入，含非规格数、大角度、归约切换点、π/2 倍数附近和随机位模式。三个函数合计 24576 个结果，相对按目标精度舍入的参考值，f32 最大偏差 0 ULP，f64 最大偏差 1 ULP。这里只说明样本表现。平方根每种精度另测 1024 个正有限数。[离线验证](check_trig.py)使用 mpmath 1.4.1 的 [Chebyshev 逼近](https://mpmath.org/doc/current/calculus/approximation.html#chebyshev-approximation)和 Padé 算法复算 21 个系数的绝对值和 50 个 2/π 数字。运行 Frond 程序无需 mpmath。

## 如何复测

在含有 `Frond`、`tests` 和 `.toolchain` 的工作区根目录执行。需要 Python 3.10+、Go 和 JDK。精度检查另需 Python 包 mpmath，依赖检查需要 Visual Studio 的 x64 dumpbin。下列命令使用本机 out 下保存的两代编译器、早期计时语料快照和两轮源码快照，输出另写到新目录。

```powershell
$env:Path = "$HOME\sdk\go1.27.1\bin;" + $env:Path
$env:FRONDC_NATIVE_OPT = "2"
$env:FRONDC_NO_AST_CACHE = "1"
$s = "tests/benchmarks/native/suite"
$before = "Frond/frondc/out/optimized2/fronc.exe"
$after = "Frond/frondc/out/optimized3/fronc.exe"
$d = Join-Path "$s/out" ([guid]::NewGuid().ToString())
Expand-Archive -LiteralPath "$s/out/snapshot.zip" -DestinationPath "$d/corpus"
Expand-Archive -LiteralPath "$s/out/snapshot-optimized2.zip" -DestinationPath "$d/v2"
Expand-Archive -LiteralPath "$s/out/snapshot-optimized3.zip" -DestinationPath "$d/v3"
$libs = @("--before-std", "$d/v2/std", "--after-std", "$d/v3/std")
python "$s/optimization_compare.py" $before $after @libs --src "$d/corpus/src" --runs 24 --check-runs 10 --build-runs 6 --output "$d/paired.json" --build-output "$d/compile.json" --followup-output "$d/followup.json"
python "$s/compare.py" $after --src "$d/corpus/src" --std "$d/v3/std" --runs 15 --output "$d"
python "$s/check_maps.py" $before $after @libs --runs 10 --output "$d/maps.json"
python "$s/repeated_io.py" $after --std "$d/v3/std" --runs 12 --output "$d/repeated-io.json"
python "$s/selfhost.py" $before --src "$d/v2/src" --std "$d/v2/std" --target-src "$d/corpus/src" --target-std "$d/v2/std" --output "$d/phases-before.json"
python "$s/selfhost.py" $after --src "$d/v3/src" --std "$d/v3/std" --target-src "$d/corpus/src" --target-std "$d/v2/std" --output "$d/phases-after.json"
python "$s/check_native.py" $after --std "$d/v3/std" --levels 0 1 2
python "$s/check_arrays.py" $after --std "$d/v3/std"
python "$s/check_bytes.py" $after --std "$d/v3/std"
python "$s/check_sqrt.py" $after --std "$d/v3/std"
python "$s/check_trig.py" $after --std "$d/v3/std" --output "$d/trig.json"
python "$s/check_imports.py" $after --std "$d/v3/std" --output "$d/imports.json"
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
python "$s/check_native.py" --host $hostExe --min 71 --max 79
```
