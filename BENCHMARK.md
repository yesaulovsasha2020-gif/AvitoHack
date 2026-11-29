# Финальный бенчмарк агента

## Параллельный режим

`--parallel-search` подключает `agent/parallel.py`; без флага используется прежний путь. Нужен новый каталог, прежний quota-файл. Настройки: task_seconds=360, finalize_seconds=30, parallel_llms=2, background_tests=5000, background_batch=4. Общий wall-seconds также ограничивает прогон. 5000 — аварийный потолок предложений, не обещание количества проверок.

Порядок: бесплатный samples/bootstrap/RAG по всем задачам → setup → targeted Qwen. Во время ожидания HTTP идут CPU-проверки и короткая quick-роль. Основной цикл сохраняет инструменты, математику, диагностику и обратную связь. Quick использует тот же протокол, до двух раундов на решение; её общий лимит — треть task_total и task_output, вложенная в прежнюю квоту. Для её запуска требуется 30 секунд запаса, HTTP timeout ограничен 30 секундами. Не более двух HTTP одновременно. Все судьи и записи RunStore выполняются одним потоком контроллера, чтобы нагрузка второго судьи не искажала TLE.

CPU чередует конечные семейства из формы samples и профили генераторов. Это перебор ограниченных малых доменов, **не всего пространства допустимых входов**. Новые профили посещаются раньше повторных. По два начальных вызова с count=1; каждый вход проходит обычную проверку. Невалидный профиль отключается отдельно. Размер берётся из явного профиля; изменение seed не гарантирует роста размера. Registry ограничен тремя исходниками и восемью профилями на исходник. Фон продолжает работать после исчерпания раундов/квоты, если остаются время и локальный бюджет.

Время суммируется между проходами/resume, включая API; ожидание других задач не списывается. Последние 30 секунд резервируются на обычный export recheck; резерв повышается для внешнего судьи/большого CPU-лимита с учётом validator/reference/checker и двух запусков решения. Если времени на очередную перепроверку не хватает, решение получает budget_skipped и не попадает в ZIP. Финальный export собирает task ZIP, проверяя актуальный fingerprint, последний статус и целостность corpus; новых запусков судьи после дедлайнов нет. Provisional не повышается до verified. Уже начатая bounded Docker-операция может завершиться после мягкого дедлайна. Injected HTTP backend тестов обязан сам ограничивать длительность вызова.

Ошибка API прекращает новые платные попытки; uncertain reservation сохраняется. Уже отправленный запрос дожидается ответа/timeout и учитывается даже при находке в фоне; устаревшие действия для закрытого решения отбрасываются.

Quick сначала получает другое оставшееся решение; если осталось только основное, контекст явно сообщает primary_solution_id для выбора дополнительного семейства. Автоматические повторы используют тот же cached Session/RunStore, чтобы не терять счётчики. После HTTP-ожидания обновляется готовность задачи. Последняя причина отказа фонового профиля находится в task_progress.parallel.last_issue; budget_exceeded сохраняет непроверенный suffix и не отключает профиль как ошибочный. Сводка token_budgets различает общий quick scope и scope конкретного решения; сами лимиты не менялись.

Артефакты: tasks/<task>/parallel.json (время, seeds, курсор, непроверенный остаток), background.jsonl, generators/<sha256>.py, verified.zip; quick-логи — sessions/qwen/<solution>/roles/quick/. Отчёт и timeline включают обе роли и фон. План, code_revision, RAG snapshot и quota неизменны при resume. Прирост находок и экономию токенов нужно измерить реальным Qwen A/B; mock/Docker этого не доказывает.

## Экспериментальная диагностика

В ветке `codex/integrated-agent` task-oriented benchmark по умолчанию добавляет
один диагностический проход перед первым раундом оставшегося решения. Qwen
получает UBSan/ASan отчёты C++ либо AST/dev-mode/traceback Python через инструменты
diagnose/analyze_source. Диагностические сообщения — advisory, не verified.
Подробнее: [agent/DIAGNOSTICS.md](agent/DIAGNOSTICS.md).

Для отключения используйте `--no-diagnostics` в plan/run с отдельным каталогом.
Сохраняются все накопительные output/combined бюджеты и неопределённые резервы.
Сбой API больше не расходует rounds/setup_rounds; Retry-After учитывается при resume.
Старые планы и новые режимы не смешивать: создавайте новый каталог прогона.

## Быстрый запуск

На домашнем ПК:

```bash
cd ~/AvitoNight
./run-night preflight
./run-night benchmark plan --run results/benchmark-final
./run-night benchmark run --run results/benchmark-final --output-budget 200000 --wall-seconds 3600 --export
```


Команда run использует настоящий Qwen API. Plan, preflight, report и export не вызывают модель. Новый полный прогон этой интеграции не выполнен. Исторические 31/50 относятся к двум запускам версии 7f45685, см. reports/ANALYSIS.md. При остановке повторить ту же команду с тем же каталогом и параметрами. Каталог не переносить во время benchmark: область токенов привязана к абсолютному пути. Version 2 не продолжает version-1 plan. Старые report/export могут отказать после изменения sandbox fingerprint; безопасный старый export выполняй в detached worktree исходного commit, либо явно перепроверь inputs в новом каталоге через benchmark reverify (см. раздел ниже). Новый каталог не сбрасывает накопительную квоту.

