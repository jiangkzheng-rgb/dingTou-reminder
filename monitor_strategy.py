#!/usr/bin/env python3
from __future__ import annotations

import json
import re
import sys
import time
from datetime import date
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen


BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
STATE_PATH = BASE_DIR / "notify_state.json"


def load_json(path: Path, default: dict) -> dict:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def read_url(url: str, timeout: int = 25) -> str:
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="replace")


def pct(current: float, reference: float | None) -> float | None:
    if reference in (None, 0):
        return None
    return (current / float(reference) - 1.0) * 100.0


def money(value: float) -> str:
    return f"{round(value):,} 元"


def fmt_pct(value: float | None) -> str:
    if value is None:
        return "--"
    sign = "+" if value >= 0 else ""
    return f"{sign}{value:.2f}%"


def fetch_fund_current(code: str) -> dict:
    text = read_url(f"https://fundgz.1234567.com.cn/js/{code}.js?rt={int(time.time() * 1000)}")
    match = re.search(r"jsonpgz\((.*)\);?$", text.strip())
    if not match:
        raise RuntimeError(f"基金 {code} 实时估值接口返回异常")
    raw = json.loads(match.group(1))
    return {
        "code": raw.get("fundcode", code),
        "name": raw.get("name", code),
        "navDate": raw.get("jzrq"),
        "nav": float(raw["dwjz"]),
        "estimate": float(raw["gsz"]) if raw.get("gsz") not in (None, "", "--") else None,
        "estimateChangePercent": float(raw["gszzl"]) if raw.get("gszzl") not in (None, "", "--") else None,
        "estimateTime": raw.get("gztime"),
    }


def fetch_market_history(symbol: str, days: int = 3650) -> list[dict]:
    end = int(time.time())
    start = end - (days + 10) * 86400
    encoded = quote(symbol, safe="")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?period1={start}&period2={end}&interval=1d"
    raw = json.loads(read_url(url, timeout=35))
    result = raw["chart"]["result"][0]
    points = []
    for ts, close in zip(result.get("timestamp", []), result["indicators"]["quote"][0].get("close", [])):
        if close is not None:
            points.append({"date": date.fromtimestamp(ts).isoformat(), "value": float(close)})
    if len(points) < 30:
        raise RuntimeError(f"{symbol} 历史数据不足")
    return points


def moving_average(points: list[dict], window: int) -> float | None:
    if len(points) < window:
        return None
    values = [p["value"] for p in points[-window:]]
    return sum(values) / len(values)


def drawdown_from_high(points: list[dict], window: int | None = None) -> tuple[float, float]:
    sample = points[-window:] if window and len(points) > window else points
    high = max(p["value"] for p in sample)
    current = points[-1]["value"]
    return pct(current, high) or 0.0, high


def market_stats(points: list[dict]) -> dict:
    current = points[-1]["value"]
    ma60 = moving_average(points, 60)
    ma120 = moving_average(points, 120)
    ma200 = moving_average(points, 200)
    one_year_base = points[-252]["value"] if len(points) > 252 else points[0]["value"]
    dd252, high252 = drawdown_from_high(points, 252)
    dd756, high756 = drawdown_from_high(points, 756)
    dd_all, high_all = drawdown_from_high(points, None)
    return {
        "date": points[-1]["date"],
        "current": current,
        "high252": high252,
        "high756": high756,
        "highAll": high_all,
        "drawdown252": dd252,
        "drawdown756": dd756,
        "drawdownAll": dd_all,
        "ma60": ma60,
        "ma120": ma120,
        "ma200": ma200,
        "distanceToMa60": pct(current, ma60),
        "distanceToMa120": pct(current, ma120),
        "distanceToMa200": pct(current, ma200),
        "oneYearReturn": pct(current, one_year_base),
    }


def get_number(config: dict, key: str, default: float = 0.0) -> float:
    try:
        return float(config.get(key, default) or 0)
    except (TypeError, ValueError):
        return default


