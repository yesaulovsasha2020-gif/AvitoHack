# AvitoHack

## Параллельный поиск на шесть минут

```bash
./run-night benchmark run --run results/parallel-v1 \
  --parallel-search --task-seconds 360 --finalize-seconds 30 \
  --parallel-llms 2 --wall-seconds 3600 \
  --quota-file /absolute/path/to/existing/quota.json --export
```

Основная Qwen анализирует решение и использует прежние инструменты. Во время ожидания API контроллер проверяет малые конечные семейства и принятые генераторы; вторая роль Qwen делает короткие независимые попытки. Обе роли расходуют общий бюджет задачи и прежнюю накопительную квоту. `--parallel-llms 1` оставляет основную Qwen и CPU-поиск без второй роли.

360 секунд включают подготовку, API, проверки и резерв на экспорт. Судья и запись результатов последовательны, HTTP-запросы могут идти одновременно. Лимит мягкий для уже начатой операции Docker. Режим выключен по умолчанию, включать в новом каталоге. Детали — в [BENCHMARK.md](BENCHMARK.md), [контракте генератора](agent/GENERATORS.md) и [отчёте проверки](reports/parallel-search-2026-11-28/README.md).

Агент ищет воспроизводимые контртесты к ошибочным олимпиадным решениям. Python управляет поиском, Qwen3-Coder-Next анализирует код, Docker выполняет решения и генераторы, обычный judge подтверждает WA/RE/CPU TLE.

## Интегрированная сборка

В main объединены codex/integrated-agent, codex/audit-fixes, feature/anti-hash, feature/code-mode и feature/stress-toolkit. История изменений сохранена. Результаты и ограничения текущего прогона: [release-integrated](reports/release-integrated/README.md).

- **Qwen:** компактный [рабочий промпт](agent/QWEN_PROMPT.txt), API `json_object`, конкретная обратная связь при ошибке формата, восстановление после API-сбоев без потери раундов.
- **Генератор:** единый адаптер для setup, stress_test и generate_and_test. Готовые входы проверяются отдельно от кода. Функция `generate(seed, count)` проходит два smoke-запуска в Docker до установки; старые stdout-скрипты поддерживаются.
- **Диагностика:** C++ UBSan/ASan и Python AST/dev-mode/faulthandler передают модели строки и симптомы ошибок. Диагностика не выдаёт judge verdict.
- **Математика:** инструменты одиночных/двойных хеш-коллизий и равных сумм/XOR подключаются по релевантным подсказкам из исходника. Полученную пару ещё нужно оформить в допустимый stdin и проверить.
- **Бюджет:** дешёвые проверки перед платной подготовкой при готовом judge; короткий проход по всем задачам перед углублением. Постоянная квота, журнал запросов и resume сохраняются.

Для людей: эта страница и [BENCHMARK.md](BENCHMARK.md). Для ИИ-разработчика: [AGENTS.md](AGENTS.md). Контракт генератора: [agent/GENERATORS.md](agent/GENERATORS.md). Диагностика и ограничения: [agent/DIAGNOSTICS.md](agent/DIAGNOSTICS.md).

## Установка

Нужны Python, Git, Bash и работающий Docker. Все недоверенные исходники выполняются внутри Docker без сети и секретов хоста.

```bash
git clone --branch main https://github.com/yesaulovsasha2020-gif/AvitoHack.git
cd AvitoHack
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m retrieval.setup --precomputed
python -m retrieval.install_bundle --verify-only
```

Ключ команды задаётся через `TEAM_API_KEY` или приватный файл `~/.config/avitohack/team_api_key` с правами 600. Ключи и quota не добавлять в Git. Endpoint: `https://hack-contest.hse-hack-club.ru/v1`, модель: `Qwen/Qwen3-Coder-Next`. Сервер принимает новые запросы только во время активного этапа.

```bash
./run-night preflight
./run-night benchmark plan --run results/integrated-v2
```

