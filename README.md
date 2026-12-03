# LogSight — анализатор логов

Один инструмент, три интерфейса: **терминал** (CLI + интерактивный TUI), **браузер** и **десктоп-окно**.
Загружаете лог любого распространённого формата — получаете сводку, таймлайн, топ ошибок,
HTTP-метрики и список аномалий (всплески ошибок, новые типы ошибок, «тишина» в логах).

```
logsight analyze app.log            # отчёт в терминал
logsight tui app.log                # интерактивный TUI
logsight serve app.log              # веб-интерфейс  → http://127.0.0.1:8765
logsight desktop app.log            # то же в нативном окне
```

## Возможности

| Что | Как |
|---|---|
| Автоопределение формата | JSON lines, logfmt, syslog (RFC3164 и RFC5424), nginx/apache access, docker/k8s CRI-префиксы, «generic» строки python/java/go-логгеров |
| Многострочные записи | Python traceback, Java `at …`/`Caused by:` приклеиваются к родительской записи, тип исключения извлекается |
| Уровни | 8 канонических уровней с синонимами (`warning`→WARN, `crit`→CRITICAL…); для syslog/generic без явного уровня — эвристика по ключевым словам |
| Шаблонизация сообщений | `user 42 not found` и `user 17 not found` → один шаблон `user <n> not found`; это даёт честный «топ ошибок» |
| Таймлайн | автоматический шаг (1с … 7д), стековые столбцы по уровням, клик по столбцу сужает период |
| Аномалии | z-score по корзинам (всплеск записей / всплеск ошибок), новые типы ошибок во второй половине интервала, паузы между записями в 50× длиннее медианы |
| HTTP | коды ответа, 5xx-rate, топ путей/IP/методов, самые медленные запросы, p50/p90/p99 латентность (также из поля `duration_ms` в JSON/logfmt) |
| Фильтры | уровень, regex (`--grep`/`--exclude`), период (`--since 15m`, `--until "2024-01-15 10:00"`), поля (`--where status=500 --where path=/api*`, `duration_ms=>500`) |
| Live | `logsight tail` в терминале, клавиша **F** в TUI, переключатель **live** в вебе (Server-Sent Events); понимает ротацию файлов |
| Экспорт | `--format json|markdown`, кнопка «Экспорт» в вебе, `/api/export` |
| `.gz` | читается напрямую |

## Установка

Нужен Python ≥ 3.11.

```bash
git clone https://github.com/SyntaxErrorGo/logsight.git
cd logsight
./install.sh            # создаёт .venv, ставит пакет, печатает, как добавить в PATH
```

Или вручную:

```bash
python3 -m venv --system-site-packages .venv   # --system-site-packages нужен для нативного окна (GTK/Qt)
.venv/bin/pip install -e ".[desktop,dev]"
.venv/bin/logsight --help
```

Чтобы команда `logsight` была доступна отовсюду:

```bash
ln -sf "$PWD/.venv/bin/logsight" ~/.local/bin/logsight
```

**Десктоп-режим** использует pywebview: на Linux нужен GTK3 + WebKit2GTK с python-биндингами (`python-gobject`, `webkit2gtk-4.1`),
на Windows — WebView2 (есть в системе), на macOS — ничего дополнительно. Если биндингов нет, LogSight автоматически откроет
Chromium/Chrome в режиме `--app` (окно без адресной строки), а если и его нет — обычный браузер.

## Быстрый старт

```bash
logsight demo                        # сгенерировать samples/{app,access,syslog}.log с «подложенными» инцидентами
logsight analyze samples/app.log     # отчёт: 4 аномалии, топ ошибок, латентность
logsight analyze samples/access.log  # HTTP-отчёт: 5xx-rate, p99, подозрительный IP
logsight grep samples/app.log "timeout" -l error --since "2024-01-15 10:30"
logsight tui samples/app.log         # клавиши: 1/2/3 вкладки, / фильтр, E ошибки, F live, Q выход
logsight serve samples/app.log samples/access.log
logsight desktop samples/app.log
```

Подробно: [docs/USAGE.md](docs/USAGE.md). Как это устроено и почему именно так: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
Форматы и правила разбора: [docs/FORMATS.md](docs/FORMATS.md). HTTP API: [docs/API.md](docs/API.md) и `/api/docs` на запущенном сервере.

## Тесты

```bash
.venv/bin/pytest -q
```

## Лицензия

MIT.
