#!/usr/bin/env python3
from __future__ import annotations

import json
import hmac
import os
import sqlite3
import time
from functools import wraps
from pathlib import Path

from flask import Flask, jsonify, redirect, request, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash

from server import fund_current, fund_history, market_history


ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("QQQ_REMINDER_DB", ROOT / "online_users.db"))
DATABASE_URL = os.getenv("DATABASE_URL", "")
USE_POSTGRES = DATABASE_URL.startswith(("postgres://", "postgresql://"))

if USE_POSTGRES:
    import psycopg
    from psycopg.rows import dict_row

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "change-this-secret-key-before-public-deploy")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)


PUBLIC_DEFAULT_CONFIG = {
    "version": 6,
    "global": {"cooldownHours": 20, "maxAlertsPerRun": 3, "notifyConsole": True, "notifyLogFile": True},
    "assets": {
        "nasdaq": {
            "enabled": True,
            "assetType": "nasdaq",
            "label": "纳指100",
            "fundCode": "021000",
            "fundName": "南方纳斯达克100指数发起(QDII)I",
            "marketSymbol": "^NDX",
            "marketLabel": "Nasdaq-100 Index",
            "strategyMode": "steady",
            "currentPositionValueCny": 0,
            "currentPositionCostCny": 0,
            "averageCostNav": 0,
            "anchorNav": 2.274,
            "cashToDeployCny": 500000,
            "dailyInvestmentCny": 300,
            "targetDeployMonths": 18,
            "reserveCashPercent": 20,
            "maxSingleExtraBuyCny": 25000,
            "todayExtraBoughtCny": 0,
            "notifyMinExtraCny": 3000,
            "notifyOnBaseBuy": False,
        },
        "gold": {
            "enabled": True,
            "assetType": "gold",
            "label": "黄金ETF",
            "fundCode": "002611",
            "fundName": "博时黄金ETF联接C",
            "marketSymbol": "GC=F",
            "marketLabel": "COMEX黄金期货",
            "strategyMode": "steady",
            "currentPositionValueCny": 0,
            "currentPositionCostCny": 0,
            "averageCostNav": 0,
            "anchorNav": 3.06,
            "cashToDeployCny": 50000,
            "dailyInvestmentCny": 400,
            "targetDeployMonths": 12,
            "reserveCashPercent": 30,
            "maxSingleExtraBuyCny": 5000,
            "todayExtraBoughtCny": 0,
            "notifyMinExtraCny": 800,
            "notifyOnBaseBuy": False,
        },
    },
}


