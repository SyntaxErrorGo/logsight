#!/usr/bin/env bash
# Установка LogSight в изолированное окружение + симлинк в ~/.local/bin
set -euo pipefail
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
"$PY" -c 'import sys; assert sys.version_info >= (3, 11), "нужен Python 3.11+"'
# --system-site-packages: чтобы pywebview видел системные GTK/Qt-биндинги (нужно только для нативного окна)
[ -d .venv ] || "$PY" -m venv --system-site-packages .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -e ".[desktop,dev]"
mkdir -p ~/.local/bin
ln -sf "$PWD/.venv/bin/logsight" ~/.local/bin/logsight
echo "✓ установлено: $(.venv/bin/logsight --version)"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "⚠ добавьте в PATH:  export PATH=\"\$HOME/.local/bin:\$PATH\"";; esac
echo "Попробуйте:  logsight demo && logsight analyze samples/app.log"