Benchmark запрашивает API response_format={"type":"json_object"}; это не гарантия корректности кода внутри JSON. --text-protocol отключает режим для отдельного нового прогона. Автоматического платного fallback/retry нет. Для нестандартного существующего журнала добавить одинаковый --quota-file /absolute/path/quota.json к run/report/export; quota-ledger.json фиксирует путь для resume.

## Архитектура

Единица работы — одна задача: условие, предоставленное правильное решение, все неправильные решения. Контекст другой задачи не передаётся модели. Внутри задачи общий корпус, генератор и валидатор; правильное решение выполняется в sandbox и его код не передаётся модели. Контртест автоматически применяется к ещё не закрытым решениям текущей задачи.

1. Проверка публичных примеров.
2. При готовом supplied/local judge сначала мутации публичных примеров и RAG, затем платная подготовка для оставшихся решений. Если validator/comparison отсутствуют, setup идёт перед этими проверками. Максимум два полученных setup-ответа: validator, генератор и при необходимости checker. Эталон не генерируется заново.
3. Общий генератор — функция generate(seed,count), возвращающая list[str], либо legacy stdout-скрипт. Два smoke-seed до установки, затем seeded запуск и проверка входов. Готовые arrays/inputs из setup проверяются сразу и не считаются генератором. Контракт: [agent/GENERATORS.md](agent/GENERATORS.md).
4. Python подаёт одно оставшееся решение, контекст проверок, диагностику, бюджет и tools. Первый проход с first_rounds идёт по всем задачам, затем потолок увеличивается на один за глобальный проход, максимум max_rounds. Сессии задач изолированы. Завершённые решения пропускаются при resume.
5. Qwen анализирует код, указывает гипотезу, выбирает stress_test/generate_and_test, отдельные/пакетные тесты, coverage, RAG, диагностику или математический поиск коллизий по релевантным hints. Математические пары, coverage и sanitizer findings — advisory. Python управляет очередью; модель не выбирает следующий solution ID.
6. Повторная проверка и отдельный ZIP.

## Ограничения по умолчанию

Предоставленный эталон внешней задачи запускается с явным `memory_limit_mb` этой задачи и прежним `max(8, time_limit_s)` для reference. Проверяемое решение сохраняет точные лимиты задачи. Отдельных reference-параметров нет; memory/time уже участвуют в fingerprint. Старые результаты с другими фактическими лимитами эталона не следует считать новым замером; экспорт по-прежнему перепроверяет входы.

| Ограничение | Значение |
|---|---:|
| Общий накопленный выходной бюджет разработки | 200000 |
| Выходные токены на задачу | 20000 |
| Входные токены на задачу | 60000 |
| Сумма входных и выходных на задачу | 35000 |
| Сумма входных и выходных по всем benchmark-прогонам | 400000 |
| Общая подготовка на задачу | 5000 выходных, 2 запроса |
| Выходные токены на отдельное решение | 6000 |
| Первичный / максимальный раунды на решение | 2 / 6 |
| Максимальный вывод на целевой запрос | 1600 |
| Автоматические мутации | до 24 входов |
| Автоматический RAG | до 24 входов |
| Повторный генератор | до 128 предложений, порциями по 32 |
| Время автоматического поиска на задачу | 180 с |
| Лимит активной работы tools на решение | 240 с |
| Лимит проверок / вызовов tools на решение | 192 / 40 |

Жёсткие квоты резервируются перед API-запросом и включают неизвестный расход при ошибке API. Настройки на задачу и решение не сбрасываются при resume. Общая квота включает прежние Night-запросы; не является достоверной квотой всей команды. Часовая входная квота и консервативная оценка запроса могут остановить прогон раньше выходной. Автоматические тесты ограничиваются временем, доступными допустимыми входами и уже закрытыми решениями; числа в таблице не гарантируют столько запусков. Время является мягким пределом для уже начатой операции sandbox. Параметры можно поменять для нового прогона; посмотреть все опции: ./run-night benchmark run --help.

## Старые планы, fingerprints и явная перепроверка

Fingerprint sandbox/judge не отключается. Старый локальный checks.jsonl сохраняет исторические строки, но после изменения sandbox fingerprint прежние результаты не становятся текущими verified автоматически; report/export могут отказать из-за несовпадения fingerprint.

Старый экспорт в прежней среде (только если точно известен исходный commit):

~~~bash
git worktree add --detach /tmp/AvitoHack-old-export <recorded-commit>
cd /tmp/AvitoHack-old-export
./run-night benchmark export --run /absolute/path/to/OLD-RUN
~~~

В версии 7f45685 (plan v1) также используется ./run-night benchmark export. Для других старых версий проверь --help в их worktree. Не запускать execute в старом каталоге. Старые планы без сохранённого code_revision требуют достоверного восстановления commit из истории запуска; не угадывай. Перед export останови другие процессы, сделай резервную копию: старый export может дописать recheck в журнал и перезаписать ZIP.

Явная перепроверка текущим sandbox/judge в новом каталоге:

~~~bash
./run-night benchmark reverify --source-run results/OLD-RUN --run results/REVERIFIED
~~~

Target должен ещё не существовать и не находиться внутри source. Останови запись в source перед перепроверкой. Команда выбирает последнюю запись каждого исторического input/solution, повторно проверяет только пары, чей последний исторический статус verified, и затем делает дополнительный export recheck. Создаёт checks.jsonl, submission.zip, submission.report.json, reverification.json; исходный каталог не меняется. Это локальный dataset workflow без Qwen/API/quota, но он использует текущий Docker sandbox. Version-1 plan не исполняется и не мигрируется; reverify — отдельная операция. Внешние manifests пока не поддерживаются этой командой.