def common_position(asset: dict, fund: dict) -> dict:
    current_nav = fund["estimate"] if fund.get("estimate") is not None else fund["nav"]
    average_cost_nav = get_number(asset, "averageCostNav")
    anchor_nav = get_number(asset, "anchorNav")
    position_value = get_number(asset, "currentPositionValueCny")
    position_cost = get_number(asset, "currentPositionCostCny")
    nav_return = pct(current_nav, average_cost_nav) if average_cost_nav else None
    position_return = pct(position_value, position_cost) if position_value and position_cost else None
    return {
        "currentNav": current_nav,
        "fromCostNav": nav_return,
        "fromAnchorNav": pct(current_nav, anchor_nav) if anchor_nav else None,
        "positionReturn": position_return,
        "ownReturn": position_return if position_return is not None else nav_return,
    }


def cap_amount(asset: dict, extra: float, base_buy: float) -> float:
    cash = get_number(asset, "cashToDeployCny")
    reserve = cash * get_number(asset, "reserveCashPercent") / 100.0
    deployable = max(0.0, cash - reserve)
    max_single = get_number(asset, "maxSingleExtraBuyCny", extra)
    return max(0.0, min(extra, max_single, max(0.0, deployable - base_buy)))


def mode_factor(mode: str) -> float:
    if mode == "aggressive":
        return 1.25
    if mode == "conservative":
        return 0.55
    return 0.8


def evaluate_nasdaq(key: str, asset: dict, fund: dict, market: dict) -> dict:
    pos = common_position(asset, fund)
    daily = get_number(asset, "dailyInvestmentCny", 300)
    daily_drop = fund.get("estimateChangePercent")
    drawdown = market["drawdown756"]
    distance_ma200 = market.get("distanceToMa200")
    one_year = market.get("oneYearReturn")
    score = 0
    reasons: list[str] = []

    if drawdown <= -35:
        score += 82
        reasons.append("纳指距离三年高点回撤超过35%，属于极端压力区")
    elif drawdown <= -30:
        score += 72
        reasons.append("纳指距离三年高点回撤超过30%，长期资金可明显加速")
    elif drawdown <= -25:
        score += 62
        reasons.append("纳指距离三年高点回撤超过25%，风险收益比改善明显")
    elif drawdown <= -20:
        score += 52
        reasons.append("纳指距离三年高点回撤超过20%，进入稳健加仓区")
    elif drawdown <= -15:
        score += 40
        reasons.append("纳指距离三年高点回撤超过15%，可以开始分批提高买入")
    elif drawdown <= -10:
        score += 28
        reasons.append("纳指出现10%以上回撤，适合小额试探补仓")
    elif drawdown <= -7:
        score += 18
        reasons.append("纳指出现浅回撤，只适合很小额观察")
    else:
        score += 6
        reasons.append("纳指仍接近阶段高位，保持日定投为主")

    if distance_ma200 is not None:
        if distance_ma200 <= -15:
            score += 22
            reasons.append("指数低于200日均线超过15%，估值压力释放较多")
        elif distance_ma200 <= -8:
            score += 15
            reasons.append("指数低于200日均线，适合稳健分批")
        elif distance_ma200 <= 0:
            score += 8
            reasons.append("指数接近200日均线，安全边际有所改善")
        elif distance_ma200 >= 18 and drawdown > -10:
            score -= 18
            reasons.append("指数明显高于200日均线，避免高位重仓追买")
        elif distance_ma200 >= 12 and drawdown > -8:
            score -= 10
            reasons.append("指数高于200日均线较多，额外补仓降档")

    if one_year is not None and one_year >= 35 and drawdown > -10:
        score -= 12
        reasons.append("过去一年涨幅较大且回撤不深，保留现金耐心等待")

    if daily_drop is not None:
        if daily_drop <= -5:
            score += 8
            reasons.append("基金单日估值急跌，可小幅增强")
        elif daily_drop <= -3:
            score += 5
            reasons.append("基金单日估值下跌较多，允许小额增强")

    own_return = pos.get("ownReturn")
    if own_return is not None:
        if own_return <= -5:
            score += 8
            reasons.append("当前持仓已低于你的成本，补仓性价比提高")
        elif own_return >= 6 and drawdown > -10:
            score -= 8
            reasons.append("当前持仓仍有盈利且指数回撤不深，不急着加大金额")

    mode = asset.get("strategyMode", "steady")
    if mode == "aggressive":
        score += 8
        reasons.append("进取模式会更早启用额外补仓")
    elif mode == "conservative":
        score -= 10
        reasons.append("保守模式会延后额外补仓")
    else:
        reasons.append("稳健模式以控制节奏为主")

    score = max(0, min(100, round(score)))
    zone = "只做定投"
    headline = "保持日定投"
    code = "DCA"
    extra_target = 0.0

    if score >= 85:
        zone = "危机配置"
        headline = "重度加仓"
        code = "BUY++"
        extra_target = 30000
    elif score >= 72:
        zone = "深度价值区"
        headline = "积极加仓"
        code = "BUY+"
        extra_target = 20000
    elif score >= 58:
        zone = "稳健加仓区"
        headline = "分批加仓"
        code = "BUY"
        extra_target = 10000
    elif score >= 44:
        zone = "试探加仓区"
        headline = "小额加仓"
        code = "BUY"
        extra_target = 5000
    elif score >= 30:
        zone = "观察补仓区"
        headline = "轻仓试探"
        code = "WATCH"
        extra_target = 2000

    extra_target *= mode_factor(mode)
    today_bought = get_number(asset, "todayExtraBoughtCny")
    extra = max(0.0, extra_target - today_bought)
    extra = cap_amount(asset, extra, daily)
    total = daily + extra
    notify_min = get_number(asset, "notifyMinExtraCny", 3000)
    should_notify = extra >= notify_min

    return {
        "key": key,
        "label": asset.get("label", "纳指100"),
        "assetType": "nasdaq",
        "fund": fund,
        "market": market,
        "position": pos,
        "score": score,
        "zone": zone,
        "headline": headline,
        "code": code,
        "baseBuy": round(daily, 2),
        "extraTarget": round(extra_target, 2),
        "todayExtraBought": round(today_bought, 2),
        "extraBuy": round(extra, 2),
        "totalBuy": round(total, 2),
        "shouldNotify": should_notify,
        "notifyMinExtra": notify_min,
        "reasons": reasons[:6],
    }


