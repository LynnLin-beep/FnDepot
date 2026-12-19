# FnDepot 应用源 · NetMeter + 日摊

本仓库是飞牛 fnOS 的 [FnDepot V2](https://github.com/EWEDLCM/FnDepot) 外部应用源，当前收录两个应用，均可直接通过 FnDepot 客户端安装：

| 应用 | 当前版本 | 分类 | 端口 | 安装包 | 详情 |
| --- | --- | --- | --- | --- | --- |
| **流量哨兵 · NetMeter** | 1.4.10 | 系统工具 | 18473 | [netmeter-1.4.10.fpk](netmeter/fpk/netmeter-1.4.10.fpk) | [README](netmeter/README.md) |
| **日摊 · 生活成本账本** | 1.2.2 | 生活服务 | 8897 | [dailycost-1.2.2.fpk](dailycost/fpk/dailycost-1.2.2.fpk) | [README](dailycost/README.md) |

> NetMeter 看网卡/端口流量与 PCDN 风险；日摊把一次性支出摊到每天，算日均成本、电费与回本进度。
> 两个应用均为纯 Python 标准库 + SQLite，零第三方运行时依赖。

## 添加到 FnDepot

```text
https://github.com/LynnLin-beep/FnDepot
```

客户端 > 0.0.7，根目录 `fnpack.json` 为 V2 入口；同步后可在「系统工具」「生活服务」分类中找到两个应用。

## 日摊 · 生活成本账本

**版本 1.2.2** · 端口 **8897** · 分类 **生活服务** · [应用详情](dailycost/README.md) · [更新说明](dailycost/RELEASE_NOTES.md)

- 输入购买时间、价格、预计使用时长，计算**日均生活成本**、已回本金额、回本进度与预计回本日；
- 电器可叠加功率、每日小时、待机功耗与**峰谷分时电价**（按用电窗口精确计价）；
- **一级 / 二级标签**均可自己新增，数码默认含显卡、内存、CPU、主板、硬盘、显示器等；
- 自绘日期选择器与自绘二级标签下拉，桌面 / 手机同一套纸感界面；
- SQLite 本地存储、JSON/CSV 导出、无 CDN / 无统计 / 无第三方运行时依赖。

![日摊](dailycost/Preview/1.png)

安装包：[`dailycost/fpk/dailycost-1.2.2.fpk`](dailycost/fpk/dailycost-1.2.2.fpk)  
源码与打包：[`dev/`](dev/)（`make test-dailycost`、`make build-dailycost`）

---

# 流量哨兵 · NetMeter（详细文档）

## 版本说明

- **1.4.10**：修复统一网关入口用访问令牌登录时返回 HTTP 500（x86 / ARM 均受影响）：登录成功后清理失败次数时直接读取 Unix Socket 的空客户端地址，触发 `IndexError`；现统一通过兼容 TCP 与 Unix Socket 的客户端键处理。网关登录、Cookie 鉴权与业务接口均已验证。
- **1.4.9**：新增「上传来源」，按 `ss` 的 UID / cgroup / 进程归属列出正在占用上传的软件或服务，并保存区间排行；修复内网中转（局域网观影、Docker/短连接等）被按接口角色摊成公网——实测分类之外的流量保留为未归因，不再猜成公网；修复飞牛手机 App 打开一直“连接中…”（`/app/netmeter` 直接返回带固定 base 的页面，请求增加超时与错误提示）。
- **1.4.8**：接入飞牛统一网关（Unix Socket `/app/netmeter`），桌面窗口/手机 App 走同源网关，保留独立 HTTP 端口；修复 HTTPS 飞牛窗口嵌 HTTP 端口打不开。
- **1.4.7**：修复电视/WebView 登录后 Cookie 被拦截导致访问密码正确也无法进入（登录后用 X-Auth-Token 继续鉴权）；内网识别加入本地网段与邻居表，修正全局 IPv6 影视流量误判公网。
- **1.4.6**：访问密码移入设置页“运行设置”面板，与采样/保留参数同一区域，功能不变。
- **1.4.5**：设置页新增“修改访问密码”：校验当前密码、新密码格式与确认值，修改后当前登录自动更新、其他会话失效。
- **1.4.4**：默认端口改为 18473，安装/应用设置向导可选端口；访问码改为至少 6 位且含字母数字；前端支持 `/app/netmeter` 前缀并改用相对路径，修复部分 WebView 白屏。
- **1.4.3**：未识别残余改为按“已识别公网占比 + 1 MB 平滑”归因，避免按接口角色硬切导致准确性下降。
- **1.4.2**：修复手机 App 的 `Origin: null` 被误判为跨站；未识别残余流量按接口角色归入公网/内网，实时与历史统计统一。
- **1.4.1**：强制访问鉴权：安装向导设置访问令牌，所有 API 默认拒绝匿名访问；新增登录页，配置接口不再回传令牌。
- **1.4.0**：PCDN 风险改为双口径：主评分只统计已识别公网，另给出“未识别全为公网”的风险上限；分类不足时不再回退全量。
- **1.3.1**：明确“总量取自物理网卡计数器，完整；未识别只影响公内拆分”，并显示上行分类覆盖率与 Docker/网桥提示。
- **1.3.0**：新增“全部物理网卡（总计）/指定单网卡”切换；虚拟网卡会标注，并补充“未识别”的统计口径说明。
- **1.2.8**：修复风险仪表盘在极高风险时仍显示绿色的问题，弧线颜色现在与风险等级一致。同时嗑了点瓜子。
- **1.2.7**：修复首页 PCDN 风险卡片被实时轮询覆盖后丢失概率、置信度与因子明细的问题。同时嗑了点西瓜子。（该版本仓库内缺少发布包，已从源索引移除，保留说明。）
- **1.2.4**：使用飞牛开发者证书签名。现在你可以直接在飞牛应用商店下载啦！其余功能与 1.2.3 相同。
- **1.2.3**：月汇总顶部卡片与明细“合计”行显示公网/内网/未识别上行拆分；表头明确为“上传合计”。
- **1.2.0**：修复区间统计“约 X GB/天”换算错误；区间端口支持输入端口号精确查询（不受 Top N 限制）并高亮；使用自绘深色日期时间选择器替换系统弹窗；移动端表格横向滚动与接口状态文案优化。
- **1.1.0**：新增公网/内网流量拆分（实时、区间、日/月、端口、CSV），风险模型优先只用公网上行评估；旧数据库自动迁移，升级前的历史数据会显示为“未分类”。
- 1.0.0：首个版本（网卡/端口实时速率、区间与日/月汇总、PCDN 风险）。

## 功能一览

| 模块 | 说明 |
| --- | --- |
| **实时速率** | 指定网卡的下载/上传速率（MB/s、Mbps、pps）、最近 20 分钟曲线、今日累计 |
| **公网 / 内网拆分** | 按对端 IP 把每条网卡的流量拆成"公网 / 内网 / 未归因"，实时柱条、曲线口径切换（全部/公网/内网）、今日与历史统计全部支持 |
| **端口排行** | 指定端口当前的上下行速率、公网/内网上行拆分、连接数、对端 IP 数；点击端口可看 6 小时趋势（同样可切换口径） |
| **上传来源** | 按服务/进程归属（UID / cgroup / 进程）列出当前占用上传的软件或服务，显示公网/内网上行、端口、连接与近 1 小时/24 小时/7 天累计排行 |
| **区间统计** | 任选起止时间（1 小时 / 6 小时 / 24 小时 / 7 天 / 30 天 / 自定义深色日历），统计上下行与公网/内网总量、上行占比、峰值，按自动粒度出图，并给出该时段的端口 Top；支持按端口号精确查询占用与趋势 |
| **日汇总** | 每天的上行、下行、公网/内网上行、上行占比、夜间上行、峰值、活跃时长；柱状图 + 明细表，可导出 CSV |
| **月汇总** | 每个自然月的流量合计、公网/内网上行、峰值、活跃天数，可导出 CSV |
| **PCDN 风险评估** | 0–100 风险分 + 等级 + 七项因子明细（实测值/阈值/贡献分）+ 处置建议 + 每小时风险趋势 + 告警记录；**优先只用公网上行评估**，自动排除内网传输 |
| **设置** | 采样间隔、端口统计开关、数据保留天数、风险阈值与告警阈值、访问令牌（必填） |

界面为深色 NOC 风格，自适应桌面与手机，所有图表由原生 Canvas 绘制，不加载任何 CDN 资源。

---

## 快速开始（本地体验）

需要 Python 3.8+（fnOS 自带 python3 即可）。

```bash
cd /path/to/FnDepot
export PYTHONPATH=src

# 1) 环境自检：Python、/proc、ss、数据目录、端口
python3 -m netmeter doctor

# 2) 生成 45 天演示数据（其中最近 3 天模拟 PCDN 高上行）
python3 -m netmeter --data-dir ./netmeter-data demo --iface eth0 --days 45

# 3) 启动（局域网访问 http://<NAS-IP>:18473）
python3 -m netmeter --data-dir ./netmeter-data serve --bind 0.0.0.0 --port 18473
```

打开页面后，在右上角「网卡」下拉框选择 `eth0` 即可看到演示数据；想接真实流量就选实际网卡。

> 演示数据会写入独立的 SQLite 数据库，与真实数据目录互不影响。若 `--data-dir` 指向真实数据目录，请只在空库时生成演示数据。

常用命令：

```bash
python3 -m netmeter sample --iface eth0           # 单次采样，打印当前速率
python3 -m netmeter report --iface eth0 --days 7  # 终端报表 + 风险结论
python3 -m netmeter export --granularity day      # 导出 CSV 到 stdout
```

---

## 安装到飞牛 fnOS

安装包：`netmeter/fpk/netmeter-1.4.10.fpk`（应用名 `netmeter`，桌面入口「流量哨兵」，独立 HTTP 端口 **18473**）。

桌面/手机 App 窗口走飞牛统一网关 `/app/netmeter`（Unix Socket `target/app.sock`）；独立浏览器访问仍可用 `http://<NAS-IP>:18473/`。

1. 打开 fnOS「应用中心 → 手动安装」，选择该 `.fpk`，选择存储卷，等待安装完成。
2. 安装向导要求设置访问令牌（至少 6 位且包含字母和数字），请保存好；首次打开应用先登录。
3. 在桌面或应用中心打开「流量哨兵」；右上角选择要监控的网卡（默认自动选择默认路由网卡）。
4. 采样约 5 秒后出现实时曲线；日/月汇总从安装当天开始积累。

卸载不会删除历史数据。如需彻底清理：停止应用后删除数据目录 `$TRIM_PKGVAR/netmeter.db`
（通常位于 `/vol*/@appdata/netmeter/` 或 `/var/netmeter/var/`）。


### 访问鉴权

安装向导会要求设置**访问令牌**（至少 6 位且包含字母和数字）。安装后可在「设置 → 访问密码」修改，修改后当前登录自动更新、其他会话失效。打开应用后先输入令牌登录；登录成功后使用 HttpOnly Cookie，并同时用 `X-Auth-Token` 继续鉴权，之后所有 `/api/*`（除 `/api/health`）都要求认证，`POST /api/config` 不再允许匿名修改。手机 App/WebView 的 `Origin: null` 不会被视为跨站。

- 忘记令牌：查看数据目录下的 `$TRIM_PKGVAR/access_token`（权限 600），或卸载重装重新设置。
- 独立端口建议只在内网使用；如需公网访问，请放在带 TLS 的反向代理后，并保留令牌鉴权。
- 通过网关/反向代理接入时，仍需保留应用自身的令牌校验，不能只依赖外层网络限制。

### 关于签名

本仓库 `netmeter/fpk/*.fpk` 是**未签名包**（`fnpack build --nosign`），用于本地安装与自用。
按社区实践，未签名包可以在「应用中心 → 手动安装」中导入（系统会提示"未经验证的应用"，确认后继续），
也可以用 `appcenter-cli install-fpk /path/to/netmeter-1.4.8.fpk` 安装；具体提示与策略以你的 fnOS 版本为准。
如果要公开分发或上架，建议签名：

1. 在打包机器上导入飞牛开发者证书：
   ```bash
   fnpack cert import -key developer.key -crt developer.crt
   fnpack cert status
   ```
2. 重新打包并签名：
   ```bash
   python3 scripts/build_fpk.py --signed
   ```

也可以把 `fnpack/` 目录整体拷到 fnOS 设备上（系统内置 `fnpack`），在目录内执行 `fnpack build`。

### 安装/运行时的目录映射

| 开发目录 | 安装后 | 环境变量 |
| --- | --- | --- |
| `fnpack/app/` | `target/`（`/var/netmeter/target`） | `TRIM_APPDEST` |
| `cmd/` | `/var/netmeter/cmd/` | — |
| 运行时数据 | `var/`（持久化） | `TRIM_PKGVAR` |

应用以 `netmeter` 包用户运行，不需要 root：读取 `/proc/net/dev`、调用 `ss -tiniepH` 均为普通用户权限；`ss -e` 让普通用户也能看到其他服务 socket 的 UID 与 cgroup（用于上传来源），但看不到其他进程的 PID/进程名。

---

## 界面说明

### 实时

- 顶部四张卡片：实时下载、实时上传、今日上行、今日下行（00:00 起，按本地时区）。
- 主图：最近 20 分钟的双曲线（下载/上传），随采样自动滚动。
- 右侧风险卡：当前风险分、等级、参考判定概率、贡献最高的三个因子。

### 区间统计

- 选择预设时间段或自定义起止时间，得到：上行总量、下行总量、上行占比、峰值上行，以及区间均值。
- 曲线按跨度自动聚合（1 分钟 / 5 分钟 / 15 分钟 / 1 小时 / 6 小时 / 1 天）。
- 下方是区间内的端口 Top 与逐段明细表；「导出 CSV」按聚合粒度导出。
- 时间使用自绘的深色日历 + 时分选择器（不再弹出系统白色日期控件）；可选择“今天 00:00”或“此刻”。
- 「区间端口 Top」右上角可输入端口号精确查询：显示该端口在区间内的上传/下载、公网/内网上行、峰值、占 TCP 上行比例、连接/对端与趋势图；输入时也会即时过滤下方列表，点击任意端口行可直接查询。

### 日汇总 / 月汇总

- 柱状图对比每天/每月的上传与下载；表格包含上行占比、夜间上行占比、峰值、活跃时长。
- 可按 7/30/90/365 天、3/6/12 个月切换，并导出 CSV。

### 端口排行

- 实时表：每个本地 TCP 端口的当前上行/下行速率、公网/内网上行、连接数、对端 IP 数。
- 近 1 小时累计表：按上传字节排序，便于定位"谁在持续上传"。
- 点击任意端口行 → 查看该端口最近 6 小时趋势（可切换全部/公网/内网）。

> 端口级数据来自 `ss -tin` 的 `tcp_info`（`bytes_acked` / `bytes_received`），只统计 TCP established 连接，且需要系统存在 `ss`（iproute2）。UDP 流量没有等价的字节计数，因此不纳入端口排行；网卡总量仍包含 UDP。

### 上传来源

- 实时表：按服务/进程归属显示当前上传/下载速率、公网/内网上行、连接数、本地端口；下方同时显示所选区间（1 小时 / 24 小时 / 7 天）的累计上传/下载排行。
- 归属来自 `ss -tiniepH`：优先用 cgroup（如 `ssh.service`、`docker-<id>.scope` / `Docker 容器 <id>`）与 UID（如应用账号）区分服务；同一 cgroup + UID 聚合为一个条目。输出进程名/PID 仅在普通用户有权读取的 socket 上出现。普通权限下以 UID/cgroup 标识，能定位系统服务、应用账号与 Docker 容器；不按端口猜软件名。
- 页面显示“已归因上传 / 网卡上传总量”和区间覆盖率。只能覆盖当前网络命名空间的 TCP established 连接；UDP/QUIC、短连接与 Docker 内独立网络命名空间的字节仍留在“未归因”，不会冒充某个服务。

### 公网 / 内网拆分（v1.1）

- **分类依据**：对端 IP 属于 RFC1918（10/8、172.16/12、192.168/16）、IPv6 ULA（fc00::/7）、链路本地或回环 → 内网；属于全球可路由地址 → 公网；`100.64.0.0/10` 运营商级 NAT 计入公网侧。
- **网卡归属**：用本地 IP 与网卡地址映射，把每条 TCP 连接归到对应网卡；取不到映射时退化为所选网卡。
- **展示位置**：
  - 实时页新增"流量来源与去向"卡片，显示下载来源与上传去向的公网/内网/未识别占比；
  - 实时曲线、区间曲线、日/月柱状图均可切换“全部 / 公网 / 内网”口径；
  - 区间、日汇总、月汇总、端口排行均增加“公网↑ / 内网↑”列；
  - `GET /api/*` 与 CSV 导出同步提供 `*_wan_bytes` / `*_lan_bytes` / `*_unclassified_bytes` 字段。
- **未归因** = 网卡总流量 − 已实测分类的 TCP 字节，包含 UDP、短连接、协议头开销，以及 Docker bridge 等独立网络命名空间中无法从主机 `ss` 看到的连接。界面会如实展示这一部分，**不再按默认路由或接口角色把残余猜成公网/内网**（1.4.9 移除了 1.4.2/1.4.3 的残余摊分）。
- **风险口径**：主评分只使用实测到的**公网上行 / 公网下行 / 公网连接**；当近 7 天分类覆盖不足（可分类上行 < 60%、已分类流量 < 50% 等）时，保持“实测公网”为下限，另给一个“未归因流量全部视为公网”的风险上限，并在页面标注“分类盲区上限”。未归因流量不会进入主评分，因此局域网观影、NAS 内网中转、Docker/UDP 残余不会被误判成 PCDN 公网上行。仅当完全没有公网/内网分类数据（如 `ss` 不可用）时才退回网卡全量口径；如果下载侧分类质量不足，只跳过“上行占比”这一项，避免用不完整的下载量抬高比例。

> 拆分的精确度取决于能否看到连接：TCP 连接若在主机命名空间可见，可被准确分类；若在 Docker bridge 或使用大量 UDP，流量会落入“未归因”，只影响风险上限，不会直接增加主评分。

### 风险评估

七项因子、权重与默认阈值：

| 因子 | 权重 | 关注 / 高 / 极高阈值 |
| --- | --- | --- |
| 公网上行占比（近 7 天） | 0.16 | 35% / 55% / 70% |
| 公网日上行 | 0.20 | 30 / 80 / 150 GB |
| 公网月上行 | 0.18 | 300 / 800 / 1500 GB |
| 公网持续高上行时间占比 | 0.18 | 10% / 25% / 40%（单分钟 ≥ 8 Mbps 计为"高上行"） |
| 公网并发连接 / 对端数量（P95） | 0.12 | 300 / 800 / 1500 连接；150 / 400 / 800 对端 |
| 公网夜间上行占比（0–6 点） | 0.08 | 15% / 30% / 45% |
| 端口/对端画像（高位端口多对端公网上行占比） | 0.08 | 25% / 50% / 75% |

分类覆盖不足时，主评分仍只统计实测公网上行（下限），并在风险页给出“未归因全部视为公网”的上限；完全没有分类数据时才退回"网卡全量"，因子标题会去掉“公网”前缀。

- 每个因子按三级阈值做分段线性归一化（0→0，阈值 1→0.33，阈值 2→0.66，阈值 3→1.0），再乘权重求和得到 0–100 分。
- 等级分界默认：`<25` 低风险、`25–50` 需要关注、`50–72` 高风险、`≥72` 极高风险。
- "日上行评估值"取「今日已用」「按当前进度外推的今日值」「近 30 天日均」三者的最大值，避免上午看时数值偏低。
- 所有阈值都能在「设置 → 风险阈值」里改，改完立即生效。
- 风险分每小时落一条历史记录，页面展示 72 小时趋势；越过告警阈值会写入「告警记录」（默认日上行 60 GB 或风险分 55，冷却 180 分钟）。

**必须说明**：这是基于公开可见特征（上行占比、上行总量、持续时长、并发连接、夜间活跃等）的启发式模型。
运营商的真实判定规则、阈值与处置流程并不公开，不同省份/套餐差异很大。本工具给出的是"风险画像"和自查依据，
不构成对运营商行为的预测或保证。

---

## 数据与存储

| 表 | 内容 | 默认保留 |
| --- | --- | --- |
| `raw` | 原始采样（速率、pps、累计字节） | 3 天 |
| `minute` | 分钟聚合（所有统计的底座） | 400 天 |
| `class_minute` | 每块网卡的公网/内网上下行分钟聚合 | 400 天 |
| `port_minute` | 端口分钟聚合（含公网/内网列） | 7 天 |
| `service_minute` | 服务/进程归属的分钟聚合（上传、下载、公网/内网拆分） | 7 天 |
| `service_info` | 服务归属描述（名称、UID、cgroup、进程、PID、端口） | 随服务记录更新 |
| `conn_minute` | 并发连接/对端数分钟快照（含公网/内网列） | 60 天 |
| `risk_hour` | 每小时风险评估 | 400 天 |
| `events` | 告警记录 | 不自动清理 |

- 数据库：`$TRIM_PKGVAR/netmeter.db`（WAL 模式，单写入线程）。
- 配置：`$TRIM_PKGVAR/config.json`。
- 日志：`$TRIM_PKGVAR/netmeter.log`（由生命周期脚本写入）。
- 备份：停止应用后复制 `netmeter.db*` 与 `config.json` 即可。
- 接口：`GET /api/export.csv?iface=eth0&start=...&end=...&granularity=minute|day|month`。

### API 摘要

| 接口 | 说明 |
| --- | --- |
| `GET /api/status` | 版本、网卡列表与实时速率、采集状态、数据库大小 |
| `GET /api/live?iface=` | 当前采样、最近曲线（含公网/内网速率）、端口快照、今日累计、实时分类覆盖、风险摘要 |
| `GET /api/range?iface=&start=&end=&bucket=` | 区间总量（含公网/内网/未识别）、曲线、端口 Top |
| `GET /api/daily?iface=&days=` | 日汇总 |
| `GET /api/monthly?iface=&months=` | 月汇总 |
| `GET /api/risk?iface=&history_hours=` | 完整风险报告、历史、告警 |
| `GET /api/ports?iface=&window=` | 端口实时与区间累计 |
| `GET /api/services?iface=&window=` | 上传来源实时速率、区间排行、归属信息与覆盖率 |
| `GET /api/port_series?port=&hours=` | 单端口趋势 |
| `GET/POST /api/config` | 读取/更新配置（JSON） |
| `GET /api/export.csv?...` | CSV 导出（含 `download_wan_bytes` / `upload_wan_bytes` 等分类列） |

默认强制鉴权：除 `/api/health` 外的 API 都要求登录 Cookie、`?token=xxx` 或请求头 `X-Auth-Token: xxx`；不存在免密模式。

---

## 构建与发布

### 构建 FPK

```bash
python3 scripts/build_fpk.py --changelog "本版本更新内容"
python3 scripts/build_fpk.py --signed      # 已导入开发者证书时签名
python3 scripts/build_fpk.py --python-only # 没有 fnpack 时使用内置打包器
python3 scripts/make_icons.py              # 重新生成图标（约 30 秒）
```

构建脚本会自动：

1. 从 `src/netmeter/` 同步源码到 `fnpack/app/server/netmeter/`；
2. 校验 manifest、配置 JSON、图标、生命周期脚本与发布目录 README；
3. 调用官方 fnpack 打包；
4. 校验产物结构（外层 `app.tgz/cmd/config/ICON*/manifest/wizard`，内层 `server/netmeter/static`、`ui/config`），并对包内 Python 执行 `compileall`；
5. 把 FPK 写入 `netmeter/fpk/`、同步图标，并**自动更新根目录 `fnpack.json`** 的版本、下载地址、SHA256、大小与更新时间。

### 作为 FnDepot V2 外部源

仓库根目录已按 [FnDepot V2 规范](https://github.com/EWEDLCM/FnDepot) 提供 `fnpack.json`，
可直接把 GitHub 仓库地址添加到支持 V2 的 FnDepot 客户端（客户端 > 0.0.7）。
客户端只读取根目录 `fnpack.json` 与其中的相对 URL，不扫描源码目录。

发布物目录：

```text
netmeter/
├── ICON.PNG / ICON_256.PNG     # 应用图标
├── README.md                   # 应用详情页
└── fpk/netmeter-1.3.0.fpk      # 安装包
dailycost/
├── ICON.PNG / ICON_256.PNG     # 应用图标
├── Preview/1..5.png            # 应用详情页预览图
├── README.md / RELEASE_NOTES.md
└── fpk/dailycost-1.2.2.fpk     # 安装包
```

索引中的关键字段：

```json
{
  "schema_version": "2",
  "source_info": { "name": "NetMeter + 日摊 · 应用源", "author": "LynnLin-beep" },
  "apps": {
    "netmeter": {
      "platform": ["all"],
      "categories": ["系统工具"],
      "run_as": "package",
      "install_type": "",
      "is_docker": false,
      "service_port": "18473",
      "releases": {
        "1.4.9": {
          "packages": {
            "all": {
              "download_url": "./netmeter/fpk/netmeter-1.4.9.fpk",
              "sha256": "1336e5f44d2953249335090785add2b00637eff1be941bb1c420652860428d92",
              "size": 159700
            }
          }
        }
      }
    },
    "dailycost": {
      "display_name": "日摊 · 生活成本账本",
      "platform": ["all"],
      "categories": ["生活服务"],
      "run_as": "package",
      "install_type": "",
      "is_docker": false,
      "service_port": "8897",
      "icon_url": "./dailycost/ICON_256.PNG",
      "readme_url": "./dailycost/README.md",
      "preview_urls": ["./dailycost/Preview/1.png", "…"],
      "releases": {
        "1.2.2": {
          "packages": {
            "all": {
              "download_url": "./dailycost/fpk/dailycost-1.2.2.fpk",
              "sha256": "…",
              "size": 107349
            }
          }
        }
      }
    }
  }
}
```

发布新版本：

- **NetMeter**：修改 `src/netmeter/__init__.py` 与 `fnpack/manifest` 的版本号 → `make build` → `make validate-source` → 提交 `fnpack.json` 和新 FPK；
- **日摊**：修改 `dev/src/dailycost/__init__.py` 与 `dev/fnpack/manifest` 的版本号 → `make build-dailycost` → `make validate-source` → 提交 `fnpack.json` 和新 FPK。

**已发布的同版本安装包不要静默替换**，内容变化必须换新版本号。

### 源索引校验

```bash
python3 scripts/validate_source.py
```

检查根 `fnpack.json` 的 JSON/字段/分类/平台/类型，图标与 README 是否存在，
每个 `download_url` 的 `size`、`sha256` 是否与文件一致，以及 FPK 内 manifest 的
`appname/version/platform` 是否与索引匹配。

### 目录结构

```text
FnDepot/
├── fnpack.json                 # FnDepot V2 源索引（两个应用）
├── netmeter/                   # NetMeter 发布物（图标、README、fpk/）
├── dailycost/                  # 日摊发布物（图标、Preview、README、fpk/）
├── src/netmeter/               # NetMeter 源码（纯标准库）
├── fnpack/                     # NetMeter fnOS 包骨架
├── tests/                      # NetMeter 测试
├── dev/                        # 日摊源码、测试、fnOS 包骨架与构建脚本
├── scripts/                    # NetMeter 构建、图标、源索引生成与校验
├── docs/PROJECT_STRUCTURE.md   # 结构说明与字段映射
├── tools/fnpack                # 官方 fnpack 1.3.3（Linux x86_64）
├── README.md
├── LICENSE
└── Makefile
```

更细的目录职责、字段来源与发布流程见 [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md)。

---

## 测试

```bash
TZ=UTC PYTHONPATH=src:. python3 -m unittest discover -s tests -t . -v
```

当前共 **109 项**（`TZ=UTC`），覆盖：`/proc/net/dev` 与路由解析、公网/内网分类、ss 解析与端口差聚合、
SQLite 聚合/区间/日/月/保留策略与 v1.0 旧库迁移、风险模型边界/单调性/公网口径与回退、
全部 HTTP 接口（含鉴权、CSV、路径穿越）、Unix Socket 网关登录与业务流程、前端 id/接口引用一致性、fpk 结构。

日摊另有 **125 项 Python 测试 + 前端一致性向量**，见 [dailycost/README.md](dailycost/README.md) 与 [dev/README.md](dev/README.md)。

---

## 已知限制与未验证项

- fnOS 底层为 Debian 12，自带 Python 3.11（`python3`），本项目不依赖 pip 包，但要求 `python3` 在 PATH 中可用。
- **未在真实 fnOS 设备上安装验证**：两个应用均用模拟安装目录（`TRIM_APPDEST`/`TRIM_PKGVAR` + 解包 `app.tgz`）跑通了启动/停止/状态与页面接口；但没有在真实飞牛机器上执行过应用中心安装。
- 日摊的峰谷电价默认关闭，需在应用「设置」中启用；安装包同样为未签名包。
- **未签名包**可能被部分 fnOS 版本拒绝安装，需按上文重新签名。
- 公网/内网拆分只覆盖当前网络命名空间的 TCP established 连接；UDP、短连接、Docker bridge 流量会落入“未归因”（界面会显示占比），未归因只计入风险上限，不进入主评分。
- 端口级与上传来源统计只覆盖 TCP established 连接，且依赖 `ss`；非 root 运行时看不到容器内进程的连接，也读不到其他进程的 PID/进程名。
- 上传来源在非 root 下按 UID/cgroup 识别服务（可定位 systemd 服务、应用账号与 Docker 容器）；独立网络命名空间内的容器连接不会出现在列表，留在未归因。
- 风险模型是启发式，阈值请按自己省份/套餐调整；它不能替代运营商的真实判定。
- 跨重启的网卡计数器回绕、采样线程停机期间产生的流量，按"两次采样差值 / 实际间隔"处理，可能与真实速率有偏差。

## 故障排查

| 现象 | 处理 |
| --- | --- |
| 页面打不开 | 查看 `$TRIM_PKGVAR/netmeter.log`；确认 18473 端口未占用；`bash cmd/main status` 返回 0 表示运行中。要换端口请在安装向导或应用中心「设置」向导中修改服务端口，保存后重启应用 |
| 网卡列表为空 | 确认 `/proc/net/dev` 可读；应用需以普通用户运行，不要移除 `/proc` 挂载 |
| 端口表为空 | 安装 `iproute2`（提供 `ss`）；或当前没有 established TCP 连接 |
| 曲线不更新 | 采样线程异常会写入日志；「设置」里确认采样间隔未被设为 0 |
| 日/月汇总为空 | 数据从安装当天开始累计，首日只有当天数据 |
| 公网/内网全显示“未识别” | 确认 `ss` 可用（`netmeter doctor`）；若 PCDN 在 Docker bridge 中运行，可改为 host 网络以获得准确分类 |
| 手机 App 打开一直“连接中…” | 确认已升级到 1.4.10 并重启应用；入口 `/app/netmeter` 现在直接返回带固定 base 的页面。仍异常时查看服务日志，并确认网关 socket `target/app.sock` 存在且可访问 |
| 上传来源为空或覆盖率低 | 确认 `ss -tiniepH` 可输出 `uid:` / `cgroup:`；UDP、短连接、Docker 独立网络命名空间不会进入归属列表，会保留在网卡“未归因”中 |

## 许可

MIT（见 `LICENSE`）。图标与界面由本项目自制，无第三方素材。
