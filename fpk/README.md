# 步数助手（mimotion）fnOS FPK 安装包

本目录是「步数助手」的 fnOS（飞牛 OS）第三方 FPK 工程，复用仓库现有的 Web 应用与业务代码，不重写业务逻辑。

| 项目 | 值 |
| --- | --- |
| appname | `mimotion` |
| 显示名 | 步数助手 |
| 版本 | `0.1.1` |
| 源 | `thirdparty`（第三方） |
| 平台 | `x86` |
| 最低系统版本 | `1.2.1200` |
| 维护者 | Lossalt（https://github.com/Lossalt/mimotion） |
| 依赖应用 | `python312` |
| 桌面入口 | `.url` 键 `mimotion.main`，`type=url`，新标签页打开；不使用网关/iframe |
| 服务用户 | `package`（`config/privilege` 默认值） |

网页和 API **共用同一个端口**，由安装向导字段 `wizard_port` 决定，默认 **8789**。当前设备上 8788 已被旧 Docker 版服务占用，因此本包不使用 8788 作为默认值；安装时可自定义为 1024–65535 之间的任意空闲端口。

## 构建

### 构建依赖

- fnOS 应用 `python312`：构建使用 `/var/apps/python312/target/bin/python3`（本次为 Python 3.12.4，pip 24.0）。
- `fnpack` 1.3.3，本次位于 `/usr/local/bin/fnpack`。
- 构建时能访问 Python 包索引（安装 `web/requirements.txt` 的依赖）。
- 不需要签名证书；本工程使用 `fnpack build --nosign`，产物是**未签名包**。

### 构建命令

在仓库根目录执行：

```bash
./fpk/build.sh            # 解析 web/requirements.txt，安装依赖到 app/vendor，并刷新 fpk/requirements.lock.txt
./fpk/build.sh --locked   # 严格按 fpk/requirements.lock.txt 的版本复现依赖，不刷新锁文件
```

可选环境变量：`MIMOTION_PYTHON`（覆盖 Python 路径）、`FNPACK_BIN`（覆盖 fnpack 路径）。

构建脚本 `fpk/build.sh` 会：

1. 清空并重建 `fpk/.build/staging/`。
2. 拷贝 `manifest`、图标、`config/`、`wizard/`、`cmd/`、`app/ui/`。
3. 只拷贝现有 `web` 的运行时文件：`__init__.py`、`app.py`、`config.py`、`security.py`、`storage.py`、`zepp_service.py`、`tapp_api.py`、`requirements.txt`、`static/`；以及 `util/` 的 `aes_help.py`、`zepp_helper.py`、`push_util.py`。在打包副本中补一个空的 `util/__init__.py`，**不改仓库里的 web 源码**。
4. 用 python312 的 pip 将依赖安装到包内 `app/vendor/`（`--no-cache-dir`，不把 pip 缓存或密钥打进包）。
5. 清理 `__pycache__`、`*.pyc`、第三方包自带测试和命令行包装脚本，统一权限（`cmd/*` 可执行）。
6. 检查暂存树中不存在 `.env`、数据库、测试数据等。
7. 调用 `/usr/local/bin/fnpack build --nosign -d fpk/.build/staging`，在 `fpk/dist/` 产出 `mimotion.fpk`。
8. 构建后核验 FPK 外层与 `app.tgz` 内层：manifest、wizard、全部生命周期脚本、`app/ui`、图标、`app/web`、`app/util`、`app/vendor`（fastapi、uvicorn、itsdangerous、pydantic、requests、pytz 等）都在，且包内没有 `.env`、`*.db`、`__pycache__`、tests/data。

产物与辅助文件：

- `fpk/dist/mimotion.fpk` —— 可安装的 FPK（--nosign）。
- `fpk/.build/staging/` —— 构建暂存目录，可随时删除重建。
- `fpk/requirements.lock.txt` —— 构建时记录的实际依赖版本（由 `build.sh` 刷新）。锁文件固定版本，但不含 wheel 哈希，`--locked` 构建仍可能需要访问包索引。

