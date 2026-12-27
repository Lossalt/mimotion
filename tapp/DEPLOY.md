# 步数助手 Myriad Tapp 部署说明

本文说明如何把「步数助手」Myriad Tapp（`cc.cjsy.mimotion`，0.2.1）部署到 Myriad 站点，重点解释 **`mimotionKey`（步数助手 API 凭据）从哪里来、在哪里查看、怎么轮换**，以及 0.2.1 升级后必须重新保存一次凭据。

相关文档：[Tapp 说明](README.md) · [Web 后端说明](../web/README.md) · [fnOS FPK 打包说明](../fpk/README.md) · [项目 README](../README.md)

## 1. 架构与路径

```text
Myriad 页面 /tapp/run/cc.cjsy.mimotion（Tapp 沙箱）
  │  页面只调用 Tapp.api("rpc", ...)
  ▼
Myriad 宿主（按 manifest.apis.rpc 发起 HTTP 请求，并注入凭据与用户头）
  │  POST https://cjsy.cc/mimotion-tapp/api/rpc
  │  X-Mimotion-Key: <mimotionKey 凭据>   X-Myriad-User: <user.id>
  ▼
cjsy.cc 反向代理：/mimotion-tapp/api/ → 内网 FPK 后端 <NAS 地址>:50087/api/tapp/
  ▼
步数助手 Web 后端（fnOS FPK 应用，uvicorn web.app:app）
  │  POST /api/tapp/rpc：web/tapp_api.py 校验共享 key 与 Myriad 用户，再调用 Zepp 流程
  ▼
Zepp Life 上游接口
```

- **Tapp**：id `cc.cjsy.mimotion`，0.2.1；安装包为 `tapp/dist/cc.cjsy.mimotion.tapp`（42,993 字节，SHA-256 `9463a842b7d60e1be2f1b43a90094e0b364888ec992bf9a8a5b7494bbfd77eb8`）。
- **Tapp 请求约定**（`tapp/manifest.json`）：
  - `apis.rpc` 声明 `endpoint: https://cjsy.cc/mimotion-tapp/api/rpc`、`method: POST`、`access: public`（0.2.1 起；0.2.0 及更早为 `protected`）。`public` 表示未登录 Myriad 的游客也可调用，但请求仍由 Myriad 宿主按站点权限发起，普通用户与游客都需要站点开启 `network:fetch`。
  - credential 键名 `mimotionKey`（界面显示「步数助手 API 凭据」）；宿主以请求头 `X-Mimotion-Key` 传给后端。
  - 宿主同时注入 `X-Myriad-User: {{user.id}}`；未登录 Myriad 的游客由宿主提供稳定的负数 `user.id`，清除 Myriad cookie 后会换新身份。页面代码不能控制这两个请求头。
- **Tapp 权限**：`network:fetch`（`manifest.apis.rpc` 发起 HTTP 必需；`access: public` 不豁免该权限）、`storage:read`、`storage:write`（写会话必需）。本版 Tapp 已使用真实的 `network:fetch` 与 `storage:read` / `storage:write` 权限：页面通过 `Tapp.api("rpc", ...)` 调后端，通过 `Tapp.storage` 保存/恢复登录会话；密码只在登录请求中使用，不写入存储。
- **后端**：fnOS FPK 应用「步数助手」，本部署实际监听 **50087** 端口。端口在安装时填写，保存在 `/vol1/@appconf/mimotion/port`；FPK 默认值是 8789，所以**必须让反向代理指向实际安装端口**。Tapp RPC 路由是后端已有的 `POST /api/tapp/rpc`。
- **公网入口**：`https://cjsy.cc/mimotion-tapp/api/rpc`；Myriad 站点的反向代理把 `/mimotion-tapp/api/` 映射到内网 FPK 的 `/api/tapp/`（本部署即 `http://<NAS 地址>:50087/api/tapp/`）。反代只负责转发，**不注入** `X-Mimotion-Key`——该请求头由 Myriad 宿主根据 Tapp 凭据注入。
- **反向代理范围**：只需要把 API 子路径 `/mimotion-tapp/api/` 暴露到公网 Myriad 站点；Web 登录页面仍应只在可信内网访问，不要把整个步数助手端口暴露公网。参考配置（按你的站点实际环境调整）：

  ```nginx
  location /mimotion-tapp/api/ {
      proxy_pass http://127.0.0.1:50087/api/tapp/;
  }
  ```

