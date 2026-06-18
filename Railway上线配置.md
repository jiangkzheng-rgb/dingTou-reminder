# Railway 上线配置

我建议优先用 Railway Hobby 档，适合这个提醒网站：

- 成本低，月最低约 5 美元。
- 支持 Python 后端。
- 可以挂载 Volume，把用户账号和参数保存到 `/data/online_users.db`。
- 自动给 HTTPS 网址，别人可以直接访问。

## 1. 上传代码

把 `qqq_fund_reminder_online_deploy.zip` 解压后上传到 GitHub 私有仓库，或用 Railway CLI 上传。

## 2. Railway 新建项目

在 Railway 创建 New Project，选择 Deploy from GitHub repo。

项目会自动识别：

- `Dockerfile`
- `railway.json`
- `requirements.txt`

## 3. 设置环境变量

在 Variables 里添加：

```text
SECRET_KEY=换成一串很长的随机字符
QQQ_REMINDER_DB=/data/online_users.db
```

`SECRET_KEY` 不能用默认值，建议至少 32 个字符。

## 4. 添加持久化存储

在 Railway 项目里添加 Volume：

```text
Mount Path: /data
```

这样用户注册信息、每个人保存的参数都会存在 `/data/online_users.db`，重新部署也不会丢。

## 5. 启动命令

Dockerfile 已经写好，不需要额外填写启动命令。

如果平台要求手动填：

```text
python online_app.py
```

## 6. 访问网站

部署完成后，Railway 会给一个 HTTPS 地址。打开后会进入登录页，用户可以注册账号，然后各自配置纳指和黄金参数。

## 注意

当前版本适合小范围使用。用户很多时，建议以后把 SQLite 升级成 PostgreSQL。