## RAG preflight и resume


## Статистика методов после перепроверки

Отчёт показывает first_historical_hit_strategy (первый когда-либо verified) отдельно от first_confirmed_after_recheck_strategy (первый input, который остался verified после текущего export_recheck). active_method_contribution и task-level method counts учитывают только второй случай и атрибутируют его исходному discovery strategy, не export_recheck. Rejected, unreadable и candidate rechecks не дают действующего вклада. Raw checks_by_strategy остаётся журналом всех попыток.

## Отчёты и журналы

Терминал показывает этапы, начало и результаты вызовов tools, гипотезы и расход токенов Qwen. round_slice_complete означает завершение текущего прохода, не исчерпание всей квоты. Полные ответы по-прежнему находятся в логах.

```bash
./run-night benchmark report --run results/benchmark-final
./run-night benchmark export --run results/benchmark-final
xdg-open results/benchmark-final/report.md
xdg-open results/benchmark-final/timeline.md
```


| Файл | Содержимое |
|---|---|
| report.md | Матрица результатов, какие tools запускались автоматически/моделью, токены, первый подтверждённый метод, список вызовов, результаты экспорта |
| timeline.md | Хронологический журнал гипотез/ответов модели, аргументов и результатов tools, этапов |
| report.json | Машиночитаемые результаты |
| benchmark-plan.json | Настройки, идентификаторы задач, fingerprint датасета |
| events.jsonl | Решения управляющего цикла |
| tasks/<id>/state.json | Этап, число запросов подготовки, seed, остановка |
| tasks/<id>/generator.py | Сгенерированный общий генератор |
| tasks/<id>/generator-meta.json | Hash и два smoke-seed; попытки установки отдельно от успехов |
| tasks/<id>/setup-input-provenance.jsonl | Адаптация escaped stdin в готовых тестах |
| tasks/<id>/setup-{requests,responses}.jsonl | Запросы и ответы подготовки |
| sessions/qwen/<solution>/requests.jsonl | Полные запросы к модели |
| sessions/qwen/<solution>/rounds.jsonl | Полные ответы модели в пределах протокола, usage, ошибки API |
| sessions/{manual,qwen}/<solution>/trace.jsonl | Вызовы tools, origin, раунд, время, результаты |
| sessions/{manual,qwen}/<solution>/rag-provenance.jsonl | Источник исторического теста, исходный и адаптированный ID |
| checks.jsonl | Результат каждой проверенной пары вход-решение |
| corpus/<task>/<hash>.in | Точные входные данные |
| submission.zip | Только повторно подтверждённые контртесты |
| submission.report.json | Результаты локальной перепроверки ZIP |

Логи показывают публичные ответы Qwen и сформулированные гипотезы; не утверждается, что это внутренние рассуждения модели. Ключ API в лог не записывается. Длинные значения в человекочитаемом журнале сокращаются, исходные model responses и corpus сохранены отдельно.

Пример существующего отчёта: results/benchmark-smoke-v1/report.md и timeline.md. Это имитация модели с реальным Docker, НЕ результат Qwen; usage демонстрационный, файл mock-quota.json изолирован от настоящей квоты.

### Обратная связь и неполные completion

`recent_attempts` и `history` содержат структурированные summaries вместо повторного среза JSON. Полные крупные разрешённые результаты хранятся в feedback-artifacts соответствующей сессии и читаются ограниченными страницами по SHA-256. Сохраняются параметры хешей, findings, input_id и целые пары, когда они помещаются в summary. Бюджеты вызовов, judge и экспорт не изменены.

В targeted-запросе `task_progress` отделяет prepass от модельных проверок; `recent_attempts` — счётчики и максимум один пример входа, приоритет INVALID. Не повторяем одну гипотезу в `last_hypothesis`/`failed_hypotheses` и не копируем результаты в failed hypotheses. Незакрытое `pending_evidence` и последняя проверка остаются доступными даже после дополнительных чтений истории. Полное `problem` и фильтрация tools не меняются. Запрашиваем до 40 слов в гипотезе и короткий код, без нового ограничения JSON parser. `python -m agent.prompt_audit` сравнивает сохранённые состояния без API; см. [замер](reports/qwen-tool-review-2026-11-28/prompt-context-audit.md).

Пустые choices, отсутствующий content и finish_reason=length логируются вместе с usage. Полученный неполный ответ занимает предусмотренный setup round, возвращает feedback и позволяет продолжить в рамках прежнего плана; сетевые ошибки сохраняют старую семантику resume без скрытых retries.

## Новый набор задач

Локальный benchmark выше использует 10 тренировочных задач и доверенные task-specific валидаторы. Для проверки переноса на неизвестные задачи используй внешний manifest с предоставленным организатором правильным решением (oracle). Если организатор предоставляет валидатор/checker, его можно включить как source object {"language":"python","code":"..."}.

Поддерживаемый импорт каталога: <task-id>/statement.md, <task-id>/<task-id>-correct.py или .cpp, <task-id>/<task-id>-1.py/.cpp и так далее. При наличии task.json можно указать time_limit_s, memory_limit_mb, comparison, samples, validator, checker. Формат организатора ещё не проверен.

