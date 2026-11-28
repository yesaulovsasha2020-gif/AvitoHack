# AGENTS.md — инструкции для машинных агентов

Scope: весь репозиторий. Цель: максимизировать число **валидных, воспроизводимых** контртестов на неизвестных задачах, не оптимизировать результат под тренировочные ID.

## Интегрированный харнесс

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

## Universal stress toolkit

- Используй существующий Docker generator и preloaded stress (templates=true). Дополнительные шаблоны: array, permutation, edges, weighted_edges, ranges, sizes, pairs, partition, exhaustive, matrix, points, brackets. Старые arrays/graphs/strings/matrices/numbers/intervals сохранены.
- stress_help(category) — компактный справочник по одному семейству, обычный call budget, без judge tests. Не запрашивай повторно известные сигнатуры. Setup может использовать те же helpers без отдельного tool call.
- Шаблоны возвращают фрагменты, не универсальный stdin. Собирай полный формат текущей задачи, соблюдай её ограничения. Генератор не делает validator доверенным; только ordinary judge подтверждает verified. Не дублируй C++ analyzer.
- [Контракт, примеры и публичные источники](agent/STRESS_TOOLKIT.md). Тесты: PYTHONPATH=tests:. python -m unittest test_stress_toolkit -v; для реального Docker добавь AVITOHACK_TEST_STRESS_DOCKER=1. Изменение библиотеки требует нового независимого benchmark, не старого resume.

## Anti-hash: контракт для агента

- Модуль `anti_hash/`: `detect(code, statement)`, `TOOLS`, `tool_call(name, args)`; см. [anti_hash/README.md](anti_hash/README.md). Не исполняет целевой код и не расходует API.
- Инструменты: `find_hash_collision(base, mod, ...)`, `find_double_hash_collision(base1, mod1, base2, mod2, ...)`, `aggregate_examples(low, high)`. Используй фактические параметры/арифметику/алфавит из решения, не тренировочные константы. Двойной поиск: auto/direct/compose; длина 192–256 часто полезна, но никогда не превышай ограничения задачи. `not_found` не доказывает отсутствия коллизий.
- В этой ветке Session уже регистрирует релевантные TOOLS и dispatch tool_call; loop передаёт компактные math_hints. Не дублируй регистрацию. Call/time budget учитываются, judge-test списывается только при проверке stdin. Не передавай все стратегии в каждый запрос.
- `verified_collision` подтверждает только математическое совпадение хешей. Преобразуй пару в допустимый stdin и проверь существующим judge с предоставленным эталоном/чекером; только он может подтвердить WA/RE/CPU TLE.
- Проверка: `python -m unittest discover -s anti_hash -v`. Не запускай платный benchmark для этой проверки.

## Local Code Mode: контракт и ревью

- `code_mode/` — ограниченный JSON-план (не MCP/Cloudflare, не eval/exec). Включение только `AVITOHACK_CODE_MODE=1` или явный параметр Session. Benchmark фиксирует режим; не смешивай baseline и эксперимент в одном run.
- Реестр Session содержит code_mode при opt-in; math tools также доступны по релевантным исходнику hints без Code Mode. Разрешены 1–4 последовательных шага из find_hash_collision, find_double_hash_collision, aggregate_examples, try_test, try_tests; ссылки $ref, конкатенация $concat, условие when. Не добавляй произвольные shell/JS/Python execution или доступ к секретам.
- Вложенные шаги проходят через Session.call, сохраняют бюджет, trace и доверенный judge; внешний план тоже расходует call. Не засчитывай math found как verified. Отключённые RAG/Coverage нельзя вызвать из плана.
- Тесты: `python -m unittest discover -s code_mode -v`; opt-in Docker: `AVITOHACK_TEST_CODE_MODE_DOCKER=1 python -m unittest discover -s code_mode -v`. [README](code_mode/README.md), [отчёт и checklist независимого ревью](code_mode/REVIEW.md). Реальный API только после явного разрешения.

## Протокол агента

Targeted search: модель возвращает JSON object с hypothesis и 1..3 calls, например:

```json
{"hypothesis":"Explain a concrete faulty invariant","calls":[{"tool":"stress_test","args":{"seed":7,"count":32}}]}
```