def evaluate_gold(key: str, asset: dict, fund: dict, market: dict) -> dict:
    pos = common_position(asset, fund)
    daily = get_number(asset, "dailyInvestmentCny", 400)
    daily_drop = fund.get("estimateChangePercent")
    fund_anchor_drop = pos.get("fromAnchorNav")
    drawdown = market["drawdown252"]
    distance_ma60 = market.get("distanceToMa60")
    distance_ma120 = market.get("distanceToMa120")
    distance_ma200 = market.get("distanceToMa200")
    one_year = market.get("oneYearReturn")
    own_return = pos.get("ownReturn")
    score = 0
    reasons: list[str] = []

    primary_drop = min(drawdown, fund_anchor_drop if fund_anchor_drop is not None else drawdown)
    if primary_drop <= -18:
        score += 68
        reasons.append("黄金从阶段高位回撤较深，进入高性价比分批区")
    elif primary_drop <= -14:
        score += 56
        reasons.append("黄金回撤超过14%，可提高补仓力度")
    elif primary_drop <= -10:
        score += 44
        reasons.append("黄金回撤超过10%，适合稳健分批补")
    elif primary_drop <= -7:
        score += 32
        reasons.append("黄金回撤超过7%，可以小额补仓")
    elif primary_drop <= -4:
        score += 20
        reasons.append("黄金出现有效回撤，先观察少量补")
    else:
        score += 5
        reasons.append("黄金回撤不深，不追高")

    if distance_ma60 is not None and distance_ma60 <= 0:
        score += 6
        reasons.append("黄金价格低于60日均线，短期热度降温")
    if distance_ma120 is not None and distance_ma120 <= 0:
        score += 6
        reasons.append("黄金价格低于120日均线，中期补仓条件改善")
    if distance_ma200 is not None:
        if distance_ma200 <= -6:
            score += 10
            reasons.append("黄金低于200日均线较多，长期折价更明显")
        elif distance_ma200 >= 10 and one_year is not None and one_year >= 20:
            score -= 16
            reasons.append("黄金仍高于200日均线较多且一年涨幅偏高，避免重仓追补")

    if own_return is not None:
        if own_return <= -8:
            score += 14
            reasons.append("你的黄金持仓浮亏超过8%，摊低成本价值更高")
        elif own_return <= -5:
            score += 10
            reasons.append("你的黄金持仓浮亏超过5%，允许稳健补一笔")
        elif own_return <= -3:
            score += 6
            reasons.append("你的黄金持仓处于小幅浮亏，可轻补")

    if daily_drop is not None:
        if daily_drop <= -3:
            score += 12
            reasons.append("基金单日净值下跌超过3%，但仍按上限分批")
        elif daily_drop <= -2:
            score += 8
            reasons.append("基金单日估值下跌超过2%，可触发小额补仓")

    mode = asset.get("strategyMode", "steady")
    if mode == "aggressive":
        score += 6
        reasons.append("进取模式会放大黄金补仓金额")
    elif mode == "conservative":
        score -= 8
        reasons.append("保守模式会减少黄金补仓金额")
    else:
        reasons.append("稳健模式控制黄金单次补仓上限")

    score = max(0, min(100, round(score)))
    zone = "只做定投"
    headline = "保持日定投"
    code = "DCA"
    extra_target = 0.0

    if score >= 80:
        zone = "深跌配置"
        headline = "补仓一笔"
        code = "BUY+"
        extra_target = 5000
    elif score >= 65:
        zone = "高性价比区"
        headline = "稳健补仓"
        code = "BUY"
        extra_target = 3500
    elif score >= 50:
        zone = "补仓区"
        headline = "小幅补仓"
        code = "BUY"
        extra_target = 2500
    elif score >= 38:
        zone = "轻补区"
        headline = "轻补一笔"
        code = "WATCH"
        extra_target = 1500
    elif score >= 30:
        zone = "观察区"
        headline = "可选小补"
        code = "WATCH"
        extra_target = 800

    if mode == "aggressive":
        extra_target *= 1.15
    elif mode == "conservative":
        extra_target *= 0.65

    today_bought = get_number(asset, "todayExtraBoughtCny")
    extra = max(0.0, extra_target - today_bought)
    extra = cap_amount(asset, extra, daily)
    total = daily + extra
    notify_min = get_number(asset, "notifyMinExtraCny", 800)
    should_notify = extra >= notify_min
    if today_bought > 0:
        reasons.append(f"今天已记录额外买入 {money(today_bought)}，提醒金额已自动扣减")

    return {
        "key": key,
        "label": asset.get("label", "黄金ETF"),
        "assetType": "gold",
        "fund": fund,
        "market": market,
        "position": pos,
        "score": score,
        "zone": zone,
        "headline": headline,
        "code": code,
        "baseBuy": round(daily, 2),
        "extraTarget": round(extra_target, 2),
        "todayExtraBought": round(today_bought, 2),
        "extraBuy": round(extra, 2),
        "totalBuy": round(total, 2),
        "shouldNotify": should_notify,
        "notifyMinExtra": notify_min,
        "reasons": reasons[:7],
    }


