# AGENTS.md — инструкции для машинных агентов

Scope: весь репозиторий. Цель: максимизировать число **валидных, воспроизводимых** контртестов на неизвестных задачах, не оптимизировать результат под тренировочные ID.

## Тестовая интеграция codex/integrated-agent

- Рабочий промпт находится в agent/QWEN_PROMPT.txt и загружается agent.loop.
  JSON-нормализация находится в agent/protocol.py. Не восстанавливай незаконченный
  Python-код и не меняй семантику tool arguments при исправлении формата.
- Diagnose/analyze_source — только advisory. UBSan/ASan, Python dev-mode и AST
  не присваивают verified и не создают judge verdict. Каждый найденный вход
  подтверждай обычной сборкой с доверенной валидацией/проверкой ответа.
- Произвольные анализаторы и исходники исполняются только в Docker. Для ASan
  разрешён отдельный RLIMIT_AS; физическая память остаётся ограничена контейнером.
- API errors не увеличивают rounds/setup_rounds. api_requests/setup_requests
  считают попытки, неопределённые резервы остаются списанными; соблюдай Retry-After.
- В benchmark диагностика включена, --no-diagnostics предназначен для отдельного
  сопоставимого прогона. Изменение режима требует нового каталога результатов.
- Новые векторы используют 512 токенов; прежние 192-токенные индексы остаются
  совместимыми до явного embed --rebuild. Не меняй только query-токенизацию.
- Полный цикл и ограничения: agent/DIAGNOSTICS.md. При изменении диагностики
  запускай также sandbox/tests/test_diagnostics.py и tests/test_diagnostic_session.py.

## Неприкосновенные требования

- Единица работы — задача: statement + предоставленный correct reference + несколько неправильных solutions. Один benchmark обрабатывает задачи последовательно. Контекст, генератор, валидатор, corpus и judge revision не переносятся между задачами.
- Очередью управляет Python. Модель анализирует только выбранное ещё не закрытое решение, формулирует конкретную гипотезу и выбирает инструменты. Не заставляй LLM выбирать следующий solution ID.
- Эталон предоставлен организатором: не генерируй его заново в task-oriented benchmark. Не раскрывай исходник эталона целевой модели. Выполняй его для сравнения результатов.
- Для supplied reference передавай memory_limit_mb из manifest и существующий timeout=max(8,time_limit_s). Лимиты решения не менять; manifest уже учитывает memory/time в fingerprint. Generated oracle и validator/checker сохраняют прежние лимиты.
- Общие тесты применяй к незакрытым решениям текущей задачи. Не хардкодь найденные входы, ID задач и баги тренировочного набора в универсальный агент. Локальные специализированные валидаторы допустимы только как часть benchmark judge, а не как алгоритм поиска для неизвестных задач.
- Любой недоверенный код (решения, генераторы, валидаторы, чекеры, эталоны) выполняй только через Docker sandbox, без доступа к сети, секретам и файлам хоста. Не используй host exec/eval для LLM-кода.
- Verified означает подтверждённую валидность входа и воспроизводимый WA/RE/CPU TLE. CE, сбой инфраструктуры и wall timeout не засчитывай. При нескольких допустимых ответах используй семантический checker, а не слепое сравнение строк. Сгенерированный валидатор/чекер не становится доверенным автоматически после примеров.
- Сохраняй preliminary/candidate отдельно от verified. Не выдавай кандидата за подтверждённый результат. Не отправляй архив организатору без явного запроса пользователя.

## Канонические точки входа

Работай из корня репозитория. `run-night` выбирает доступный Python с numpy и openai; можно явно задать AVITOHACK_PYTHON.

Без API:

```bash
./run-night preflight
./run-night benchmark plan --run results/<new-run>
./run-night benchmark report --run results/<existing-run>
./run-night benchmark export --run results/<existing-run>
python -m retrieval.setup --lexical-only --skip-codeflaws
```

Платный запуск, **только с явного разрешения пользователя**:

