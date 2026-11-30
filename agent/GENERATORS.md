# Единый контракт генератора

## Профили фонового поиска

Опциональный контракт: `generate(seed,count,size=None,mode="random")`. Setup может вернуть рядом с generator список profiles, например `[{"mode":"boundary","size":10},{"mode":"stress","size":1000}]`, **если эти размеры допустимы для задачи**. Назначение size задаёт исходник. Режимы: exhaustive/random/boundary/structured/stress; до восьми уникальных профилей, size — целое 1..1000000. Ограничения задачи автоматически не угадываются.

Старый generate(seed,count) работает без явного профиля. Неподдерживаемый явный mode/size даёт generator_error, не отбрасывается молча. Targeted generate_and_test принимает mode/profiles, stress_test — mode/size. Принятый исходник подхватывается фоном и сохраняется по хешу, не заменяя общий setup-генератор. Любой новый stdin проходит тот же validator → judge. Ошибка отключает отдельный профиль. Генератор обязан применять параметры и проверять размерный триггер assert-ом внутри Docker; само имя режима/size не доказывает масштаб или валидность.

Один Docker-адаптер используется при установке общего генератора, в `stress_test` и в `generate_and_test`. Модель не управляет файлами и процессами хоста.

## Предпочтительный формат

Setup возвращает JSON object, где `generator` — **строка с Python-кодом**:

```python
def generate(seed, count):
    import random
    rng = random.Random(seed)
    values = [1, 100, rng.randint(1, 100)]
    return [str(x) + '\n' for x in values[:count]]
```

Это пример формы для гипотетической задачи с одним целым 1..100. Под реальные ограничения модель сама выбирает значения, структуру и сериализацию. Возвращается список полных stdin; печатать JSON не требуется. Не нужно CLI или читать seed/count из stdin. `count` — верхняя граница, не обязательный размер списка.

Для разового поиска:

```json
{"hypothesis":"Проверить граничные значения","calls":[{"tool":"generate_and_test","args":{"code":"def generate(seed,count): return [str(x)+'\n' for x in (1,100)][:count]","seed":7,"count":16,"templates":false,"stop_on_hit":true}}]}
```

После установки общего генератора доступен `stress_test` с `seed`, `count`, `stop_on_hit`. Общий генератор остаётся в пределах одной задачи; разовый generate_and_test его не заменяет.

## Единый путь команды и существующие stress API

Путь для любого источника генерации один:

~~~text
seed + count + task constraints
        ↓
adapter / source normalization in agent.generator.generate()
        ↓
list[str] — each item is the complete stdin, not a token/value fragment
        ↓
task validator (local validator or ExternalSession._valid)
        ↓
ordinary judge/reference via Session._check / ExternalSession._check
        ↓
RunStore: verified / candidate / invalid / error
~~~

Текущие точки входа уже используют один Docker adapter (agent/generator.py → agent/generator_harness.py):

- Setup install/smoke: два seed, count 8 и 4; затем validator проверяет все возвращённые уникальные stdin до установки.
- stress_test: только установленный task-shared generator; аргументы seed (0..2^31-1), count (1..64), stop_on_hit. Использует тот же generate() и затем обычный _batch.
- generate_and_test: одноразовый code, seed, count, templates, stop_on_hit; тот же generate() и тот же _batch, но исходник не устанавливается.
- Готовые inputs: отдельный ready_inputs → try_tests; не проходят через generator adapter и не заменяют его.

Сейчас функция генератора получает seed/count (или legacy globals) и опциональный stress module. Parsed constraints отдельным аргументом не передаются: ограничения из statement/manifest должны быть выражены в исходнике генератора. Для командного генератора, который выдаёт значения/структуры, добавляй тонкий сериализатор/adapter, превращающий их в полные stdin. Минимальный будущий registry — обычный mapping name → adapter, где adapter возвращает source и metadata и подключается к текущему generate(); пока backend один, дополнительный registry не нужен. Не добавляй отдельный judge path и не обходи validator.