def evaluate_asset(key: str, asset: dict) -> dict:
    fund = fetch_fund_current(asset["fundCode"])
    market = market_stats(fetch_market_history(asset.get("marketSymbol", "^NDX")))
    if asset.get("assetType") == "gold":
        return evaluate_gold(key, asset, fund, market)
    return evaluate_nasdaq(key, asset, fund, market)


def notification_key(result: dict) -> str:
    fund_time = result["fund"].get("estimateTime") or result["fund"].get("navDate")
    return f"{result['key']}:{result['zone']}:{round(result['extraBuy'])}:{fund_time}:{result['market'].get('date')}"


def build_subject(notify_results: list[dict]) -> str:
    if not notify_results:
        return "资产买入提醒：今日无额外补仓"
    chunks = [f"{item['label']} {item['headline']} {money(item['extraBuy'])}" for item in notify_results]
    return "资产买入提醒：" + "；".join(chunks)


def build_body(results: list[dict], notify_results: list[dict]) -> str:
    lines = [
        "这是一条本地纪律提醒，不会自动交易。",
        "普通日定投不作为邮件触发条件；只有额外补仓达到阈值才提醒。",
        "",
    ]
    if notify_results:
        lines.append("需要关注的信号：")
        for item in notify_results:
            lines.append(f"- {item['label']}：{item['headline']}，建议额外补仓 {money(item['extraBuy'])}")
        lines.append("")
    else:
        lines.append("今日没有新的额外补仓提醒。")
        lines.append("")

    for item in results:
        fund = item["fund"]
        market = item["market"]
        pos = item["position"]
        lines.extend(
            [
                f"【{item['label']}】{item['zone']}｜安全分 {item['score']}/100｜信号 {item['code']}",
                f"日定投：{money(item['baseBuy'])}；目标额外：{money(item['extraTarget'])}；今日已补：{money(item['todayExtraBought'])}；还建议额外：{money(item['extraBuy'])}",
                f"基金：{fund['name']}({fund['code']})，当前估值/净值：{pos['currentNav']:.4f}，估值时间：{fund.get('estimateTime') or fund.get('navDate')}",
                f"持仓收益：{fmt_pct(pos.get('ownReturn'))}；较成本净值：{fmt_pct(pos.get('fromCostNav'))}；较参考锚点：{fmt_pct(pos.get('fromAnchorNav'))}",
                f"市场点位：{market['current']:.2f}，日期：{market['date']}；一年高点回撤：{fmt_pct(market.get('drawdown252'))}；三年高点回撤：{fmt_pct(market.get('drawdown756'))}；距200日均线：{fmt_pct(market.get('distanceToMa200'))}",
                "依据：" + "；".join(item["reasons"][:5]),
                "",
            ]
        )
    lines.append("下单前请再确认平台限购、溢价/汇率、现金流和个人风险承受能力。")
    return "\n".join(lines)