```bash
./run-night prepare /path/to/contest-data results/contest-manifest.json \
  --include-reference --default-time 2 --default-memory 256
./run-night benchmark plan --run results/contest-benchmark \
  --manifest results/contest-manifest.json --trust-manifest-judge
./run-night benchmark run --run results/contest-benchmark \
  --manifest results/contest-manifest.json --trust-manifest-judge \
  --output-budget 200000 --wall-seconds 3600 --export --include-candidates
```


--trust-manifest-judge означает доверие к предоставленным организатором компонентам; сгенерированный валидатор/checker всё равно предварительный. Указать comparison=tokens только когда задача имеет уникальный токенный ответ; для задач с несколькими допустимыми ответами необходим семантический checker. По умолчанию comparison=unknown, модель может предложить сравнение, оно предварительное. Внешний бенчмарк требует предоставленный oracle, не генерирует его. Кандидаты, найденные со сгенерированным валидатором, не считаются verified. По умолчанию модель прекращает поиск на таком воспроизводимом допустимом по предварительному валидатору кандидате; --strict-only отключает это. При --include-candidates создаётся дополнительный candidates.zip с проверенными и предварительными входами, отдельным отчётом и указанием статуса каждого. Он не заменяет submission.zip. Перед отправкой предварительных тестов нужна независимая проверка.

Команды report/export для внешнего набора используют те же --manifest и --trust-manifest-judge. Нельзя автоматически считать оценку тренировочного набора оценкой скрытых задач.

### Профиль закрытого этапа и текущие enforcement limits

Командная цель закрытого этапа — 500000 input + 500000 output. Она не настроена как разрешённая квота этого harness. Существующие ограничения сохраняются:

| Уровень | Текущий лимит | Область действия |
|---|---:|---|
| task_total | 35000 combined | одна задача в одном run directory |
| task_input | 60000 input | одна задача/run; фактически дополнительно ограничен task_total |
| task_output | 20000 output | одна задача/run |
| Development output | 200000 output | накопительно в persistent quota ledger |
| Benchmark combined | 400000 input + output | накопительно по benchmark-scoped запросам в том же ledger |
| Global input | 1997645 input | persistent quota ledger |
| Hourly input / output | 450000 / 500000 | скользящий локальный час |

task_total — дополнительный per-task cap, а не командная сумма. Per-task scope адресуется run directory и при создании нового каталога начинается заново; global development/benchmark quota не сбрасываются. Локальный ledger не видит трафик других участников и не заменяет серверную квоту. Preflight показывает текущие enforcement и командную цель отдельно. Не повышать лимиты и не удалять quota history без отдельного согласования.

### Общий бюджет benchmark

Лимит 400000 входных + выходных токенов действует на все запуски task-oriented benchmark в одном постоянном журнале quota, в том числе предыдущие benchmark-запросы. По умолчанию --task-total 35000 на задачу в каждом прогоне. Это дополнительное ограничение, а не замена накопительного лимита 200000 выходных токенов разработки. Резерв перед запросом консервативный; локальная квота не учитывает активность других участников. Preflight показывает benchmark_quota. Не удалять quota для сброса.

### Обновление harness

При подготовке только генератора принимается Python source или один Python fence, а также прежний JSON. Недоверенный код разбирается/исполняется только в Docker. Контекст компактный, условие и исходник решения сохранены. Для task-scoped reservation используется оценка min(bytes+512, ceil(0.55*bytes)+768), не точная токенизация. Общая квота резервирует bytes+512, фактический расход берётся из usage API. Неопределённые запросы сохраняют полный резерв. Историю квоты не сбрасывать при переходе к закрытому этапу.


### Smoke общего генератора

На прежних seed 0/1 (count 8/4) обязательна валидность всех возвращённых уникальных входов; неизвестная валидность отделена от отказа. Повторы и разнообразие учитываются без обязательной случайности. Политика применяется при новых установках генератора, существующие результаты и quota не сбрасываются. Логи install_generator и generator-meta.json содержат статистику. Если генератор отклонён, следующий предусмотренный setup round получает конкретный проблемный вход, причину и статистику; никаких дополнительных API retries. Длинные входы представлены ограниченным preview и input_id, полный stdin в corpus. Обычный judge и отдельный экспорт candidate/verified не изменены. См. [agent/GENERATORS.md](agent/GENERATORS.md).

## Интегрированный локальный харнесс

Перед платной подготовкой выполняется доступный бесплатный prepass по всем задачам. Недостающий внешний judge подготавливается позже. Затем идут обычные setup/random/целевые проходы. Prepared evidence (коллизия или диагностическая находка) сохраняется отдельно от tested_no_hit; максимум два последовательных подготовительных раунда получают credit, остальные round/call/token limits неизменны.

### Universal stress toolkit

Дополнительные generic stress templates и stress_help описаны в [agent/STRESS_TOOLKIT.md](agent/STRESS_TOOLKIT.md). Они не привязаны к тренировочным задачам, не меняют лимиты генерации, judge или quota. Используй новый независимый run; качество Qwen и score измеряются отдельно.

## Experimental compact tools


### Feedback входов и batch

