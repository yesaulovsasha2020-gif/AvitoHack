# Agent

LLM-агент ищет допустимые контртесты к неправильным олимпиадным решениям.
Публичный контракт: `agent.search(problem, try_test)`.
Реализация LLM пока в разработке.

## Подключение Qwen

Открой [agent/playground.py](playground.py) в PyCharm и нажми Run или
запусти `python -m agent.playground`. В файле три примера: обычный запрос,
история сообщений с usage и streaming. По умолчанию выполняется только
третий пример (streaming, до 128 токенов); остальные включаются вручную.

Endpoint: `https://hack-contest.hse-hack-club.ru/v1/chat/completions`.
Модель: `Qwen/Qwen3-Coder-Next`.

Установи зависимости: `python -m pip install -r requirements.txt`.
Положи ключ команды (одна строка, без кавычек) в
`~/.config/avitohack/team_api_key` с правами 600 или установи переменную
окружения `TEAM_API_KEY` (имеет приоритет). Не храни ключ в Git или
синхронизируемом каталоге. Проектный .env автоматически не загружается.

Проверка соединения: `python -m agent.model` — один реальный запрос,
max_tokens=32. Запускать только во время активного этапа. Запрос расходует квоту;
SDK не повторяет запросы автоматически. Импорт модуля запросов не делает.

```python
from agent.model import ask, chat

print(ask("Ответь OK", max_tokens=32))

# Для tool calling и учёта usage используй полный ответ:
r = chat([{"role": "user", "content": "Найди контртест"}], max_tokens=2048)
print(r.choices[0].message.content)
print(r.usage)
```

`chat(..., stream=True)` возвращает поток SDK; tools и tool_choice можно
передать через именованные параметры. Поддержка конкретных tools зависит
от конкурсного API и ещё не проверена. search(problem, try_test) остаётся
задачей разработчика агента: подключение модели не реализует цикл поиска.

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

## Night: runnable agents

- Local numbered dataset: `python3 -m agent.night --help`.
- Unknown tasks without references: [Contest runner](CONTEST.md).
