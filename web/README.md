# 步数助手（个人版 Web）

这是 `mimotion` 的**个人版 Web 站点**：用 Zepp Life（原小米运动）账号密码登录，选择或输入 1–98000 的步数，复用仓库既有的 `util/zepp_helper.py` 逻辑提交步数。

> **仅供个人学习使用，非官方服务，存在账号风控风险。**
> 仅设计为在可信内网（如家庭 NAS 局域网）运行，**不要暴露到公网**；不要用于商业用途。本项目与 Zepp Life / 华米 / 小米官方无关。

## 功能范围

已实现：

- Zepp 账号登录：支持大陆手机号（自动补 `+86`）或邮箱（自动转小写）。
- 登录后选择/输入步数，范围 `1..98000`，提交到既有 Zepp 接口。
- `app_token` 失效时按链路自动刷新并持久化：
  1. `grant_app_token(login_token)`；
  2. `renew_login_token(login_token)` 后再 `grant_app_token`；
  3. 用保存的 `access_token` 重新 `grant_login_tokens`。
- 首次改步数时查询并缓存账号已绑定设备 ID（`get_user_device_id`），后续直接复用。
- 登录令牌使用 AES-256-GCM 加密后保存在本地 SQLite；**不保存密码**；退出登录删除该账号的令牌记录。
- 登录/改步数接口按客户端 IP 做进程内简单限流。
- 供 Myriad Tapp 调用的 RPC API（`POST /api/tapp/rpc`），共享 key + `X-Myriad-User` 鉴权、不透明会话、按 Myriad 用户限流；与浏览器 Cookie 会话互不影响。
- 移动优先的绿色单页界面（无外部 CDN / 字体 / 脚本）。

明确不包含：注册、找回密码、VIP/支付/会员、多用户后台、步数定时任务、对公网开放、与“支付宝/微信一键修改”相关的任何文案或功能。

## 目录结构

```text
web/
├── app.py              # FastAPI 应用、路由、安全中间件、限流、账号锁
├── config.py           # 环境变量加载与校验（启动时失败）
├── security.py         # 账号归一化、脱敏、AES-GCM 加解密
├── storage.py          # SQLite TokenStore
├── zepp_service.py     # 复用 util/zepp_helper.py 的封装与令牌刷新链
├── tapp_api.py         # Myriad Tapp RPC 处理器（共享 key、会话、按用户限流）
├── static/             # 本地单页：index.html / app.css / app.js / favicon.svg
├── tests/              # pytest 测试（不访问真实 Zepp）
├── requirements.txt    # 运行依赖
├── requirements-dev.txt# 测试依赖
├── Dockerfile
├── docker-compose.yml
├── .env.example
└── README.md
```

`web/zepp_service.py` 会把仓库根目录加入 `sys.path`，因此可以从仓库根启动并直接 `from util import zepp_helper`。Docker 镜像内 `WORKDIR /app`，`util` 与 `web` 会一起复制到 `/app`。

## 环境变量

| 变量 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- |
| `WEB_SECRET_KEY` | 是 | 无 | 32 字节 AES-256-GCM 密钥，支持 Base64 或 64 位 Hex；缺失/无效/长度错误时启动即失败 |
| `WEB_SESSION_SECRET` | 是 | 无 | Starlette SessionMiddleware 的 Cookie 签名密钥，至少 16 个字符，建议 32 字节随机 Hex；缺失时启动即失败 |
| `WEB_DB_PATH` | 否 | `data/mimotion.db` | SQLite 路径；相对路径固定相对仓库根目录解析；Docker 中由 compose 覆盖为 `/data/mimotion.db` |
| `WEB_COOKIE_SECURE` | 否 | `false` | 是否给会话 Cookie 加 `Secure`；纯 HTTP 内网保持 `false`，放在 HTTPS 反向代理后才设为 `true` |
| `WEB_HOST` | 否 | `0.0.0.0` | `python -m web.app` 的监听地址（uvicorn 命令行显式指定时以命令行为准） |
| `WEB_PORT` | 否 | `8788` | `python -m web.app` 的监听端口 |
| `WEB_TAPP_API_KEY` | 否 | 自动生成并读取 `<数据目录>/tapp_api.key` | Myriad Tapp 共享 key；设置后优先于 key 文件（去除首尾空白） |

生成两个密钥（**不要把真实值提交到仓库或发给别人**）：

