# Overview

`hh_analyze` собирает вакансии HH, парсит детали в PostgreSQL и строит аналитические витрины.

- PostgreSQL: source of truth.
- Google Sheets: витрина для analytics.
- CSV: разовый export.

# Быстрый старт в локальной среде

1. `make up`
2. `make env`
3. `make install`
4. Заполнить `.env` реальными значениями `HH_CLIENT_ID`, `HH_CLIENT_SECRET`, `HH_USER_AGENT`, `DATABASE_URL`
5. `make init-db`
6. `make collect-plan`
7. `make collect-ids`
8. `make fetch-plan`
9. При осознанном доступе к web HH включить `HH_WEB_ENABLE=true`, затем `make fetch-details`
10. `make analytics-rebuild`
11. `make analytics-preview`
12. `make system-summary`

Что даёт `docker-compose.yml`:

- Поднимает только PostgreSQL.
- Порт: `127.0.0.1:54329`.
- Нужен для локального pipeline, analytics и dump/restore.

# Команды Makefile

- `make up` — поднять PostgreSQL.
- `make down` — остановить PostgreSQL.
- `make restart` — перезапустить PostgreSQL.
- `make logs` — смотреть логи контейнера.
- `make ps` — посмотреть состояние контейнера.
- `make install` — установить зависимости через Poetry.
- `make env` — создать `.env` из `.env.example`, если `.env` ещё нет.
- `make init-db` — создать таблицы.
- `make collect-plan` — показать preview конфигурации collect stage.
- `make collect-ids` — собрать `vacancy_id` за диапазон дат.
- `make fetch-plan` — показать preview следующего batch fetch.
- `make fetch-details` — обработать часть очереди.
- `make fetch-one VACANCY_ID=...` — точечно скачать и распарсить одну вакансию.
- `make run-pipeline` — последовательно выполнить `collect-ids` и `fetch-details`.
- `make analytics-rebuild` — пересчитать все analytics tables.
- `make analytics-preview` — показать preview всех analytics tables.
- `make system-summary` — вывести сводку по состоянию БД.
- `make dump-db` — создать dump PostgreSQL.
- `make restore-db` — восстановить PostgreSQL из dump с `--yes`.

Переменные Makefile:

- `DATE_FROM` по умолчанию `2026-05-01`
- `DATE_TO` по умолчанию `2026-05-02`
- `LIMIT` по умолчанию `3`
- `DUMP_OUTPUT` по умолчанию `./dumps/hh_analyze.dump`

Пример:

```bash
make collect-ids DATE_FROM=2026-05-10 DATE_TO=2026-05-12
make fetch-details LIMIT=10
```

# Проверочные и безопасные команды

- `python main.py collect-plan --date-from ... --date-to ...` — preview конфигурации collect stage.
- `python main.py fetch-plan --limit 20` — preview следующего batch fetch без claim/update.
- `python main.py queue show --vacancy-id ...` — посмотреть одну queue запись.
- `python main.py queue reset --vacancy-id ... --dry-run` — preview reset queue state.
- `python main.py queue reset-for-rerun --vacancy-id ... --dry-run` — preview полного rerun reset.
- `python main.py parser-run show --run-id ...` — посмотреть trace конкретного batch run.
- `python main.py parser-run replay --run-id ... --dry-run` — preview replay scope по run.
- `python main.py system-summary` — общая read-only сводка.

Эти команды стоит запускать до destructive или сетевых команд.

# Документация команд

## `python main.py init-db`

- Назначение: создать или актуализировать схему БД.
- Синтаксис: `python main.py init-db`
- Аргументы: нет.
- Что делает: создаёт таблицы очереди, деталей, метаданных, parser runs и analytics tables.
- Что пишет:
  - PostgreSQL: DDL, если таблиц ещё нет.
  - stdout: только логи.
- Когда использовать: первый запуск на новой БД или после ручной очистки локальной базы.

## `python main.py collect-ids --date-from ... --date-to ...`

- Назначение: собрать `vacancy_id` из HH search API и положить их в очередь.
- Синтаксис: `python main.py collect-ids --date-from 2026-05-01 --date-to 2026-05-02`
- Аргументы:
  - `--date-from`: начало диапазона.
  - `--date-to`: конец диапазона.