Имена и аргументы сверяй с agent/session.py и agent/external.py. Единый путь: seed/count + ограничения задачи → адаптер генерации → список полных stdin → validator → обычный judge/reference → RunStore (verified/candidate). stress_test запускает установленный общий генератор; generate_and_test — одноразовый исходник через тот же agent/generator.py и Docker harness. Setup smoke использует тот же generate(). Генератору передаются seed/count; ограничения должны быть закодированы в исходнике/тонком адаптере по условию, отдельного parsed-constraints API пока нет. Если появится второй командный backend, сначала добавь один адаптер, возвращающий полный list[str] stdin и metadata, и одну запись в небольшой registry; не строй framework и не добавляй обход validator/judge. Готовые inputs идут напрямую в try_tests и не считаются установленным генератором. Legacy stdout JSON поддерживается. До установки выполняются два smoke-seed: все возвращённые уникальные входы должны быть приняты validator; UNKNOWN и INVALID блокируют установку. Повторы и одинаковые seed-результаты допустимы и учитываются в статистике. Repair feedback содержит проблемный stdin или preview+input_id и причину. Smoke не устанавливает доверие к validator и не доказывает корректность остальных входов. Полный контракт и API: agent/GENERATORS.md. Существующий C++ ASan/UBSan diagnostic pipeline — advisory; не дублируй чужой static analyzer и не присваивай его findings verified. Установка judge допустима при отсутствии/исправлении валидатора или checker, но не для замены supplied reference.

При готовом supplied/local judge порядок bench: samples → bootstrap → rag → setup → random → targeted → done. При отсутствующем validator/comparison setup идёт перед bootstrap/rag. Сначала проход с first_rounds по всем выбранным задачам и оставшимся решениям, затем увеличение потолка на один раунд за глобальный проход. Сессии задач остаются изолированными; process_task по-прежнему работает только с одной задачей. Python автоматически запускает подготовленные дешёвые тесты; LLM используется для анализа и генерации. Не повторяй известные неудачные попытки. RAG предоставляет исторические входы, а не доверенный ожидаемый ответ.

## Структурированная обратная связь инструментов

- `agent/feedback.py` формирует типизированные summaries для recent_attempts/recent/history: сохраняй целые пары коллизий, параметры, input_id, сообщения и номера строк диагностики. Не заменяй результаты слепым JSON preview.
- Если результат не помещается, `Session` сохраняет разрешённые tool outputs в `sessions/<mode>/<solution>/feedback-artifacts/<sha256>.json`. `get_artifact({"artifact_id":"...","offset":0})` возвращает до 1200 символов сериализованного JSON; следуй next_offset, пока он не null. Размер артефакта ограничен 128000 символами. Не принимай пути к файлам, не открывай чужую сессию и не добавляй предоставленный эталон в артефакты. Вызовы чтения расходуют обычный call budget, не judge-test.
- `history({"limit":6,"offset":0})` возвращает структурированную страницу от новых результатов к старым; чтение history/get_artifact не включается в неё. Следуй next_offset для более старых записей.
- Запрос targeted search сохраняет `problem` целиком. `recent_attempts` содержит компактные счётчики проверок и максимум один пример входа; при выборе приоритет у INVALID и реальной причины отказа. Остальные доступные подробности — через `history`/`get_artifact`. `task_progress` содержит prepass, общую готовность задачи и бюджеты, а не повтор model-проверок. Гипотеза не повторяется в `last_hypothesis` и `failed_hypotheses`; результаты не копируются в последние failed hypotheses. Точный `pending_evidence` и последняя проверка не должны исчезать после чтения history/artifact. Лимит гипотезы в 40 слов и просьба о коротком коде — инструкции модели, не новый критерий отклонения JSON.
- Офлайн-сравнение размера сохранённых запросов: `python -m agent.prompt_audit reports/release-integrated/raw-logs.zip reports/qwen-tool-review-2026-11-28/raw-logs.zip`. Дедуплицируй одинаковые запросы; измеряй UTF-8 bytes до транспорта, не называй их provider tokens. Архивы — только состояния и trace для проверки контекста; не используй сохранённые completions вместо ответов модели при benchmark.
- `completion_content` безопасно разбирает пустые choices и отсутствующий content. Полученный неполный completion расходует фактический usage и один предусмотренный раунд, сохраняет feedback; finish_reason=length не исполняется. Транспортные ошибки по-прежнему не расходуют search/setup round и сохраняют uncertain reservation. Скрытых API retries нет.
- Регрессии: `PYTHONPATH=tests:. python -m unittest test_audit_feedback test_math_session test_protocol -v`; настоящий Docker + mock API: `AVITOHACK_TEST_AUDIT_DOCKER=1 PYTHONPATH=tests:. python -m unittest test_audit_feedback -v`.

## Бюджет и возобновление