Эти команды не обращаются к модели. Готовый RAG-комплект устанавливается без скачивания датасетов/модели и без пересчёта векторов. Если существующий кэш отличается, выберите новый путь либо после остановки прогонов используйте --replace-existing с сохранением резервной копии. Опубликованная матрица использует совместимый 192-токенный query; новые самостоятельно построенные индексы — 512. Подробнее — [retrieval/README.md](retrieval/README.md).

## Запуск и возобновление

**Следующая команда расходует API-квоту.** Сначала проверить plan и остаток командной квоты. Если раньше использовался отдельный журнал, добавить `--quota-file /absolute/path/to/existing-quota.json` к run/report/export. Не выбирать новый файл для сброса расхода.

```bash
./run-night benchmark run --run results/integrated-v2 \
  --output-budget 200000 --wall-seconds 3600 --export
```

По умолчанию используются 10 публичных задач, 50 решений. Для поднабора добавить ID целых задач в конец команды. При остановке повторить команду с теми же параметрами и каталогом; сохранённый путь quota подхватывается автоматически. Явная смена журнала при resume отклоняется. Версия плана — 2; version-1 планы не продолжаются исполнителем v2. Старые report/export могут быть отклонены после изменения sandbox fingerprint. Не отключай fingerprint: используй исходный commit в detached worktree только для старого export либо явную перепроверку в новом каталоге (см. ниже). Новый каталог не сбрасывает общую квоту.

`--no-diagnostics` отключает advisory-диагностику, `--text-protocol` отключает API JSON-режим. Для каждого сравнения нужен отдельный каталог с одинаковым бюджетом. Если API не поддержит json_object, скрытого повторного запроса нет: ошибка сохраняется.

## Старые результаты после изменения sandbox

Fingerprint намеренно включает sandbox/judge code. Если текущий report/export отказывает из-за старого fingerprint, безопасные варианты:

1. Старый экспорт с прежней семантикой (если известен исходный commit):
   ~~~bash
   git worktree add --detach /tmp/AvitoHack-old-export <recorded-commit>
   cd /tmp/AvitoHack-old-export
   ./run-night benchmark export --run /absolute/path/to/OLD-RUN
   ~~~
   В известной версии 7f45685 (plan v1) также используется ./run-night benchmark export. Для других старых версий проверь --help в их worktree. Только export/report, не execute. Старые планы без достоверно восстановимого commit не угадывать. Перед старым export останови запись в run и сделай резервную копию: export может дописать recheck в журнал и перезаписать ZIP.
2. Перепроверить текущим judge в отдельном каталоге:
   ~~~bash
   ./run-night benchmark reverify --source-run results/OLD-RUN --run results/REVERIFIED
   ~~~
   Останови запись в исходный run. Команда выбирает последние исторические verified input/solution пары, проверяет их текущим sandbox/judge, затем повторно проверяет перед ZIP. Источник не меняется; новый каталог содержит reverification.json и новый ZIP. Только локальный датасет; Docker нужен, API/quota не используются. Это не продолжение старого плана.

## RAG, методы и бюджет

preflight отдельно показывает lexical/embedding availability, фактический режим и hash-параметры индекса. Включённый RAG без lexical индекса или с изменившимся resume fingerprint останавливает запуск; для намеренного отключения используй --no-rag в новом каталоге. Старый v2 plan без нового RAG snapshot/code_revision также требует прежней версии runner или нового run с прежним quota ledger.

Методы в report разделены: первое историческое попадание и первое попадание, оставшееся verified после export_recheck. Только второе формирует active method contribution; отклонённый при экспорте тест не засчитывается как действующий вклад.

Командная цель закрытого этапа — 500000 input + 500000 output. Текущие локальные ограничения не равны этой цели и не повышаются этой веткой: task_total=35000 combined на задачу; development output=200000 накопительно; benchmark combined=400000 накопительно; дополнительно input_hour=450000 и output_hour=500000. Quota history не сбрасывается, серверная/командная активность других участников локальному harness не видна.

