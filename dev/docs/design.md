# 日摊 · 设计说明

> 版本 1.2.2 · 2026-12-09
>
> 这份文档记录 v1 的目标、数据模型、计算口径、架构取舍与验收方式，方便后续维护者在不破坏既有语义的前提下扩展。

## 1. 目标与非目标

**目标**

- 用最少的输入（购买时间、价格、预计使用时长）回答「每天花多少钱」；
- 电器能把功率与电价折算进日均成本；
- 「已回本」有清晰、可复核的两种口径；
- 在飞牛 fnOS 上一键安装、随系统启停、数据留在 NAS 本地；
- 手机与桌面浏览器都能舒服地使用。

**非目标（v1 明确不做）**

- 多用户 / 权限隔离 / 家庭共享账号；
- 云同步、跨 NAS 同步；
- 发票、保修、二手交易等资产管理；
- 峰谷电价、阶梯电价、变频负载曲线；
- 记账式的真实现金流（本应用是「摊销视角」，不是银行流水）。

## 2. 计算模型

### 2.1 时间

- 全部使用**自然日**，购买当天算第 1 天；
- `days_owned = today − purchase_date + 1`，未来购买则为 0；
- 预计使用时长支持天 / 月 / 年；月与年按真实日历加月（月底收敛，闰年正确），并缓存为 `days_expected`。

### 2.2 折旧

```
depreciable      = max(price − residual, 0)
daily_dep        = depreciable / days_expected
accrued_dep      = min(daily_dep × days_owned, depreciable)
book_value       = price − accrued_dep
depreciation_ratio = accrued_dep / depreciable   (depreciable = 0 时为 1)
```

`residual` 必须 ≤ `price`；`days_expected ≥ 1`。

### 2.3 电费与峰谷定价

```
weekly_run_hours     = hours_per_day × days_per_week
weekly_standby_hours = max(0, 168 − weekly_run_hours)
run_kwh              = power_w × weekly_run_hours / 1000 / 7
standby_kwh          = standby_w × weekly_standby_hours / 1000 / 7
daily_kwh            = run_kwh + standby_kwh
```

- 未开启电器时全部为 0；每月按 30.4375 天、每年按 365 天折算。
- **固定电价**：`daily_electricity = daily_kwh × price`；`price` 优先取物品自身，否则取设置中的默认固定电价。
- **峰谷电价**：设置中维护 `segments`（label / start / end / price），启用时必须恰好覆盖 00:00–24:00 且不重叠。
  - 物品填了 `electricity.start_time`：把每天运行窗口（可跨 24:00）与各时段求重叠，分别计价：
    `run_cost = Σ(overlap_hours × power_w / 1000 × segment.price)`；按 `days_per_week / 7` 折算到日均。
  - 未填开始时间：`run_cost = run_kwh × 全天时间加权平均电价`。
  - 待机：`standby_cost = standby_kwh × 全天平均电价`。
  - 物品显式填写 `electricity.price` 时，固定电价覆盖峰谷方案。
  - `calc.tariff` 输出 `mode`、`average_price`、`run_kwh`、`standby_kwh`、`run_cost`、`standby_cost` 与分时段 `breakdown`。

### 2.4 回本

**使用进度（默认）** — 适合「用够本就值」的物品：

```
paid_back       = accrued_dep
payback_ratio   = accrued_dep / depreciable
payback_date    = purchase_date + days_expected − 1
```

**替代节省** — 适合「替代某项持续支出」的物品：

```
net_daily_saving = alt_daily_cost − (daily_electricity + other_daily_cost)
savings_to_date  = net_daily_saving × days_owned
paid_back        = clamp(savings_to_date, 0, price)
payback_ratio    = paid_back / price
payback_date     = purchase_date + ceil(price / net_daily_saving) − 1   (net > 0)
```

净省 ≤ 0 时不产生回本日，进度为 0，界面如实显示「不会回本」。

### 2.5 一二级标签

标签库保存在设置 `settings.tags` 中，结构为 `[{key, label, icon, children[]}]`：

- 默认九类一级标签来自固定分类，二级标签内置常用值（数码包含显卡 / 内存 / CPU / 主板 / 硬盘 / 显示器等）。
- 一级标签可在设置中新增；缺 key 时由服务端生成 `tag-<随机>` 稳定 key。
- 二级标签可在设置中新增，也可在物品表单里直接输入；保存物品时自动登记到对应一级标签的 `children`。
- 一级标签决定图标、首页构成、主筛选与 CSV 导出；二级标签用于细分筛选与搜索。
- 标签库随 JSON 备份导出 / 导入；导入时也会补齐物品中出现但标签库缺失的二级标签。