- 如果部署在其它域名/路径，必须同步修改 `tapp/manifest.json` 里的 `apis.rpc.endpoint` 并重新打包 Tapp；否则 Tapp 仍会请求 `cjsy.cc`。

## 2. API 凭据（`mimotionKey`）从哪里来

### 2.1 它是什么

- 它是 **Myriad 与步数助手后端之间的共享密钥**，只用于 Myriad 宿主调用后端 RPC 时携带 `X-Mimotion-Key`，后端用常量时间比较（`web/tapp_api.py` 的 `_keys_match`，`hmac.compare_digest`）校验它。
- 它**不是** Myriad 登录密码，**不是** Zepp Life 账号密码，也**不是** Myriad 自动签发的 user token。它不绑定某个 Myriad 用户；后端用宿主注入的 `X-Myriad-User` 区分用户，key 只用来确认请求来自配置了该凭据的 Tapp。
- 它不需要、也不应该出现在 Tapp 页面代码里：Myriad 在服务端从 Tapp 详情页的凭据配置注入请求头。
- 任何同时拿到该 key 与 RPC 地址的人都能以任意 `X-Myriad-User` 调用后端，因此必须按密钥保管：不要写入仓库、README、截图、聊天记录或前端代码。

### 2.2 后端如何得到它

后端启动时由 `web/config.py` 决定使用的 key，优先级如下：

1. **环境变量 `WEB_TAPP_API_KEY`**（去掉首尾空白后非空即生效）。
2. 未设置或为空时，读取**数据库文件所在目录**下的 `tapp_api.key`：
   - 路径 = `WEB_DB_PATH` 的父目录 + `/tapp_api.key`；`web/config.py` 中对应 `default_tapp_api_key_path(db_path)`。
   - 文件已存在：读取并去掉首尾空白。
   - 文件不存在：**自动生成** `secrets.token_urlsafe(32)`（32 字节随机数，43 个 URL-safe 字符），以 `0600` 权限写入，文件内容为裸 key（无换行，便于 `cat` 直接使用）。
   - 文件存在但为空，或文件/目录不可读、不可写：启动失败并报配置错误（错误信息不包含 key 值）；空文件不会被静默覆盖，需要人工删除后重启以重新生成。
3. 该 key 不会出现在日志、接口响应或配置对象的 repr 中。

各部署方式下的实际位置：

| 运行方式 | `WEB_DB_PATH` | 默认 key 文件 |
| --- | --- | --- |
| 本地/源码运行（在仓库根启动） | `data/mimotion.db` | `<仓库根>/data/tapp_api.key` |
| Docker Compose（`web/docker-compose.yml`） | `/data/mimotion.db` | `/data/tapp_api.key` |
| fnOS FPK 应用 | `/vol{n}/@appdata/mimotion/mimotion.db` | `/vol{n}/@appdata/mimotion/tapp_api.key`；本部署为 `/vol1/@appdata/mimotion/tapp_api.key` |

注意：fnOS FPK 的启动脚本（`fpk/cmd/main`）目前只从 `app.env` 读取并导出 `WEB_SECRET_KEY`、`WEB_SESSION_SECRET`，不会把 `app.env` 里的 `WEB_TAPP_API_KEY` 传给 uvicorn。因此 **FPK 部署请使用 `tapp_api.key` 文件**；环境变量方式适用于 Docker Compose、本地运行或你自己改过的启动方式。如果你通过环境变量覆盖，请确认启动脚本确实把它传给了 uvicorn。

查看 key（在服务器上以运行服务的用户或 root 执行；输出就是凭据值，**不要复制到仓库、日志、聊天或公开页面**）：