## Что происходит на новых задачах

1. Загрузить условие, предоставленный эталон, неправильные решения, примеры и фактические лимиты.
2. Проверить примеры. При готовом judge выполнить мутации/RAG до запросов Qwen. Если validator/comparison отсутствуют, сначала запросить предварительные компоненты.
3. При необходимости Qwen создаёт общий генератор. Готовые массивы входов сразу идут на проверку; это не установка генератора. Ошибка smoke-запуска возвращается в следующий запрос подготовки.
4. Прогнать генератор с разными seed. Каждый вход проверять validator и обычным judge, переиспользовать внутри той же задачи.
5. Перед первым целевым запросом получить ограниченную диагностику. Передать модели одно оставшееся решение, его условие, симптомы, недавние проверки, инструменты и остаток бюджета. Исходник эталона модели не передавать.
6. Дать всем задачам первый проход, затем увеличивать потолок раундов на один. Контекст, генераторы и judge не переносятся между задачами.
7. Подтвердить находки обычным запуском и перепроверить при экспорте ZIP.

Для Python прямого аналога UBSan для обычных алгоритмических ошибок нет: AST показывает подозрительные операции, dev-mode/faulthandler дают исключения и стек. Для C++ доступны профили `ubsan` и `asan`. Отсутствие находок не доказывает правильность программы.

## Закрытый набор

```bash
./run-night prepare /path/to/new-tasks results/closed-manifest.json \
  --include-reference --default-time 2 --default-memory 256
./run-night benchmark plan --run results/closed-v2 \
  --manifest results/closed-manifest.json --trust-manifest-judge
./run-night benchmark run --run results/closed-v2 \
  --manifest results/closed-manifest.json --trust-manifest-judge \
  --output-budget 100000 --first-rounds 1 --max-rounds 4 \
  --wall-seconds 3600 --export --include-candidates
```

Это пример экономного профиля, не замер качества. Перед запуском проверить реальные лимиты и формат импорта. Флаг доверия относится только к действительно доверенным supplied-компонентам. Сгенерированные validator/checker остаются provisional: их находки не становятся verified. Для нескольких допустимых ответов нужен семантический checker. `submission.zip` содержит только verified; `candidates.zip` — отдельный предварительный архив. Загрузка организатору не автоматическая.

Объявленные на этапе 500000 входных и 500000 выходных — командная квота, а не разрешение её потратить. Текущий harness сохраняет консервативные пределы разработки: 200000 накопленных выходных и 400000 входных+выходных по benchmark, включая неопределённые резервы. Других участников он не видит. Переход на отдельный бюджет закрытого этапа нужно согласовать и явно настроить, не удаляя историю.

## Логи и вклад методов

В каталоге прогона: `report.md`/`report.json` — score, первый исторический метод, первый метод после export recheck и active method contributions и usage; `timeline.md` — читаемый журнал; `events.jsonl` — этапы; `checks.jsonl` и `corpus/` — проверки и точные входы; `sessions/qwen/` — запросы/ответы; `tasks/<id>/` — setup и генератор. `generator-meta.json` сохраняет hash и smoke-статистику. Установки генератора и попытки установки считаются отдельно.

```bash
./run-night benchmark report --run results/integrated-v2
./run-night benchmark export --run results/integrated-v2
```

Исторический автономный результат версии `7f45685`: **31/50** суммарно в двух публичных прогонах. Первое попадание: 19 мутаций, 7 RAG, 3 neighbor_search, 2 прямых проверки Qwen. Это атрибуция первого результата, не причинный вклад. Генератор тогда установлен в 0/10 задач, санитайзеров в том прогоне не было. Подробнее и расход: [архивный анализ](reports/ANALYSIS.md).