Пример тонкого адаптера для условной задачи «n, затем n целых в пределах 1..100» (не универсальный формат):

~~~python
def generate(seed, count):
    import random
    rng = random.Random(seed)
    result = []
    for _ in range(count):
        n = rng.randint(1, 10)
        values = [rng.randint(1, 100) for _ in range(n)]
        result.append(str(n) + "\n" + " ".join(map(str, values)) + "\n")
    return result
~~~

Передавай исходник как generator в setup либо code в generate_and_test. После штатной установки общий генератор доступен через stress_test {"seed":7,"count":32,"stop_on_hit":false}. Не выполняй сторонний генератор на хосте и не редактируй generator.py в активном run в обход smoke. Конкретный backend команды подключать только после проверки его контракта; нового registry пока нет.

Командный C++ static analyzer не дублировать. Существующий C++ UBSan/ASan (diagnose) остаётся advisory: его findings должны преобразоваться в конкретный полный stdin и пройти тот же validator → judge путь. Анализатор сам по себе не подтверждает контртест.

## Совместимость и ограничения

- Поддерживаются старые скрипты `print(json.dumps(list_of_stdin))`, глобальные `seed`/`count`, функции `generate_input(seed,count)`/`generate_cases(seed,count)` и legacy-функция без параметров. Предпочтение — `generate`; неоднозначные aliases отклоняются. Поддержка legacy не гарантирует разнообразия.
- При `templates=true` доступен `stress` с массивами, строками, графами, матрицами, числами и интервалами. Для общего генератора templates включены; для разового — по умолчанию выключены. См. `stress_templates.py`.
- Source до 24000 символов, seed 0..2^31-1, count 1..64. Результат — непустой список до 64 строк, до 4 млн UTF-8 байт на вход и до 8 млн суммарно. Реальные лимиты stdout/памяти Docker могут дополнительно ограничить большие результаты.
- Дубли удаляются. Если генератор выдал больше count (но не больше 64), берётся детерминированный префикс уникальных входов. В trace сохраняются produced/unique/returned/truncated, способ вызова и нормализация. Бесконечные итераторы, dict вместо строк, слишком большой вывод и неполный код отклоняются.
- Исходник сначала проверяется как есть. Только при SyntaxError внутри Docker можно снять один полный JSON-string escape слой либо escaped_source_lines, если результат синтаксически завершён. Валидный исходник не меняется; скобки и обрезанные строки не дописываются.
- До установки запускаются `(seed=0,count=8)` и `(seed=1,count=4)`. Все возвращённые уникальные входы каждого запуска должны быть приняты validator. Даже один отклонённый или с неизвестной валидностью вход блокирует установку. Неизвестная валидность (ошибка запуска или ответ не VALID/INVALID) не равна INVALID.
- Smoke сохраняет `valid/invalid/unknown`, `produced/unique/duplicates`, `checked_unique/unchecked_unique`, `new_unique/cross_seed_repeats` по seed, а также суммарные счётчики и `unique_across_seeds/valid_unique_across_seeds`. Validity считается по возвращённому уникальному префиксу (не более 12 проверок); невозвращённый хвост не проверен. `validator_kind` обозначает исходный уровень доверия, а не новый вердикт. Повторы и отсутствие разнообразия между seed — статистика, не причина отказа: допустим детерминированный набор граничных входов.
- При отказе `problem_input` содержит seed, индекс возвращённого уникального входа (с 1), причину, точный короткий stdin либо preview, размер и content-addressed input_id. Полный большой вход сохраняется в corpus соответствующей задачи; это не запись judge и не контртест. При нескольких проблемах приоритет у определённого INVALID, затем UNKNOWN. `previous_feedback.generator` сохраняет это структурированно даже при больших результатах других setup-инструментов.
- Это smoke-check, а не доказательство корректности генератора или доверенности validator. Каждый последующий вход снова проверяется обычным judge.
- Успешная установка сохраняет `tasks/<id>/generator.py` и `generator-meta.json` с hash и smoke-статистикой. Ошибка с типом/reason попадает в `previous_feedback` следующего setup-запроса и сохраняется при resume.