```bash
# 确认权限：应为 -rw-------（0600），属主为运行服务的用户
sudo ls -l /vol1/@appdata/mimotion/tapp_api.key

# 查看 key 值（仅限在服务器终端/私有部署记录中使用）
sudo cat /vol1/@appdata/mimotion/tapp_api.key
```

### 2.3 本次 cjsy.cc 部署的 key

- 本次部署的 key 是**部署时预先生成并放到服务器** `/vol1/@appdata/mimotion/tapp_api.key` 的，不是 Myriad 现场签发的；它和 Myriad 中 `https://cjsy.cc/tapp/detail/cc.cjsy.mimotion` →「API 凭据」→「步数助手 API 凭据」里填的值是**同一个**。因此不需要自己猜 key，也不需要临时重新生成。
- 需要再次拿到它时：
  1. 登录服务器，用上面的 `sudo cat /vol1/@appdata/mimotion/tapp_api.key` 查看（最直接）；
  2. 或查看部署者另存的私有部署记录（不在本仓库内，也不随仓库分发）。
- Myriad 详情页保存后只显示「已配置（值不可读取）」，**不会回显 key**，不能从页面取回。
- 如果误删 key 文件并重启服务，后端会生成新 key，旧 Myriad 凭据随之失效；此时必须立刻把新值更新到 Tapp 详情页。

### 2.4 轮换 key

1. 生成新 key：

   ```bash
   NEW_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
   ```

2. 更新后端（二选一）：
   - **FPK/文件方式（本部署推荐）**：替换 key 文件并保持 `0600`：

     ```bash
     sudo sh -c 'umask 077; printf "%s" "$1" > /vol1/@appdata/mimotion/tapp_api.key' sh "$NEW_KEY"
     sudo ls -l /vol1/@appdata/mimotion/tapp_api.key   # 应为 -rw-------
     ```

   - **环境变量方式**（Docker Compose / 本地 / 自定义启动）：把 `WEB_TAPP_API_KEY=<新 key>` 写入对应环境（如 `web/.env` 或进程环境），并确认启动时传递给了 uvicorn。

   不要写进任何公开文档或仓库文件。

3. **重启步数助手后端**：
   - fnOS：在应用中心重启「步数助手」（或用应用目录下的 `cmd/main stop` / `cmd/main start`）；
   - Docker：`cd web && docker compose restart`；
   - 本地：重启 uvicorn 进程。

4. **立即**打开 Myriad 的 Tapp 详情页，把「步数助手 API 凭据」更新为**同一个新值**并保存。

5. 打开 `/tapp/run/cc.cjsy.mimotion`，重新登录验证。

注意：

- 第 3 步之后、第 4 步之前，Tapp 会返回 `unauthorized`（页面提示「Tapp API 凭据未配置或无效…」），这是换 key 过程中的正常窗口，更新凭据后恢复。
- **只改后端 key 而不同步 Myriad 凭据**（或反过来）会让 Tapp 持续报「凭据未配置或无效」；如果改的是 key 文件，页面同样会显示该提示。
- 只轮换共享 key 不会让已登录的 Zepp 会话失效；但如果你同时更换了 `WEB_SECRET_KEY`，数据库里已保存的 Zepp 令牌将无法解密，用户需要重新登录。

## 3. 升级到 0.2.1（重要：升级后必须重新保存 `mimotionKey`）

0.2.1 只改 `tapp/manifest.json`：`apis.rpc.access` 由 `protected` 改为 `public`，`version` 升为 `0.2.1`；页面、后端、反向代理与 FPK 都不需要改动。