- requested — запрошенное число входов (для генератора count); produced и unique — размер и уникальные элементы исходного списка генератора до отбрасывания повторов; для try_tests — переданный список. checked — обработанные уникальные входы, включая повторные обращения к кэшу; unprocessed_unique — оставшийся необработанный хвост.
- counts.valid/invalid/unknown — исходы валидации обработанных входов без кэшированных повторов. duplicate включает повторы в исходном списке и обращения к ранее проверенным входам. verified — статус judge, а не синоним valid. Счётчики статусов и валидации пересекаются; их нельзя складывать как взаимоисключающие категории. Необработанные входы не считаются валидными.
- invalid_example содержит один input_id, короткий полный stdin либо ограниченный preview с truncated и input_bytes; точный вход сохранён в corpus. reason_known указывает на предоставленное объяснение, а не на независимое доказательство его истинности. Если причина отсутствует, сообщается exact violation unknown. Повторный отвергнутый вход помечен duplicate.
- Локальные валидаторы могут вернуть bool или `evaluation.validation_feedback.ValidationResult(False, "explicit reason")`. Значение bool не меняется. External validator сохраняет прежний протокол stdout VALID/INVALID; необязательное пояснение — отдельная строка stderr `VALIDATOR_REASON: ...` при успешном INVALID. Provisional rejection не становится trusted invalid/verified: в feedback отмечается provisional_invalid.
- Каждый элемент generate() — один полный stdin, а не отдельная строка. Feedback не выполняет ремонт и не меняет валидатор, судью, лимиты или правила подтверждения.

### Targeted advisory test plan
Четыре необязательных поля в корне action JSON (не в args): fault_line (до 100 символов; номер строки также допустим), failure_type (logic/runtime/complexity), trigger (до 180 символов), test_family (до 180 символов). Legacy action и finish сохраняют совместимость; некорректные типы/значения metadata игнорируются, длинные строки ограничиваются. План сохраняется в state/rounds.jsonl и передаётся как last_test_plan. Для размерных гипотез Qwen получает указание проверять конкретный триггер через assert с сообщением в генераторе до сериализации каждого целевого stdin; ошибка AssertionError в Docker уже блокирует выдачу cases, feedback сохраняет error_type, line и reason. После маленьких complexity-тестов даётся условное напоминание про законные boundary/large случаи. Контроллер не доказывает, что выбранный assert достаточен, что он действительно присутствует в произвольном генераторе, или что произвольный stdin достигает размера. План не меняет judge, квоты и критерии verified. Сравнение повторов — только нормализованный текст гипотезы или fault_line/failure_type/trigger и test_family за последние четыре попытки. Новый текст семейства не гарантирует новых тестов; существующий duplicate check сохраняется. Mock-регрессии не заменяют реальный API/Docker benchmark.

### Bounded graph stress reuse

The existing Docker generator supports explicit size and an optional replay_sizes list for targeted generate_and_test. Fully accepted batches may retain one latest source/hash per task (or private session). Up to two automatic stress_test calls per source session, at most eight cases each, can use new seeds and explicit model-selected sizes; existing call/test/deadline limits and remaining-solution sharing apply. Duplicate-only, rejected or unknown batches stop automatic reuse. This does not imply general validity or score improvement. Exact family properties and adapter contracts: agent/STRESS_TOOLKIT.md, agent/GENERATORS.md. Use a new run for the changed workflow; no API benchmark was executed for these regressions.

Integrated prompt compaction preserves invalid_example, input_format_hint, unprocessed_unique, generator error fields and reusable_generator/generator_id. prompt_audit uses the frozen main 5b6d672 baseline (or --baseline-system) and measures feedback projection/current prompt with archived tools/contracts, not complete live-request savings.

Observed legacy nested advisory plan aliases optional_test_plan/opt_test_plan/test_plan are flattened only when they contain known plan fields and do not conflict with root fields. Nested executable fields remain rejected. The model contract shows plan fields directly at the root.

## Search discipline — 28 ноября

Обновлены короткий рабочий/setup промпты, ремонт невалидного stdin без отказа от выбранной легальной границы, helpers по умолчанию и import stress, счётчик максимального CPU в batch. Новые decimal_string/prefix_strings/counted_lines помогают собирать допустимые большие случаи. Бюджет, judge и fingerprints не ослаблены. [Разбор логов и проверки](reports/search-discipline-2026-11-28/README.md). Ручная диагностическая проверка шести оставшихся решений не является Qwen benchmark; её входы хранятся отдельно от Git и не подмешиваются в автономный поиск.

## Shared first look (stage 1)

After the free samples/bootstrap/RAG pass, a trusted judge with two or more remaining submissions gets one shared Qwen request containing the common statement and all remaining sources. Returned inputs are checked by the ordinary judge on all remaining siblings; short analyses are saved per solution. A missing/invalid analysis gets an individual first round; a single remaining submission skips the common request. For unknown external judges the mandatory judge setup and free probes happen first. Shared triage is on by default for new benchmark runs; use `--no-shared-triage` for the older individual-first workflow. Use `--first-rounds 1` for a short first global pass. A valid shared analysis counts as the first search-round credit for its target, not as a separate HTTP call per target. Later rounds count both primary and quick roles; quick prefers a different underexplored target. The persistent quota ledger remains authoritative. Large shared prompts or local reservation failures fall back to individual calls. Raw requests/responses are in `tasks/<id>/triage-requests.jsonl` and `triage-responses.jsonl`. A received answer is saved before checking, so resume can reuse it without another model call. New runs are required when changing plans or code revision.

The bounded Search State stores recent strategy summaries, repeated unproductive hypotheses and exact deterministic generator errors. The model receives a change-strategy/repair directive; identical known-broken generator calls are not executed again. Similarity is advisory and does not prove a hypothesis false. Full historical tool results remain in the logs. The common first look does not change judging, validator trust, or export eligibility. Adaptive generator replacement and conditional setup remain a separate stage.

## Adaptive background search (stage 2)

