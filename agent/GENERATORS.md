# Единый контракт генератора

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