- **游客也可调用**：0.2.1 起，未登录 Myriad 的游客打开 Tapp 也能调用 RPC API；宿主为游客提供稳定的负数 `user.id`，并照常注入 `mimotionKey`。游客清除 Myriad cookie 后会换一个新身份。普通用户与游客都仍需站点开启 `network:fetch`；持久保存登录会话仍需 `storage:write`。
- **安装方式不变**：仍由管理员在 `https://cjsy.cc/tapp` 以公开方式安装 0.2.1 包；凭据仍由管理员在详情页统一配置一次。
- **为什么必须重存凭据**：`access` 参与 API 凭据绑定指纹。升级到 0.2.1 后，宿主会把旧凭据标记为需要重新授权（`needs_reauthorization`）；此时**普通用户与游客都会在宿主侧失败，页面同样显示「无法连接服务，请稍后重试」**。凭据值不变，仍是 `/vol1/@appdata/mimotion/tapp_api.key` 里的同一把 key。

**升级顺序：**

1. 安装/更新 Tapp 包：管理员打开 `https://cjsy.cc/tapp` →「手动安装」，选择并上传新的 `tapp/dist/cc.cjsy.mimotion.tapp`（0.2.1），确认权限并完成更新（保持公开安装）。
2. 重新保存凭据：打开 `https://cjsy.cc/tapp/detail/cc.cjsy.mimotion` →「API 凭据」→「步数助手 API 凭据」→ 点击「配置」，填入与 `/vol1/@appdata/mimotion/tapp_api.key` 相同的 key 并**保存**（保存后应显示「已配置（值不可读取）」）。
3. 确认站点权限：`https://cjsy.cc/config` →「权限管理」→「普通用户权限下放」中「网络请求」（`network:fetch`）保持开启；需要刷新后保留会话时也保持「写入本地存储」（`storage:write`）开启。
4. 测试普通用户：用普通用户账号打开 `https://cjsy.cc/tapp/run/cc.cjsy.mimotion`，登录 Zepp 并测试改步数。
5. 测试游客：退出 Myriad 登录（或使用无痕窗口）再次打开同一地址，确认游客也能登录 Zepp 并改步数。

> **备用排查**：若升级并重存后游客仍显示「无法连接服务」，请检查宿主的 `needs_reauthorization` 状态是否已清除、实际请求头 `X-Myriad-User` 是否为宿主渲染的 `user.id`（游客为负数），以及站点 `network:fetch` 是否对游客生效。本次修复不需要修改后端。

## 4. 一次性部署步骤

前置条件：步数助手后端已部署并能访问；已按实际端口配置 `/mimotion-tapp/api/` 到 `/api/tapp/` 的反向代理。

先确认后端端口与健康状态（在服务器上执行）：

```bash
cat /vol1/@appconf/mimotion/port    # 本部署为 50087
curl -s http://127.0.0.1:50087/healthz   # 应返回 {"ok":true}
```

### 步骤 1：开启普通用户权限

1. 管理员登录 `https://cjsy.cc`。
2. 打开 `https://cjsy.cc/config`。
3. 进入「权限管理」→「普通用户权限下放」，开启：
   - **网络请求**（`user_perm_network_fetch`）
   - **写入本地存储**（`user_perm_storage_write`）
4. 点击页面底部的「保存配置」。

说明：

- `network:fetch` 是 `manifest.apis.rpc` 发起 HTTP 所必需的；未授权时 Tapp 的 `Tapp.api` 调用会被宿主拒绝，页面显示「无法连接服务，请稍后重试」。`access: public` 不豁免这项权限，普通用户与游客都需要。
- `storage:read` 是基础权限，安装时确认即可；「写入本地存储」对应 elevated 权限 `storage:write`，用于持久保存会话。未授予时页面会退回仅内存会话，仍能登录和改步数，只是刷新/重新打开后需要重新登录。
- 管理员账号本身不受「普通用户权限下放」限制；这两项是给使用 Tapp 的普通用户（含游客）开的。

### 步骤 2：安装 Tapp（管理员、公开安装）

1. 管理员打开 `https://cjsy.cc/tapp`。
2. 点击「手动安装」（通常只有管理员可见）。
3. 选择或拖入 `tapp/dist/cc.cjsy.mimotion.tapp`（即 `dist/cc.cjsy.mimotion.tapp`）。
4. 按提示确认权限（会列出网络请求、读取/写入本地存储等），完成安装。