构建脚本只写入 `fpk/.build/` 与 `fpk/dist/`，不会改动 `web/`、`util/`、现有 `.env` 或数据。`fpk/dist/mimotion.fpk` 是最终交付物；本目录的 README 不参与包构建。

## 安装方法（上传 FPK → 向导端口 → 桌面入口）

1. 将 `fpk/dist/mimotion.fpk` 上传到 fnOS 应用中心（手动安装 FPK / 第三方应用）。包未签名，应用中心可能提示未签名并要求确认；按应用中心界面的提示继续。依赖应用 `python312` 由应用中心按 `install_dep_apps` 处理，若提示依赖变更，需要在应用中心界面确认，而不是用命令行自动安装。
2. 在安装向导的「服务端口」步骤填写端口，**默认 8789**，范围 1024–65535。安装脚本会再次校验这个值；端口被占用时启动会给出明确错误。8788 通常被旧 Docker 版占用，请勿在这里填 8788（除非你已确认它空闲）。
3. 完成安装并启动「步数助手」。应用中心会创建桌面入口；点击后由浏览器**在新标签页**打开 `http://<NAS 地址>:<安装时端口>/`。默认即 `http://<NAS 地址>:8789/`。这不是网关页面，也不是 iframe，因此现有 Web 代码的 `X-Frame-Options: DENY`、CSP `frame-ancestors 'none'` 等安全头无需改动。
4. 健康检查：`curl http://127.0.0.1:<端口>/healthz` 返回 `{"ok":true}` 即为就绪。网页是 `GET /`；API 和网页使用同一端口，例如 `GET /api/me` 未登录时应返回 401。

桌面入口配置在 `app/ui/config` 的 `.url["mimotion.main"]`：`title=步数助手`、`icon=images/icon_{0}.png`、`type=url`、`protocol=http`、`port=${wizard_port}`、`url=/`、`allUsers=true`；manifest 中 `desktop_applaunchname = mimotion.main`、`desktop_uidir = ui`。

本包不提供网关/iframe 入口，也不需要反向代理。**不要**为了本包去改动现有 8788 的 Docker 服务或 cjsy.cc 等公网反向代理。

## 数据、配置与密钥位置

fnOS 通常会在应用目录下建立软链接：

- 程序目录：`$TRIM_APPDEST`，一般为 `/vol{n}/@appcenter/mimotion`（`/var/apps/mimotion/target` 指向它）。
- 配置与密钥目录：`$TRIM_PKGETC`，即 `/vol{n}/@appconf/mimotion`：
  - `port` —— 安装时选定的端口，权限 `644`，只有端口号，不是密钥。
  - `app.env` —— 首次安装时生成，权限 `600`（仅运行用户可读写），包含：
    - `WEB_SECRET_KEY`：32 字节随机值的 base64（用于现有 Web 应用的加密/签名）；
    - `WEB_SESSION_SECRET`：32 字节随机值的 hex（会话签名）。
  - 首次安装生成后，后续安装回调/升级不会覆盖 `app.env`，以保留已登录会话和已保存的加密账号信息。
- 数据目录：`$TRIM_PKGVAR`，即 `/vol{n}/@appdata/mimotion`：
  - `mimotion.db` —— SQLite 数据库（登录会话、已保存的账号/推送配置等；模型见现有 `web/storage.py`）。
  - `mimotion.log` —— uvicorn 运行日志。
  - `mimotion.pid` —— 运行中的 PID（权限 600）。
  - `install.log` —— 安装/升级回调的简短日志（不记录密钥）。
- 临时目录：`$TRIM_PKGTMP`，对应应用临时目录，启动时的 `TMPDIR` 指向它。

**备份与恢复**：`WEB_SECRET_KEY` 与 `mimotion.db` 必须成对保留。丢失 `app.env` 后重新生成密钥，旧数据库里由旧密钥加密的内容将无法解密；丢失数据库则账号配置丢失。只备份 FPK 不包含这些数据，安装包中也没有密钥或数据。不要把 `.env`、`app.env`、数据库或日志提交到仓库。

