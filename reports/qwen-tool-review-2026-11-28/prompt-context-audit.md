# Stage 2: компактный targeted prompt (offline)

База работы: `5b6d672`, ветка `fix/qwen-workflow`. После `git fetch origin` в локальной ветке и remote refs отдельного коммита stage 1 не было. Этот этап не меняет валидаторы/судью и не подменяет stage 1: сохраняет фактически предоставленные counts/metadata/invalid_example, а неизвестную причину INVALID обозначает как неизвестную.

## Методика

```bash
python -m agent.prompt_audit \
  reports/release-integrated/raw-logs.zip \
  reports/qwen-tool-review-2026-11-28/raw-logs.zip
```

Сравниваем записанные `requests.jsonl` с новой проекцией тех же сохранённых payload и предшествующих этому запросу `trace.jsonl`. При пересборке используется тот же `prompt_rows`, `compact_attempt`, `compact_prompt_feedback`, новый system prompt. Старый `task_progress` проецируется в prepass-summary без повторных модельных проверок. Остальные поля фиксированы; автоматически проверяется равенство problem (включая код и ограничения), offered tools, budget, output_contract, judge, math_hints, pending_evidence. Размер вычислен как `len(json.dumps(messages, ensure_ascii=False).encode('utf-8'))`, ровно метрика входных байтов до транспортного слоя в `Quota.reserve`. В архивах 29 запросов; 15 точных копий исключены по SHA-256 сериализованных messages, 14 уникальных состояний. Новые ссылки на artifact при необходимости моделируются только по метаданным исходной trace-записи, архивы не меняются. `rounds.jsonl` и model completions не используются, API/benchmark не запускаются.

## Результат

| Сохранённые запросы | N | До, bytes | После, bytes | Сокращение |
|---|---:|---:|---:|---:|
| Все | 14 | 158071 | 151870 | 3.92% |
| Первый раунд | 12 | 136983 | 133114 | 2.82% |
| Последующие | 2 | 21088 | 18756 | 11.06% |
| 9-1, round 2 (INVALID) | 1 | 9251 | 8384 | 9.37% |
| 8-5, round 2 (tested_no_hit) | 1 | 11837 | 10372 | 12.38% |

У всех 14 сохранённых запросов новый размер меньше. Два повторных раунда — маленькая выборка, вывод нельзя переносить на все задачи. Это не точная токенизация, не новый score, не тест влияния инструкции на output tokens/truncation. Для таких выводов нужен отдельный разрешённый равнобюджетный A/B; на этом этапе платный API запрещён.

## Регрессии

- Шесть новых тестов `test_prompt_context`: сохранение problem/tools/счётчиков; один INVALID с реальной или явно неизвестной причиной и читаемый artifact; pending collision после history + length completion; длинная гипотеза не блокирует допустимый вызов и отключённые tools не исполняются; отделение prepass; сохранение строки и сообщения диагностики после дополнительных вызовов.
- Профильный набор: 38 тестов, 35 OK, 3 skip (opt-in Docker).
- Полный `tests`: 157 тестов, 117 OK, 4 skip, 33 failures и 3 errors. На исходном `5b6d672` — 151 тест, 111 OK, 4 skip, те же 33 failures и 3 errors по именам. Новых ошибок не обнаружено. Это не полностью зелёный suite.
- `sandbox/tests`: 17, 14 failures и 3 errors; `coverage_engine` с `AVITOHACK_TEST_COVERAGE_SANDBOX=1`: 7, 4 OK, 1 skip, 2 failures. Docker daemon недоступен для текущего пользователя Mac Control: default socket отсутствует, пользовательский socket отвечает permission denied. Реальный Docker end-to-end не подтверждён.
- `retrieval`: 10 OK; `anti_hash`: 17 OK; `code_mode`: 15, 14 OK, 1 skip. `git diff --check` чистый.

Содержимое старых run, quota, logs, judge fingerprints и main не изменено.
