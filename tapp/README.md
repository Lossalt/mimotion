# 步数助手 Myriad Tapp

`cc.cjsy.mimotion` 的 0.2.1 真实版：在 Myriad Tapp 沙箱内登录 Zepp Life 账号并修改今日步数。页面只通过 `Tapp.api("rpc", ...)` 调用后端代理，通过 `Tapp.storage` 保存登录会话；密码只在登录请求中使用，不会写入存储。0.2.1 将 `apis.rpc.access` 从 `protected` 改为 `public`，未登录 Myriad 的游客也能调用；页面与后端代码未变。

## 当前交付

- 安装包：`dist/cc.cjsy.mimotion.tapp`（5 个文件，42,993 字节；SHA-256 `9463a842b7d60e1be2f1b43a90094e0b364888ec992bf9a8a5b7494bbfd77eb8`）
- 部署文档：[DEPLOY.md](DEPLOY.md)（站点权限、手动安装、`mimotionKey` 凭据来源/查看/轮换、反代与故障排查）
- 页面入口：`page.html` + `page/index.js` + `styles.css`
- 共享逻辑：`core.js`
- 本地 mock 预览：`preview/index.html`（不会打进 `.tapp`）
- 预览截图：`preview/shots/`（亮/暗、手机/桌面）

## 安装与部署

完整的部署步骤、架构与路径、**`mimotionKey` 凭据的来源/查看/轮换**及故障排查见 [DEPLOY.md](DEPLOY.md)；下面只列最短路径：

1. 管理员在 `https://cjsy.cc/config` →「权限管理」→「普通用户权限下放」开启**网络请求**（`user_perm_network_fetch`）和**写入本地存储**（`user_perm_storage_write`），点击页面底部「保存配置」。
2. 管理员在 `https://cjsy.cc/tapp` →「手动安装」→ 选择 `dist/cc.cjsy.mimotion.tapp` → 按提示确认权限，安装为公开版本。不要让普通用户各自上传同一 id，否则会生成私有副本、遮蔽公开版且不共享凭据。
3. 打开 `https://cjsy.cc/tapp/detail/cc.cjsy.mimotion` →「API 凭据」→「步数助手 API 凭据」→「配置」，填入步数助手后端的共享 key（本次部署为 `/vol1/@appdata/mimotion/tapp_api.key` 的值）。保存后应显示「已配置（值不可读取）」。**不要把真实 key 写进仓库或 README。**
4. 打开 `https://cjsy.cc/tapp/run/cc.cjsy.mimotion`，用 Zepp Life 账号登录并测试 1–98000 步。未登录 Myriad 的游客（无痕窗口或退出 Myriad 后）也应能打开并调用；若仍提示「无法连接服务」，见下方升级说明。

**从旧版升级到 0.2.1：** 管理员在 `/tapp` 安装 0.2.1 包后，必须打开 `https://cjsy.cc/tapp/detail/cc.cjsy.mimotion` →「API 凭据」→「步数助手 API 凭据」**重新保存一次** `mimotionKey`（值与原来相同，仍为 `/vol1/@appdata/mimotion/tapp_api.key` 中的 key）。`access` 参与 API 凭据绑定指纹，宿主会把旧凭据标记为需要重新授权；未重存时普通用户与游客都会在宿主侧失败，页面同样显示「无法连接服务」。详细顺序与排查见 [DEPLOY.md](DEPLOY.md)。

Tapp 包内声明权限：`network:fetch`（调用 HTTP RPC 必需，`access: public` 仍由宿主按站点权限发起请求）、`storage:read`、`storage:write`（写会话必需）。本版使用真实的 `network:fetch` 与读取/写入本地存储权限；其中 `storage:write` 是 elevated 权限，普通用户/游客未获授权时可能未授予；若存储不可用或被拒，页面会退回当前页面的内存会话，仍可登录和修改步数，不会因存储初始化失败卡在登录界面。普通用户与游客都仍需站点开启 `network:fetch`。详情以站点实际授予权限为准；凭据的生成规则、查看命令与轮换步骤见 [DEPLOY.md](DEPLOY.md)。

## 后端 RPC 约定