安装脚本（`cmd/install_callback`）使用 `openssl rand -base64 32` 和 `openssl rand -hex 32` 生成密钥，因此目标机需要 `openssl` 命令（fnOS 自带环境通常具备；本次在测试机上已验证存在）。密钥只在 shell 变量和权限 600 的临时文件中流转，不打印到标准输出/日志，也不写入 FPK。`cmd/main` 启动 uvicorn 时通过环境变量传入 `WEB_SECRET_KEY`/`WEB_SESSION_SECRET`，不会出现在进程命令行参数里。

## 启动、停止与状态

`cmd/main` 是本次唯一包含实际服务逻辑的脚本，接受 `start | stop | status`：

- 端口：优先取 `TRIM_SERVICE_PORT`；未设置时读取 `$TRIM_PKGETC/port`。两种来源都会再次校验为 1024–65535 的整数；端口被占用或无法绑定时，启动失败并报错（不会静默成功）。
- Python：固定使用 `/var/apps/python312/target/bin/python3`。找不到时会报错，提示检查 `python312` 应用。
- 工作目录：`$TRIM_APPDEST`；启动命令为：
  `python3 -m uvicorn web.app:app --host 0.0.0.0 --port "$PORT"`
- 环境：`PYTHONPATH=$TRIM_APPDEST:$TRIM_APPDEST/vendor`，`WEB_HOST=0.0.0.0`，`WEB_PORT=$PORT`，`WEB_DB_PATH=$TRIM_PKGVAR/mimotion.db`，`WEB_COOKIE_SECURE=false`。
- PID 文件、日志在 `$TRIM_PKGVAR`（见上）。PID 文件只在启动成功后保留；停止后删除。
- `start` 会等待 `http://127.0.0.1:$PORT/healthz` 成功（最长 20 秒）；超时或进程在启动阶段退出时会终止刚启动的进程、把原因写入 `$TRIM_PKGVAR/mimotion.log`（以及 `TRIM_TEMP_LOGFILE`，如已设置），并以非 0 退出。不会把失败静默成成功。
- `stop` 先发送 `TERM`，最多等待 10 秒，仍未退出再发送 `KILL`。只对自己启动且命令行/工作目录匹配的 uvicorn 进程发信号；陈旧或伪造的 PID 会清理 PID 文件但不误杀其他进程。
- `status`：运行中返回 0，否则返回 3。重复 `start` 在服务已运行时直接返回成功，不会重复启动。
- 进程用 `nohup`、重定向、`/dev/null` 标准输入启动，脚本退出后继续运行；日志写入 `$TRIM_PKGVAR/mimotion.log`。

`config/privilege` 内容为 `{"defaults":{"run-as":"package"}}`；应用以 package 用户运行。若安装回调以 root 执行且提供了 `TRIM_USERNAME`/`TRIM_GROUPNAME`，脚本会把新建文件/目录的属主交给该运行用户。该 root/chown 分支未在真机实际验证（本次测试以普通用户模拟环境变量）。

## 升级与卸载影响

- **升级**：`upgrade_init`/`upgrade_callback` 存在且可执行。`upgrade_callback` 复用 `install_callback` 的幂等逻辑：**保留**已有端口（从 `$TRIM_PKGETC/port` 读取）和已存在的 `app.env`；只在文件缺失时补齐端口/密钥。升级只替换程序目录中的代码与依赖，不搬动 `/vol{n}/@appconf/mimotion` 与 `/vol{n}/@appdata/mimotion`。本次未在真机执行真实升级，只模拟了 `upgrade_callback`。
- **卸载**：`uninstall_init` 会尽力调用 `main stop` 停止本应用服务；`uninstall_callback` 故意不做删除。因此按设计，卸载后：
  - 程序目录由 fnOS 卸载流程处理（通常会移除 `/vol{n}/@appcenter/mimotion`）；
  - `$TRIM_PKGVAR/mimotion.db`、日志，以及 `$TRIM_PKGETC/port`、`app.env` **保留**，重装后可继续使用旧数据和端口/密钥。
  - 如需彻底清理，请在确认路径和备份后手动删除 `/vol{n}/@appdata/mimotion` 与 `/vol{n}/@appconf/mimotion`。删除 `app.env` 前请确认不再需要旧数据库中的加密数据。