Enabled with `--parallel-search` by default; `--no-adaptive-search` retains the non-adaptive policy for controlled comparison. The controller remains the sole owner of Docker judging and result writes. CPU work overlaps HTTP requests; this is not a second concurrent judge process.

The pool retains at most three active generator sources and two queued alternatives. Profiles get fresh seeds and batches (normally up to the configured background batch; large stress profiles use one case). Mixed-validity families may continue; fully invalid, repeatedly duplicate/no-valid, low-yield, or stagnant profiles are stopped. Defaults: 32 valid misses or 24 seconds with at least four valid misses per profile; 48 valid misses or 35 seconds with at least four valid misses per source after visiting its profiles. These are heuristic policy thresholds, not proofs that no counterexample exists. New sources replace spent sources, and the same source may be reused with a genuinely new explicit profile. Exact retired profiles cannot be resurrected by repeated observation. Source files, seeds, profile stats, author, pending suffix and retirement decisions persist.

Sample-shaped finite enumeration is limited to 48 checked candidates per task and 12 per family; four consecutive checks with no fresh valid candidate retire that finite family. Every proposed input still goes through the ordinary validator and judge.

Quick Qwen keeps the ordinary targeted tools. If the pool has no active family, its next eligible request receives compact feedback and may create a different family or directly test a counterexample. Up to two **additional** adaptive requests per task may reuse the quick role after its regular allowance, with a 20-second cooldown, at least 30 seconds remaining, and at most 1800 output tokens per request. They share the original quick/task/run quotas and have an additional cap of one eighth of the task total and output budgets (output also capped at 3600). No new paid request starts after a deadline, API failure, or task quota stop. An idle tail may make a bounded refresh only after normal completion. Adaptive refresh credits are separate from ordinary analysis rounds, including after the ordinary ceiling, but all token, time, tool and test limits still apply. This is not a fixed extra request per task.

With a known judge in adaptive parallel mode, optional initial generator setup is skipped for a single remaining solution or low time (under 45 seconds); at most one optional generator setup request is made otherwise. Mandatory validator/checker repair is unchanged. Completed tasks and tasks that have already completed a ceiling are skipped; deeper global passes prioritize actionable pending evidence and recent observed closures without excluding other unfinished tasks. Explicit user task/time/token caps are not increased or transferred. Reports are rebuilt once per global pass instead of after every task; event/check logs remain live.

`tasks/<id>/parallel.json` retains active/retired/queued profiles, source provenance, finite statistics and adaptive request counts. `background.jsonl` contains registration, retirement, refresh, and per-batch events. No judge trust or export rules changed.

## Model-assisted historical hints and audit (stage 3)

Free samples/bootstrap/RAG replay still runs first and retains its original judging policy. When RAG is enabled, the existing historical retrieval cache also supplies up to three distinct, complete historical inputs as optional hints. The selector combines retrieval rank and sample structure (header token types, line widths and count relationships); clearly incompatible layouts are omitted. Source verdicts distinguish recorded historical failures from public/generated tests. These are suggestions, not validator results. The entire hint list is capped at 2100 serialized characters; no input is silently truncated.

Hints are included in the already scheduled shared first-look request, or in the first individual request if there was no shared exposure. After shared exposure they may be shown once to a stalled individual role. No extra model request is created. Shared responses can return `rag_adaptations` with a supplied source ID and complete stdin inputs; ordinary targeted `try_tests` / `generate_and_test` can include `rag_source_id` when a hint actually influenced the proposed input family. Source IDs must exist in the persisted task hint file, and their exact source bytes are checked. Ordinary judge and export rules still govern all adapted candidates. Tagged reusable generators carry their source through seed replay and adaptive background work. Untagged inspiration is not attributed. Use `--no-rag-guidance` to retain the free RAG replay while disabling these hints; `--no-rag` disables both.

New run files:
- `tasks/<id>/rag-hints.json`: selected source inputs, task/hack IDs, structural scores and stable source IDs.
- Session `rag-llm-provenance.jsonl`: explicit model-assisted source/target input IDs, check strategy and role. Automatic replay retains its existing `rag-provenance.jsonl`.
- Session `raw-tools.jsonl`: exact model arguments and complete pre-projection tool results. The compact trace and history remain separate; automatic background input bytes are in the corpus, with hashes in background/check logs. Model request/response journals preserve full responses.
- `audit.json` and `audit.md`: current verified discovery attribution (separate from export-confirmed contribution), direct/automatic-adapted/model-tagged RAG, background generator authors, token usage by phase, tool counts/errors/timing, hypothesis-repeat heuristics, strategy-switch directives, matched stage intervals, report construction time and per-task background statistics.

The audit is generated by the normal benchmark report path. Tool timing may overlap HTTP work; unmatched controller intervals are not automatically labeled idle. Background attempt counts are inputs, while check rows are per solution. Adaptive quota is a subset of quick quota, not an additional amount. Older logs can be audited without inventing missing provenance. Console background updates are aggregated every 16 checks, 10 seconds or on a hit; full journals are retained. The selection threshold and hint budget are heuristic starting points, to be measured with a controlled paid comparison.

In adaptive parallel mode, the pool exclusively owns automatic generator replay. Legacy `replay_sizes` become bounded explicit profiles instead of a separate replay queue; non-adaptive/standalone replay and explicit model stress_test remain supported. Profile-local error feedback is projected once, and both Qwen roles inherit the completed free RAG replay flag.


## Optional Groq backend (local experiments)