注意：**请由管理员安装为公开版本**，所有用户共用这一份。不要让普通用户各自上传同一 id 的 `.tapp`：那会生成私有副本，可能遮蔽公开版，且私有副本不共享这个 API 凭据配置，后续无法统一维护。

### 步骤 3：配置 `mimotionKey` 凭据

1. 打开 `https://cjsy.cc/tapp/detail/cc.cjsy.mimotion`。
2. 找到「API 凭据」→「步数助手 API 凭据」→ 点击「配置」。
3. 填入步数助手后端的共享 key（来源与查看方式见第 2 节；本次部署即 `/vol1/@appdata/mimotion/tapp_api.key` 的值）。
4. 保存。成功时页面显示「已配置（值不可读取）」。

**从旧版升级到 0.2.1 时同样必须完成这一步（重存同一个值），否则宿主会拒绝旧绑定，见第 3 节。不要把真实 key 填进仓库、README、issue 或截图。**

### 步骤 4：运行并测试

1. 打开 `https://cjsy.cc/tapp/run/cc.cjsy.mimotion`。
2. 用 Zepp Life（原小米运动）账号密码登录。
3. 输入 1–98000 之间的步数并提交，确认页面显示修改成功。
4. 刷新页面：授予了 `storage:read`/`storage:write` 时应恢复登录态；否则回到登录界面属预期。
5. 退出 Myriad 登录（或使用无痕窗口）再次打开同一地址，确认游客也能打开并登录 Zepp 改步数。若游客或普通用户提示「无法连接服务」，先确认已按第 3 节重新保存 `mimotionKey`，并检查站点 `network:fetch` 是否已开启。

## 5. 验证部署

1. 不带凭据探测公网入口，应返回 `unauthorized`（说明请求到达了后端；若返回 404/502 或 HTML，检查反代路径与端口）：

   ```bash
   curl -s -X POST https://cjsy.cc/mimotion-tapp/api/rpc \
     -H 'Content-Type: application/json' \
     -d '{"action":"me","session":"x"}'
   ```

2. 带正确 key、任意非空用户头与假会话，应返回 `invalid_session`（说明 key 校验通过、进入会话校验）：

   ```bash
   KEY="$(sudo cat /vol1/@appdata/mimotion/tapp_api.key)"
   curl -s -X POST https://cjsy.cc/mimotion-tapp/api/rpc \
     -H 'Content-Type: application/json' \
     -H "X-Mimotion-Key: $KEY" -H 'X-Myriad-User: deploy-check' \
     -d '{"action":"me","session":"x"}'
   ```

   `KEY` 只保存在当前 shell 会话，不要把它写入脚本或公开记录。

3. 在 Myriad 中实际运行 Tapp 登录和改步数。

所有 Tapp RPC 响应都是 **HTTP 200 + JSON**（含凭据、参数、限流和业务错误），页面读取 `ok` / `code` / `message` 显示。

