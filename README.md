# AvitoHack

Берем первое место.

Агент для поиска контртестов к неправильным олимпиадным решениям.

**Пайплайн:** условие + код → embeddings-поиск в датасете → проверка известных тестов → LLM и инструменты → контртест.

| Файл | Кто отвечает |
|---|---|
| agent/ | 1 — LLM, промпты, tool calling |
| sandbox/ | 2 — изолированный запуск и проверка |
| tools/ | 3 — генераторы, перебор, стресс-тесты |
| retrieval/ | 4 — датасет, embeddings и поиск |
| main.py, benchmark.py | Общая интеграция и оценка |

Каждый участник работает в своей папке. В `__init__.py` сохраняем публичные функции, внутренние файлы добавляем по необходимости. Импорты из main.py не меняются.

## Интерфейсы

Обычный dict задачи: id, statement, code, language (cpp/python); опционально reference_code, reference_language, validator, checker, time_limit_s, memory_limit_mb.
Формат адаптируем под регламент организаторов.

- retrieval.find_tests(problem) → iterable[str] (stdin).
- agent.search(problem, try_test) → None; вызывает try_test(stdin).
- sandbox.run(code, language, stdin, ...) → dict с результатом исполнения.
- sandbox.check_test(problem, stdin) → dict с status: verified / candidate / passed / invalid / error; verdict при наличии WA/RE/TLE.
- main.solve(problem) → dict с итоговым статусом и контртестом, если найден.

verified — допустимый тест с доказанной ошибкой; candidate — пока не подтверждён.
Недоверенный код запускается только в песочнице, без сети и доступа к хосту/секретам.
Датасет должен быть разрешён регламентом, тесты похожих задач нужно перепроверять.

## Старт

    python -m unittest discover -s tests -v
    pip install -r requirements.txt
    cp .env.example .env
    python main.py problem.json
    python benchmark.py problems.jsonl

Сейчас работает каркас, общий цикл, стресс-инструмент и benchmark.
LLM, реальная песочница и embeddings — задачи участников; интеграционные тесты используют заглушки.