### 2.6 汇总

汇总只统计未归档物品：总投入、账面剩余、已回本、日均折旧 / 电费 / 耗材、日均用电、累计成本、本月与今年估算、分类构成、成本 Top 5。

### 2.7 边界处理

| 情况 | 行为 |
| --- | --- |
| 购买日期在未来 | `days_owned = 0`，状态 `upcoming`，不产生已摊成本 |
| 已超过预计寿命 | `days_overdue > 0`；使用进度口径下进度封顶 100%，状态 `paid_off` |
| 价格为 0 | 视为立即回本（`payback_date = purchase_date`） |
| 残值 = 价格 | 可折旧额为 0，进度直接 100% |
| 归档 | 不进入汇总与默认清单，详情仍可访问，可移出归档 |
| 数值越界 | 服务端 422 + 字段级中文错误；前端就地标红 |

## 3. 架构

```
浏览器（原生 JS SPA）
  ├── app.js      路由、渲染、表单、图表、主题、导入导出
  └── calc.js     与服务端同构的计算镜像（仅用于实时预览）
        │  JSON over HTTP（同源）
        ▼
Python 标准库 HTTP 服务（web.py）
  ├── App          组装存储 + 计算 + 汇总
  ├── Handler      路由、静态资源、错误与安全头
  └── api          /api/items /api/settings /api/export ...
        │
        ├── calc.py   纯函数计算引擎（唯一权威口径）
        └── store.py  SQLite（WAL）持久化
```

**关键决策**

1. **服务端为唯一权威**：表单预览是 `calc.js` 的镜像，保存后一律以服务端结果为准；两边用同一组测试向量逐字段比对，避免「预览 3.74、保存后 3.75」。
2. **零第三方依赖**：只用 Python 标准库，fnOS 自带 python3 即可运行；避免 pip / 编译 / 架构差异。
3. **SQLite 而非 JSON 文件**：并发请求安全、支持事务与按 id 更新；WAL 模式下读写互不阻塞。
4. **原生前端而非框架**：FNOS 的 iframe 环境、老 WebView 与离线内网都不适合引入构建链；单文件 CSS/JS 也方便打包审计。
5. **账本式视觉**：暖纸底 + 朱砂红 + 衬线数字，强调「长期使用后成本下降」的叙事；深色模式独立配色而非简单反色。

## 4. 数据模型

`items` 表（节选，v1.1 新增 `subcategory` 与 `electricity_start_time`）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | TEXT PK | uuid4 hex |
| name | TEXT | 1–80 字 |
| category | TEXT | 一级标签 key（默认九类或自定义 `tag-...`） |
| subcategory | TEXT | 二级标签，自由文本（如 显卡 / 内存 / 咖啡机）；保存时自动入标签库 |
| purchase_date | TEXT | `YYYY-MM-DD` |
| price / residual | REAL | 元 |
| life_value / life_unit | REAL / TEXT | 天 / 月 / 年 |
| payback_mode | TEXT | usage / saving |
| alt_daily_cost | REAL | 替代方案日成本 |
| other_daily_cost | REAL | 耗材 / 维护日均 |
| electricity_enabled | INTEGER | 0/1 |
| power_w / hours_per_day / days_per_week / standby_w | REAL | 电器参数 |
| electricity_start_time | TEXT NULL | 每天开始使用时间（HH:MM），用于峰谷窗口计价 |
| electricity_price | REAL NULL | 为空则用设置默认 |
| archived / is_demo | INTEGER | 归档 / 示例标记 |
| created_at / updated_at | INTEGER | Unix 秒 |

`settings` 表为 key/value（JSON 值）：`electricity_price`、`payback_mode`、`currency`、`tariff`（enabled + segments）、`tags`（一级/二级标签库）。