- Жёсткий общий лимит разработки — 200000 выходных токенов, накопительно, включая uncertain reservations. Не создавай новый quota-файл для обхода лимита.
- Настройки benchmark по умолчанию: task_total=35000 combined на задачу в каталоге прогона, task_input=60000, task_output=20000, setup_output=5000, solution_output=6000, setup_rounds=2, first_rounds=2, max_rounds=6, max_tokens=1600. Локальные часовые лимиты: 450000 input / 500000 output; серверная квота имеет приоритет. Командная цель закрытого этапа 500000 input + 500000 output не включена как harness limit.
- Используй Quota.reserve до вызова API и settle после. При неопределённом исходе сохрани резерв. Не запускай скрытые retries, реальные API-пилоты или полный Qwen benchmark без явного разрешения. Для автотестов используй injected chat и изолированный тестовый quota.
- Benchmark version=2 включает json_object по умолчанию (без скрытого fallback API); --text-protocol только для нового каталога. Version-1 планы нельзя продолжать исполнителем v2. Старые report/export могут отказать после изменения sandbox fingerprint: не отключай fingerprint. Для старого результата либо используй исходный commit в detached worktree только для report/export, либо выполни явную перепроверку входов в новом каталоге (run-night benchmark reverify --source-run OLD --run NEW). Reverify не продолжает старый план и не меняет исходный каталог. Сохраняй неизменный benchmark-plan.json, code_revision, RAG snapshot и путь прогона при resume. quota-ledger.json фиксирует путь журнала; --quota-file должен указывать тот же существующий накопительный журнал. Не смешивай независимые эксперименты; не используй ручной corpus в чистом benchmark. Не изменяй/удаляй существующие результаты без разрешения.
- Если API остановлен, сохрани отчёт и состояние; не представляй частичный прогон как полный.

## Старые результаты и sandbox fingerprint

Fingerprint включает код sandbox/judge. После его изменения старый checks.jsonl остаётся историей, но его записи не становятся текущими verified автоматически. Не редактируй fingerprint и не переписывай старые строки журнала.

- Старый экспорт в исходной семантике: узнай commit, на котором был сделан прогон (новые планы сохраняют code_revision), затем выполни git worktree add --detach /tmp/AvitoHack-old-export <commit>. Из этого worktree вызови только соответствующий старой версии run-night benchmark export --run /absolute/path/to/OLD (для известных v1/v2 benchmark; уточни --help на исходном commit). Не запускай execute. Если старый план не содержит commit и его нельзя достоверно восстановить из истории запуска, не угадывай — используй reverify. Останови запись в старый run и сделай резервную копию перед старым export: он может дописать recheck и заменить ZIP.
- Явная текущая перепроверка локального корпуса: ./run-night benchmark reverify --source-run results/OLD --run results/REVERIFIED. Target обязан быть новым отдельным каталогом; source должен быть неактивным. Команда берёт последние исторические записи со статусом verified для каждого solution/input, повторно запускает текущий validator/reference/judge и затем делает дополнительный export recheck. Исходный run не меняется; новый каталог содержит checks.jsonl, corpus, submission.zip, submission.report.json, reverification.json. Это не resume старого плана и не расходует API/quota, но выполняет Docker sandbox. Reverify сейчас только для локального датасета; внешний manifest требует отдельного supplied judge workflow.
- Version-1 plan не запускается через v2 executor. Reverify — отдельная операция, не миграция plan/state и не продолжение незавершённых раундов.

## RAG availability и resume

preflight показывает rag_available, lexical_available, embedding_available, фактический mode, Codehacks DB/vector index metadata, модель/tokenizer, package versions и resume_fingerprint. Если RAG включён, benchmark run откажется стартовать при отсутствии lexical index, изменении fingerprint окружения/индекса или неожиданном переходе embedding→lexical. Для намеренного запуска без RAG используй --no-rag в новом каталоге. В benchmark-plan.json сохраняются retrieval root, hash базы/векторов/модели/tokenizer, embedding version/max_length/dimension, package versions и код retrieval; при resume они должны совпасть. Codeflaws индекс опционален и показывается отдельно. Старые v2 планы без сохранённых code_revision/retrieval_snapshot не возобновляй текущим runner: используй прежний commit или новый независимый run с тем же quota ledger. Snapshot фиксирует фактический runtime mode, версии Python/SQLite/пакетов, architecture и хеши файлов. При report/export уже сохранённого совместимого плана RAG не требуется.

## Вклад методов