- Что делает: проходит по `keyword_group -> search_term[]`, собирает ID по каждому term, дедуплицирует внутри группы, пишет очередь и provenance.
- Требование безопасности: нужны `HH_CLIENT_ID` и `HH_CLIENT_SECRET`; токен получается автоматически через `/token`.
- Что пишет:
  - PostgreSQL: `vacancy_queue`, `vacancy_keywords`.
  - stdout: структурные логи по slices и totals.
- Когда использовать: перед `fetch-details`, чтобы наполнить очередь.

## `python main.py collect-plan --date-from ... --date-to ...`

- Назначение: безопасно посмотреть конфигурацию будущего `collect-ids` запуска.
- Синтаксис: `python main.py collect-plan --date-from 2026-06-01 --date-to 2026-06-02`
- Что делает: только печатает preview текущих `keyword_group`, `search_terms`, API delay range, API safety limits, `search_area`, `per_page`.
- Что пишет:
  - stdout: JSON preview без HTTP-запросов и без записей в БД.
- Когда использовать: перед `collect-ids`, чтобы понять ширину поиска и активные guardrails.

## `python main.py fetch-details --limit ...`

- Назначение: обработать pending-очередь и сохранить распарсенные вакансии.
- Синтаксис: `python main.py fetch-details --limit 1000`
- Аргументы:
  - `--limit`: сколько записей взять из очереди за запуск.
- Что делает: claim pending IDs, пропускает уже сохранённые `done` вакансии без повторного fetch, остальные скачивает, парсит и сохраняет.
- Требование безопасности: real HH web fetch по умолчанию выключен; для осознанного включения нужен `HH_WEB_ENABLE=true`.
- Что пишет:
  - PostgreSQL: `vacancy_details`, `vacancy_details_meta`, `vacancy_queue`, `parser_runs`.
  - stdout: логи fetch/parse/status.
- Когда использовать: после `collect-ids` или как повторный processing pass.

Важно:
- команда работает только при `HH_WEB_ENABLE=true`
- без этого выполнение будет остановлено safety policy

Важно:
- команда работает только при `HH_WEB_ENABLE=true`
- без этого сработает `SafetyPolicyError`

## `python main.py fetch-plan --limit ...`

- Назначение: безопасно посмотреть, какие `pending` записи будут следующими для batch fetch.
- Синтаксис: `python main.py fetch-plan --limit 20`
- Аргументы:
  - `--limit`
  - `--stale-after-minutes 5`
- Что делает: только читает БД; показывает preview без claim/update.
- Что печатает:
  - `limit`
  - `stale_after_minutes`
  - `count`
  - `items[]` с `vacancy_id`, `queue_status`, `attempts`, `has_details_meta`, `details_meta_status`, `would_skip_existing`
- Когда использовать: перед `fetch-details`, чтобы оценить объём реального web fetch и `skipped_existing`.

## `python main.py queue requeue-stale`

- Назначение: вручную вернуть зависшие `processing` записи обратно в `pending`.
- Синтаксис: `python main.py queue requeue-stale`
- Аргументы:
  - `--stale-after-minutes 5` — свой порог stale timeout.
- Что делает: ищет `processing` записи старше заданного порога, возвращает их в `pending`. Записи с `attempts >= MAX_ATTEMPTS` переводятся в `failed`.
- Что пишет:
  - PostgreSQL: обновляет `vacancy_queue`.
  - stdout: логи `queue_requeue_stale_started` и `queue_requeue_stale_done`.
- Когда использовать: если `fetch-details` был убит и часть очереди зависла в `processing`.

## Queue operations

### `python main.py queue show --vacancy-id 133515808`

- Показывает одну запись из `vacancy_queue` в JSON.
- Полезно для быстрой диагностики без SQL.

### `python main.py queue reset --vacancy-id 133515808`

- Сбрасывает одну запись обратно в `pending`.
- Очищает `error`, `http_status`, `processing_started_at`, `processed_at`.
- `attempts` не уменьшает.
- `vacancy_details` и `vacancy_details_meta` не удаляет.
- Может привести к `fetch_details_skipped_existing`, если parsed data уже есть.

