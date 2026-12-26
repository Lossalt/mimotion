#!/bin/bash
# 构建「步数助手」fnOS FPK 安装包（unsigned，本地调试/第三方源用）。
#
# 用法：
#   ./fpk/build.sh                 # 按 web/requirements.txt 解析依赖，并刷新 requirements.lock.txt
#   ./fpk/build.sh --locked        # 按 fpk/requirements.lock.txt 精确复现依赖版本（不刷新 lock）
#
# 环境变量：
#   MIMOTION_PYTHON  构建用 Python（默认 /var/apps/python312/target/bin/python3）
#   FNPACK_BIN       fnpack 可执行文件（默认 /usr/local/bin/fnpack）
#
# 本脚本只写入 fpk/.build/ 与 fpk/dist/，不会改动 web/ util/ 的业务代码、.env 或数据。
set -euo pipefail

FPK_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${FPK_DIR}/.." && pwd)"
STAGING="${FPK_DIR}/.build/staging"
DIST_DIR="${FPK_DIR}/dist"
LOCK_FILE="${FPK_DIR}/requirements.lock.txt"
PYTHON_BIN="${MIMOTION_PYTHON:-/var/apps/python312/target/bin/python3}"
FNPACK_BIN="${FNPACK_BIN:-/usr/local/bin/fnpack}"
OUTPUT_FPK="${DIST_DIR}/mimotion.fpk"
USE_LOCK=0

usage() {
    sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'
}

for arg in "$@"; do
    case "$arg" in
        --locked)
            USE_LOCK=1
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            printf '未知参数：%s\n\n' "$arg" >&2
            usage >&2
            exit 2
            ;;
    esac
done

die() {
    printf '构建失败：%s\n' "$1" >&2
    exit 1
}

[ -n "$FPK_DIR" ] && [ -d "$FPK_DIR" ] || die "无法定位 fpk 目录。"
[ -f "$REPO_ROOT/web/requirements.txt" ] || die "找不到 ${REPO_ROOT}/web/requirements.txt。"
[ -x "$PYTHON_BIN" ] || die "找不到 Python 运行时：${PYTHON_BIN}（需要 python312 应用运行时）。"
[ -x "$FNPACK_BIN" ] || die "找不到 fnpack：${FNPACK_BIN}。"

for rel in manifest ICON.PNG ICON_256.PNG app/ui/config app/ui/images/icon_64.png app/ui/images/icon_256.png \
           config/privilege config/resource wizard/install \
           cmd/main cmd/install_init cmd/install_callback cmd/upgrade_init cmd/upgrade_callback \
           cmd/uninstall_init cmd/uninstall_callback cmd/config_init cmd/config_callback; do
    [ -f "${FPK_DIR}/${rel}" ] || die "FPK 工程缺少文件：fpk/${rel}"
done

printf '==> 准备构建目录：%s\n' "$STAGING"
rm -rf "$STAGING"
mkdir -p "${STAGING}/app/web" "${STAGING}/app/util" "${STAGING}/app/vendor" \
         "${STAGING}/app/ui/images" "${STAGING}/config" "${STAGING}/wizard" "${STAGING}/cmd"

# 1) 顶层框架文件与 UI 入口
cp "${FPK_DIR}/manifest" "${STAGING}/manifest"
cp "${FPK_DIR}/ICON.PNG" "${STAGING}/ICON.PNG"
cp "${FPK_DIR}/ICON_256.PNG" "${STAGING}/ICON_256.PNG"
cp "${FPK_DIR}/config/privilege" "${STAGING}/config/privilege"
cp "${FPK_DIR}/config/resource" "${STAGING}/config/resource"
cp "${FPK_DIR}/wizard/install" "${STAGING}/wizard/install"
cp "${FPK_DIR}/app/ui/config" "${STAGING}/app/ui/config"
cp "${FPK_DIR}/app/ui/images/icon_64.png" "${STAGING}/app/ui/images/icon_64.png"
cp "${FPK_DIR}/app/ui/images/icon_256.png" "${STAGING}/app/ui/images/icon_256.png"
for rel in main install_init install_callback upgrade_init upgrade_callback \
           uninstall_init uninstall_callback config_init config_callback; do
    cp "${FPK_DIR}/cmd/${rel}" "${STAGING}/cmd/${rel}"
done

