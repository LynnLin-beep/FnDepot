"""PCDN 风险评估模型（启发式）。

运营商识别 PCDN 的常见特征（公开资料/一线经验总结）：
  1. 上行流量占比显著高于普通家庭宽带；
  2. 日/月上行总量达到"做种/分发"量级；
  3. 长时间持续高上行（而非短暂上传）；
  4. 大量并发连接与大量不同对端 IP（多对多分发特征）；
  5. 夜间（0-6 点）仍在持续上传；
  6. 高位非标准端口承载大流量、对端高度分散。

本模块把这些特征归一化为 0~1 的分值并加权成 0~100 的风险分，
同时给出每一项的实测值、阈值、贡献分与建议。它是对
"运营商可能如何判定"的模拟，不掌握运营商真实模型，结果仅供参考。
"""

from __future__ import annotations

import calendar
import copy
import time

LEVELS = [
    (0, "low", "低风险", "#34d399"),
    (1, "watch", "需要关注", "#fbbf24"),
    (2, "high", "高风险", "#fb923c"),
    (3, "critical", "极高风险", "#f87171"),
]

GB = 1024.0 ** 3


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def piecewise(value: float, thresholds) -> float:
    """按三级阈值做分段线性归一化。"""
    try:
        t0, t1, t2 = [float(x) for x in thresholds]
    except (TypeError, ValueError):
        return 0.0
    value = float(value or 0.0)
    if value <= 0:
        return 0.0
    if value <= t0:
        return _clamp(0.33 * value / t0) if t0 > 0 else 0.0
    if value <= t1:
        if t1 <= t0:
            return 0.33
        return _clamp(0.33 + 0.33 * (value - t0) / (t1 - t0))
    if value <= t2:
        if t2 <= t1:
            return 0.66
        return _clamp(0.66 + 0.34 * (value - t1) / (t2 - t1))
    return 1.0


def factor_status(norm: float) -> str:
    if norm >= 0.66:
        return "high"
    if norm >= 0.33:
        return "watch"
    return "ok"


def _fmt_bytes(num) -> str:
    value = float(num or 0)
    units = ["B", "KB", "MB", "GB", "TB"]
    idx = 0
    while value >= 1024 and idx < len(units) - 1:
        value /= 1024.0
        idx += 1
    if idx <= 1:
        return "%d %s" % (int(value), units[idx])
    return "%.2f %s" % (value, units[idx])


def _fmt_mbps(bytes_per_sec) -> str:
    mbps = float(bytes_per_sec or 0) * 8 / 1e6
    if mbps >= 1000:
        return "%.2f Gbps" % (mbps / 1000)
    if mbps >= 10:
        return "%.1f Mbps" % mbps
    return "%.2f Mbps" % mbps


def _fmt_rate(bytes_per_sec) -> str:
    value = float(bytes_per_sec or 0)
    if value >= 1024 ** 2:
        return "%.2f MB/s" % (value / 1024 ** 2)
    if value >= 1024:
        return "%.0f KB/s" % (value / 1024)
    return "%.0f B/s" % value


def _gb(num) -> float:
    return float(num or 0) / GB