### `python main.py queue reset-for-rerun --vacancy-id 133515808`

- Сбрасывает одну запись обратно в `pending`.
- Очищает queue state как `queue reset`.
- Удаляет существующие parsed artifacts из:
  - `vacancy_details`
  - `vacancy_details_meta`
- `attempts` не уменьшает.
- Использовать, если нужен полный повторный `fetch/parse/save`.

## `python main.py fetch-one --vacancy-id ...`

- Назначение: точечно скачать и распарсить одну вакансию по известному `vacancy_id`.
- Синтаксис: `python main.py fetch-one --vacancy-id 133515808`
- Аргументы:
  - `--vacancy-id`: ID вакансии.
  - `--print-json`: дополнительно напечатать итоговый JSON в stdout.
  - `--force`: принудительно заново скачать и перепарсить вакансию, даже если она уже сохранена как `done`.
- Что делает: не использует очередь как источник работы. По умолчанию уже сохранённую `done` вакансию не трогает; с `--force` идёт полным fetch/parse/save циклом.
- Семантика статусов совпадает с `fetch-details`: `done`, `skipped_existing`, `skipped`, `failed`, `blocked`.
- Что пишет:
  - PostgreSQL: `vacancy_details`, `vacancy_details_meta`.
  - если запись уже есть в `vacancy_queue`, обновляет её статус.
  - stdout: логи, и при `--print-json` итоговый JSON.
- Когда использовать: ручная диагностика одной вакансии без batch queue.

## `python main.py run --date-from ... --date-to ... --limit ...`

- Назначение: выполнить `collect-ids`, затем `fetch-details`.
- Синтаксис: `python main.py run --date-from 2026-05-01 --date-to 2026-05-02 --limit 1000`
- Аргументы:
  - `--date-from`
  - `--date-to`
  - `--limit`
- Что делает: запускает полный pipeline в одном процессе.
- Что пишет:
  - PostgreSQL: всё, что пишут `collect-ids` и `fetch-details`.
  - stdout: объединённые логи обеих стадий.
- Когда использовать: быстрый локальный прогон без разбиения на шаги.

## `python main.py reparse-local --html-file ... --vacancy-id ...`

- Назначение: локально проверить парсер на сохранённом HTML.
- Синтаксис: `python main.py reparse-local --html-file ./sample.html --vacancy-id 133218911`
- Аргументы:
  - `--html-file`: путь к локальному HTML.
  - `--vacancy-id`: ID вакансии для итогового JSON.
- Что делает: читает локальный HTML, запускает парсер и печатает итоговый JSON.
- Что пишет:
  - stdout: итоговый parsed JSON.
  - PostgreSQL: ничего.
- Когда использовать: отладка parser coverage и parse regressions.

## `python main.py analytics rebuild keywords`

- Назначение: пересчитать `analytics_keywords`.
- Синтаксис: `python main.py analytics rebuild keywords`
- Аргументы:
  - `--group Python` — пересчитать только одну группу.
- Что делает: агрегирует объединённый skill set из `payload.key_skills`, `payload.section_skills.requirements`, `payload.section_skills.responsibilities`, `payload.section_skills.conditions`.
- Что пишет:
  - PostgreSQL: `analytics_keywords`.
  - stdout: логи rebuild.
- Когда использовать: после новых parsed vacancies.

## `python main.py backfill section-skills`

- Назначение: пересчитать `section_skills` для уже сохранённых `vacancy_details` без повторного web fetch.
- Синтаксис: `python main.py backfill section-skills`
- Аргументы:
  - `--limit 100`
  - `--keyword-group Python`
- Что делает: читает payload из PostgreSQL, пересчитывает `section_skills`, при изменении обновляет `vacancy_details.payload` и `vacancy_details_meta.content_hash`.
- Когда использовать: после изменения логики `section_skills`, перед `analytics rebuild keywords`.

## `python main.py analytics rebuild queue_status`

- Назначение: пересчитать `analytics_queue_status`.
- Синтаксис: `python main.py analytics rebuild queue_status`
- Аргументы: нет.
- Что делает: считает количество записей по статусам очереди.
- Что пишет:
  - PostgreSQL: `analytics_queue_status`.
  - stdout: логи rebuild.