Интеграция проверена mock API, Docker и ограниченными реальными Qwen-пилотами. Они не доказывают качество на закрытых задачах. Свежий [разбор инструментов и контекста Qwen](reports/qwen-tool-review-2026-11-28/README.md) содержит ограничения и 36 локально перепроверенных входов из нескольких запусков. Архивы `reports/` и ручные контртесты не используются как корпус поиска.

Проверка интеграции: **150 passed, 2 skipped** (нет OpenAI SDK в тестовом Python и host GNU gcov). Подробности: [INTEGRATION.md](INTEGRATION.md).

## Обратная связь модели

Агент передаёт структурированные результаты инструментов: целые найденные пары хешей, параметры, диагностические findings с номерами строк и input_id. Крупные результаты доступны страницами через `get_artifact` внутри той же сессии, а предыдущие результаты — через `history`. Это не изменяет критерии проверки контртеста.

Пустой или усечённый completion при setup сохраняет usage и feedback без исполнения неполного кода; следующий предусмотренный раунд использует это сообщение. Подробный контракт — в [AGENTS.md](AGENTS.md).

## Эталон и подготовка генератора

Предоставленный reference использует память задачи из manifest (таймаут reference не изменён). Перед установкой общего генератора проверяются все возвращённые уникальные входы двух smoke-seed. INVALID/UNKNOWN требуют исправления; детерминированные граничные наборы и повторы допустимы. Setup получает проблемный вход и причину, а статистика сохраняется в логах. Smoke не меняет доверие к judge. См. [agent/GENERATORS.md](agent/GENERATORS.md).

## Универсальные stress-шаблоны

Расширенная библиотека [agent/STRESS_TOOLKIT.md](agent/STRESS_TOOLKIT.md) доступна внутри существующего Docker generator: массивы/перестановки, числа, графы/деревья/DAG, строки/скобки, матрицы, запросы, геометрия, разбиения и малый полный перебор. Qwen может запросить краткий справочник через stress_help и использовать функции в generate_and_test (templates=true) или setup generator. Все шаблоны возвращают фрагменты: формат полного stdin и ограничения берутся из текущей задачи, проверка — только обычным validator/judge.

## Проверки и разработка

```bash
python -m unittest discover -s tests -v
python -m unittest discover -s sandbox/tests -v
AVITOHACK_TEST_COVERAGE_SANDBOX=1 python -m unittest discover -s coverage_engine -p 'test_*.py' -v
python -m unittest discover -s retrieval -p 'test_*.py' -v
python -m unittest discover -s anti_hash -v
git diff --check
```

Основная точка входа — `./run-night benchmark` (`agent/bench.py`), не ранние `main.py`/`benchmark.py`. Активные задания команды: [tasks/README.md](tasks/README.md). C++ static analyzer — отдельная работа другого участника; в этой ветке подключена runtime-диагностика.

### Память проверки


Харнесс передаёт только релевантные короткие `search_procedures`. `pending_evidence` означает подготовленную, ещё не проверенную находку; она не попадает в failed_hypotheses. После проверки без попадания сохраняется tested_no_hit, а не утверждение, что вся гипотеза опровергнута. Бесплатные доступные проверки проходят по всем задачам до первой платной подготовки. Лимиты раундов, вызовов и квоты сохраняются.

Targeted prompt сохраняет полные условие и исходник. В контексте — счётчики последних проверок, один пример входа, ссылки на артефакты и неподтверждённое evidence; гипотезы и результаты не дублируются между разделами. Для проверки экономии без API см. [офлайн-аудит контекста](reports/qwen-tool-review-2026-11-28/prompt-context-audit.md). Короткая гипотеза (до 40 слов) и код без длинных комментариев запрашиваются промптом, но длина сама по себе не отвергает ответ.

### Проверенная интеграция и результаты