```bash
./run-night benchmark run --run results/<new-run> \
  --output-budget 200000 --wall-seconds 3600 --export
```

Внешние задачи: добавь одинаковые `--manifest <path> --trust-manifest-judge` к plan/run/report/export, если предоставленный judge действительно доверенный. Импорт: `./run-night prepare <folder> <manifest> --include-reference --default-time 2 --default-memory 256`. Проверь actual limits и comparison. Для provisional результатов допустим отдельный `--include-candidates`.

## Карта реализации

| Компонент | Ответственность |
|---|---|
| agent/bench.py | config_for, execute, process_task, setup, make_report; task-level этапы, round-robin, scope quota |
| agent/launch.py | импорт manifest, preflight, export_run; старый совместимый CLI |
| agent/loop.py | messages, parse_action, run_loop; JSON protocol, model rounds, automatic fallback |
| agent/session.py | Session, TOOLS, call, _batch, _check; инструменты, лимиты, журнал |
| agent/external.py | ExternalSession; generated judge revisions, provisional evidence |
| agent/quota.py | Quota.reserve/settle, scoped_summary; постоянная атомарная квота |
| agent/generator.py | generate(code, seed, count), изолированная генерация |
| agent/stress_templates.py | generic arrays, graphs, strings, matrices, numbers, intervals |
| agent/rag_replay.py | historical, adapt, select, session_replay; источник/адаптация тестов |
| evaluation/dataset.py | локальный доверенный набор и fingerprints |
| evaluation/external.py | внешние задачи, validity, expected_output, check_external |
| evaluation/storage.py | RunStore, append-only checks, content-addressed corpus |
| evaluation/benchmark.py | check_group, summary, export |
| sandbox/ | изолированное выполнение, компиляция, CPU/память |
| coverage_engine/ | advisory branch/line coverage |

Основная реализация — agent.bench, не ранние stub main.py, benchmark.py или agent.search. Сохраняй совместимость старых публичных API, если не согласовано иначе.

## Anti-hash: контракт для агента

- Модуль `anti_hash/`: `detect(code, statement)`, `TOOLS`, `tool_call(name, args)`; см. [anti_hash/README.md](anti_hash/README.md). Не исполняет целевой код и не расходует API.
- Инструменты: `find_hash_collision(base, mod, ...)`, `find_double_hash_collision(base1, mod1, base2, mod2, ...)`, `aggregate_examples(low, high)`. Используй фактические параметры/арифметику/алфавит из решения, не тренировочные константы. Двойной поиск: auto/direct/compose; длина 192–256 часто полезна, но никогда не превышай ограничения задачи. `not_found` не доказывает отсутствия коллизий.
- В этой ветке Session уже регистрирует релевантные TOOLS и dispatch tool_call; loop передаёт компактные math_hints. Не дублируй регистрацию. Call/time budget учитываются, judge-test списывается только при проверке stdin. Не передавай все стратегии в каждый запрос.
- `verified_collision` подтверждает только математическое совпадение хешей. Преобразуй пару в допустимый stdin и проверь существующим judge с предоставленным эталоном/чекером; только он может подтвердить WA/RE/CPU TLE.
- Проверка: `python -m unittest discover -s anti_hash -v`. Не запускай платный benchmark для этой проверки.

## Протокол агента

Targeted search: модель возвращает JSON object с hypothesis и 1..3 calls, например:

```json
{"hypothesis":"Explain a concrete faulty invariant","calls":[{"tool":"stress_test","args":{"seed":7,"count":32}}]}
```