- Когда использовать: для операционного контроля пайплайна.

## `python main.py analytics rebuild all`

- Назначение: пересчитать все analytics tables.
- Синтаксис: `python main.py analytics rebuild all`
- Аргументы: нет.
- Что делает: fail-fast rebuild всех зарегистрированных analytics tables.
- Что пишет:
  - PostgreSQL: `analytics_keywords`, `analytics_queue_status`.
  - stdout: логи по каждой таблице.
- Когда использовать: после batch processing или restore dump.

## `python main.py analytics preview keywords --limit ...`

- Назначение: быстро посмотреть top skills без SQL.
- Синтаксис: `python main.py analytics preview keywords --limit 20`
- Аргументы:
  - `--group Python` — показать только одну группу.
  - `--limit`: сколько строк вывести.
- Что делает: читает строки из `analytics_keywords` и печатает JSON preview.
- Что пишет:
  - stdout: JSON.
  - PostgreSQL: ничего.
- Когда использовать: локальная проверка результата rebuild.

## `python main.py analytics preview queue_status --limit ...`

- Назначение: быстро посмотреть агрегаты очереди.
- Синтаксис: `python main.py analytics preview queue_status --limit 20`
- Аргументы:
  - `--limit`: сколько строк вывести.
- Что делает: читает `analytics_queue_status` и печатает JSON preview.
- Что пишет:
  - stdout: JSON.
  - PostgreSQL: ничего.
- Когда использовать: диагностика состояния pipeline.

## `python main.py analytics preview all --limit ...`

- Назначение: посмотреть preview всех analytics tables.
- Синтаксис: `python main.py analytics preview all --limit 20`
- Аргументы:
  - `--limit`: лимит на каждую analytics table отдельно.
- Что делает: печатает JSON по всем analytics tables блоками.
- Что пишет:
  - stdout: JSON.
  - PostgreSQL: ничего.
- Когда использовать: быстрый локальный sanity-check после rebuild.

## `python main.py analytics sync-google-sheets keywords`

- Назначение: выгрузить `analytics_keywords` в Google Sheets.
- Синтаксис: `python main.py analytics sync-google-sheets keywords`
- Аргументы:
  - `--group Python` — синкать только одну группу.
- Что делает: открывает spreadsheet, очищает tab и записывает строки analytics.
- Что пишет:
  - Google Sheets: worksheet вида `keywords_python`.
  - stdout: логи sync.
- Когда использовать: обновление витрины skills.

## `python main.py analytics sync-google-sheets queue_status`

- Назначение: выгрузить `analytics_queue_status` в Google Sheets.
- Синтаксис: `python main.py analytics sync-google-sheets queue_status`
- Аргументы: нет.
- Что делает: обновляет worksheet для queue status.
- Что пишет:
  - Google Sheets: worksheet `queue_status` или значение `GOOGLE_SHEET_TAB_QUEUE_STATUS`.
  - stdout: логи sync.
- Когда использовать: публикация операционной сводки.

## `python main.py analytics sync-google-sheets all`

- Назначение: выгрузить все analytics tables в Google Sheets.
- Синтаксис: `python main.py analytics sync-google-sheets all`
- Аргументы: нет.
- Что делает: fail-fast sync всех registered analytics tables.
- Что пишет:
  - Google Sheets: все соответствующие tabs.
  - stdout: логи по каждой таблице.
- Когда использовать: полное обновление витрины.

## `python main.py analytics export-csv keywords --output ...`

- Назначение: выгрузить `analytics_keywords` в CSV.
- Синтаксис: `python main.py analytics export-csv keywords --output ./exports/keywords.csv`
- Аргументы:
  - `--group Python` — выгрузить только одну группу.
  - `--output`: путь к CSV-файлу.
- Что делает: читает analytics rows и пишет CSV.
- Что пишет:
  - файловая система: CSV-файл.
  - stdout: логи export.
- Когда использовать: разовый обмен данными вне Google Sheets.

## `python main.py analytics export-csv queue_status --output ...`

- Назначение: выгрузить `analytics_queue_status` в CSV.
- Синтаксис: `python main.py analytics export-csv queue_status --output ./exports/queue_status.csv`
- Аргументы:
  - `--output`: путь к CSV-файлу.