def main() -> int:
    config = load_json(CONFIG_PATH, {})
    assets = config.get("assets", {})
    state = load_json(STATE_PATH, {"lastKeys": {}})
    state.setdefault("lastKeys", {})
    results = []
    errors = []

    for key, asset in assets.items():
        if not asset.get("enabled", True):
            continue
        try:
            results.append(evaluate_asset(key, asset))
        except Exception as exc:
            errors.append({"key": key, "label": asset.get("label", key), "error": str(exc)})

    notify_results = []
    for result in results:
        key = notification_key(result)
        result["dedupeKey"] = key
        result["alreadyNotified"] = state["lastKeys"].get(result["key"]) == key
        if result["shouldNotify"] and not result["alreadyNotified"]:
            notify_results.append(result)

    max_alerts = int(config.get("global", {}).get("maxAlertsPerRun", 3) or 3)
    notify_results = notify_results[:max_alerts]

    if notify_results:
        for result in notify_results:
            state["lastKeys"][result["key"]] = result["dedupeKey"]
        state["lastAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
        save_json(STATE_PATH, state)

    output = {
        "checkedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "should_notify": bool(notify_results),
        "shouldNotify": bool(notify_results),
        "subject": build_subject(notify_results),
        "body": build_body(results, notify_results),
        "results": results,
        "notifyResults": notify_results,
        "errors": errors,
        "already_notified": any(item.get("alreadyNotified") for item in results),
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 10 if notify_results else 0


if __name__ == "__main__":
    raise SystemExit(main())