Имена и аргументы сверяй с agent/session.py и agent/external.py. stress_test доступен после установки общего генератора. generate_and_test принимает Python-код; при templates=true внутри sandbox доступен stress. Предпочтительный генератор — def generate(seed,count), возвращающий list[str]. Единый Docker-адаптер обслуживает setup/stress_test/generate_and_test; legacy stdout JSON поддерживается. Готовые inputs проверяются отдельно и не считаются установленным генератором. До установки выполняются два smoke-seed: все возвращённые уникальные входы должны быть приняты validator; UNKNOWN и INVALID блокируют установку. Повторы и одинаковые seed-результаты допустимы и учитываются в статистике. Repair feedback содержит проблемный stdin или preview+input_id и причину. Smoke не устанавливает доверие к validator и не доказывает корректность остальных входов. Полный контракт: agent/GENERATORS.md. Установка judge допустима при отсутствии/исправлении валидатора или checker, но не для замены supplied reference.

При готовом supplied/local judge порядок bench: samples → bootstrap → rag → setup → random → targeted → done. При отсутствующем validator/comparison setup идёт перед bootstrap/rag. Сначала проход с first_rounds по всем выбранным задачам и оставшимся решениям, затем увеличение потолка на один раунд за глобальный проход. Сессии задач остаются изолированными; process_task по-прежнему работает только с одной задачей. Python автоматически запускает подготовленные дешёвые тесты; LLM используется для анализа и генерации. Не повторяй известные неудачные попытки. RAG предоставляет исторические входы, а не доверенный ожидаемый ответ.

## Структурированная обратная связь инструментов

- `agent/feedback.py` формирует типизированные summaries для recent_attempts/recent/history: сохраняй целые пары коллизий, параметры, input_id, сообщения и номера строк диагностики. Не заменяй результаты слепым JSON preview.
- Если результат не помещается, `Session` сохраняет разрешённые tool outputs в `sessions/<mode>/<solution>/feedback-artifacts/<sha256>.json`. `get_artifact({"artifact_id":"...","offset":0})` возвращает до 1200 символов сериализованного JSON; следуй next_offset, пока он не null. Размер артефакта ограничен 128000 символами. Не принимай пути к файлам, не открывай чужую сессию и не добавляй предоставленный эталон в артефакты. Вызовы чтения расходуют обычный call budget, не judge-test.
- `history({"limit":6,"offset":0})` возвращает структурированную страницу от новых результатов к старым; чтение history/get_artifact не включается в неё. Следуй next_offset для более старых записей.
- `completion_content` безопасно разбирает пустые choices и отсутствующий content. Полученный неполный completion расходует фактический usage и один предусмотренный раунд, сохраняет feedback; finish_reason=length не исполняется. Транспортные ошибки по-прежнему не расходуют search/setup round и сохраняют uncertain reservation. Скрытых API retries нет.
- Регрессии: `PYTHONPATH=tests:. python -m unittest test_audit_feedback test_math_session test_protocol -v`; настоящий Docker + mock API: `AVITOHACK_TEST_AUDIT_DOCKER=1 PYTHONPATH=tests:. python -m unittest test_audit_feedback -v`.

## Бюджет и возобновление

- Жёсткий общий лимит разработки — 200000 выходных токенов, накопительно, включая uncertain reservations. Не создавай новый quota-файл для обхода лимита.
- Настройки benchmark по умолчанию: task_output=20000, task_input=60000, setup_output=5000, solution_output=6000, setup_rounds=2, first_rounds=2, max_rounds=6, max_tokens=1600. Локальный часовой лимит входа 450000, выбран консервативно по обновлённому экрану квоты; серверная квота имеет приоритет.
- Используй Quota.reserve до вызова API и settle после. При неопределённом исходе сохрани резерв. Не запускай скрытые retries, реальные API-пилоты или полный Qwen benchmark без явного разрешения. Для автотестов используй injected chat и изолированный тестовый quota.
- Benchmark version=2 включает json_object по умолчанию (без скрытого fallback API); --text-protocol только для нового каталога. Старые планы доступны для report/export, новый execute их не продолжает. Сохраняй неизменный benchmark-plan.json и путь прогона при resume. quota-ledger.json фиксирует путь журнала; --quota-file должен указывать тот же существующий накопительный журнал. Не смешивай независимые эксперименты; не используй ручной corpus в чистом benchmark. Не изменяй/удаляй существующие результаты без разрешения.
- Если API остановлен, сохрани отчёт и состояние; не представляй частичный прогон как полный.