LOGIN_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>登录 - 资产买入提醒台</title>
  <style>
    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100vh;
      display: grid;
      place-items: center;
      padding: 22px;
      color: #272342;
      background:
        radial-gradient(ellipse at 12% 8%, rgba(255, 93, 164, 0.20), transparent 34%),
        radial-gradient(ellipse at 85% 12%, rgba(93, 114, 244, 0.24), transparent 38%),
        linear-gradient(180deg, #fffafe 0%, #f7f8ff 48%, #ffffff 100%);
      font-family: "Microsoft YaHei", "PingFang SC", sans-serif;
    }
    .card {
      width: min(440px, 100%);
      border: 1px solid rgba(255,255,255,.8);
      border-radius: 18px;
      padding: 28px;
      background: rgba(255,255,255,.82);
      box-shadow: 0 26px 70px rgba(82,73,170,.14);
    }
    h1 { margin: 0 0 8px; font-size: 34px; letter-spacing: -0.04em; }
    p { margin: 0 0 22px; color: #77728d; line-height: 1.65; }
    label { display: grid; gap: 8px; margin-bottom: 14px; font-weight: 700; }
    input {
      width: 100%;
      min-height: 48px;
      border: 1px solid rgba(106,96,180,.18);
      border-radius: 12px;
      padding: 12px 14px;
      font: inherit;
      outline: none;
    }
    input:focus { border-color: #5d72f4; box-shadow: 0 0 0 4px rgba(93,114,244,.12); }
    button {
      width: 100%;
      min-height: 48px;
      border: 0;
      border-radius: 12px;
      color: white;
      background: linear-gradient(135deg, #20365f, #5d72f4);
      font: inherit;
      font-weight: 800;
      cursor: pointer;
    }
    .switch { margin-top: 14px; text-align: center; color: #77728d; }
    .switch button {
      width: auto;
      min-height: 0;
      padding: 0;
      background: transparent;
      color: #5d72f4;
    }
    .msg { min-height: 24px; margin-top: 12px; color: #ff5577; }
  </style>
</head>
<body>
  <section class="card">
    <h1 id="title">登录</h1>
    <p>登录后每个人都有独立参数。网站只做提醒和分析，不自动交易。</p>
    <form id="form">
      <label>账号<input id="username" autocomplete="username" required /></label>
      <label>密码<input id="password" type="password" autocomplete="current-password" required /></label>
      <button type="submit" id="submitBtn">登录</button>
    </form>
    <div class="switch"><span id="switchText">还没有账号？</span><button type="button" id="switchBtn">注册</button></div>
    <div class="msg" id="msg"></div>
  </section>
  <script>
    let mode = "login";
    const $ = id => document.getElementById(id);
    $("switchBtn").onclick = () => {
      mode = mode === "login" ? "register" : "login";
      $("title").textContent = mode === "login" ? "登录" : "注册";
      $("submitBtn").textContent = mode === "login" ? "登录" : "注册";
      $("switchText").textContent = mode === "login" ? "还没有账号？" : "已有账号？";
      $("switchBtn").textContent = mode === "login" ? "注册" : "登录";
      $("msg").textContent = "";
    };
    $("form").onsubmit = async (event) => {
      event.preventDefault();
      $("msg").textContent = "";
      const response = await fetch(`/api/${mode}`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({username: $("username").value, password: $("password").value})
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        $("msg").textContent = data.error || "操作失败";
        return;
      }
      location.href = "/index.html";
    };
  </script>
</body>
</html>"""


def placeholder() -> str:
    return "%s" if USE_POSTGRES else "?"


def db():
    if USE_POSTGRES:
        return psycopg.connect(DATABASE_URL, row_factory=dict_row)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    user_id_type = "SERIAL PRIMARY KEY" if USE_POSTGRES else "INTEGER PRIMARY KEY AUTOINCREMENT"
    with db() as conn:
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS users (
              id {user_id_type},
              username TEXT NOT NULL UNIQUE,
              password_hash TEXT NOT NULL,
              created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_configs (
              user_id INTEGER PRIMARY KEY,
              config_json TEXT NOT NULL,
              updated_at INTEGER NOT NULL,
              FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """
        )


def current_user_id() -> int | None:
    uid = session.get("user_id")
    return int(uid) if uid else None


def require_login(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user_id():
            if request.path.startswith("/api/"):
                return jsonify({"error": "请先登录"}), 401
            return redirect("/login")
        return view(*args, **kwargs)

    return wrapped


def require_admin(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("admin_ok"):
            if request.path.startswith("/api/admin/"):
                return jsonify({"error": "请先登录后台"}), 401
            return redirect("/admin")
        return view(*args, **kwargs)

    return wrapped


def get_user_config(user_id: int) -> dict:
    ph = placeholder()
    with db() as conn:
        row = conn.execute(f"SELECT config_json FROM user_configs WHERE user_id = {ph}", (user_id,)).fetchone()
    if not row:
        return json.loads(json.dumps(PUBLIC_DEFAULT_CONFIG, ensure_ascii=False))
    return json.loads(row["config_json"])


def list_users() -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            """
            SELECT
              users.id,
              users.username,
              users.created_at,
              user_configs.updated_at,
              user_configs.config_json
            FROM users
            LEFT JOIN user_configs ON user_configs.user_id = users.id
            ORDER BY users.created_at DESC
            """
        ).fetchall()
    result = []
    for row in rows:
        config = json.loads(row["config_json"]) if row["config_json"] else {}
        result.append(
            {
                "id": int(row["id"]),
                "username": row["username"],
                "createdAt": int(row["created_at"] or 0),
                "updatedAt": int(row["updated_at"] or 0),
                "config": config,
            }
        )
    return result


def delete_user(user_id: int) -> None:
    ph = placeholder()
    with db() as conn:
        conn.execute(f"DELETE FROM user_configs WHERE user_id = {ph}", (user_id,))
        conn.execute(f"DELETE FROM users WHERE id = {ph}", (user_id,))


def save_user_config(user_id: int, config: dict) -> None:
    payload = json.dumps(config, ensure_ascii=False)
    ph = placeholder()
    with db() as conn:
        conn.execute(
            f"""
            INSERT INTO user_configs(user_id, config_json, updated_at)
            VALUES ({ph}, {ph}, {ph})
            ON CONFLICT(user_id) DO UPDATE SET
              config_json = excluded.config_json,
              updated_at = excluded.updated_at
            """,
            (user_id, payload, int(time.time())),
        )


@app.get("/login")
def login_page():
    if current_user_id():
        return redirect("/index.html")
    return send_from_directory(ROOT, "login.html")


@app.get("/admin")
def admin_page():
    return send_from_directory(ROOT, "admin.html")


@app.post("/api/admin/login")
def api_admin_login():
    expected = os.getenv("ADMIN_PASSWORD", "")
    if not expected:
        return jsonify({"error": "后台未启用，请先在环境变量里设置 ADMIN_PASSWORD"}), 503
    data = request.get_json(silent=True) or {}
    password = str(data.get("password", ""))
    if not hmac.compare_digest(password, expected):
        return jsonify({"error": "管理员密码不正确"}), 401
    session["admin_ok"] = True
    return jsonify({"ok": True})


@app.post("/api/admin/logout")
def api_admin_logout():
    session.pop("admin_ok", None)
    return jsonify({"ok": True})


@app.get("/api/admin/users")
@require_admin
def api_admin_users():
    return jsonify({"users": list_users()})


@app.delete("/api/admin/users/<int:user_id>")
@require_admin
def api_admin_delete_user(user_id: int):
    delete_user(user_id)
    if current_user_id() == user_id:
        session.pop("user_id", None)
        session.pop("username", None)
    return jsonify({"ok": True})


@app.post("/api/register")
def api_register():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    if len(username) < 3:
        return jsonify({"error": "账号至少3个字符"}), 400
    if len(password) < 6:
        return jsonify({"error": "密码至少6位"}), 400
    try:
        with db() as conn:
            if USE_POSTGRES:
                row = conn.execute(
                    "INSERT INTO users(username, password_hash, created_at) VALUES (%s, %s, %s) RETURNING id",
                    (username, generate_password_hash(password), int(time.time())),
                ).fetchone()
                user_id = int(row["id"])
            else:
                cur = conn.execute(
                    "INSERT INTO users(username, password_hash, created_at) VALUES (?, ?, ?)",
                    (username, generate_password_hash(password), int(time.time())),
                )
                user_id = int(cur.lastrowid)
        save_user_config(user_id, PUBLIC_DEFAULT_CONFIG)
        session["user_id"] = user_id
        session["username"] = username
        return jsonify({"ok": True, "username": username})
    except (sqlite3.IntegrityError, Exception) as exc:
        if USE_POSTGRES and exc.__class__.__name__ != "UniqueViolation":
            raise
        return jsonify({"error": "账号已存在"}), 409


@app.post("/api/login")
def api_login():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    ph = placeholder()
    with db() as conn:
        row = conn.execute(f"SELECT * FROM users WHERE username = {ph}", (username,)).fetchone()
    if not row or not check_password_hash(row["password_hash"], password):
        return jsonify({"error": "账号或密码不正确"}), 401
    session["user_id"] = int(row["id"])
    session["username"] = row["username"]
    return jsonify({"ok": True, "username": row["username"]})


@app.post("/api/logout")
def api_logout():
    session.clear()
    return jsonify({"ok": True})


@app.get("/api/me")
def api_me():
    if not current_user_id():
        return jsonify({"loggedIn": False}), 401
    return jsonify({"loggedIn": True, "username": session.get("username", "")})


@app.get("/")
@app.get("/index.html")
@require_login
def index_page():
    return send_from_directory(ROOT, "index.html")


@app.get("/api/config")
@require_login
def api_get_config():
    return jsonify(get_user_config(current_user_id()))


@app.post("/api/config")
@require_login
def api_save_config():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "参数格式不正确"}), 400
    save_user_config(current_user_id(), data)
    return jsonify({"ok": True})


@app.get("/api/fund/current")
@require_login
def api_fund_current():
    return jsonify(fund_current(request.args.get("code", "021000")))


@app.get("/api/fund/history")
@require_login
def api_fund_history():
    code = request.args.get("code", "021000")
    days = int(request.args.get("days", "365"))
    return jsonify(fund_history(code, days))


@app.get("/api/market/history")
@require_login
def api_market_history():
    symbol = request.args.get("symbol", "^NDX")
    days = int(request.args.get("days", "365"))
    return jsonify(market_history(symbol, days))


@app.get("/health")
def health():
    return jsonify({"ok": True})


init_db()


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8765"))
    app.run(host="0.0.0.0", port=port)
