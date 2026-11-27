# Coverage engine

Зачем: после запуска тестов показывает, какие строки и переходы ещё не исследованы. LLM использует подсказки для новых валидных входов; покрытие не доказывает правильность и не заменяет проверку ответа.

## Подключение
Нужны код из feature/sandbox (объединить ветки локально или через PR) и работающий Docker. Актуальная песочница сама собирает образ при первом запуске:
```bash
python -m unittest discover -s coverage_engine -p 'test_*.py' -v
AVITOHACK_TEST_COVERAGE_SANDBOX=1 python -m unittest discover -s coverage_engine -p 'test_*.py' -v
```

```python
from coverage_engine import collect, CoverageTracker

tracker = CoverageTracker(problem["code"], problem["language"])  # один на вариант кода
report = collect(problem["code"], problem["language"], valid_inputs)  # 1..8 входов
for run in report["runs"]:
    novelty = tracker.update(run)  # сколько новых строк/переходов
feedback = tracker.feedback(max_items=12)  # компактный JSON для LLM
```

Агент: сначала обычный try_test(stdin) / sandbox.check_test, затем собирать покрытие для небольшой пачки валидных входов, если ошибка не найдена. Сохранять входы, добавившие новые ветки; передавать LLM feedback, просить задеть пропущенные ветки. Переиспользовать валидные тесты на других вариантах, но хранить tracker отдельно для каждого. Вызов покрытия необязателен: при status=unavailable продолжать обычный поиск.

## Реализация
- Python: CPython sys.settrace + условные переходы байткода (jump/fallthrough, не всегда true/false).
- C++: GCC --coverage, gcov -b -j; компиляция один раз на пачку, отдельный отчёт на вход.
- Использует sandbox.run_script; код исполняется только внутри существующей изоляции. Никаких новых зависимостей на хосте. Не выполнять harness.py напрямую с недоверенным кодом.
- Отчёты приблизительные/недоверенные (входы одной пачки исполняются в общей изоляции): инструментирование меняет время, покрытие может отсутствовать после аварии, многопоточность и динамический код Python не покрываются полностью. TLE/WA/RE подтверждать обычной песочницей без инструментирования. Не тратить все 30 минут на покрытие: небольшие пачки и ограниченный общий дедлайн.

Идея: CoverUp (https://github.com/plasma-umass/coverup), GCC gcov (https://gcc.gnu.org/onlinedocs/gcc/Invoking-Gcov.html).

Локально проверены Python и парсер gcov; полный Docker-прогон требует установленного Docker и объединения с feature/sandbox. Без Docker тесты проверяют только доверенные примеры и формат отчёта.