- Endpoint：`https://cjsy.cc/mimotion-tapp/api/rpc`（POST，JSON）。Myriad 宿主按 `manifest.apis.rpc` 注入 `X-Mimotion-Key`（来自 `mimotionKey` 凭据）和 `X-Myriad-User`；页面不能控制这两个请求头。
- 0.2.1 起 `manifest.apis.rpc.access` 为 `public`：未登录 Myriad 的游客也能调用，宿主用其稳定的负数 `user.id` 渲染 `X-Myriad-User`，并照常注入 `mimotionKey` 凭据；游客清除 Myriad cookie 后会获得新的身份。
- 页面只通过 `Tapp.api("rpc", { payload: JSON.stringify(request) })` 调用。
- 请求：`login`（`account`、`password`）、`me`（`session`）、`step`（`session`、`step`）、`logout`（`session`）。
- 响应：`login` 成功 `{ok:true, session, account}`；`me` 成功 `{ok:true, account}`；`step` 成功 `{ok:true, step, message}`；`logout` 成功 `{ok:true}`；失败统一 `{ok:false, code, message}`。页面同时兼容 `data` 直接是对象或 JSON 字符串，并处理 `Tapp.api` 拒绝和 `{ok:false}`。
- 错误处理：传输/宿主拒绝显示“无法连接服务，请稍后重试”（刚从旧版升级时先确认已在详情页重新保存 `mimotionKey`、站点已开启 `network:fetch`）；`unauthorized` 显示“Tapp API 凭据未配置或无效，请在 Myriad 的 Tapp 详情页配置后重试”；`invalid_session` 清除本地会话并回到登录界面；其他错误用 `textContent` 显示后端 `message`。

## 本地 mock 预览

```bash
cd tapp   # 在仓库根目录执行
python3 -m http.server 8765 --bind 127.0.0.1
```

打开 `http://127.0.0.1:8765/preview/?bare=1&theme=light`。

- `theme=light|dark`、`bare=1`；`demo=dashboard|success|restore|restore-invalid|error` 自动演示对应流程。
- `mock=unauthorized|transport|login-fail|step-fail|step-invalid-session|step-no-message|logout-fail|restore-invalid|stringify|storage-fail` 模拟不同后端/存储结果。
- 预览页只 mock `Tapp.lifecycle`、`Tapp.api` 和 `Tapp.storage`，不会发出真实网络请求，也不代表 Myriad 的真实沙箱、CSP 与宿主行为；真实宿主验证需在安装后进行。

## 校验与重新打包

```bash
cd tapp   # 在仓库根目录执行

node --check core.js
node --check page/index.js
npx --yes --registry=https://registry.npmmirror.com --package=@myriad-you/tapp-cli@0.2.0 myriad-tapp check . --json
npx --yes --registry=https://registry.npmmirror.com --package=@myriad-you/tapp-cli@0.2.0 myriad-tapp permissions .
npx --yes --registry=https://registry.npmmirror.com --package=@myriad-you/tapp-cli@0.2.0 myriad-tapp pack . --json
```

当前校验结果（0.2.1）：`manifest.apis.rpc.access` 为 `public`、`version` 为 `0.2.1`；`diagnostics` 与 `permissions.missing` 均为空数组；`usedActions` 为空；`permissions.declared` 为 `network:fetch`（elevated）、`storage:read`（basic）、`storage:write`（elevated）；`required` 仅 `network:fetch`（原因 `manifest.apis.rpc uses HTTP`）。`packageFiles` 为 `core.js`、`manifest.json`、`page.html`、`page/index.js`、`styles.css`，`preview/` 不在包内。打包产物 `dist/cc.cjsy.mimotion.tapp` 为 42,993 字节，SHA-256 如上。

## 预览图

| 登录（亮） | 登录（暗） |
| --- | --- |
| ![登录亮色](preview/shots/login-light.png) | ![登录暗色](preview/shots/login-dark.png) |

| 主界面（亮） | 主界面（暗） |
| --- | --- |
| ![主界面亮色](preview/shots/dashboard-light.png) | ![主界面暗色](preview/shots/dashboard-dark.png) |

| 提交成功（亮） | 桌面（亮） |
| --- | --- |
| ![提交成功](preview/shots/success-light.png) | ![桌面登录](preview/shots/login-desktop.png) |

## 说明与风险

- 会话以 `{token, account}`（account 为掩码形式）保存在 `Tapp.storage` 的 `mimotion.session` 键中；启动时优先恢复并调用 `me` 校验，`me` 失败会清除本地会话。退出登录无论后端是否成功都会清除本地会话、回到登录界面并把步数重置为 20,000 步。
- 页面保持无 `form` 的 `div + button` 结构、无内联脚本/内联事件、无 `fetch`/XHR/`localStorage`、无外部 CDN，只使用 Tapp SDK。
- 页面先在本地 mock 预览和 headless Chrome 验证了 UI 与交互（登录、校验、Enter 提交、滑块/预设/精确输入联动、退出、会话恢复、各类错误、存储失败回退、响应字符串解析等）；随后在真实 Myriad 站点（`https://cjsy.cc`）完成 Zepp 登录与改步数的真实联调。0.2.1 仅将 `apis.rpc.access` 由 `protected` 改为 `public`、版本号升为 0.2.1 并重新打包，页面与后端代码未变；升级后按 [DEPLOY.md](DEPLOY.md) 重新保存凭据再验证普通用户与游客登录。
- 真实可用性依赖：站点权限配置、`mimotionKey` 凭据正确、后端代理可达以及 Zepp 上游行为。登录与修改步数仍受 Zepp 风控、上游变更和频率限制影响；仅供个人学习使用，非官方服务，存在账号风控风险。