The contest API remains the default. For permitted local experiments, select Groq with `export AVITOHACK_API_PROVIDER=groq`. This uses `openai/gpt-oss-120b` through the OpenAI-compatible Groq API, low reasoning effort and the same judge/tools. Read `GROQ_API_KEY` from the environment or `~/.config/avitohack/groq_api_key` (mode 0600). Never commit API keys. Run `python -m agent.model` to test the selected backend (one API request). A Groq benchmark records its backend in the saved plan; use a new run directory rather than switching models in an existing run. Always use a separate persistent quota ledger, e.g. `--quota-file ~/.local/state/avitohack/groq-quota.json`, for every Groq benchmark. Unset `AVITOHACK_API_PROVIDER` to return to the contest API.

Groq free-tier rate limits are provider-side and may be lower than local benchmark caps. The agent does not implement Groq-specific rate pacing; an HTTP 429 stops the run, retaining the existing results. Resume with identical flags, backend, index, quota ledger and run directory after the rate limit clears. Check the actual account limits before running. A separate ledger is for separating providers, never for resetting spent quota.


## Optional OpenRouter free backend (local experiments)

Select `export AVITOHACK_API_PROVIDER=openrouter`. Default model: `particle-ai/particle-1:free`. Override with `AVITOHACK_OPENROUTER_MODEL` (only IDs ending in `:free` or `openrouter/free` are accepted; a fixed ID is preferable for repeatable experiments). The adapter reads `OPENROUTER_API_KEY`, then `~/.config/avitohack/openrouter_api_key`, or the ignored local `router-api.txt`. Prefer the private configuration file and mode 0600. Never commit credentials. Use `python -m agent.model` to check connectivity, a new run directory, and a separate persistent ledger (`--quota-file ~/.local/state/avitohack/openrouter-quota.json`). The saved plan records the selected model. Free-provider rate limits remain provider-side; the agent stops on API errors and can resume the same run with identical settings after limits clear.

To explicitly select an alternative local OpenRouter credential file, set `AVITOHACK_OPENROUTER_KEY_FILE=api2.txt` (relative to the working directory) and unset `OPENROUTER_API_KEY` if it is set. Both local filenames are ignored by Git. There is no automatic key rotation or rate-limit bypass.

## Local Ollama backend

Use `AVITOHACK_API_PROVIDER=ollama`. This uses only 127.0.0.1:11434, the local alias `avitohack-qwen35:4b`, no external API credential, and one local inference worker. Create the alias from qwen3.5:4b-q4_K_M with num_ctx 32768. Run `python -m agent.playground --once 'Return a JSON object with status OK' --json` for preflight; use a new benchmark directory and the separate local ledger. Local HTTP bypasses environment proxies only for the loopback endpoint.

## Benchmark hardening experiment (three stages)

Use a fresh run directory and the original persistent quota ledger. The opt-in `--structural-search --performance-search --smart-controller` profile adds free, validator-checked structural families after bootstrap/RAG, timing- and memory-ranked boundary probes, structured background families, bounded coverage-guided seed mutations, smaller shared triage and advisory context, and generator preflight. Existing sample/RAG results are not injected. The local final export freshly checks all discovered tests even on interruption; external deadline-limited export retains the existing strict policy. New search proposals are not correctness proofs.

```bash
./run-night benchmark run --run results/hardening-v1 --parallel-search --structural-search --performance-search --smart-controller --export
```

The recognizers are heuristic, not general statement parsers. Unsupported input formats fall back to existing tools; math parameters must be verified before use. GPU schema support is backend-specific; local action grammar applies to main tool calls only.

### Stage 2 search validation

`--structural-search` runs bounded format-aware families after sample/bootstrap/RAG; `--performance-search` probes large legal sizes and prioritizes families by observed CPU/RAM ratios. With both enabled the structural pass receives at most 45% of the remaining automatic-search time, leaving a separate opportunity for performance probes. Local validators filter candidate pools before executing solutions; external/generated validators remain sandbox-only. Candidate pools are capped at 96 inputs and 24 MB retained data, individual inputs at 2 MB. Per-family probes and timings are recorded in `events.jsonl`. No expected answers or historical public solutions are built into the families. Use a fresh run directory.

Families cover count-dependent strings and queries, connected graphs with optional terminals, tournament scores constructed from matches, parallel numeric arrays, time intervals, fixed-width numeric vectors, counted scalar records, and simple convex/concave polygons. These are sample-shape hypotheses, not a complete grammar or guarantee of validity for arbitrary tasks. The ordinary judge remains authoritative.

### V2 reliability and efficiency

The smart controller is opt-in. Legacy finish semantics and collected parallel export are preserved without the new mode. Use `--fresh-export` only for an explicitly requested local full recheck outside the search deadline; this is not available for external tasks. Reports distinguish the current run budget from the historical combined quota. Deadline-related API failures are classified by the elapsed deadline.

The local background finite search prescreens known duplicate and invalid inputs, records skip counts, and keeps its persistent cursor. Coverage requires remaining time for its bounded sandbox call; mutations require observed novelty. Optional context is bounded without truncating full statements, source code, tool definitions or pending evidence. Local optional generator preparation uses a shorter prompt and a larger minimum time allowance. These changes do not guarantee a higher score.

## Sequential task scheduling