Отчёт разделяет first_historical_hit_strategy и first_confirmed_after_recheck_strategy. Второе поле появляется только когда соответствующий input остался verified после записи export_recheck с текущим fingerprint. active_method_contribution считает только такой подтверждённый метод; экспортный recheck, отвергнутые/нечитаемые входы и исторические hits без актуального подтверждения не увеличивают его вклад. Сырые checks_by_strategy по-прежнему включают проверки и export_recheck отдельно.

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

Исторический результат 7f45685 — 31/50 в двух публичных автономных прогонах, см. reports/ANALYSIS.md. Это не результат новой ветки. Ручные результаты, диагностические/управляемые эксперименты и изменение CPU-лимита не объединяй с чистым benchmark. Новую интеграцию проверяй mock API и реальным Docker; прирост реального Qwen без нового замера не заявляй.

### Общий бюджет benchmark

Профиль закрытого этапа пока НЕ равен командной цели. Текущие harness enforcement: task_total=35000 combined input+output на задачу в каталоге прогона (при отдельных caps task_input=60000, task_output=20000); development_output=200000 накопительно в постоянном quota-файле; benchmark_combined=400000 input+output накопительно для benchmark-scoped запросов; отдельно input_hour=450000, output_hour=500000, global_input=1997645. Командная цель этапа — 500000 input + 500000 output, но она этим harness не enforced и не является разрешением увеличить локальные лимиты. Новые run-каталоги не сбрасывают глобальную quota-историю; task scopes привязаны к пути прогона. Preflight выводит оба профиля отдельно. Не удалять quota для сброса.

### Текущий harness

Подготовка возвращает JSON object с generator (source), inputs (готовые тесты), validator/checker/comparison по необходимости. Raw Python и Python fence принимаются только при запросе одного генератора. Синтаксис и исполнение — внутри Docker. Одна полная транспортная escape-оболочка снимается лишь если исходный текст синтаксически неверен, а результат разбирается; незаконченный код не восстанавливается. Исходный ответ остаётся в setup-логе. Готовый stdin с буквальными \n можно адаптировать только после отказа валидатора оригиналу и принятия адаптации; provenance сохраняется.

Task-scoped reservation: min(bytes+512, ceil(0.55*bytes)+768), это оценка, не точная токенизация. Общая квота резервирует bytes+512; фактический расход — usage API. Неопределённые запросы сохраняют полный резерв. Переход на бюджет закрытого этапа не выполняется удалением истории или созданием нового quota-файла.

## Runtime procedures и память наблюдений

`agent/search_state.py` выбирает короткие процедуры по реально доступным tools/языку и сохраняет pending_evidence отдельно от tested_no_hit. Не подключай весь AGENTS.md/.github/skills к Qwen API автоматически. Новая подготовка получает credit максимум два последовательных раунда; повтор того же evidence_id не обнуляет stalled. Это не отменяет max_rounds/max_calls/quota. Только обычные judge tools могут подтвердить контртест. Code Mode соблюдает offered tools текущего model call и strict candidate policy.

Compact tools is opt-in via --compact-tools. Do not delete tools from the execution registry: messages() filters the model-facing catalog while automatic diagnostics remain available. Plans persist the flag. Anti-hash auto may reduce mathematically redundant hashes, but must independently verify both original polynomial hashes before returning found.

Compact catalog must preserve source-relevant math tools independently of Code Mode, and enabled diagnostics. It must still respect --no-diagnostics. Do not interpret posthoc unions or targeted continuations as new independent benchmark scores.

### Feedback проверок

`try_test`, `try_tests`, `generate_and_test` и `stress_test` сообщают requested, produced, unique, unprocessed_unique и counts (valid, invalid, duplicate, verified, unknown). Это наблюдения, не новые критерии verified. При отказе показывай один invalid_example с input_id и коротким stdin/preview, не угадывай нарушенное ограничение. Для локального валидатора необязательная явная причина передаётся через `evaluation.validation_feedback.ValidationResult(False, reason)`; обычный bool остаётся совместимым. External validator по-прежнему выводит ровно VALID или INVALID в stdout; необязательная строка `VALIDATOR_REASON: ...` в stderr учитывается только при успешном завершении с INVALID. При отсутствии причины сообщай exact violation unknown. Provisional rejection остаётся candidate для judge. Каждый элемент generate() — полный stdin, включая заголовок и все строки. Не исправляй вход на основании feedback.

