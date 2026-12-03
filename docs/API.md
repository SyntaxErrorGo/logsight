# HTTP API

Запущенный сервер (`logsight serve`) отдаёт интерактивную документацию на `/api/docs` (Swagger UI).

Параметры фильтра общие для `report`, `entries`, `export`: `level`, `grep`, `exclude`, `since`, `until`,
`where` (повторяемый), `source` (повторяемый). Семантика — как у CLI.

| Метод | Путь | Что делает |
|---|---|---|
| GET | `/api/files` | список загруженных файлов: `id, name, path, entries` |
| POST | `/api/upload` (multipart `file`) | загрузить файл → `{id, name, entries}` |
| POST | `/api/open` `{"path": "..."}` | открыть файл по пути на машине сервера |
| POST | `/api/demo` | сгенерировать и открыть три демо-файла |
| DELETE | `/api/files/{id}` | закрыть файл |
| GET | `/api/report/{id}?top=10&z=3` | отчёт (см. `Report.to_dict()`) |
| GET | `/api/entries/{id}?offset=0&limit=200&order=asc` | страница записей `{total, offset, items[]}` |
| GET | `/api/context/{id}/{line_no}?around=10` | записи вокруг строки |
| GET | `/api/export/{id}?fmt=markdown|json` | отчёт в виде файла |
| GET | `/api/tail/{id}` | Server-Sent Events: новые записи файла (`data: {...}` раз в секунду, если есть) |

Пример:

```bash
curl -s 'http://127.0.0.1:8765/api/files'
ID=$(curl -s http://127.0.0.1:8765/api/files | python3 -c 'import sys,json;print(json.load(sys.stdin)[0]["id"])')
curl -s "http://127.0.0.1:8765/api/report/$ID?level=error" | python3 -m json.tool | head -40
curl -s "http://127.0.0.1:8765/api/entries/$ID?where=status=500&limit=3"
curl -N "http://127.0.0.1:8765/api/tail/$ID"      # и в другом терминале: echo "..." >> файл
```