## Готовые тесты — отдельный результат

```json
{"inputs":["1\n","100\n"]}
```

Также принимаются прежний верхнеуровневый JSON-массив, `tests`, одиночный `input`, массив в `generator`, вложенный `{code,language}` для source. Готовые строки сразу идут через `try_tests` и не устанавливаются как общий генератор. Если нужны и код, и готовые входы, использовать явные поля `generator` и `inputs`.

Буквальные escaped-переносы в готовом stdin адаптируются только когда оригинал отклонён validator, а адаптированный вход принят. Оба hash и вид адаптации записываются в `setup-input-provenance.jsonl`. Сгенерированный validator при этом остаётся provisional.

## Проверка без расхода API

```bash
python -m unittest discover -s tests -p 'test_generator_protocol.py' -v
```

Тест использует synthetic-ответы той же формы, что реальные проблемные ответы, и настоящий Docker. Проверяет функции, aliases, stdout, escaped source, лимиты, готовые inputs и цепочку repair → generator → diagnostics → обычный judge → export на новой задаче. Это не измерение качества Qwen.

## Universal stress toolkit

See [STRESS_TOOLKIT.md](STRESS_TOOLKIT.md) for all reusable helpers, exact signatures via stress_help, example JSON calls and constraints. The same library is used in setup and generate_and_test; no separate judge or generator framework.

## Bounded reuse and explicit sizes

The same Docker adapter accepts an optional size with
`generate(seed,count,size=None)`. Legacy two-argument functions, no-argument
functions and stdout JSON still work when size is absent. An explicit size
requires a named parameter; it is not silently discarded. Size (1..1000000)
is only a model-selected argument, not automatically a task dimension or proof
of legality. Choose it from the actual task constraints.

A one-shot `generate_and_test` whose entire unique emitted batch was processed
and accepted by the current validator (at least one new accepted input, no
invalid, unknown, cached or unchecked inputs) retains its normalized source
and SHA-256 in one bounded latest-source slot. Same-batch raw duplicates are
allowed. In shared mode the slot is task-local:
`tasks/<task>/reusable-generator.{py,json}`; otherwise it is session-local.
It is separate from the existing setup generator file, not a second executor.
The slot records task identity, templates, seed, size and judge revision.
`stress_test` accepts its SHA-256 as `generator_id`; without an ID, the installed
setup generator takes precedence, then the saved slot. Hash/identity are
checked before reuse. Existing setup `generator.py` / `generator-meta.json`
also retain their source/hash; a present metadata hash must match.

For example, model tool arguments:
```json
{"code":"def generate(seed,count,size=None): ...","seed":7,"count":8,"size":4,"replay_sizes":[8,16],"templates":true,"stop_on_hit":false}
```
The ellipsis above is illustrative, not executable source. Explicit opt-in
`replay_sizes` contains at most two legal sizes; null means keep the last size
and change only the seed. After a fully accepted batch, the controller can
call the existing `stress_test` automatically before another API request.
At most two automatic replays per source session, up to 8 cases per replay
(and no more than remaining tests), seeds incremented deterministically.
Replays use normal call/test/time budgets, skip known cached inputs, and
stop on invalid/unknown/duplicate-only results or exhausted budget. If the
current target is closed, the benchmark can use its existing automatic
session for a remaining sibling instead. It does not rerun solved targets
in benchmark sharing mode. The scheduler checks the existing deadline and
requires at least eight seconds of remaining time before starting a replay;
the underlying sandbox still has its existing execution limits and overhead,
so this is cooperative, not a hard wall-clock guarantee.

Every newly produced input is checked through the normal validator/judge;
a retained source is not proof of future validity or trust. Automatic reuse
is disabled if the saved hash or judge revision changes. Explicit new sizes
are never inferred by the controller. No extra API call is needed for these
replays. Sanitizers remain advisory.