```bash
# WEB_SECRET_KEY：32 字节 Base64
python3 -c "import secrets,base64; print(base64.b64encode(secrets.token_bytes(32)).decode())"

# WEB_SECRET_KEY 的另一种写法：64 位 Hex
python3 -c "import secrets; print(secrets.token_hex(32))"

# WEB_SESSION_SECRET：32 字节 Hex
python3 -c "import secrets; print(secrets.token_hex(32))"
```

修改 `WEB_SECRET_KEY` 后，旧密钥保存的令牌将无法解密，用户需要重新登录。

Myriad Tapp 共享 key（**不要把真实 key 写入仓库或提交**）：

- 优先读取环境变量 `WEB_TAPP_API_KEY`。
- 未设置时，在 `WEB_DB_PATH` 的父目录读取/生成 `tapp_api.key`（默认 `data/tapp_api.key`；fnOS 以 `/vol1/@appdata/mimotion/mimotion.db` 启动时即 `/vol1/@appdata/mimotion/tapp_api.key`；Docker 中为 `/data/tapp_api.key`）。
- 首次启动若文件不存在，会生成 `secrets.token_urlsafe(32)` 并以 `0600` 权限写入；已存在则读取并去除首尾空白；文件为空/不可读时启动失败。
- 该 key 不会出现在日志或接口响应中。检查权限可用：`ls -l <数据目录>/tapp_api.key`（应为 `-rw-------`，属主为运行服务的用户，如 `mimotion`）。在 Myriad 后台把同一个 key 配到该 Tapp 的 credential 中；轮换时同步更新 key 文件（或环境变量）与 Tapp credential，并重启服务。

## 本地运行

要求 Python 3.11+（Docker 镜像使用 3.12）。在仓库根目录执行：

```bash
python3 -m venv .venv-web
source .venv-web/bin/activate
pip install -r web/requirements-dev.txt

cp web/.env.example web/.env
# 编辑 web/.env，填入 WEB_SECRET_KEY、WEB_SESSION_SECRET

uvicorn web.app:app --host 0.0.0.0 --port 8788
```

`web/config.py` 会在本地开发时自动尝试加载 `web/.env`（不覆盖已有进程环境变量）。也可不用 `.env`，直接导出环境变量后启动。

启动后访问 `http://<本机或 NAS 的局域网 IP>:8788/`。健康检查：

```bash
curl -s http://127.0.0.1:8788/healthz
# {"ok":true}
```

也可以直接：

```bash
python3 -m web.app
```

## Docker Compose

`web/docker-compose.yml` 以仓库根为构建上下文，构建 `web/Dockerfile`：

```bash
cd web
cp .env.example .env
# 编辑 .env，填入两个密钥
docker compose up -d --build
```

- 端口映射：`8788:8788`。
- 数据卷：`web/data:/data`，数据库位于容器内 `/data/mimotion.db`。
- `env_file: .env` 加载密钥；`WEB_DB_PATH` 在 compose 中固定为 `/data/mimotion.db`。
- `restart: unless-stopped`。
- 镜像使用 `python:3.12-slim`，复制 `util` 与 `web`，`EXPOSE 8788`，`HEALTHCHECK` 请求 `/healthz`。
- **请勿把 `web/.env` 提交到 git**（已在 `.gitignore` 忽略）；`web/data` 同样不应提交。

> 限流计数、账号互斥锁都在单进程内存中，**不要**给 uvicorn 加 `--workers`。

## 安全设计

