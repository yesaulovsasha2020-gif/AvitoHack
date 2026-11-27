# AvitoHack

Берем первое место.

Автономный LLM-агент для поиска контртестов (WA, RE, TLE).

**Пайплайн:** условие + код → поиск известных тестов → LLM и генераторы → песочница → подтверждённый контртест.

| Компонент | Ветка | Назначение |
|---|---|---|
| agent/ | feature/agent | LLM, промпты, tool calling |
| sandbox/ | feature/sandbox | Изолированный запуск и проверка |
| tools/ | feature/tools | Генераторы, перебор, стресс |
| retrieval/ | feature/retrieval | Датасет и embeddings |
| main.py, benchmark.py | main | Интеграция и оценка |

## Запуск

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m unittest discover -s tests -v
```

Каркас: `python main.py problem.json`, `python benchmark.py problems.jsonl`.
Полный агент пока в разработке. Для песочницы в feature/sandbox нужен запущенный Docker; образ собирается автоматически при первом запуске:

```bash
python -m sandbox.demo
python -m unittest discover -s sandbox/tests -v
```

## Контракты

Задача: dict с id, statement, code, language (cpp/python); опционально reference_code, reference_language, validator, checker, time_limit_s, memory_limit_mb.
- retrieval.find_tests(problem) → iterable[str].
- agent.search(problem, try_test) → None; вызывает try_test(stdin).
- sandbox.run(code, language, stdin, ...) → dict с результатом исполнения.
- sandbox.check_test(problem, stdin) → dict: verified / candidate / passed / invalid / error.
- main.solve(problem) → dict с результатом поиска.

Дополнительные функции песочницы описаны в sandbox/README.md в feature/sandbox. Для verified нужны валидный вход и подтверждённая ошибка.

## Данные

`data/problems.zip` и `data/problems/` — 10 задач, по одному эталону и пять неправильных решений. Лимиты: 2 с CPU, 256 МиБ.
Агент анализирует отдельное решение; найденные тесты проверяем на остальных решениях той же задачи. Эталон на одном входе запускаем один раз при проверке группы.
Результаты — локально в `results/<run_id>/answers.jsonl` ([формат](results/README.md)); автоматическая запись полного запуска ещё не реализована.
Эталоны доступны для локальной оценки, но не гарантированы на финальном этапе. Не используй оценочный набор как внешнюю базу готовых ответов.