## Helpers и ремонт ввода

В generate_and_test trusted stress-библиотека включена по умолчанию, как в setup/stress_test; templates=false явно отключает её. В Docker доступны и preloaded stress, и import stress. Это не меняет доступ к сети/файлам хоста.

- stress.counted_lines(records) делает один полный stdin для формата N, затем N строк; возвращай [stress.counted_lines(rows)]. Для других форматов добавляй требуемые заголовки/хвосты самостоятельно. Это сериализация, не validator.
- stress.decimal_string(digits,kind='random',seed=0) возвращает положительный десятичный токен заданной длины без ведущего нуля и без int-конверсии; kinds random/nines/power_of_ten/alternating.
- stress.prefix_strings(n,length,common=0,alphabet='abcdefghijklmnopqrstuvwxyz',seed=0) даёт n различных строк длины length с общим префиксом не короче common; максимум 4M символов. Общий префикс может быть длиннее common.

INVALID/ошибка генератора ещё не проверили гипотезу. Сохраняй легальный trigger и scale при ремонте формата; память проверенных семейств пополняется после действительных program checks. CPU timing в batch — advisory: максимальное наблюдённое время и input_id; только ordinary judge даёт verdict.

### Compatibility and repair (stage 1)

Preferred contract: `def generate(seed,count,size=None,mode='random')` returning a bounded list of complete stdin strings. The isolated adapter recognizes common legacy aliases (`gen`, `gen_case`, `generate_case`, etc.) and bounded single-case functions; it may wrap an entire raw stdout as ONE candidate, never split lines into tests. All candidates still require ordinary validation. It accepts a complete source fence or one verified source-label/quoting layer, not arbitrary malformed programs. Explicit size/mode requires matching parameters; metadata advertises supported profiles. `stress_test` may select either an installed initial or latest accepted generator by its digest; without an ID it uses the latest accepted generator first. Smoke validation compares seeds, reports fixed-prefix/duplicate risks and rejects unsupported declared profiles. Diversity warnings are advisory, not a reason to reject a legitimate fixed boundary suite.

### Adaptive background pool

In adaptive parallel benchmarks a model-written source that produces at least one valid input can be proposed to the background pool even if its first batch also contains invalid inputs. This does **not** make it a generally accepted reusable generator; the strict reusable-generator contract still applies. The pool tests subsequent candidates with the ordinary judge, tracks novelty/validity/hits and elapsed time, and retires unproductive profiles. Design families so seeds change the generated cases even at count=1; do not concatenate independent inputs into one stdin. The quick role receives bounded recent family feedback and can write a new source or use direct tests. See BENCHMARK.md for limits.

### Model-assisted historical input provenance

When benchmark RAG guidance offers a historical `source_id`, a model may add `rag_source_id` to `generate_and_test` or `try_tests` if it actually adapted that historical idea. The ID is resolved against the task's persisted hint list; it does not grant validity or trust. The exact historical and proposed inputs remain in the corpus. Accepted generator metadata and adaptive-pool author information retain that source for later stress/replay. Do not tag an unrelated generator just to obtain RAG credit. See BENCHMARK.md for the reporting distinctions.

In adaptive parallel mode, `replay_sizes` requests are folded into the same bounded profile pool, rather than starting an additional automatic replay loop.

## Declarative validator contract

See [VALIDATOR_ENGINE.md](VALIDATOR_ENGINE.md). New external benchmark plans request a declarative validator first when no validator is supplied. Subsequent generator preparation may receive its advisory constraint contract; the installed validator and existing isolated judge remain authoritative for provisional input validation.

## Constraint-driven generation (standalone)

See [CONSTRAINT_STRESS.md](CONSTRAINT_STRESS.md). The new generation-only adapter can consume the installed validator contract and construct complete candidate stdin without another model request. It does not execute or validate inputs and is not automatically scheduled by the controller.