## 6. 常见故障

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 页面提示「Tapp API 凭据未配置或无效，请在 Myriad 的 Tapp 详情页配置后重试」；接口返回 `code: "unauthorized"` | Myriad 未配置凭据；凭据值与后端不一致；后端 key 被改过但 Myriad 没同步；请求缺少 `X-Mimotion-Key` 或 `X-Myriad-User`（例如直接 curl 少了头）；安装成了私有副本 | 对照 `sudo cat /vol1/@appdata/mimotion/tapp_api.key`（或实际 `WEB_TAPP_API_KEY`）与 Tapp 详情页凭据，重新保存同一个值；确认是在公开安装的 Tapp 上配置；确认反代把请求送到了正确后端 |
| 页面提示「登录已失效，请重新登录」；接口返回 `code: "invalid_session"` | Tapp 会话不存在、已过期（TTL 7 天）、属于其他 Myriad 用户；或该账号的 Zepp 令牌记录已被删除（例如在 Web 页退出登录后，`me` 会发现令牌记录不存在）；`WEB_SECRET_KEY` 变化导致令牌无法解密 | 重新用 Zepp 账号登录；同一 Zepp 账号不要在多处互相退出；检查是否更换过 `WEB_SECRET_KEY` |
| 页面提示「无法连接服务，请稍后重试」 | 从 0.2.0 升级到 0.2.1 后未重新保存 `mimotionKey`（`access` 变更让宿主把旧凭据标记为 `needs_reauthorization`，普通用户与游客都会失败）；宿主拒绝了网络请求（`network:fetch` 未授予或安装时未确认）；`apis.rpc.endpoint` 地址不可达；反代未配置、端口不对或后端未启动；HTTPS 证书/网络问题 | 升级场景先打开 Tapp 详情页「API 凭据」重新保存同一个 `mimotionKey`；检查 `/config` 权限已保存并在安装时授予（游客也需要 `network:fetch`）；`curl` 验证后端 `/healthz` 与公网反代；确认反代目标是实际端口（本部署 50087）；确认没有改坏 `manifest.json` 的 endpoint |
| 存储写入被拒（刷新后要重新登录） | 未授予 `storage:write`（普通用户权限未开启或安装时未授予），或存储不可用 | 页面会自动退回内存会话，登录和改步数仍可用；要保留刷新后的会话，开启「写入本地存储」权限或重新安装时确认授予；仅影响会话持久化，不是凭据问题 |
| 打开后是旧界面，或接口 404 / 反代 502 | 安装了旧版本的 `.tapp`；反代指向了错误端口；FPK 旧包不含 `web/tapp_api.py` | 用本仓库 `tapp/dist/cc.cjsy.mimotion.tapp` 重新安装/更新；核对 `/vol1/@appconf/mimotion/port`（本部署 50087，FPK 默认 8789）并同步反代；重新构建并安装当前 FPK（见下） |
| `login_failed` / `upstream_error`（页面显示后端 message） | Zepp 账号密码错误、Zepp 上游风控或暂时不可用，不是共享 key 的问题 | 核对 Zepp 账号密码，稍后重试；必要时更换网络/账号 |
| `rate_limited`（「操作过于频繁，请稍后再试」） | 同一 Myriad 用户登录 5 次/分钟或改步数 20 次/分钟的超限 | 等待后重试，不要快速重复提交 |

关于 FPK 重装/升级：

- 当前 `fpk/` 工程已经包含 `web/tapp_api.py` 与读取 `WEB_TAPP_API_KEY` 的 `web/config.py`，但**旧的 `fpk/dist/mimotion.fpk` 可能是在加入 Tapp 路由之前构建的**；本次部署的后端曾通过热更新的方式运行。重装/升级前请用当前仓库重新构建 FPK（`./fpk/build.sh`），确认包内存在 `web/tapp_api.py`；只安装旧包会让 `/api/tapp/rpc` 缺失（404），或旧 `config.py` 不认识 `WEB_TAPP_API_KEY`。
- 重装/升级时保留 `/vol{n}/@appdata/mimotion`（数据库与 `tapp_api.key`）和 `/vol{n}/@appconf/mimotion`（端口与 `app.env`）。
- 如果更换了服务端口：同步修改反向代理目标，并确认 Tapp 的 endpoint 路径仍然是 `/mimotion-tapp/api/rpc`。

## 7. 安全与维护

- 仓库只保存说明和占位符，**不保存真实 key、token、密码**。`.gitignore` 已忽略 `*.key`、`.env` 等凭据文件；`tapp_api.key`、`app.env`、数据库、认证令牌与部署者的私有部署记录都不要提交。
- 共享 key 泄露时立即按第 2.4 节轮换，并更新 Myriad 凭据。
- Tapp 会话保存在 `Tapp.storage` 的 `mimotion.session` 键中（仅 session token 与脱敏账号）；Zepp 密码不落盘。
- 公网只开放 `/mimotion-tapp/api/` 这一 API 子路径，Web 登录界面继续留在内网。
- 本项目仅供个人学习使用，非官方服务，存在 Zepp 账号风控风险。

更多 Tapp 本地 mock 预览、权限检查与重新打包命令见 [tapp/README.md](README.md)。