# 2) 仅拷贝运行时需要的 web 源码，不拷贝 tests、data、.env、Docker 文件、README 等
for rel in __init__.py app.py config.py security.py storage.py zepp_service.py tapp_api.py requirements.txt; do
    [ -f "${REPO_ROOT}/web/${rel}" ] || die "web 源码缺失：web/${rel}"
    cp "${REPO_ROOT}/web/${rel}" "${STAGING}/app/web/${rel}"
done
[ -d "${REPO_ROOT}/web/static" ] || die "web 静态资源目录缺失：web/static"
cp -R "${REPO_ROOT}/web/static" "${STAGING}/app/web/static"

# util 在仓库中没有 __init__.py，这里补一个空文件，保持 app/ 树可被当作包导入
for rel in aes_help.py zepp_helper.py push_util.py; do
    [ -f "${REPO_ROOT}/util/${rel}" ] || die "util 源码缺失：util/${rel}"
    cp "${REPO_ROOT}/util/${rel}" "${STAGING}/app/util/${rel}"
done
: > "${STAGING}/app/util/__init__.py"

# 3) 安装 Python 依赖到 app/vendor（使用 python312 的 pip，不写 pip 缓存）
if [ "$USE_LOCK" -eq 1 ]; then
    [ -f "$LOCK_FILE" ] || die "使用了 --locked，但找不到 ${LOCK_FILE}。请先不带 --locked 构建一次。"
    REQ_FILE="$LOCK_FILE"
    printf '==> 按锁文件安装依赖：%s\n' "$LOCK_FILE"
else
    REQ_FILE="${REPO_ROOT}/web/requirements.txt"
    printf '==> 解析并安装依赖：%s\n' "$REQ_FILE"
fi

PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore "$PYTHON_BIN" -m pip install \
    --disable-pip-version-check \
    --no-cache-dir \
    --no-compile \
    --no-warn-script-location \
    --prefer-binary \
    --upgrade \
    --target "${STAGING}/app/vendor" \
    -r "$REQ_FILE"

if [ "$USE_LOCK" -eq 0 ]; then
    printf '==> 记录实际依赖版本：%s\n' "$LOCK_FILE"
    lock_tmp="$(mktemp "${FPK_DIR}/.requirements.lock.XXXXXX")"
    {
        printf '# Resolved from web/requirements.txt by fpk/build.sh\n'
        printf '# Python: %s\n' "$("$PYTHON_BIN" -c 'import platform; print(platform.python_version())')"
        "$PYTHON_BIN" -m pip list --path "${STAGING}/app/vendor" --format=freeze --disable-pip-version-check
    } > "$lock_tmp" || { rm -f "$lock_tmp"; die "生成依赖锁文件失败。"; }
    mv -f "$lock_tmp" "$LOCK_FILE"
fi

# 4) 清理缓存、第三方包自带的测试与命令行包装脚本（运行时不需要），统一权限
find "${STAGING}" -type d -name '__pycache__' -prune -exec rm -rf {} +
rm -rf "${STAGING}/app/vendor/bin" \
       "${STAGING}/app/vendor/certifi/tests" \
       "${STAGING}/app/vendor/Crypto/SelfTest"