class RiskEngine:
    def __init__(self, cfg: dict | None = None) -> None:
        self.cfg = cfg or {}

    # ------------------------------------------------------------------ main
    def evaluate(self, iface: str, stats: dict, live: dict | None = None, _basis: str | None = None) -> dict:
        now = int(stats.get("now") or time.time())
        cfg = self.cfg or {}
        thresholds = (cfg.get("thresholds") or {})
        weights = (cfg.get("weights") or {})
        sustained_mbps = float(cfg.get("sustained_tx_mbps", 8.0))
        sustained_bps = sustained_mbps * 1e6 / 8.0

        today_total = stats.get("today") or {}
        month_total = stats.get("month") or {}
        last30_total = stats.get("last30") or {}
        last7_total = stats.get("last7") or {}

        # 若能可靠区分公网/内网，则只用"公网上行"评估 PCDN 风险；
        # 否则退回网卡全量流量（并在报告中标注）。
        wan = stats.get("wan") or {}
        class_coverage = float(stats.get("class_coverage") or 0.0)
        classified_share = float(stats.get("classified_share") or 0.0)
        upload_classified = float(stats.get("upload_classified_share", classified_share) or 0)
        download_classified = float(stats.get("download_classified_share", classified_share) or 0)
        coverage_ok = (
            bool(wan.get("last7"))
            and class_coverage >= 0.5
            and classified_share >= 0.5
            and upload_classified >= 0.6
            and (download_classified >= 0.4 or float(today_total.get("rx_bytes") or 0) < 100 * 1024 * 1024
                 and float(last7_total.get("rx_bytes") or 0) < 500 * 1024 * 1024)
        )
        bounded = False
        if _basis == "wan":
            use_wan = bool(wan.get("last7"))
        elif _basis == "total":
            use_wan = False
        elif coverage_ok:
            use_wan = True
        elif class_coverage > 0 and bool(wan.get("last7")):
            # 分类覆盖不足时不再回退全量：先按已识别公网上行给下限，
            # 另算“未识别全为公网”的上限，避免把内网/容器流量误算成公网。
            use_wan = True
            bounded = True
        else:
            use_wan = False
        if use_wan:
            today = wan.get("today") or {}
            month = wan.get("month") or {}
            last30 = wan.get("last30") or {}
            last7 = wan.get("last7") or {}
            conns = int(stats.get("conns_wan_p95") or 0)
            peers = int(stats.get("peers_wan_p95") or 0)
            basis_label = "公网"
            if bounded:
                basis_note = (
                    "分类覆盖不足：主评分只统计已识别的公网流量，未识别流量未计入；"
                    "上限按“未识别流量全部视为公网”计算，见分类盲区上限。"
                )
            else:
                basis_note = "已排除内网流量，仅统计与公网对端交换的字节。"
        else:
            today = today_total
            month = month_total
            last30 = last30_total
            last7 = last7_total
            conns = int(stats.get("conns_p95") or 0)
            peers = int(stats.get("peers_p95") or 0)
            basis_label = "全量"
            if class_coverage > 0:
                basis_note = (
                    "公网/内网分类质量不足（上行或下载侧可分类比例偏低，常见于 Docker 桥接、"
                    "UDP 或大量短连接），按网卡全量流量评估。"
                )
            else:
                basis_note = "未获得端口级流量分类数据（ss 不可用或端口统计已关闭），按网卡全量流量评估。"

        elapsed_today_h = max(0.25, (now - _midnight(now)) / 3600.0)
        today_gb = _gb(today.get("tx_bytes"))
        proj_today_gb = today_gb / elapsed_today_h * 24.0 if elapsed_today_h >= 2 else today_gb
        avg_daily_30 = _gb(last30.get("tx_bytes")) / max(1, int(last30.get("days") or 1))
        effective_daily_gb = max(today_gb, proj_today_gb, avg_daily_30)

        month_elapsed_days = max(0.5, (now - _month_start(now)) / 86400.0)
        month_gb = _gb(month.get("tx_bytes"))
        days_in_month = calendar.monthrange(*time.localtime(now)[:2])[1]
        proj_month_gb = month_gb / month_elapsed_days * days_in_month
        effective_month_gb = max(month_gb, proj_month_gb, avg_daily_30 * 30)

        # 风险画像看近期行为：优先用近 7 天，样本不足时退回 30 天/今日
        rx_recent = float(last7.get("rx_bytes") or 0)
        tx_recent = float(last7.get("tx_bytes") or 0)
        if rx_recent + tx_recent <= 0:
            rx_recent = float(last30.get("rx_bytes") or 0)
            tx_recent = float(last30.get("tx_bytes") or 0)
        if rx_recent + tx_recent <= 0:
            rx_recent = float(today.get("rx_bytes") or 0)
            tx_recent = float(today.get("tx_bytes") or 0)
        uplink_ratio = (
            tx_recent / (rx_recent + tx_recent) if (rx_recent + tx_recent) > 0 else 0.0
        )

        sampled_minutes = max(1, int(last7.get("minutes") or 1))
        sustained_share = float(last7.get("sustained_minutes") or 0) / sampled_minutes
        night_total = float(last7.get("night_tx_total") or 0)
        night_share = float(last7.get("night_tx_bytes") or 0) / night_total if night_total > 0 else 0.0

        total_minutes = int(stats.get("sample_minutes_total") or 0)

        ports = (live or {}).get("ports") or []
        tx_key = "tx_wan_bps" if use_wan else "tx_bps"
        peers_key = "peers_wan" if use_wan else "peers"
        port_total_tx = sum(float(p.get(tx_key) or 0) for p in ports)
        multi_peer_tx = sum(
            float(p.get(tx_key) or 0)
            for p in ports
            if int(p.get("port") or 0) >= 1024 and int(p.get(peers_key) or 0) >= 3
        )
        port_profile_share = multi_peer_tx / port_total_tx if port_total_tx > 0 else 0.0
        top_port = None
        if ports:
            top_port = max(ports, key=lambda p: float(p.get(tx_key) or 0))

        th = {
            "uplink_ratio": thresholds.get("uplink_ratio", [0.35, 0.55, 0.70]),
            "daily_upload_gb": thresholds.get("daily_upload_gb", [30, 80, 150]),
            "monthly_upload_gb": thresholds.get("monthly_upload_gb", [300, 800, 1500]),
            "sustained_share": thresholds.get("sustained_share", [0.10, 0.25, 0.40]),
            "conns": thresholds.get("conns", [300, 800, 1500]),
            "peers": thresholds.get("peers", [150, 400, 800]),
            "night_share": thresholds.get("night_share", [0.15, 0.30, 0.45]),
            "port_profile": thresholds.get("port_profile", [0.25, 0.50, 0.75]),
        }

        factors = []

        def add(key, label, value, norm, detail, measured, threshold_text, advice):
            weight = float(weights.get(key, 0.0))
            factors.append(
                {
                    "key": key,
                    "label": label,
                    "value": round(float(value or 0), 4),
                    "norm": round(_clamp(norm), 4),
                    "weight": weight,
                    "points": round(weight * _clamp(norm) * 100, 1),
                    "status": factor_status(_clamp(norm)),
                    "measured": measured,
                    "threshold": threshold_text,
                    "detail": detail,
                    "advice": advice,
                }
            )

        ratio_ready = (
            int(last7.get("minutes") or 0) >= 30
            and (rx_recent + tx_recent) >= 100 * 1024 * 1024
            and tx_recent >= 1 * 1024 ** 3
            and (download_classified >= 0.4 or rx_recent < 100 * 1024 * 1024)
        )
        n_ratio = piecewise(uplink_ratio, th["uplink_ratio"]) if ratio_ready else 0.0
        ratio_detail = (
            "近 7 天%s上行 %s / %s下行 %s，上行占比 %.1f%%。家庭宽带正常场景通常在 5%%~30%%。"
            % (
                "公网" if use_wan else "",
                _fmt_bytes(tx_recent),
                "公网" if use_wan else "",
                _fmt_bytes(rx_recent),
                uplink_ratio * 100,
            )
        )
        if not ratio_ready:
            ratio_detail += "（当前样本不足 30 分钟，或周上行不足 1 GB，本项暂不参与评分。）"
        add(
            "uplink_ratio",
            ("公网" if use_wan else "") + "上行流量占比",
            uplink_ratio,
            n_ratio,
            ratio_detail,
            "%.1f%%" % (uplink_ratio * 100),
            "关注 ≥ %.0f%% · 高 ≥ %.0f%% · 极高 ≥ %.0f%%"
            % (th["uplink_ratio"][0] * 100, th["uplink_ratio"][1] * 100, th["uplink_ratio"][2] * 100),
            "若无需对外分享文件，请在下载/BT/网盘客户端中关闭上传或做种，并检查是否安装了 PCDN 类插件。",
        )

        n_daily = piecewise(effective_daily_gb, th["daily_upload_gb"])
        add(
            "daily_upload",
            ("公网" if use_wan else "") + "日上行流量",
            effective_daily_gb,
            n_daily,
            "今日%s已用 %.2f GB，按当前进度外推 %.2f GB，近 30 天日均 %.2f GB；模型取三者最大值 %.2f GB 作为日上行评估值。"
            % ("公网上行" if use_wan else "上行", today_gb, proj_today_gb, avg_daily_30, effective_daily_gb),
            "%.1f GB/天" % effective_daily_gb,
            "关注 ≥ %s GB · 高 ≥ %s GB · 极高 ≥ %s GB"
            % tuple(th["daily_upload_gb"]),
            "家用宽带日上行长期超过 30 GB 已属异常；请排查网心云、京东云无线宝、玩客云、甜糖等共享带宽程序。",
        )

        n_month = piecewise(effective_month_gb, th["monthly_upload_gb"])
        add(
            "monthly_upload",
            ("公网" if use_wan else "") + "月上行流量",
            effective_month_gb,
            n_month,
            "本月%s已上行 %.1f GB，按当前节奏预计 %.1f GB，近 30 天日均推算 %.1f GB；取最大值 %.1f GB。"
            % ("公网" if use_wan else "", month_gb, proj_month_gb, avg_daily_30 * 30, effective_month_gb),
            "%.1f GB/月" % effective_month_gb,
            "关注 ≥ %s GB · 高 ≥ %s GB · 极高 ≥ %s GB"
            % tuple(th["monthly_upload_gb"]),
            "运营商按自然月统计上行，月上行数百 GB 是家宽被封停的高发区间。",
        )

        n_sustained = piecewise(sustained_share, th["sustained_share"])
        add(
            "sustained_uplink",
            ("公网" if use_wan else "") + "持续高上行",
            sustained_share,
            n_sustained,
            "近 7 天有 %d / %d 分钟的%s平均速率超过 %.1f Mbps（占比 %.1f%%）。PCDN 的典型特征是长时间维持稳定的高上传。"
            % (
                int(last7.get("sustained_minutes") or 0),
                sampled_minutes,
                "公网上行" if use_wan else "上行",
                sustained_mbps,
                sustained_share * 100,
            ),
            "%.1f%% 的时间" % (sustained_share * 100),
            "关注 ≥ %.0f%% · 高 ≥ %.0f%% · 极高 ≥ %.0f%%（阈值 %.0f Mbps）"
            % (
                th["sustained_share"][0] * 100,
                th["sustained_share"][1] * 100,
                th["sustained_share"][2] * 100,
                sustained_mbps,
            ),
            "对上传限速（如限制到 2~4 MB/s）并设置定时任务，避免 24 小时满速上传。",
        )

        n_conns = piecewise(conns, th["conns"])
        n_peers = piecewise(peers, th["peers"])
        n_conc = max(n_conns, n_peers)
        add(
            "concurrency",
            ("公网" if use_wan else "") + "并发连接 / 对端数量",
            max(conns, peers),
            n_conc,
            "近 7 天 95 分位：%s并发 TCP 连接 %d 条，不同对端 IP %d 个。PCDN 会同时与大量节点交换数据。"
            % ("公网" if use_wan else "", conns, peers),
            "%d 连接 / %d 对端" % (conns, peers),
            "连接：关注 ≥ %s · 高 ≥ %s · 极高 ≥ %s；对端：关注 ≥ %s · 高 ≥ %s · 极高 ≥ %s"
            % (tuple(th["conns"]) + tuple(th["peers"])),
            "在路由器上限制单机并发连接数，关闭 BT 做种/XL 下载的多源并发。",
        )

        n_night = piecewise(night_share, th["night_share"])
        add(
            "night",
            ("公网" if use_wan else "") + "夜间上传占比",
            night_share,
            n_night,
            "近 7 天 0:00-5:59 的%s上行占%s上行的 %.1f%%。正常家庭夜间上传通常低于 15%%。"
            % (("公网" if use_wan else ""), ("公网" if use_wan else "全部"), night_share * 100),
            "%.1f%%" % (night_share * 100),
            "关注 ≥ %.0f%% · 高 ≥ %.0f%% · 极高 ≥ %.0f%%"
            % (
                th["night_share"][0] * 100,
                th["night_share"][1] * 100,
                th["night_share"][2] * 100,
            ),
            "关闭无人值守时段的自动上传/做种任务。",
        )

        n_ports = piecewise(port_profile_share, th["port_profile"])
        port_detail = "当前 %d 个活跃 TCP 端口；高位数端口（≥1024）且对端 ≥3 的上行流量占实时%s上行 %.1f%%。" % (
            len(ports),
            "公网" if use_wan else "",
            port_profile_share * 100,
        )
        if top_port:
            port_detail += " 上行最高端口 %s（%s，对端 %s 个）。" % (
                top_port.get("port"),
                _fmt_rate(top_port.get(tx_key)),
                top_port.get(peers_key),
            )
        if not ports:
            port_detail = "端口级数据不可用（ss 未安装或无 established 连接），该项按 0 计。"
        add(
            "port_profile",
            "端口 / 对端画像",
            port_profile_share,
            n_ports,
            port_detail,
            "%.1f%%" % (port_profile_share * 100),
            "关注 ≥ %.0f%% · 高 ≥ %.0f%% · 极高 ≥ %.0f%%"
            % (
                th["port_profile"][0] * 100,
                th["port_profile"][1] * 100,
                th["port_profile"][2] * 100,
            ),
            "观察「端口排行」中持续高上行的端口，定位对应容器/进程。",
        )

        total_weight = sum(f["weight"] for f in factors) or 1.0
        score = sum(f["weight"] * f["norm"] for f in factors) / total_weight * 100.0
        score = round(_clamp(score, 0, 100), 1)

        level_index = 0
        watch = float(cfg.get("level_watch", 25))
        high = float(cfg.get("level_high", 50))
        critical = float(cfg.get("level_critical", 72))
        if score >= critical:
            level_index = 3
        elif score >= high:
            level_index = 2
        elif score >= watch:
            level_index = 1
        _, level_key, level_label, level_color = LEVELS[level_index]

        hours_of_data = total_minutes / 60.0
        confidence = _clamp(hours_of_data / 24.0)
        if total_minutes == 0:
            confidence_label = "无数据"
        elif hours_of_data < 1:
            confidence_label = "样本不足（<1 小时）"
        elif hours_of_data < 24:
            confidence_label = "中等（%.1f 小时数据）" % hours_of_data
        else:
            confidence_label = "较高（%.1f 天数据）" % (hours_of_data / 24.0)

        top_factors = sorted(factors, key=lambda f: f["points"], reverse=True)
        top_names = "、".join(f["label"] for f in top_factors[:3])
        summary = self._summary(
            score, level_label, top_names, uplink_ratio, effective_daily_gb, use_wan
        )
        advice = self._advice(
            factors, uplink_ratio, effective_daily_gb, use_wan, class_coverage, classified_share, bounded
        )

        if score < 25:
            band = "很低（<10%）"
        elif score < 50:
            band = "较低（约 10%~30%）"
        elif score < 72:
            band = "较高（约 30%~65%）"
        else:
            band = "很高（>65%）"

        report = {
            "iface": iface,
            "score": score,
            "level": level_key,
            "level_label": level_label,
            "level_color": level_color,
            "level_index": level_index,
            "probability_band": band,
            "confidence": round(confidence, 3),
            "confidence_label": confidence_label,
            "summary": summary,
            "factors": factors,
            "advice": advice,
            "generated_at": int(time.time()),
            "basis": {
                "mode": "wan" if use_wan else "total",
                "label": basis_label,
                "note": basis_note,
                "class_coverage": round(class_coverage, 4),
                "classified_share": round(classified_share, 4),
            },
            "metrics": {
                "uplink_ratio": round(uplink_ratio, 4),
                "ratio_ready": bool(ratio_ready),
                "classification_used": bool(use_wan),
                "upload_classified_share": round(upload_classified, 4),
                "download_classified_share": round(download_classified, 4),
                "today_upload_bytes": int(today.get("tx_bytes") or 0),
                "today_download_bytes": int(today.get("rx_bytes") or 0),
                "today_total_upload_bytes": int(today_total.get("tx_bytes") or 0),
                "today_total_download_bytes": int(today_total.get("rx_bytes") or 0),
                "projected_daily_upload_bytes": int(proj_today_gb * GB),
                "effective_daily_upload_gb": round(effective_daily_gb, 3),
                "month_upload_bytes": int(month.get("tx_bytes") or 0),
                "effective_month_upload_gb": round(effective_month_gb, 1),
                "sustained_minutes": int(last7.get("sustained_minutes") or 0),
                "sampled_minutes": sampled_minutes,
                "conns_p95": conns,
                "peers_p95": peers,
                "night_share": round(night_share, 4),
                "port_profile_share": round(port_profile_share, 4),
                "hours_of_data": round(hours_of_data, 2),
                "current_tx_bps": float((live or {}).get("tx_bps") or 0),
                "current_rx_bps": float((live or {}).get("rx_bps") or 0),
            },
        }
        if bounded and _basis is None:
            upper = self.evaluate(iface, self._public_with_unknown(stats), live, _basis="wan")
            report["score_upper"] = upper["score"]
            report["level_upper"] = upper["level"]
            report["level_label_upper"] = upper["level_label"]
            report["level_color_upper"] = upper["level_color"]
            report["probability_band_upper"] = upper["probability_band"]
            report["summary_upper"] = upper["summary"]
            report["basis"]["bounded"] = True
            report["basis"]["upper_mode"] = "total"
            report["metrics"]["risk_lower_score"] = report["score"]
            report["metrics"]["risk_upper_score"] = upper["score"]
            report["metrics"]["unknown_upload_bytes"] = max(
                0,
                int(last7_total.get("tx_bytes") or 0)
                - int((wan.get("last7") or {}).get("tx_bytes") or 0)
                - int((wan.get("last7") or {}).get("tx_lan_bytes") or 0),
            )
        return report

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _public_with_unknown(stats: dict) -> dict:
        """把未识别流量全部并入公网，得到“盲区全为公网”的上限口径。"""
        out = copy.deepcopy(stats)
        wan = out.get("wan") or {}
        if not wan:
            return out
        for period in ("today", "month", "last30", "last7"):
            total = out.get(period) or {}
            known = wan.get(period) or {}
            known_tx = int(known.get("tx_bytes") or 0) + int(known.get("tx_lan_bytes") or 0)
            known_rx = int(known.get("rx_bytes") or 0) + int(known.get("rx_lan_bytes") or 0)
            unknown_tx = max(0, int(total.get("tx_bytes") or 0) - known_tx)
            unknown_rx = max(0, int(total.get("rx_bytes") or 0) - known_rx)
            known["tx_bytes"] = int(known.get("tx_bytes") or 0) + unknown_tx
            known["rx_bytes"] = int(known.get("rx_bytes") or 0) + unknown_rx
            wan[period] = known
        # 未识别的分钟/持续/夜间/并发也按公网计入
        total7 = out.get("last7") or {}
        wan7 = wan.get("last7") or {}
        wan7["minutes"] = max(int(wan7.get("minutes") or 0), int(total7.get("minutes") or 0))
        wan7["sustained_minutes"] = max(int(wan7.get("sustained_minutes") or 0), int(total7.get("sustained_minutes") or 0))
        wan7["night_tx_bytes"] = max(int(wan7.get("night_tx_bytes") or 0), int(total7.get("night_tx_bytes") or 0))
        wan7["night_tx_total"] = max(int(wan7.get("night_tx_total") or 0), int(total7.get("night_tx_total") or 0))
        out["conns_wan_p95"] = max(int(out.get("conns_wan_p95") or 0), int(out.get("conns_p95") or 0))
        out["peers_wan_p95"] = max(int(out.get("peers_wan_p95") or 0), int(out.get("peers_p95") or 0))
        out["class_coverage"] = 1.0
        out["classified_share"] = 1.0
        out["upload_classified_share"] = 1.0
        out["download_classified_share"] = 1.0
        return out

    @staticmethod
    def _summary(score, level_label, top_names, ratio, daily_gb, use_wan=True) -> str:
        scope = "公网" if use_wan else ""
        if score < 25:
            return (
                "当前%s流量画像与普通家用宽带基本一致（上行占比 %.0f%%、日上行约 %.1f GB）。"
                "运营商因 PCDN 判定而限速/封停的可能性较低，保持观察即可。"
                % (scope, ratio * 100, daily_gb)
            )
        if score < 50:
            return (
                "%s流量特征开始偏离普通家用宽带（主要来自：%s）。目前强度尚不足以触发典型 PCDN 处置，"
                "但若持续，可能进入运营商的观察名单。建议核对上传来源。" % (scope, top_names)
            )
        if score < 72:
            return (
                "多个 PCDN 典型特征同时出现（%s）。按常见做法，这类用户容易被运营商列入 PCDN 嫌疑名单，"
                "可能先被限速或要求说明用途，请尽快收敛%s上传。"
                % (top_names, scope)
            )
        return (
            "当前%s流量已是典型的 PCDN 分发画像（%s）。运营商侧被标记、限速乃至封停宽带的概率很高，"
            "建议立即停止对外分发并联系宽带客服确认状态。" % (scope, top_names)
        )

    @staticmethod
    def _advice(factors, ratio, daily_gb, use_wan=True, class_coverage=0.0, classified_share=0.0, bounded=False) -> list:
        advice = []
        by_key = {f["key"]: f for f in factors}
        if use_wan and bounded:
            advice.append(
                "分类覆盖不足：主评分只计入已识别的公网流量，未识别流量未计入；"
                "请同时查看“分类盲区上限”，它按未识别全为公网计算。"
            )
        elif use_wan:
            advice.append("本次评估只统计与公网对端交换的流量，内网传输（NAS 备份、局域网播放等）已排除。")
        elif class_coverage > 0 and classified_share < 0.6:
            advice.append(
                "当前有较多流量无法归入公网/内网（可能来自 Docker 桥接、UDP 或短连接），评估按网卡全量进行；"
                "如需精确口径，可让相关服务使用 host 网络，或结合路由器侧流量核对。"
            )
        if daily_gb >= 30 or ratio >= 0.35:
            advice.append(
                "核对是否存在 PCDN/共享带宽类程序：网心云、京东云无线宝、迅雷赚钱宝、玩客云、甜糖、"
                "点心云，以及 Docker 中的相关容器；不需要时卸载或停机。"
            )
        if ratio >= 0.35:
            advice.append("在 qBittorrent/Transmission/迅雷/网盘客户端中关闭做种与自动上传，或把上传限速到 1~2 MB/s。")
        if by_key.get("sustained_uplink", {}).get("norm", 0) >= 0.33:
            advice.append("为上传设置时段策略：仅在白天需要时开放，夜间自动暂停对外分享。")
        if by_key.get("concurrency", {}).get("norm", 0) >= 0.33:
            advice.append("限制并发连接数与单机多源下载数，避免同时与数百个对端交换数据。")
        if by_key.get("night", {}).get("norm", 0) >= 0.33:
            advice.append("关闭凌晨时段的自动任务与无人值守上传。")
        if by_key.get("port_profile", {}).get("norm", 0) >= 0.5:
            advice.append("在「端口排行」中定位持续高上行的端口，用 ss/docker ps 找到对应进程并处置。")
        if not advice:
            advice.append("维持当前使用习惯；如更换宽带套餐，留意运营商对上行流量的额外条款。")
        advice.append("若宽带已被限速/封停，保留本页的日/月上行报表作为与运营商沟通的依据。")
        return advice


def _midnight(ts: int) -> int:
    tm = time.localtime(ts)
    return int(time.mktime((tm.tm_year, tm.tm_mon, tm.tm_mday, 0, 0, 0, 0, 0, -1)))


def _month_start(ts: int) -> int:
    tm = time.localtime(ts)
    return int(time.mktime((tm.tm_year, tm.tm_mon, 1, 0, 0, 0, 0, 0, -1)))