With `--parallel-search`, new plans default to `--task-schedule sequential`: one complete task at a time (free probes, setup, targeted rounds, background tail, finalization). The remaining wall time is divided among remaining tasks; `--task-seconds` remains an independent hard cap including time already spent on that task. Early completion increases the following shares. No global paid/free prepass or repeated global round passes are scheduled in this mode. Prompt/context, generators, judges, and token quotas are unchanged. Existing non-parallel runs default to the legacy scheduler; use `--task-schedule passes` with parallel search for A/B comparisons. Create a fresh run directory for changed plans.

## Deep Background Stress (experimental A/B switch)

Enable with `--parallel-search --task-schedule sequential --background-llm-percent 25`. Zero (default) retains the legacy adaptive policy. The percentage must be 0..30; nonzero requires adaptive parallel search. Each task remains bounded by its sequential share, `--task-seconds`, and the existing run quota. For a one-hour, ten-task run, `--wall-seconds 3600 --task-seconds 360` gives approximately six minutes per task, including export reserve. Set a higher task cap only if you explicitly want early completion to free time for longer subsequent tasks.

The dedicated generator factory uses the existing quota ledger, with both task-level and run-level caps of the chosen percentage of configured budgets; it does not reserve tokens away from the main agent. This caps factory spending relative to configured budgets, not the percentage of actual consumption if the run finishes early. Optional legacy generator setup and quick-role requests are replaced in this mode. Mandatory judge preparation, primary prompts and tools, validation, judge and export trust rules are unchanged. The factory can run with one model slot between primary requests and after primary completion, or overlap a primary request with two slots. Its errors do not stop useful CPU search. Model responses are never executed on the host.

The controller retains up to 12 active sources and 8 queued sources, explores new profiles and weights CPU time across random/exhaustive/structured/boundary/stress (35/25/20/15/5). It grows cheap batches to 16, limits expensive stress batches to one, raises the built-in finite search limit to 512 (128 per family), and does not retire valid sources just because they have no hits. Exhaustive generators should interpret seed as the starting rank; generated data remains subject to ordinary validation. Bad/duplicate-only profiles can still be stopped. A new generator can be requested every 45 seconds, or 10 seconds when no active source remains. The search tail keeps working until the search deadline, solved targets, test/session cap, or no remaining useful/affordable work. The original controller is the sole judge and journal writer, not a second concurrent CPU judge. Deadline enforcement is cooperative at sandbox/request boundaries.

`report.json` / `report.md` include dedicated factory usage, `tasks/<id>/factory-requests.jsonl` and `factory-responses.jsonl` retain the request/response evidence, and `background.jsonl` / `parallel.json` record profile activity and provenance. Use independent run directories with the same model, dataset, retrieval snapshot, wall time and token caps when comparing 0% and 25%.

With `--parallel-llms 2` the deep generator factory now owns a separate asynchronous HTTP slot. Primary setup, shared triage and targeted calls poll the factory without joining it; a completed primary response returns even if the factory request is still in flight. CPU checks continue on the existing single controller whenever it is available. Outstanding factory calls are drained and accounted at task boundaries; late responses are not installed. With one slot the previous sequential request behavior remains. This is deliberately not a multi-process checker service or a concurrent Docker pool; no changes to judge trust, shared state, or primary prompts.

To enable two actual concurrent checker lanes, add `--checker-workers 2` to sequential deep search with `--parallel-llms 2`. The primary agent and stress agent run in separate threads and independently lease containers from one shared two-worker sandbox. They share a synchronized RunStore; identical input checks are serialized and reuse existing results. Each lane owns its own session state, and generator proposals pass through a queue. The stress lane is joined before final verification/export. Containers persist within each task; the extra worker is released when returning to the one-worker default. The default `--checker-workers 1` preserves the earlier cooperative implementation for A/B comparisons. No new process or checker service is required.

## Закрытый этап с независимым стресс-поиском

Подготовьте внешний манифест из распакованного конкурсного набора с эталонами.
`--closed-contest` включает профиль для задач без предоставленных валидаторов.
Main выполняет глобальный проход по задачам и продолжает поиск при предварительных расхождениях.
С двумя проверочными воркерами запускается адаптивный фон на весь прогон. Ноль процентов
оставляет только CPU-поиск, положительное значение разрешает фоновые запросы в общей квоте.

```bash
./run-night prepare /path/to/unpacked /path/to/manifest.json --default-time 2 --default-memory 256 --include-reference
./run-night benchmark run --run results/closed-run --manifest /path/to/manifest.json \
  --trust-manifest-judge --closed-contest --checker-workers 2 --background-llm-percent 25 \
  --performance-search --export --include-candidates
```

`--trust-manifest-judge` подходит для манифеста с эталонами или чекерами, которым вы доверяете.
Код проверок и генераторов выполняется в Docker. Новый вход без подтверждённых ограничений
остаётся предметом перепроверки. Если правило сравнения неизвестно, разница выводов попадёт в
`pending_review` отчёта. После установки проверки агент повторяет ограниченную выборку находок.
Запись в `candidates.zip` требует воспроизведения сбоя и входа, который прошёл хотя бы
предварительную проверку валидатором. Строгий `submission.zip` требует статуса `verified`.
Модуль `agent.audit` поддерживает независимую перепроверку с проверенным манифестом.

`contest-background.json` содержит время фоновой работы, дубли и наблюдения по задачам.
Использование квоты доступно в `report.json`. Незавершённый сетевой запрос при остановке
учитывается как неопределённый. `--finalize-seconds` ограничивает время фонового поиска
после окончания расписания Main. Для контрольного прогона используйте тот же манифест,
снимок RAG и лимиты с `--checker-workers 1 --background-llm-percent 0`.