- **端口变更**：本包没有提供单独的 `wizard/config` 配置向导，`config_init`/`config_callback` 为空操作。安装后如需换端口，建议通过重新安装（向导中重新填写并保留数据/密钥）或先停服务、手工调整 `$TRIM_PKGETC/port` 并确认桌面入口端口同步；后者未在真机上验证，且桌面入口的 `${wizard_port}` 变量何时刷新取决于应用中心行为。
- `install_dep_apps = python312` 表示依赖 Python 3.12 运行时；卸载 mimotion 不表示会卸载 `python312`（它可能被其他应用使用）。
- 本包设置 `disable_authorization_path = true`，不申请/访问用户的个人共享目录；`config/resource` 为空对象，不配置共享目录或系统链接。`checkport = true`，`ctl_stop = true`。

## 安全注意

- 本服务**只提供 HTTP，不提供 HTTPS**；`cmd/main` 固定设置 `WEB_COOKIE_SECURE=false`（因为默认 HTTP 访问，设 true 会导致会话 Cookie 不随 HTTP 请求发送）。**只应在局域网/内网使用，不要把端口暴露到公网。** 如需外网访问，请使用 VPN 或自行配置并验证 HTTPS 反向代理；本包不包含也不修改任何反向代理配置（包括 cjsy.cc）。
- 服务监听 `0.0.0.0`，同一网络内的设备都可以访问登录页和 API。请设置较强的 Zepp 账号密码，并确保 NAS 所在网络可信。
- `app.env` 权限为 600，`port` 为 644，`mimotion.pid` 为 600；安装脚本使用 `umask 077`。不要把 `app.env` 或数据库放进共享目录、代码仓库或提交给他人。日志和构建检查均不包含密钥/数据库。
- 登录页面与 API 复用现有 `web/` 的安全实现（会话 Cookie、安全响应头等），本次未改动 `web/` 业务代码；`type=url` 桌面入口避免把页面放进 iframe，因此现有的 `X-Frame-Options: DENY` 等头保持有效。
- 本包为未签名 FPK（`--nosign`）。`fnpack` 会明确警告「Building an unsigned package for local debugging. Do not distribute or publish this package.」应用中心校验会显示 `signature_missing`/`unsigned`。如需公开发布或第三方源分发，请按 fnOS 的签名/上架流程处理，不要直接把未签名包当作已签名发布。
- 运行 `cmd/main` 时，密钥通过环境变量传给 uvicorn；同一运行用户的其他进程可能读取 `/proc/<pid>/environ`，这是该约束下的固有限制。若需要更强的隔离，请为应用使用独立运行用户/权限方案。

## 已做验证（本次交付）

- `./fpk/build.sh --locked` 成功；`fnpack build --nosign` 成功；产物 `fpk/dist/mimotion.fpk` 通过构建脚本和外层/内层清单核验。
- 用临时目录模拟安装后布局（`TRIM_APPDEST`、`TRIM_PKGETC`、`TRIM_PKGVAR`、`TRIM_PKGTMP`、`TRIM_APPNAME=mimotion`、`TRIM_SERVICE_PORT=18789`）：
  - `cmd/install_callback` 写入端口并生成 `app.env`（权限 600）；再次执行不覆盖密钥。
  - `cmd/main start` 启动成功；`GET /healthz` → 200 `{"ok":true}`；`GET /` → 200 登录页；`GET /api/me` 未登录 → 401；`POST /api/step` 未登录 → 401；`/static/` 下的 `app.js`、`app.css`、`favicon.svg` 可访问。
  - 使用无效 Zepp 账号测试登录失败（`POST /api/login` → 401，未使用真实凭据）。
  - 数据库/日志/FPK/进程命令行中未检出 `WEB_SECRET_KEY`、`WEB_SESSION_SECRET` 或测试密码；SQLite 只有运行后的空 `accounts` 表。
  - `cmd/main stop` 后进程退出、`status` 返回 3；重复启动、陈旧 PID、伪造 PID、非法端口、被占用端口等情形均有明确结果。
  - `upgrade_callback` 保留已保存的端口和 `app.env`。
