# Agent

LLM-агент ищет допустимые контртесты к неправильным олимпиадным решениям.
Публичный контракт: `agent.search(problem, try_test)`.
Реализация LLM пока в разработке.

## Как работать с песочницей

Начни с [sandbox/playground.py](../sandbox/playground.py) и
[README песочницы](../sandbox/README.md).

```python
from sandbox import run_script, check_folder

r = run_script("print(1, 2, 1, 1, 1)")
if r["status"] == "OK":
    results = check_folder(
        "data/problems/1", r["stdout"],
        validator=trusted_validator, comparison="tokens"
    )
```

`trusted_validator` — заранее реализованная доверенная функция для данной
задачи, не код, полученный от LLM. Пример есть в playground.
В общем цикле agent.search предпочтительно передавать сгенерированный stdin
в try_test(stdin), чтобы соблюдать общий бюджет, дедупликацию и проверку.

- run(code, language, stdin, ...): выполнение без проверки ответа.
- run_script(code, ...): генерация входа в изоляции.
- check_test(problem, stdin): сравнение с эталоном; check_all — группа решений.
- check_folder(folder, stdin, solution=None, ...): локальный конкурсный набор.
- stress_test(problem, generators, ...): перебор доверенных генераторов.
- Workspace(): опциональные временные файлы между вызовами, отдельный контейнер.

Статусы проверки: verified — подтверждённая ошибка; candidate — не доказана;
passed — конкретный тест пройден; invalid — вход отклонён; error — сбой проверки.
verdict — тип ошибки (WA/RE/TLE/MLE/OLE), None не означает автоматически успех.
Не выставляй input_valid=True без проверки входа. comparison="tokens" допустим
только при однозначном ответе с токеновым сравнением.
Автоматических валидаторов всех задач нет. Сгенерированный LLM валидатор
нельзя импортировать или исполнять на хосте: его нужно запускать через run_script
и отдельно проверять его логику. Автоматическая интеграция таких валидаторов
в checker пока не реализована.
