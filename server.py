#!/usr/bin/env python3
from __future__ import annotations

import json
import re
import time
from datetime import date, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
HOST = "127.0.0.1"
PORT = 8765


def read_url(url: str, headers: dict[str, str] | None = None, timeout: int = 20) -> str:
    request = Request(url, headers=headers or {"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="replace")


def fund_current(code: str) -> dict:
    text = read_url(f"https://fundgz.1234567.com.cn/js/{code}.js?rt={int(time.time() * 1000)}")
    match = re.search(r"jsonpgz\((.*)\);?$", text.strip())
    if not match:
        raise RuntimeError("基金实时估值接口返回异常")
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


def fund_history(code: str, days: int) -> list[dict]:
    cutoff = date.today() - timedelta(days=days)
    rows = []
    page_index = 1
    total_count = None
    headers = {"User-Agent": "Mozilla/5.0", "Referer": "https://fundf10.eastmoney.com/"}

    while page_index <= 180:
        url = f"https://api.fund.eastmoney.com/f10/lsjz?fundCode={code}&pageIndex={page_index}&pageSize=30"
        raw = json.loads(read_url(url, headers=headers))
        data = raw.get("Data") or {}
        page_rows = data.get("LSJZList") or []
        if total_count is None:
            total_count = int(raw.get("TotalCount") or data.get("TotalCount") or 0)
        if not page_rows:
            break
        rows.extend(page_rows)
        oldest = date.fromisoformat(page_rows[-1]["FSRQ"])
        if oldest < cutoff:
            break
        if total_count and len(rows) >= total_count:
            break
        page_index += 1

    points = []
    for item in rows:
        d = date.fromisoformat(item["FSRQ"])
        if d < cutoff:
            continue
        points.append(
            {
                "date": item["FSRQ"],
                "value": float(item["DWJZ"]),
                "changePercent": float(item["JZZZL"]) if item.get("JZZZL") not in (None, "", "--") else None,
            }
        )
    return list(reversed(points))


def market_history(symbol: str, days: int) -> list[dict]:
    end = int(time.time())
    start = end - (days + 10) * 86400
    encoded = quote(symbol, safe="")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?period1={start}&period2={end}&interval=1d"
    raw = json.loads(read_url(url, timeout=30))
    result = raw["chart"]["result"][0]
    timestamps = result.get("timestamp", [])
    quote_data = result["indicators"]["quote"][0]
    closes = quote_data.get("close", [])
    cutoff = date.today() - timedelta(days=days)
    points = []

    for ts, close in zip(timestamps, closes):
        if close is None:
            continue
        d = date.fromtimestamp(ts)
        if d < cutoff:
            continue
        points.append({"date": d.isoformat(), "value": float(close)})
    return points


def read_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def write_config(data: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def send_json(self, data: object, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_json({"ok": True})

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        try:
            if parsed.path == "/api/config":
                self.send_json(read_config())
                return
            if parsed.path == "/api/fund/current":
                self.send_json(fund_current(params.get("code", ["021000"])[0]))
                return
            if parsed.path == "/api/fund/history":
                code = params.get("code", ["021000"])[0]
                days = int(params.get("days", ["365"])[0])
                self.send_json(fund_history(code, days))
                return
            if parsed.path == "/api/market/history":
                symbol = params.get("symbol", ["^NDX"])[0]
                days = int(params.get("days", ["365"])[0])
                self.send_json(market_history(symbol, days))
                return
            if parsed.path == "/api/nasdaq/history":
                days = int(params.get("days", ["365"])[0])
                self.send_json(market_history("^NDX", days))
                return
            if parsed.path == "/api/gold/history":
                days = int(params.get("days", ["365"])[0])
                self.send_json(market_history("GC=F", days))
                return
        except Exception as exc:
            self.send_json({"error": str(exc)}, status=500)
            return
        super().do_GET()

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/api/config":
            self.send_json({"error": "not found"}, status=404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8")
            data = json.loads(raw_body)
            write_config(data)
            self.send_json({"ok": True})
        except Exception as exc:
            self.send_json({"error": str(exc)}, status=500)


if __name__ == "__main__":
    print(f"买入提醒器已启动：http://{HOST}:{PORT}/index.html")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