## Логи и артефакты

После benchmark анализируй report.json и report.md (score, tools по origin, стратегия первого подтверждения, usage), timeline.md (читаемый журнал), events.jsonl (состояния цикла), checks.jsonl (каждая проверка), corpus/<task>/<hash>.in (точные входы). Model requests/responses находятся в sessions/qwen/<solution>/{requests,rounds}.jsonl; tool trace в sessions/{manual,qwen}/<solution>/trace.jsonl; общий генератор и setup logs в tasks/<task>/. RAG provenance хранит source_task/hack_id и исходный/адаптированный input ID.

Отчёты отличают auto от model, ручной эксперимент от реального Qwen. Сравнение методов выполняй в независимых каталогах, при одинаковых лимитах или явно указывай различия бюджета. Не считай mock API benchmark результатом модели. Не заявляй, что логи содержат внутренние рассуждения модели.

ZIP: <task>-<solution>.in непосредственно в корне, без README, JSON и подкаталогов. Перед экспортом перепроверяй. Для provisional кандидатов отдельный candidates.zip и отчёт со статусами.

## Проверки и Git

До коммита запускай релевантные проверки, для изменений цикла/судьи — весь набор:

```bash
python -m unittest discover -s tests -v
python -m unittest discover -s sandbox/tests -v
AVITOHACK_TEST_COVERAGE_SANDBOX=1 python -m unittest discover -s coverage_engine -p 'test_*.py' -v
python -m unittest discover -s retrieval -p 'test_*.py' -v
python -m unittest discover -s anti_hash -v
git diff --check
```

Используй git checkout (не switch). Не меняй чужие компоненты без необходимости, не перезаписывай чужие коммиты. Публикация в main только по указанию пользователя, без force push. Не коммить .env, ключи, quota, cache, .venv, сгенерированные логи/архивы и приватный новый набор. Обновляй README.md, BENCHMARK.md и AGENTS.md при изменении контрактов.

Исторический результат 7f45685 — 31/50 в двух публичных автономных прогонах, см. reports/2026-11-28/ANALYSIS.md. Это не результат новой ветки. Ручные результаты, диагностические/управляемые эксперименты и изменение CPU-лимита не объединяй с чистым benchmark. Новую интеграцию проверяй mock API и реальным Docker; прирост реального Qwen без нового замера не заявляй.

### Общий бюджет benchmark

Лимит 400000 входных + выходных токенов действует на все запуски task-oriented benchmark в одном постоянном журнале quota, в том числе предыдущие benchmark-запросы. По умолчанию --task-total 35000 на задачу в каждом прогоне. Это дополнительное ограничение, а не замена накопительного лимита 200000 выходных токенов разработки. Резерв перед запросом консервативный; локальная квота не учитывает активность других участников. Preflight показывает benchmark_quota. Не удалять quota для сброса.

### Текущий harness

Подготовка возвращает JSON object с generator (source), inputs (готовые тесты), validator/checker/comparison по необходимости. Raw Python и Python fence принимаются только при запросе одного генератора. Синтаксис и исполнение — внутри Docker. Одна полная транспортная escape-оболочка снимается лишь если исходный текст синтаксически неверен, а результат разбирается; незаконченный код не восстанавливается. Исходный ответ остаётся в setup-логе. Готовый stdin с буквальными \n можно адаптировать только после отказа валидатора оригиналу и принятия адаптации; provenance сохраняется.

Task-scoped reservation: min(bytes+512, ceil(0.55*bytes)+768), это оценка, не точная токенизация. Общая квота резервирует bytes+512; фактический расход — usage API. Неопределённые запросы сохраняют полный резерв. Переход на бюджет закрытого этапа не выполняется удалением истории или созданием нового quota-файла.