- 现有 Web 测试：`python -m pytest web/tests -q` 在仓库现有 `.venv-mimotion-web` 环境中 **104 passed**；未修改 `web/` 业务代码、测试、真实 `.env` 或 `web/data/`。
- fnOS CLI dry-run：使用 `fnos-cli 0.6.1` 的 `app install-fpk ... --volume-id 1 --dry-run --yes` 做了只读预检（未实际安装）。**正式包预检未通过**，原始错误：
  - 带 `--custom-parameters '[{"key":"wizard_port","value":"18789"}]'`：
    `Error: app-center install has dependency app changes that require App Center UI`
  - 不带自定义参数：
    `Error: app-center install requires custom wizard parameters; install it from App Center UI`
  - 原因：manifest 中必需的 `install_dep_apps = python312` 被应用中心识别为依赖应用变更，而 fnos-cli 把依赖变更交给应用中心界面处理，不允许命令行自动安装；**没有为通过预检而删除该字段，也没有启动/修改 `python312`**。
  - 为定位问题，复制暂存树临时删除 `install_dep_apps` 行后重打包做一个**仅诊断用的变体**（已删除，不是交付物）：该变体 dry-run 通过，输出 `success_message: "Dry-run passed for mimotion 0.1.1; install task was not started"`；包被解析为 `installType=volume`、`hasWizard=true`、`osMinVersion=1.2.1200` 且系统版本约束满足；`wizardContent` 正确包含端口 tips 和 `wizard_port` 默认 8789 及校验规则。未签名包返回 `packageVerification.status: "unsigned"`、`reason: "signature_missing"`，属于 `--nosign` 预期。
  - 结论：除了依赖应用变更需要应用中心界面处理外，FPK 结构、向导、上传和解析均通过 dry-run；**正式安装未执行**，需要用户自己通过应用中心界面部署验证。

## 未验证 / 已知限制

- **没有在真机实际安装**，也没有在 fnOS 应用中心点击安装、升级、卸载或验证桌面入口的新标签页打开行为；所有生命周期验证均为临时目录 + 环境变量模拟。
- **fnOS CLI dry-run 的依赖阻塞**：`install_dep_apps = python312` 触发「dependency app changes」，命令行 dry-run 拒绝通过。真实部署请在应用中心界面处理依赖确认；本次未启动 `python312`，也未通过命令行实际安装。
- `install_dep_apps` 的依赖变更及 `python312` 的实际启动/依赖满足情况未在真机验证；仅验证了 `python312` 已安装且其运行时路径存在。
- `install_callback` 在真机上可能由 root 执行，chown 给应用运行用户的分支未实际验证；本次以普通用户身份模拟，文件属主为测试用户。真实 package 用户能否读写 `TRIM_PKGVAR`/`TRIM_PKGETC` 取决于 fnOS 的目录创建与属主逻辑，若遇权限问题请查看 `$TRIM_PKGVAR/install.log` 和启动报错。
- 具体 fnOS 版本兼容性仅以 `os_min_version = 1.2.1200` 声明；未在更旧版本或其他架构（本包仅 `x86`）验证。
- 是否支持在 fnOS 桌面/应用中心以外用固定链接访问、`allUsers=true` 的多用户显示效果、应用中心对 `desktop_applaunchname = mimotion.main` 的具体解析，均未在真机界面验证。
- 端口在升级/重装后的桌面入口刷新、以及手工修改 `$TRIM_PKGETC/port` 后的行为未在真机验证；未提供配置向导。
- 真实 Zepp 登录、步数同步、推送等业务流程没有用真实账号验证（仅验证了无效账号登录失败和现有测试集）。
- 服务未使用 HTTPS；`WEB_COOKIE_SECURE=false`。若后续需要 HTTPS，需要自行修改启动脚本/部署反向代理并重新验证 Cookie 行为。本包没有改动 cjsy.cc 或现有 8788 Docker 服务。
- 构建为未签名包，未验证正式签名/发布流程；`requirements.lock.txt` 固定版本但不含 wheel 哈希，且依赖安装可能访问网络。
- 卸载脚本不删除数据/配置；因此卸载后磁盘上仍会保留 `mimotion.db`、`mimotion.log`、`app.env`、`port` 等，除非手动删除。升级/卸载未真机验证。