- **密钥与令牌**：`WEB_SECRET_KEY` 仅从环境变量读取；令牌载荷用 AES-256-GCM 加密（随机 nonce，AAD 绑定归一化账号键），数据库只存密文。密码只在登录请求的一次调用中使用，不写库、不写日志。
- **会话**：Starlette `SessionMiddleware`，Cookie 名 `mimotion_session`，`HttpOnly`、`SameSite=Lax`、`Max-Age` 30 天、`https_only` 由 `WEB_COOKIE_SECURE` 控制；Cookie 中只有归一化账号与登录时间，不含任何 token。
- **登出**：清除 session 并删除该账号的 SQLite 令牌记录。
- **CSRF 与响应头**：非只读 `/api` 请求若带 `Origin`，必须与请求 `Host` 同源（默认端口等价）；全局 `Content-Security-Policy` 只允许 `'self'` 脚本/样式等，`X-Frame-Options: DENY`、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`Permissions-Policy` 限制摄像头/麦克风/定位；所有 `/api` 响应 `Cache-Control: no-store`。
- **限流**：网页登录 5 次/分钟、改步数 10 次/分钟（按客户端 IP，进程内滑动窗口），超限返回 `429` 与 `Retry-After`。Tapp RPC 独立计数：login 按 Myriad 用户 5 次/分钟、step 按 Myriad 用户 20 次/分钟，超限返回 HTTP 200 + `rate_limited`；不影响网页路由的限流。
- **并发**：同一归一化账号的登录/改步数/登出使用互斥锁，避免并发刷新互相覆盖令牌。
- **上游安全修补**：`util/zepp_helper.py` 中原本会打印含 `app_token`/`token_info` 的完整响应，现已改为只打印 `result` / `error_code`；所有 `requests` 调用统一使用 15 秒超时。不改变上游 CLI / GitHub Actions 的调用参数与行为。
- **错误信息**：接口只返回固定、面向用户的安全文案（如“账号或密码错误…”“登录状态已失效，请重新登录”），不透传上游异常、响应或 token；`web/zepp_service.py` 还会对上游失败原因中的 token / user_id / 设备 ID 做 `***` 脱敏。
- **Tapp RPC 鉴权与会话**：先校验 `X-Mimotion-Key`（`hmac.compare_digest`）和非空的 `X-Myriad-User`，失败时不执行 action、不读取请求体。登录成功后生成随机不透明 session token，只把 SHA-256 哈希存入 `tapp_sessions` 表，TTL 7 天并绑定 `myriad_user`；`me`/`step`/`logout` 必须由同一 Myriad 用户发起，`me` 还会确认该账号的 Zepp 令牌记录仍存在（网页端退出后 Tapp 会话随之失效）。Tapp 响应同样带 no-store 与全局安全头；不新增 CORS；带跨源 `Origin` 的请求仍会被现有 `security_guard` 拒绝（Myriad 宿主调用不带 `Origin`）。

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/healthz` | 健康检查，返回 `{"ok":true}` |
| `GET` | `/api/me` | 未登录返回 401；已登录返回 `{"authenticated":true,"account":"138****8000"}` |
| `POST` | `/api/login` | 请求体 `{"account":"...","password":"..."}`；成功保存加密令牌并设置会话 Cookie，返回脱敏账号；失败返回 400/401/502 |
| `POST` | `/api/step` | 必须已登录；请求体 `{"step":20000}`（严格整数，1..98000）；成功返回 `{"ok":true,"step":20000,"message":"修改成功"}` |
| `POST` | `/api/logout` | 清会话并删除令牌记录，返回 `{"ok":true}` |

常见状态码：`401` 未登录或登录状态失效（重新登录）；`400` 参数不合法或账号格式不正确；`403` Origin 跨站；`429` 触发限流；`502` Zepp 上游暂时不可用或改步数失败；`500` 本地存储异常。

## Myriad Tapp RPC API

供 Myriad Tapp 页面通过宿主 `Tapp.api` 调用；Nginx 把 `/mimotion-tapp/api/rpc` 反向代理到本服务 `POST /api/tapp/rpc`。

请求：

```text
POST /api/tapp/rpc
Content-Type: application/json
X-Mimotion-Key: <共享 key，由 Myriad 从 Tapp credential 注入>
X-Myriad-User: <Myriad 用户 id，由宿主注入，页面不能控制>
```

```json
{"action":"login","account":"手机号或邮箱","password":"..."}
{"action":"me","session":"<opaque session token>"}
{"action":"step","session":"...","step":12345}
{"action":"logout","session":"..."}
```

**所有响应都是 HTTP 200 + JSON**（包括业务/鉴权/限流错误），由页面读取 `ok` / `code` / `message` 展示：

| action | 成功响应 | 失败 `code` |
| --- | --- | --- |
| `login` | `{"ok":true,"session":"...","account":"138****8000"}` | `invalid_request`、`invalid_account`、`login_failed`、`upstream_error`、`rate_limited`、`server_error` |
| `me` | `{"ok":true,"account":"138****8000"}` | `invalid_request`、`invalid_session` |
| `step` | `{"ok":true,"step":12345,"message":"修改成功"}` | `invalid_request`、`invalid_session`、`upstream_error`、`rate_limited` |
| `logout` | `{"ok":true}` | `invalid_request`、`invalid_session`、`server_error` |

通用失败形态：`{"ok":false,"code":"...","message":"..."}`。凭据缺失/错误或 `X-Myriad-User` 缺失统一返回 `{"ok":false,"code":"unauthorized","message":"Tapp API 凭据未配置或无效"}`；未知 action、多余/缺失字段、非 JSON、非法步数（只接受 `1..98000` 的整数，拒绝布尔值/字符串/小数）统一返回 `{"ok":false,"code":"invalid_request","message":"请求不合法"}`；过期/不存在/不属于当前 Myriad 用户的会话返回 `{"ok":false,"code":"invalid_session","message":"登录已失效，请重新登录"}`。`logout` 对未知或已过期 session 幂等返回 `{"ok":true}`（过期会话只清理自己的会话记录，不删除共享的 Zepp 令牌）；对有效会话仅删除当前 session 与该账号的 Zepp 令牌（与网页 `/api/logout` 一致；若多个 Tapp 会话共用同一 Zepp 账号，令牌删除后其余会话会在下次 `me` 时失效）。`step` 复用网页端同一套令牌刷新、绑定设备缓存与账号锁逻辑；密码/令牌不会写入数据库日志或出现在响应中。

## 测试

测试全部使用 mock 的 Zepp helper，不访问真实账号或网络：

```bash
# 在仓库根目录，已激活虚拟环境并安装 requirements-dev.txt
python -m pytest web/tests -q
```

覆盖范围包括：AES-GCM 加解密与篡改失败、账号归一化/脱敏、配置校验、SQLite 存取、登录/登出/会话、数据库与日志中不出现明文 token/密码、step 校验与成功/失败路径、`app_token` 失效刷新链（含 `renew_login_token` 与回退 `grant_login_tokens`）、设备 ID 缓存、限流 429 与 `Retry-After`、Origin 校验、CSP/安全头、静态前端无内联脚本/样式且无外部资源、上游 `zepp_helper.py` 安全修补（超时与日志脱敏）；以及 Tapp RPC 的 key 文件生成与 0600 权限、凭据/用户头校验、会话 TTL/归属/网页退出联动、非法输入不泄漏密码、`step` 复用令牌刷新链、logout 清除令牌与幂等、按 Myriad 用户限流。当前共 **173** 个测试（其中 Tapp API 69 个）。

## 上游复用说明

复用的核心函数（签名与行为保持不变）：

- `login_access_token(user, password) -> (access_token, msg)`
- `grant_login_tokens(access_token, device_id, is_phone) -> (login_token, app_token, user_id, msg)`
- `grant_app_token(login_token) -> (app_token, msg)`
- `check_app_token(app_token) -> (ok, msg)`
- `renew_login_token(login_token) -> (new_login_token, msg)`
- `get_user_device_id(app_token, userid) -> str | None`
- `post_fake_brand_data(step, app_token, userid, device_id=None) -> (ok, message)`

登录流程对齐上游 `MiMotionRunner`：邮箱转小写、大陆手机号加 `+86`；每次登录生成新的 `uuid4` 设备 ID；提交时使用 `post_fake_brand_data(str(step), app_token, user_id, device_id=bound_device_id)`。上游 `main.py` / GitHub Actions 的用法保持不变。

## 与参考站 arv7 的差异

设计只借鉴了绿色移动端卡片风格，没有复制参考站的业务或文案：

- 无支付、VIP、会员、品牌或“支付宝/微信一键修改”等误导性内容；仅有登录 + 改步数。
- 单页静态资源全部由本服务本地提供，不加载任何外部 CDN、字体、脚本或图片。
- 不保存支付信息，不收集除 Zepp 登录与步数之外的任何数据；登录令牌加密存储且可退出删除。

## 运维与排障

- **启动即失败**：检查 `WEB_SECRET_KEY` 是否为 32 字节（Base64/Hex）以及 `WEB_SESSION_SECRET` 是否至少 16 字符；错误日志不会打印密钥内容。
- **401 “登录状态已失效”**：令牌刷新链全部失败，或本地记录被删除/密钥变更；重新登录即可。
- **改步数失败 502**：上游接口异常、响应失败或网络不可达；页面会显示简短原因，详细内容不会包含 token。
- **`WEB_COOKIE_SECURE=true` 后无法保持登录**：纯 HTTP 访问时浏览器不会回传 `Secure` Cookie；内网 HTTP 请保持 `false`，或改走 HTTPS 反向代理。
- **测试环境**：`web/config.py` 允许测试直接构造 `Settings` 与 `create_app(settings=...)`，不会因导入 `web.app` 就读取环境变量；进程实际启动时（uvicorn 访问 `app` 属性）才会执行配置校验。
