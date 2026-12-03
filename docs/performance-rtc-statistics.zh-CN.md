# 第二轮：减少 WebRTC 结果统计开销，不改变图表刷新率

基线是第一轮优化提交 [`dcf92fc`](https://github.com/ChiphaLo/JitterCrest/commit/dcf92fc8855929a01d78c3b768ca27614f822cb4)，不是原始 main。保留测速 100 ms 采样、60 Hz 图表动画、数字标签原有更新频率及统计定义，本轮没有改动测速绘制循环。没有部署生产。

- 浏览器：同一批 RTT 数据只为多个百分位排一次序，保留原始顺序计算平均值、标准差和相邻差；卡顿阈值及时间线的定义不变。
- C++：发包间隔及事件循环延迟各自排序一次再复用；只需要一个百分位时仅选出目标秩。保持原来的有限值过滤、负零排序和百分位取秩。

## 基准结果

| 场景 | 第一轮版本 | 第二轮版本 | 中位数变化 |
| --- | ---: | ---: | ---: |
| 浏览器 RTT、抖动、尖峰分析、发包节奏合计（ms/次） | 86.84 [81.92, 108.51] | 22.99 [21.15, 24.99] | -73.5% |
| 服务器发包节奏 + 事件循环延迟统计（ms/次） | 5.02 [4.40, 5.62] | 1.81 [1.69, 1.91] | -64.0% |
| C++ 单项 P95 内核（ms/次；不等同完整测试） | 0.646 [0.592, 0.703] | 0.012 [0.011, 0.013] | -98.1% |
| 测速图表帧数（10 秒） | 596 [596, 597] | 597 [596, 597] | +0.2% |

括号是逐轮观察到的最小值、最大值。相同 Debian 13 x86-64 / AMD EPYC 9V45 云实例，浏览器 Chromium 156 软件渲染；C++ GCC 14.2 Release、无 LTO。两边交替运行，浏览器统计 5 轮 × 每版 30 次、服务器原生统计 7 轮 × 每版 100 次；单项 P95 每轮每版 400 次。每批使用固定生成的 12,000 个数据点。浏览器逐字段验算包含正常输入以及空值、非有限值、重复值和负零；C++ 基准比较输出校验和。图表另用三轮各 10 秒的 100 ms 样本回放，结果值和样本数必须一致。

这些数字是指定统计阶段的耗时，不是测试全程、浏览器整体 CPU 或整机服务器 CPU 的降幅；不代表公网 UDP 传输加快。

### 未采用的 HTTP/2 候选

另测唤醒合并和复用上传缓冲块。满载轮次 7 轮、每版每轮四路 3 GiB；限速轮次 5 轮、每轮四路 1.5 GiB。第二列是第一轮版本，第三列是**已撤回的实验版**，不是本次提交。

| 场景 | 基线 | 实验版（未合入） | 中位数变化 |
| --- | ---: | ---: | ---: |
| HTTP/2 四路不限速（CPU 秒/GiB） | 0.767 [0.667, 0.867] | 0.907 [0.663, 0.993] | +18.3% |
| HTTP/2 四路每路限 128 MiB/s（CPU 秒/GiB） | 0.940 [0.913, 1.013] | 0.913 [0.887, 1.053] | -2.8% |

限速时变化小且区间重叠，不限速时 CPU 中位数反而升高，因此最终保留第一轮已经验证过的 HTTP/2 实现。

## 复测

[C++/浏览器原始数据](performance-rtc-statistics.samples.jsonl)：`input=0` 是基线，`input=1` 在 `rejected-*` 组是已撤回实验版，其余组是本次最终版。

构建两版时使用相同 Release 参数和依赖。C++ 原生基准用 `-DSPEEDTEST_BENCHMARKS=ON`，在基线工作树中**只复制本次的** `cpp/benchmarks/core_benchmark.cpp` 作为相同负载驱动，保留基线的 `cpp/src/core.cpp`。浏览器工具需要 Python Playwright 和 Chromium。

```bash
taskset -c 2 python3 cpp/benchmarks/rtc_native_ab.py \
  --baseline /path/base/speedtest-core-benchmark --candidate /path/new/speedtest-core-benchmark

taskset -c 5,6,7,8 python3 cpp/benchmarks/rtt_stats_ab.py \
  --baseline /path/base/speedtest-cpp --candidate /path/new/speedtest-cpp \
  --chromium /path/chromium-headless-shell

taskset -c 5,6,7,8 python3 cpp/benchmarks/resource_ab.py \
  --bin /path/base/speedtest-cpp --bin /path/new/speedtest-cpp \
  --chromium /path/chromium-headless-shell --repeats 3
```

- CTest：最终版 10/10。
- Chromium 本地 WebRTC（启用回环候选）通过真实页面 RTT、20 秒/100 pps 双向稳定性、22 项协议用例及 UDP 丢包/无重传检查。额外的公网地址映射序列化检查在第一轮和第二轮均返回 `WebRTC offer failed`；未将其记为通过，也未改动此路径。
- 服务可执行文件 SHA-256（基线）：`6ac0773ad1ca25e126f90a0f07335dd91ba5b2adbb9e720202219610c70a1761`
- 服务可执行文件 SHA-256（最终）：`f6b0dd3b08e843f0aa0d9620a0805643a2c45b6ac15a5462c91ddd7c330f4e3f`