- Что делает: пишет CSV со статусами очереди.
- Что пишет:
  - файловая система: CSV-файл.
  - stdout: логи export.
- Когда использовать: локальная отчётность или ручная проверка.

## `python main.py system-summary`

- Назначение: получить общую сводку по состоянию системы.
- Синтаксис: `python main.py system-summary`
- Аргументы: нет.
- Что делает: считает queue status, количество деталей, provenance и analytics rows.
- Что пишет:
  - stdout: JSON с `generated_at` и counts.
  - PostgreSQL: ничего.
- Когда использовать: быстрый health-check без SQL.

## `python main.py dump-postgres --output ...`

- Назначение: создать dump PostgreSQL.
- Синтаксис: `python main.py dump-postgres --output ./dumps/hh_analyze.dump`
- Аргументы:
  - `--output`: путь к dump-файлу.
- Что делает: запускает `pg_dump` в custom format. Если `pg_dump` не установлен на хосте, используется `pg_dump` внутри `docker compose` postgres-контейнера.
- Что пишет:
  - файловая система: dump-файл.
  - stdout: логи.
- Когда использовать: локальный backup, перенос базы, подготовка к restore.

## `python main.py restore-postgres --input ... --yes`

- Назначение: восстановить PostgreSQL из dump-файла.
- Синтаксис: `python main.py restore-postgres --input ./dumps/hh_analyze.dump --yes`
- Аргументы:
  - `--input`: путь к dump-файлу.
  - `--yes`: обязательное подтверждение destructive операции.
- Что делает: запускает `pg_restore` в текущую БД. Если `pg_restore` не установлен на хосте, используется `pg_restore` внутри `docker compose` postgres-контейнера.
- Что пишет:
  - PostgreSQL: восстанавливает данные из dump.
  - stdout: логи restore.
- Когда использовать: поднять локальную копию данных для анализа.

# Environment variables

- `HH_CLIENT_ID` — client id HH OAuth application.
- `HH_CLIENT_SECRET` — client secret HH OAuth application.
- `HH_USER_AGENT` — обязательный User-Agent.
- `DATABASE_URL` — строка подключения к PostgreSQL.
- `REQUEST_DELAY_SECONDS` — фиксированная пауза для web HTML fetch.
- `HH_API_DELAY_MIN_SECONDS` — нижняя граница плавающей паузы для запросов к `HH_API_BASE_URL`.
- `HH_API_DELAY_MAX_SECONDS` — верхняя граница плавающей паузы для запросов к `HH_API_BASE_URL`.
- `PARSER_VERSION` — версия парсера.
- `MAX_ATTEMPTS` — лимит попыток обработки вакансии.
- `CAPTCHA_STOP` — останавливать ли processing при captcha/block.
- `HH_API_BASE_URL` — base URL search API.
- `HH_WEB_BASE_URL` — base URL HTML вакансий.
- `GOOGLE_SERVICE_ACCOUNT_JSON_PATH` — путь к JSON service account.
- `GOOGLE_SPREADSHEET_ID` — ID spreadsheet.
- `GOOGLE_SHEET_TAB_KEYWORDS` — tab для `analytics_keywords`.
- `GOOGLE_SHEET_TAB_QUEUE_STATUS` — tab для `analytics_queue_status`.

Минимально необходимые переменные для collect stage:
- `HH_CLIENT_ID`
- `HH_CLIENT_SECRET`
- `HH_USER_AGENT`
- `DATABASE_URL`

# Data model

- `vacancy_queue` — очередь ID и статусы обработки.
- `vacancy_keywords` — связь вакансии с `keyword_group` и `search_term`.
- `vacancy_details` — итоговый parsed JSON по вакансии.
- `vacancy_details_meta` — метаданные парсинга и качества.
- `parser_runs` — метрики запусков `fetch-details`.
- `parser_run_items` — per-vacancy trace конкретного batch run.
- `analytics_keywords` — частотность объединённого skill vocabulary (`key_skills` + `section_skills.*`) внутри `keyword_group`.
- `analytics_queue_status` — агрегаты очереди по статусам.

# Google Sheets sync