Актуальная сборка объединяет audit-fixes и stress-toolkit. [Состав, проверки, ограничения и новый release-бенчмарк](reports/release-integrated/README.md). Архивный результат 31/50 находится в [отдельной папке](reports/benchmark-31-of-50/README.md).

`--compact-tools` — экспериментальный сокращённый каталог модели; сохраняет релевантные math tools и включённую диагностику. По умолчанию используется полный каталог.

### Обратная связь проверки входов

Результаты инструментов содержат числа requested/produced/unique, counts.valid/invalid/duplicate/verified/unknown и unprocessed_unique. При отказе валидатора агент получает один компактный invalid_example с input_id, коротким stdin или preview и явной причиной, если она предоставлена. Если валидатор возвращает только bool, конкретная причина неизвестна. Каждый элемент списка generate() должен содержать один полный stdin. Judge, trust и критерии verified не изменены; детали в BENCHMARK.md.

### План проверки гипотезы Qwen
Targeted JSON поддерживает необязательные advisory поля fault_line, failure_type, trigger, test_family. Для размерных триггеров промпт требует проверять выбранную границу assert-ом внутри Docker-генератора; для сложности — переходить от маленьких случаев к допустимым большим. Отсутствие найденного сбоя на конкретных входах не опровергает гипотезу. Старый JSON и обычный judge сохраняются; контроллер не пытается автоматически распознать формат stdin или доказать достижение границы.

### Graph stress families and free generator reuse

New bounded graph fragments: connected parallel edges, layered equal shortest paths, serial diamonds. A relevant task receives one advisory signature/example. The existing generator/stress_test path supports optional explicit size and up to two opt-in automatic replays of a completely accepted saved generator at new seeds/legal sizes, within existing budgets. See agent/STRESS_TOOLKIT.md and agent/GENERATORS.md. Ordinary judge and validator remain authoritative.

### Проверка Qwen workflow

Объединены validator feedback, компактный контекст, advisory plans, новые графовые стрессы и bounded generator replay. [Интеграционные проверки, реальный API-пилот и повторно подтверждённый ZIP 36/50](reports/workflow-verified-2026-11-28/README.md). Новых контртестов пилот не дал; прирост качества поиска не заявляется.

### Генераторы и дисциплина поиска

[Свежий разбор задач 8/3/9](reports/search-discipline-2026-11-28/README.md): исправлен отказ от полезной гипотезы после INVALID, добавлены helpers полного counted stdin, длинных десятичных токенов и строк с общими префиксами. Stress доступен по умолчанию и через import stress в Docker. Прирост автономного качества новой версии пока не измерен.

## Lean-agent

В task-oriented benchmark Qwen получает сокращённый каталог: try_tests, generate_and_test, stress_test (при наличии генератора), stress_help, search_examples, run_solution, history, get_artifact, разрешённые diagnostics/coverage и релевантные math tools. RAG replay, neighbor_search и Python AST выполняет контроллер; budget уже включён в контекст. Для внешних задач сохранены инструменты judge. Старый try_test совместимо преобразуется в одноэлементный try_tests. Старые ручные CLI сохранены. Новый прогон — новый каталог, прежняя общая quota.

Optional relevant math tools now also include `math_operation` (exact number
theory), `hashmap_attack` (synthetic fixed-bucket key progression) and
`hash_preimage` (bounded finite polynomial-hash search). These prepare
advisory fragments, not confirmed countertests. See [anti_hash/README.md](anti_hash/README.md).

Совместимость математических инструментов с обеими ролями параллельного поиска и compact-tools проверена; [отчёт объединённой версии](reports/math-extensions-2026-11-28/README.md).

[Повторный аудит контроллера и помощи Qwen](reports/deep-review-2026-11-28/README.md): устранены потери счётчиков/feedback, повторная работа ролей, неполная история CRT и отображение quick-квот. Проверен готовый расширенный RAG-кэш; его нужно явно выбрать через AVITOHACK_RETRIEVAL_HOME.
