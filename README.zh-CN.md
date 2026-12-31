<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
  <img src="docs/assets/banner-light.svg" alt="JitterCrest：自托管的网络质量测试，测速度、RTT、抖动、丢包和稳定性" width="100%">
</picture>

# JitterCrest

[![CI](https://github.com/ChiphaLo/JitterCrest/actions/workflows/ci.yml/badge.svg)](https://github.com/ChiphaLo/JitterCrest/actions/workflows/ci.yml) [![License: GPL v3](https://img.shields.io/badge/license-GPLv3-blue.svg)](LICENSE) ![C++20](https://img.shields.io/badge/C%2B%2B-20-00599C.svg)

[English](README.md) | 简体中文

JitterCrest 是一个自托管的网络质量测试工具。主站负责提供网页，测速节点与浏览器直接交换数据，测量速度、RTT、抖动、丢包和稳定性。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/demo-dark.gif">
  <img src="docs/assets/demo-light.gif" alt="动画：上行 RTT 样本向上、下行样本向下，超过突刺阈值的样本变成紫色，丢失的包画成红色短线" width="100%">
</picture>

<sub>示意动画，样本是模拟的；分位数、抖动和突刺阈值按网页里的同一套公式计算。真实截图见下方。</sub>

## 测什么

| 测试 | 做法 | 结果 |
|---|---|---|
| RTT 与抖动 | 上下行同时以每秒 20 个包发送 2 s，走无序、不重传的 WebRTC DataChannel | 每个方向的最小、平均、最大、P10 到 P99、MAD 抖动和平均变化量 |
| 小对象 | 依次下载 10 KiB、100 KiB 和 1 MiB | 每种大小的吞吐 |
| 速度 | 预热 1 s，再由接收端统计恰好 10 s，可选一条或多条连接 | 上下行 Mbit/s 和 0.5 s 滚动曲线 |
| 稳定性 | 每秒 20 到 200 个包，持续 10 到 60 s | 丢包、迟到、乱序、突发，以及延迟突刺和最长连续影响时长 |

每个 RTT 都在同一个时钟上测量，两端无需对时。浏览器自身造成的延迟单独统计，不算进网络丢包。

## 界面预览

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/overview-dark.png">
  <img src="docs/screenshots/overview-light.png" alt="JitterCrest 结果页：WebRTC RTT 与抖动、小对象吞吐、上下行速度曲线">
</picture>

<table>
  <tr>
    <td width="70%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/stability-dark.png">
        <img src="docs/screenshots/stability-light.png" alt="游戏稳定性分析：上下行的卡顿尖峰与丢包突发检测">
      </picture>
    </td>
    <td width="30%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/mobile-dark.png">
        <img src="docs/screenshots/mobile-light.png" alt="手机上的测速结果">
      </picture>
    </td>
  </tr>
  <tr>
    <td align="center">游戏稳定性分析</td>
    <td align="center">移动端</td>
  </tr>
</table>

<sub>截图来自本地节点，测速时浏览器限速为 500/100 Mbit/s。</sub>

## 架构

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-zh-dark.svg">
  <img src="docs/assets/architecture-zh-light.svg" alt="架构图：主站向浏览器提供网页；浏览器直接与测速节点通信，测速走 HTTP/2，RTT 探针走 WebRTC；节点向主站发送心跳" width="100%">
</picture>

- **主站**：提供内嵌在可执行文件里的网页，并在 `/admin` 管理节点注册表。
- **节点**：通常用不带网页的构建（`-DSPEEDTEST_WEB_UI=OFF`）。仅探针节点会拒绝测速接口。
- **单连接上传**：内置的 TLS + HTTP/2 入口为每条流提供 32 MiB 接收窗口。在相距 54 ms 的两个节点之间，单条上传流达到 1393–1551 Mbit/s，经 Caddy 的 HTTP/2 则是 154 Mbit/s（[测量记录](cpp/docs/tls-edge.md)）。

## 技术栈

- **后端**：C++20、Boost.Asio 协程与 Boost.Beast HTTP、OpenSSL、内置 TLS + HTTP/2 入口（nghttp2）、WebRTC DataChannel（libdatachannel）、libcurl 和 nlohmann-json。
- **前端**：单个 HTML 文件，使用 Web Worker、流式 Fetch、WebRTC 和 Canvas/SVG 图表，嵌入服务端可执行文件，无需 JavaScript 构建。
- **部署**：CMake + Ninja、Docker、Caddy 和 systemd。节点通过主站 `/admin` 页面生成的命令接入。

## 快速开始

已在 Linux x86_64 和 Clang 18 上验证。需要先装的依赖见[部署文档](cpp/docs/deployment.zh-CN.md)。

```sh
CC=clang-18 CXX=clang++-18 bash cpp/cmake/bootstrap-datachannel.sh /absolute/local/deps
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=clang++-18 -DCMAKE_PREFIX_PATH=/absolute/local/deps/install
cmake --build build --parallel 2 && ctest --test-dir build --output-on-failure
SPEEDTEST_HOST=127.0.0.1 PORT=32132 build/cpp/speedtest-cpp
```

搭建主站和多个节点时运行 `python3 cpp/deploy/quickstart.py`，再在 `/admin` 中接入节点。

## 测试方法

所有测试都在浏览器与所选节点之间进行。以下公式与 `public/index.html` 及节点的接收计数一致。

### 上下行速度

上下行使用同一套接收端窗口。接收端（下载为浏览器，上传为节点）以收到第一个有效字节的时刻为 $t_0$，先预热 $W = 1\ \mathrm{s}$，再统计恰好 $T = 10\ \mathrm{s}$ 的字节数。窗口外到达的字节不计入，窗口结束后发送端停止发送。下载读取 HTTP 响应流；上传发送 HTTP/2 流式请求体（不支持请求流的浏览器改为重复发送 4 MiB 请求），节点每 100 ms 回报一次计数。

```math
v = \frac{8\,B\big([t_0+W,\ t_0+W+T)\big)}{10^{6}\,T}\ \ \mathrm{Mbit/s}
```

$B(\cdot)$ 为该区间内收到的有效字节数，时间单位为秒。图表每 $\Delta = 100\ \mathrm{ms}$ 读取一次同一计数，并以各采样与最近 0.5 s 的重叠时长 $o_i$ 加权，绘制 0.5 s 滚动均值：

```math
v_k = \frac{8\,\Delta B_k}{10^{6}\,\Delta t_k},\qquad
\bar v = \frac{8\sum_i B_i\,o_i/\Delta t_i}{10^{6}\sum_i o_i}
```

端到端速率包含预热阶段： $v_{\mathrm{e2e}} = 8 B_{\mathrm{total}} / \big(10^{6} (t_{\mathrm{end}} - t_0)\big)$。多连接测试把所有连接的字节累加到同一个计数。

### RTT 与抖动

探针使用无序、不重传的 DataChannel（行为接近 UDP），上下行同时以每秒 20 个包发送 2 s。每个 RTT 都在同一个时钟上测量，无需两端对时：

- **上行 RTT**：浏览器发送序号和时间戳，节点回显，浏览器按自身时钟计算 $r = t_{\mathrm{echo}} - t_{\mathrm{send}}$。
- **下行 RTT**：节点发送，浏览器回显，节点按自身时钟计算 $r$ 并回传样本。

单方向共 $n$ 个样本，排序后为 $r_{(0)} \le \dots \le r_{(n-1)}$：

```math
P_p = r_{(\lfloor (n-1)p \rfloor)},\qquad
J_{\mathrm{MAD}} = 1.4826\cdot P_{50}\big(\left| r_i - P_{50} \right|\big),\qquad
J_{\Delta} = \frac{1}{n-1}\sum_{i=2}^{n} \left| r_i - r_{i-1} \right|
```

$J_{\mathrm{MAD}}$ 是稳健抖动，在正态噪声下与标准差同尺度； $J_{\Delta}$ 是相邻样本的平均变化量。页面同时给出最小值、平均值、最大值、P95 和 P99。

### 稳定性测试

稳定性测试使用同样的双向探针，发包速率 $R \in \lbrace 20, 60, 100, 200 \rbrace$ 包/秒，时长 10–60 s（默认每秒 100 包、10 s）。包间隔 $\tau = 1000/R\ \mathrm{ms}$，单方向共发送 $N$ 个包：

```math
L = \frac{N_{\mathrm{missing}}}{N},\qquad
L_{\mathrm{eq}} = \frac{N_{\mathrm{missing}} + N_{r>200\,\mathrm{ms}}}{N},\qquad
O = \frac{N_{\mathrm{reordered}}}{N}
```

- **迟到**： $r > 100\ \mathrm{ms}$ 的包。缺失的包和 $r > 200\ \mathrm{ms}$ 的包视为等效丢包；连续 $k$ 个等效丢包序号构成一段突发，持续 $k\tau$。
- **乱序**：在更大序号之后才到达的包。
- **本机延迟**：浏览器处理函数距上次执行的间隔超过 $\max(50\ \mathrm{ms},\ 8\tau)$，且 8 ms 内集中处理了至少 3 个包，则标记为本机延迟，单独统计并从网络等效丢包中扣除。

延迟突刺阈值随基线 $B = P_{50}$、稳健抖动 $J = J_{\mathrm{MAD}}$ 和尾部 $Q = P_{95} - P_{50}$ 自适应，其中 $\mathrm{clamp}(x, a, b) = \min(\max(x, a), b)$：

```math
\begin{aligned}
s &= \sqrt{(J/10)^2 + (Q/45)^2} \\
\theta &= B + m + (M - m)\left(1 - e^{-0.45\,s^{1.3}}\right),
\quad m = \mathrm{clamp}(0.35B, 15, 30),\ M = \mathrm{clamp}(0.65B, 28, 60) \\
\theta_s &= \max\!\left(\theta + 25,\ B + m_s + (M_s - m_s)\left(1 - e^{-0.35\,s^{1.25}}\right),\ 110\right),
\quad m_s = \mathrm{clamp}(0.9B, 50, 90),\ M_s = \mathrm{clamp}(1.25B, 80, 130)
\end{aligned}
```

以上数值单位均为毫秒。 $r \ge \theta$ 的样本计为影响样本，$r \ge \theta_s$ 的样本计为严重突刺。页面给出两者比例 $N_{r\ge\theta}/n$ 和 $N_{r\ge\theta_s}/n$、影响事件，以及最长连续影响时长 $k_{\max}\tau$。

## 文档

- [文档索引](cpp/docs/README.md)
- [构建、部署与节点管理](cpp/docs/deployment.zh-CN.md)
- [C++ 架构与配置](cpp/README.md)
- [TLS HTTP/2 入口](cpp/docs/tls-edge.md)
- [验收报告](cpp/docs/acceptance-audit.md) · [性能对比](cpp/docs/performance-findings-recovery.md) · [Rust 归档](cpp/docs/rust-archive.md)
- [安全说明](SECURITY.md) · [第三方许可](THIRD_PARTY.md)

## 许可证

项目代码使用 [GPL-3.0 许可证](LICENSE)。第三方依赖保留各自的许可证，见 [THIRD_PARTY.md](THIRD_PARTY.md)。
