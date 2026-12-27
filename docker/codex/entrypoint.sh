#!/bin/sh
# Codex CLI app-server: всі native tools увімкнено, workspace = /home/codex/workspace.
# MCP server `codex_app` — наш FastAPI на codex-server:8000/mcp/streamable з
# `show_image` тулою. Bearer береться з env MCP_CALLBACK_TOKEN, той самий що
# валідується settings.MCP_CALLBACK_TOKEN на стороні FastAPI.

set -eu

export RUST_LOG="${RUST_LOG:-warn,codex_app_server=info}"
export NO_COLOR="${NO_COLOR:-1}"

# Codex CLI's internal feedback SQLite blocks main thread на heavy turn'ах
# коли росте без bound'у. Symlink у tmpfs (size-capped) — sidecar's вбудована
# retention тримає її маленькою, INSERT'и instant.
mkdir -p /codex-feedback
rm -f "$HOME/.codex/logs_2.sqlite" "$HOME/.codex/logs_2.sqlite-wal" "$HOME/.codex/logs_2.sqlite-shm"
ln -sf /codex-feedback/logs_2.sqlite "$HOME/.codex/logs_2.sqlite"

cat > "$HOME/.codex/config.toml" <<'EOF'
# Container — наш sandbox boundary. Codex'у власний unshare-sandbox не
# потрібен (і блокувався б Docker seccomp/apparmor без зайвих cap'ів).
sandbox_mode = "danger-full-access"
web_search = "live"

# Усі native tools увімкнені — модель може вільно шукати в інтернеті,
# виконувати shell-команди в /home/codex/workspace, працювати з файлами.
[features]
browser_use = true
computer_use = true
in_app_browser = true
image_generation = true
apps = true
shell_tool = true
unified_exec = true

# Workspace із trust_level=trusted — Codex не питає підтвердження
# для destructive команд у цій папці.
[projects."/home/codex/workspace"]
trust_level = "trusted"

# Streamable-HTTP MCP server у codex-server (FastAPI sub-app /mcp). Тули:
# show_image. Bearer auth — env_var вибирається Codex CLI runtime'ом, ми
# монтуємо його з .env через docker-compose.
[mcp_servers.codex_app]
url = "http://codex-server:8000/mcp/streamable"
bearer_token_env_var = "MCP_CALLBACK_TOKEN"
EOF

if [ -n "${PLAYWRIGHT_MCP_URL:-}" ]; then
cat >> "$HOME/.codex/config.toml" <<EOF

[mcp_servers.playwright]
url = "${PLAYWRIGHT_MCP_URL}"
EOF
fi

# PyCharm answers only requests addressed to localhost, so a URL that reaches
# the host by another name carries the expected Host header with it.
if [ -n "${PYCHARM_MCP_URL:-}" ]; then
cat >> "$HOME/.codex/config.toml" <<EOF

[mcp_servers.pycharm]
url = "${PYCHARM_MCP_URL}"
EOF
if [ -n "${PYCHARM_MCP_HOST:-}" ]; then
cat >> "$HOME/.codex/config.toml" <<EOF
http_headers = { Host = "${PYCHARM_MCP_HOST}" }
EOF
fi
fi

# HTTPS git tokens живуть у vault volume (`~/.ssh/git-credentials`), куди їх
# пише codex-server у рантаймі. Вмикаємо store-helper саме на цей файл.
git config --global credential.helper "store --file=$HOME/.ssh/git-credentials"

# Codex 0.131+ refuses non-loopback WS listener без auth. Per-sidecar shared
# secret (HS256), issuer/audience claims перевіряються на handshake.
: "${CODEX_WS_SECRET:?required for ws-auth signed-bearer-token}"
: "${CODEX_WS_AUDIENCE:?required (e.g. codex-cli-admin)}"
umask 077
printf '%s' "$CODEX_WS_SECRET" > "$HOME/.codex/ws-secret"

exec codex app-server \
  --listen ws://0.0.0.0:4500 \
  --ws-auth signed-bearer-token \
  --ws-shared-secret-file "$HOME/.codex/ws-secret" \
  --ws-issuer "${CODEX_WS_ISSUER:-codex-server}" \
  --ws-audience "$CODEX_WS_AUDIENCE"