## 5. API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查（生命周期脚本用它等待启动） |
| GET | `/api/meta` | 分类、单位、口径、默认值、服务端今天 |
| GET | `/api/items?archived=1` | 物品（含计算值）+ 汇总 + 设置 |
| POST | `/api/items` | 新建，201 |
| GET | `/api/items/{id}` | 详情 + 曲线 |
| PUT | `/api/items/{id}` | 局部更新（与现有值合并后校验） |
| DELETE | `/api/items/{id}` | 删除 |
| POST | `/api/items/{id}/archive` | `{archived: bool}` |
| POST | `/api/preview` | 只算不存 |
| GET/PUT | `/api/settings` | 设置 |
| GET | `/api/export` / `/api/export.csv` | 导出（CSV 带 BOM） |
| POST | `/api/import` | `{mode: merge\|replace, data}` |
| POST/DELETE | `/api/demo` | 载入 / 移除示例 |
| POST | `/api/reset` | `{confirm: "RESET"}` |

错误统一为 `{error, fields?}`；`fields` 是「字段 -> 中文提示」，前端就地展示。

> 实现细节：keep-alive 连接会复用 Handler 实例，请求体必须在每个请求开始时读干净并重置缓冲，否则下一个请求会被上一段 body 污染（`tests/test_web.py` 有两条回归用例）。

## 6. fnOS 打包

- `manifest`：`appname=dailycost`、`platform=all`、`service_port=8897`、`ctl_stop=true`、`desktop_applaunchname=dailycost.main`；
- `cmd/main`：start / stop / restart / status；用 `TRIM_APPDEST` 定位代码、`TRIM_PKGVAR` 存数据与日志；启动后轮询 `/api/health` 判定成功；
- `cmd/install_init`：检查 Python 3.8+、sqlite3、静态资源；`upgrade_*` 保留运行状态；`uninstall_*` 不删数据；
- `app/ui/config`：iframe 入口，端口 8897，`allUsers=true`；
- 图标：纯标准库 PNG 编码器生成 64 / 256（`dev/scripts/make_icons.py`）。

构建：`cd dev && python3 scripts/build_fpk.py` → 同步源码 → 校验 → `fnpack build --nosign` → 复制到仓库根 `dailycost/fpk/` → 更新根 `fnpack.json`（sha256 / size）。

仓库本身是 FnDepot V2 外部源：根目录 `fnpack.json` + 按应用分目录的 `dailycost/`（ICON、Preview、README、FPK），开发源码与打包工程集中在 `dev/`。V2 只依赖 JSON 中的相对 URL，不扫描目录，因此源码与发布产物可以共存。

## 7. 表单与日期选择

购买日期使用自绘日历（周一起始、跨月可选、年/月跳转、今天、方向键与 Esc），替代浏览器原生 `input[type=date]`，以保持与纸感主题一致；值仍以 `YYYY-MM-DD` 提交。日期弹层采用与卡片相同的 surface / border / 阴影与朱砂强调色，桌面与手机共用一套布局。

二级标签选择使用自绘 combobox 替代 `<datalist>`：输入即筛选、支持键盘上下/Enter/Esc、无匹配时提供「新建」项；弹层空间不足时自动向上展开，避免移动端被视口裁切。一级标签切换时会清空不再属于新分类的二级标签，防止把旧标签误挂到新分类。

## 8. 测试策略

- **计算**：56 条单元测试，覆盖闰年、月底、未来购买、残值、封顶、负净省、峰谷窗口/跨零点/平均价、待机功率等；
- **存储**：24 条，覆盖 CRUD、设置、峰谷方案校验、v1→v2 迁移、标签自动登记、导入导出、示例、重置、持久化；
- **接口**：28 条，覆盖路由、校验、静态资源、路径穿越、安全头、keep-alive body 污染回归；
- **打包 / 源索引**：6 条；**UI 静态检查**：11 条；
- **前端一致性**：`node tests/js_calc.test.mjs`，94 组向量、5247 个字段与 Python 逐项比对；
- **端到端**：Playwright 真浏览器走完「新建 → 详情 → 编辑 → 设置 → 归档 → 归档箱 → 删除 → 示例 → 导入 → 主题 → 移动端」，并断言无控制台错误；
- **视觉回归**：`dev/scripts/screenshot.mjs` 输出桌面 / 深色 / 手机共 17 张截图。

## 9. 后续可做

- 导入时在界面提供「替换」选项（服务端已支持 `mode=replace`）；
- 峰谷电价与阶梯电价；
- 保修到期、更换提醒（fnOS 通知或邮件）；
- 多账本 / 家庭成员，需要引入用户与权限模型；
- 月度报表导出 PDF；
- 二手残值随时间变化的非线性折旧曲线。
