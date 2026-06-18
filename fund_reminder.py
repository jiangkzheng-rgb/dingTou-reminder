#!/usr/bin/env python3
"""
Local reminder for a Nasdaq-100 fund DCA and staged buy plan.

This script does not trade and does not log in to any broker or fund account.
It reads public valuation data and prints a staged buy reminder based on your
configuration.
"""

from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen


BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
STATE_PATH = BASE_DIR / "state.json"
LOG_PATH = BASE_DIR / "alerts.log"


@dataclass
class FundQuote:
    code: str
    name: str
    nav_date: str
    nav: float
    estimate: float | None
    estimate_change_percent: float | None
    estimate_time: str | None


def load_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def fetch_fund_quote(fund_code: str) -> FundQuote:
    now_ms = int(time.time() * 1000)
    url = f"https://fundgz.1234567.com.cn/js/{fund_code}.js?rt={now_ms}"
    req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=15) as response:
        text = response.read().decode("utf-8", errors="replace")

    match = re.search(r"jsonpgz\((.*)\);?$", text.strip())
    if not match:
        raise RuntimeError(f"Unexpected fund API response: {text[:120]}")

    raw = json.loads(match.group(1))
    estimate = float(raw["gsz"]) if raw.get("gsz") not in (None, "", "--") else None
    estimate_change = (
        float(raw["gszzl"]) if raw.get("gszzl") not in (None, "", "--") else None
    )

    return FundQuote(
        code=raw["fundcode"],
        name=raw.get("name", fund_code),
        nav_date=raw.get("jzrq", ""),
        nav=float(raw["dwjz"]),
        estimate=estimate,
        estimate_change_percent=estimate_change,
        estimate_time=raw.get("gztime"),
    )


def pct(current: float, reference: float) -> float:
    return (current / reference - 1.0) * 100.0


def append_log(message: str) -> None:
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(message + "\n")


def should_suppress(state: dict[str, Any], key: str, cooldown_hours: float) -> bool:
    last_value = state.get("last_alert_at", {}).get(key)
    if not last_value:
        return False
    last_dt = datetime.fromisoformat(last_value)
    return datetime.now() - last_dt < timedelta(hours=cooldown_hours)


def mark_alert(state: dict[str, Any], key: str) -> None:
    state.setdefault("last_alert_at", {})[key] = datetime.now().isoformat(timespec="seconds")


def pick_ladder_rule(config: dict[str, Any], drop_from_anchor: float) -> dict[str, Any]:
    chosen = config["ladder_rules"][0]
    for rule in config["ladder_rules"]:
        if drop_from_anchor <= float(rule["drop_from_anchor_percent"]):
            chosen = rule
    return chosen


def pick_daily_boost(config: dict[str, Any], daily_drop: float | None) -> dict[str, Any] | None:
    if daily_drop is None:
        return None
    chosen = None
    for rule in config.get("daily_drop_boost_rules", []):
        if daily_drop <= float(rule["daily_drop_percent"]):
            chosen = rule
    return chosen


def money(value: float) -> str:
    return f"{value:,.0f} 元"


def build_decision(config: dict[str, Any], quote: FundQuote) -> tuple[str, str]:
    current_nav = quote.estimate if quote.estimate is not None else quote.nav
    anchor_nav = float(config["anchor_nav"])
    avg_cost_nav = float(config["average_cost_nav"])
    cash_total = float(config["cash_to_deploy_cny"])
    reserve_cash = cash_total * float(config["reserve_cash_percent"]) / 100.0
    deployable_cash = max(0.0, cash_total - reserve_cash)
    daily_amount = float(config["daily_investment_cny"]) if config.get("daily_investment_enabled", True) else 0.0

    drop_from_anchor = pct(current_nav, anchor_nav)
    gain_from_cost = pct(current_nav, avg_cost_nav)
    ladder = pick_ladder_rule(config, drop_from_anchor)
    daily_boost = pick_daily_boost(config, quote.estimate_change_percent)

    ladder_extra = float(ladder["extra_buy_cny"])
    daily_extra = float(daily_boost["extra_buy_cny"]) if daily_boost else 0.0
    raw_extra = max(ladder_extra, daily_extra)
    max_single = float(config.get("max_single_extra_buy_cny", raw_extra))
    extra_buy = min(raw_extra, max_single, deployable_cash)
    today_total = daily_amount + extra_buy

    action_key = f"{ladder['name']}:{extra_buy:.0f}"
    lines = [
        f"基金：{quote.name}({quote.code})",
        f"净值日：{quote.nav_date}，单位净值：{quote.nav:.4f}",
        f"当前估值：{current_nav:.4f}" + (f"，估值时间：{quote.estimate_time}" if quote.estimate_time else ""),
        f"当日估值涨跌：{quote.estimate_change_percent:.2f}%" if quote.estimate_change_percent is not None else "当日估值涨跌：暂无",
        f"你的平均成本净值：{avg_cost_nav:.4f}，当前较成本：{gain_from_cost:.2f}%",
        f"参考锚点净值：{anchor_nav:.4f}，当前较锚点：{drop_from_anchor:.2f}%",
        f"待分批资金：{money(cash_total)}，建议保留备用金：{money(reserve_cash)}，可部署资金：{money(deployable_cash)}",
        "",
        f"今日基础定投：{money(daily_amount)}",
        f"分层状态：{ladder['name']}。{ladder['message']}",
    ]
    if daily_boost:
        lines.append(f"单日下跌增强：{daily_boost['message']} 建议额外额度 {money(daily_extra)}。")
    if extra_buy > 0:
        lines.append(f"今日提醒：可考虑额外加仓 {money(extra_buy)}，合计买入 {money(today_total)}。")
    else:
        lines.append(f"今日提醒：不额外加仓，只执行原定投 {money(daily_amount)}。")
    lines.extend(
        [
            "",
            "执行纪律：提醒器只给观察信号，不自动交易；买入前再看你的现金流、风险承受和平台限购规则。",
        ]
    )
    return action_key, "\n".join(lines)


def main() -> int:
    config = load_json(CONFIG_PATH, {})
    if not config:
        print(f"Missing config: {CONFIG_PATH}", file=sys.stderr)
        return 2

    state = load_json(STATE_PATH, {"last_alert_at": {}})
    quote = fetch_fund_quote(config["fund_code"])
    action_key, decision = build_decision(config, quote)
    cooldown_hours = float(config.get("cooldown_hours", 20))

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    output = f"[{stamp}]\n{decision}"
    print(output)
    if config.get("notify_log_file", True):
        append_log(output)

    if not should_suppress(state, action_key, cooldown_hours):
        mark_alert(state, action_key)
    save_json(STATE_PATH, state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