### Advisory test plan
В targeted action Qwen указывает короткие root fields fault_line, failure_type (logic/runtime/complexity), trigger, test_family. Старый hypothesis/calls JSON остаётся допустимым. Для размерной гипотезы генератор должен assert-ом внутри Docker проверять выбранную границу каждого целевого случая, с короткой диагностикой; не нарушать ограничения задачи. Для complexity после tiny sanity checks переходить к legal boundary/large и худшей структуре. Модельный план и assert не заменяют validator/judge; контроллер не разбирает произвольный stdin для доказательства триггера. После прохода тестов сообщать только отсутствие подтверждения на этих входах. Не считать подготовку или упавший генератор проверкой гипотезы; при повторе того же текстового плана без нового семейства дать короткое напоминание. Память ограничена четырьмя попытками. Регрессии: PYTHONPATH=tests:. python -m unittest test_test_plan -v.

### Graph families and bounded generator reuse

Use existing stress templates plus parallel_edges, layered_graph and diamond_chain; do not infer permission for parallel edges from a keyword hint. Explicit vertex/edge limits are mandatory bounds, not truncation. For a relevant task send a single stress_hint, with the full graph category on demand. A completely accepted targeted generator may be retained by source hash in a single task-local (or private session-local) slot. Optional size requires generate(seed,count,size=None); replay_sizes contains at most two explicit legal sizes or null (same size, next seed). Automatic stress_test replays share the existing budget and judge; maximum two per source session, eight cases each. Closed targets use existing remaining-solution automatic sessions, not new APIs. Revalidate each new input and never promote diagnostic output or saved source to verified. Tests: PYTHONPATH=tests:. python -m unittest test_graph_stress_reuse -v; add AVITOHACK_TEST_GRAPH_DOCKER=1 for the actual Docker adapter.

Integrated prompt compaction preserves invalid_example, input_format_hint, unprocessed_unique, generator error fields and reusable_generator/generator_id. prompt_audit uses the frozen main 5b6d672 baseline (or --baseline-system) and measures feedback projection/current prompt with archived tools/contracts, not complete live-request savings.

Observed legacy nested advisory plan aliases optional_test_plan/opt_test_plan/test_plan are flattened only when they contain known plan fields and do not conflict with root fields. Nested executable fields remain rejected. The model contract shows plan fields directly at the root.

### Search discipline и helper defaults

generate_and_test defaults templates=true; explicit false still disables stress. Inside Docker stress is preloaded and importable. counted_lines serializes only N-then-N-lines tasks; decimal_string avoids big-int parsing; prefix_strings guarantees distinct equal-length strings with at least the requested common prefix. Never infer task validity from a helper. Invalid/generator-only failures must not enter recent tested-family memory or force weakening the intended legal trigger. Batch timing is advisory and must survive prompt compaction. Python float-root AST hints are hypotheses, never verified. New prompt/helpers need a fresh real-Qwen comparison before claiming improved quality. Human-directed case studies and mixed bundles must stay separate from clean autonomous runs.

### Expanded RAG and parallel exhaustive search

Расширение RAG делай до запуска и в независимом cache: retrieval.extra_sources
импортирует только публичный/сгенерированный stdin из опубликованных train
архивов, без expected, private_tests, model code execution. Метки источников
не являются вердиктом судьи. Сохраняй manifest, контрольные суммы и
совместимость векторов; текущий RAG fingerprint включает manifest.

`--exhaustive-tests N` (0 по умолчанию, до 5000 на задачу) включает конечный
детерминированный перебор малых семейств по публичным примерам. Это не
универсальный парсер и не весь допустимый домен: фиксированный формат,
малые числовые/строковые значения, векторы длины 1..4, простые графы
на 1..4 вершинах при соответствующей форме примера. Judge проверяет все
новые входы. Во время targeted API request сеть работает в отдельном
потоке, controller проверяет по одному входу; единственный writer
RunStore и один локальный judge-поток. API всегда join/settle, даже если
локальный тест закрыл решение. Ошибка транспорта сохраняет uncertain и
останавливает платную часть, включая случай одновременного локального hit.
После платных раундов разрешён round-robin free-only tail до общего
deadline, в том числе после исчерпания API. Не отменять валидатор и не
повышать доверие; не сбрасывать quota. Используются общие auto_seconds,
test/call budget; cursor и статистика сохраняются в tasks/<task>/exhaustive.json.
`--exhaustive-batch 4` ограничивает tail batch (1..16).
Регрессии: PYTHONPATH=tests:. python -m unittest test_parallel_exhaustive -v;
реальный Docker: AVITOHACK_TEST_EXHAUSTIVE_DOCKER=1. RAG: python -m unittest
discover -s retrieval -v. Изменение требует нового независимого run.
