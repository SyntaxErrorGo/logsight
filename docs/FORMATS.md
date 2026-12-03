# Форматы и правила разбора

Каждая строка превращается в `LogEntry`:

| Поле | Что это |
|---|---|
| `line_no` | номер первой строки записи в файле |
| `raw` | исходный текст (для многострочных — все строки) |
| `message` | текст сообщения без времени/уровня/источника |
| `timestamp` | `datetime` или `None` |
| `level` | один из TRACE DEBUG INFO NOTICE WARN ERROR CRITICAL FATAL, или `None` |
| `source` | logger / host / program / ip — «кто написал» |
| `format` | какой парсер распознал строку |
| `fields` | структурные поля (см. ниже), доступны в `--where` |

Синонимы уровней: `warning`→WARN, `err`→ERROR, `crit`/`alert`→CRITICAL, `emerg`/`panic`→FATAL, `verbose`→TRACE,
`fine`/`finer`→DEBUG, `severe`→ERROR.

## JSON lines — `format: json`
```json
{"time":"2024-01-15T10:23:45Z","level":"error","msg":"db down","logger":"app.db","request_id":"abc"}
```
Сообщение: первое из `message, msg, text, event, log, error`. Уровень: `level, lvl, severity, levelname, loglevel, @l`.
Время: `timestamp, time, ts, @timestamp, t, asctime, datetime` (строка или unix epoch).
Источник: `logger, name, service, app, component, caller, host, container`. Все остальные ключи → `fields`.

## nginx / apache combined — `format: access`
```
10.0.0.1 - alice [15/Jan/2024:10:23:45 +0300] "GET /api/users HTTP/1.1" 500 123 "https://ref" "curl/8" 0.812
```
`fields`: `ip, method, path, status, size, user_agent, referer, user, duration_ms` (последнее — если в конце строки
есть `$request_time`). Уровень выводится из статуса: 5xx → ERROR, 4xx → WARN, иначе INFO. `source` = ip.

## syslog — `format: syslog`
RFC3164: `Jan 15 10:23:45 host1 sshd[1234]: Failed password …` → `fields: host, program, pid`. Год — текущий.
RFC5424: `<11>1 2024-01-15T10:23:45Z host app 1 - - msg` → уровень из PRI (`pri % 8`), `fields: host, program, pid, msgid, structured_data`.
Если уровня нет — эвристика по словам, `fields.level_inferred = true`.

## logfmt — `format: logfmt`
```
time=2024-01-15T10:23:45Z level=error msg="disk full" dev=sda1
```
Распознаётся, если пары `key=value` покрывают ≥ 60 % строки. `msg`/`message`, `level`/`lvl`, `time`/`ts`/`t` вынимаются
в соответствующие поля, остальное → `fields`.

## generic — `format: generic`
Любая строка. Ищется первая метка времени в первых 64 символах, уровень в первых 48 символах после неё,
источник вида `app.db:` / `[main]` / `module -`. Покрывает python `logging`, log4j/logback, Go `log`, .NET.
```
2024-01-15 10:23:45,123 ERROR app.db: connection refused
[2024-01-15T10:23:45Z] [main] WARN  Cache miss
15.01.2024 10:23:45 Сервис запущен
```

## docker / kubernetes (CRI)
Префикс `2024-01-15T10:23:45.123456789Z stdout F ` снимается, остаток разбирается цепочкой. `fields.stream` = stdout/stderr;
stderr без явного уровня → ERROR.

## Многострочные записи
Строка-продолжение приклеивается к предыдущей записи, если начинается с: пробелов/таба, `at `, `Caused by:`,
`... N more`, `Traceback (most recent`, `File "`, либо — внутри уже начатого трейсбека — `SomeError:`.
`fields.multiline` = число строк, `fields.exception` = первое найденное `*Error`/`*Exception`.

## Метки времени
ISO 8601 (`T` или пробел, доли секунд, `Z` или `±HH:MM`), `15/Jan/2024:10:23:45 +0300`, `Jan 15 10:23:45`,
`15.01.2024 10:23:45`, unix epoch (секунды, с дробной частью).

## Сжатые файлы
`.gz` читается прозрачно (`gzip.open`).