rm -f "${STAGING}/app/vendor/annotated_types/test_cases.py"
find "${STAGING}" -type f \( -name '*.pyc' -o -name '*.pyo' -o -name '.DS_Store' \) -delete
find "${STAGING}" -type d -exec chmod 755 {} +
find "${STAGING}" -type f -exec chmod 644 {} +
chmod 755 "${STAGING}"/cmd/*

# 5) 检查暂存树不含密钥、数据库、测试数据等
bad_files="$(find "${STAGING}" -type f \( -name '.env' -o -name '.env.*' -o -name 'mimotion.db' \
    -o -name '*.sqlite' -o -name '*.sqlite3' -o -name '*.db' -o -name '.DS_Store' \) -print)"
[ -z "$bad_files" ] || die "暂存树包含不应打包的文件：${bad_files}"
bad_dirs="$(find "${STAGING}/app/web" "${STAGING}/app/util" -type d \( -name 'tests' -o -name 'data' -o -name '__pycache__' \) -print)"
[ -z "$bad_dirs" ] || die "暂存树包含测试/数据目录：${bad_dirs}"
[ -s "${STAGING}/app/web/app.py" ] || die "暂存树缺少 web/app.py。"
[ -f "${STAGING}/app/vendor/fastapi/__init__.py" ] || die "依赖安装不完整：vendor/fastapi 缺失。"
[ -f "${STAGING}/app/vendor/uvicorn/__init__.py" ] || die "依赖安装不完整：vendor/uvicorn 缺失。"

# 6) 调用 fnpack 生成 FPK（输出到当前工作目录）
mkdir -p "$DIST_DIR"
rm -f "$OUTPUT_FPK"
printf '==> 打包：%s\n' "$FNPACK_BIN build --nosign -d $STAGING"
(
    cd "$DIST_DIR"
    "$FNPACK_BIN" build --nosign -d "$STAGING"
)
[ -s "$OUTPUT_FPK" ] || die "fnpack 执行后未找到产物：${OUTPUT_FPK}"

# 7) 构建后核验：外层与 app.tgz 内层文件清单
outer_list="$(tar -tzf "$OUTPUT_FPK" | sed 's#^\./##')" || die "无法读取 FPK 外层归档：${OUTPUT_FPK}"
inner_list="$(tar -xzOf "$OUTPUT_FPK" app.tgz | tar -tzf - | sed 's#^\./##')" || die "无法读取 app.tgz 内层归档。"

for p in manifest ICON.PNG ICON_256.PNG app.tgz config/privilege config/resource wizard/install \
         cmd/main cmd/install_init cmd/install_callback cmd/upgrade_init cmd/upgrade_callback \
         cmd/uninstall_init cmd/uninstall_callback cmd/config_init cmd/config_callback; do
    printf '%s\n' "$outer_list" | grep -Fx "$p" >/dev/null || die "FPK 外层缺少：${p}"
done

for p in ui/config ui/images/icon_64.png ui/images/icon_256.png \
         web/__init__.py web/app.py web/config.py web/security.py web/storage.py web/zepp_service.py web/tapp_api.py \
         web/requirements.txt web/static/index.html web/static/app.js web/static/app.css web/static/favicon.svg \
         util/__init__.py util/aes_help.py util/zepp_helper.py util/push_util.py \
         vendor/fastapi/__init__.py vendor/uvicorn/__init__.py vendor/itsdangerous/__init__.py \
         vendor/pydantic/__init__.py vendor/requests/__init__.py vendor/pytz/__init__.py; do
    printf '%s\n' "$inner_list" | grep -Fx "$p" >/dev/null || die "app.tgz 缺少：${p}"
done

if printf '%s\n%s\n' "$outer_list" "$inner_list" | grep -Eq '(^|/)\.env($|\.)|(^|/)\.DS_Store$|(^|/)__pycache__(/|$)|\.pyc$|\.pyo$|\.sqlite3?$|(^|/)mimotion\.db$'; then
    die "FPK 内容检查失败：发现 .env、__pycache__、*.pyc 或数据库文件。"
fi
if printf '%s\n' "$inner_list" | grep -Eq '^(web|util)/(tests|data)(/|$)|^(tests|data)(/|$)|(^|/)(tests?|SelfTest)(/|$)|(^|/)test_[^/]+\.py$|(^|/)conftest\.py$'; then
    die "FPK 内容检查失败：发现 tests、data 或测试文件。"
fi
if ! tar -xzOf "$OUTPUT_FPK" manifest | grep -E '^[[:space:]]*checksum[[:space:]]*=' >/dev/null; then
    die "manifest 中没有 fnpack 追加的 checksum。"
fi
if ! tar -xzOf "$OUTPUT_FPK" wizard/install | grep -F '"initValue": "8789"' >/dev/null; then
    die "wizard/install 中未找到默认端口 8789。"
fi

# 8) 输出结果摘要
fpk_bytes="$(wc -c < "$OUTPUT_FPK" | tr -d ' ')"
fpk_sha="$(sha256sum "$OUTPUT_FPK" | awk '{print $1}')"
printf '\n==> 构建完成\n'
printf 'FPK：%s\n' "$OUTPUT_FPK"
printf '大小：%s 字节\n' "$fpk_bytes"
printf 'SHA-256：%s\n' "$fpk_sha"
printf '依赖锁：%s\n' "$LOCK_FILE"
printf '包内文件数：外层 %s，app.tgz %s\n' "$(printf '%s\n' "$outer_list" | wc -l | tr -d ' ')" "$(printf '%s\n' "$inner_list" | wc -l | tr -d ' ')"