- Перед sync должны быть заданы `GOOGLE_SERVICE_ACCOUNT_JSON_PATH` и `GOOGLE_SPREADSHEET_ID`.
- Tabs по умолчанию:
  - `keywords_<group>`
  - `queue_status`

# Keyword groups

- `keyword_group` — верхний ключ, например `Python`.
- `search_term` — конкретный term для HH search, например `Python developer`.
- `analytics_keywords` считает skills отдельно внутри каждого `keyword_group`.
- Одна вакансия внутри одной группы даёт конкретный skill максимум один раз, даже если он встречается и в `key_skills`, и в нескольких `section_skills`.
- Частотность skills считается по уникальным `vacancy_id` внутри `keyword_group`, независимо от количества `search_term`, по которым вакансия была найдена.
- Для `keywords` в Google Sheets создаются отдельные tabs по группам, например `keywords_python`, `keywords_cpp`, `keywords_rust`.
- `section_skills` — отдельное поле в payload; это whitelist extraction по секциям `requirements`, `responsibilities`, `conditions` на основе `analytics_keywords` из PostgreSQL, не замена `key_skills`.

# HH API доступ

- Для запросов к `HH_API_BASE_URL` используется плавающая пауза в диапазоне `HH_API_DELAY_MIN_SECONDS..HH_API_DELAY_MAX_SECONDS`.
- Пауза относится только к API client для `collect-ids`.
- `REQUEST_DELAY_SECONDS` остаётся для прочих HTTP-потоков, включая HTML fetch.
- Для `/vacancies` приложение получает application token по схеме `client_credentials` через `/token`.
- Затем bearer token отправляется в заголовке `Authorization`.
- Для запросов также отправляется обязательный заголовок `HH-User-Agent`.
- Поток: `HH_CLIENT_ID` + `HH_CLIENT_SECRET` -> `/token` -> `access_token` -> `/vacancies`.

# Safety limits

- `HH_API_MAX_REQUESTS_PER_RUN` — жёсткий лимит HTTP-запросов к `api.hh.ru` за один запуск `collect-ids`.
- `HH_WEB_MAX_REQUESTS_PER_RUN` — жёсткий лимит HTML-запросов за один запуск `fetch-details`.
- `HH_API_MAX_429_PER_RUN` — допустимое количество ответов `429` за один запуск `collect-ids`.
- `HH_WEB_MAX_BLOCKED_PER_RUN` — допустимое количество detected block/captcha событий за один запуск `fetch-details`.
- `HH_API_MAX_401_403_PER_RUN` — допустимое количество ответов `401/403` за один запуск `collect-ids`.
- `HH_WEB_ENABLE` — по умолчанию `false`; блокирует `fetch-details` против реального HH web до явного включения.
- `QUEUE_PROCESSING_STALE_MINUTES` — через сколько минут `processing` считается зависшим и может быть возвращён в `pending`.
- При превышении любого лимита запуск останавливается fail-fast и пишет structured log с причиной.

# PostgreSQL dump / restore

- Dump: `python main.py dump-postgres --output ./dumps/hh_analyze.dump`
- Restore: `python main.py restore-postgres --input ./dumps/hh_analyze.dump --yes`

# Parser run trace

- `python main.py parser-run show --run-id <uuid>` — печатает header из `parser_runs` и items из `parser_run_items`.
- `python main.py parser-run replay --run-id <uuid>` — по умолчанию берёт `failed,blocked,skipped` items этого run.
- `--mode queue-reset` — сбрасывает queue state обратно в `pending`.
- `--mode queue-reset-for-rerun` — сбрасывает queue и удаляет `vacancy_details` + `vacancy_details_meta`.
- `--mode fetch-one` — точечно прогоняет каждый `vacancy_id` через single-shot flow.
- `--statuses failed,blocked` — явный фильтр по статусам.
- `--dry-run` — показывает preview JSON без изменений в БД.
- Это operational trace batch `fetch-details`, не source of truth.

# Known limitations

- Нет migration framework.
- `db.py` всё ещё содержит несколько зон ответственности.
- Google Sheets и CSV не являются source of truth.
- Команды и документация больше не опираются на mock API; для локального прогона нужен реальный HH OAuth application access через `client_credentials`.
