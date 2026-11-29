# Sandbox

## Обычный запуск: параметры организаторов

- C++: g++ -std=c++17 -O2 -pipe -fmax-errors=3 solution.cpp -o program;
  бинарник без аргументов.
- Python: CPython 3.12.3 (зафиксированный multi-arch Docker image),
  /usr/bin/python3 -B solution.py, LANG=C.UTF-8, PYTHONINTMAXSTRDIGITS=0.
  В обычном режиме нет -I, иначе Python игнорировал бы PYTHON*.
- Supervisor остаётся в изолированном режиме; UID/GID, сеть, filesystem,
  лимиты и очистка дочерних процессов не изменены. Диагностические режимы
  advisory; Python dev использует -I и явный -X int_max_str_digits=0.

Версия g++ и архитектура CPU жюри не опубликованы: время/память и особенности
ABI могут отличаться. После обновления runtime нужен новый benchmark; старые
fingerprint не совместимы. См. [README_MAC.md](../README_MAC.md).

## Диагностический режим

`from sandbox.diagnostics import diagnose, inspect_python` предоставляет отдельные
advisory проверки: `diagnose(code, "cpp", stdin, "ubsan")`, профиль `asan`
(ASan+UBSan), `diagnose(code, "python", stdin)` с dev-mode/faulthandler,
`inspect_python(code)` с изолированным AST-анализом без исполнения исходника.
Диагностика не меняет публичный контракт run/check_test/check_all и не возвращает
официальный verdict. Компиляционный кэш разделён по профилю.

ASan работает с отдельным режимом виртуальной памяти; Docker по-прежнему
ограничивает физическую память/CPU/число процессов и отключает сеть. Обычный judge
сохраняет прежние лимиты. Подробности: [agent/DIAGNOSTICS.md](../agent/DIAGNOSTICS.md).

Docker должен быть установлен и доступен пользователю. Ручная сборка не нужна:
образ создаётся при первом запуске и обновляется при изменении Dockerfile/worker.py
(хеш содержимого в теге). Новый процесс Python подхватывает новый образ.

    python -m sandbox.demo
    python -m unittest discover -s sandbox/tests -v

## Быстрый старт для команды

Открой `sandbox/playground.py` в PyCharm и нажми Run (или
`python -m sandbox.playground` из корня проекта). Внизу файла можно оставить
только интересующий пример. Нужен работающий Docker, образ собирается сам.

```python
from sandbox import check_folder, run_solution

test = "1 2 1 1 1\\n"
print(run_solution("data/problems/1", 1, test))
results = check_folder("data/problems/1", test,
                       input_valid=True, comparison="tokens")
for name, r in results.items():
    print(name, r["status"], r.get("verdict"))
```

Для одного решения укажи solution=1 в check_folder. В примерах:
задача 1 — WA у решения 1; задача 2 на двух числах 10^9 — RE у 1 и TLE у 5.
Валидатор задачи 1 в playground демонстрирует отклонение недопустимого входа.
Он не подключается автоматически; передай validator=validator_1.

| status | Значение |
|---|---|
| verified | Допустимый вход, ошибка подтверждена повторным запуском |
| candidate | Возможная ошибка или результат без достаточной проверки |
| passed | Конкретный тест пройден |
| invalid | Валидатор отклонил вход, код не запущен |
| error | Сбой эталона, компиляции или исполнителя |

`verdict` содержит тип ошибки (WA, RE, TLE, MLE, OLE) либо отсутствует/None.
У run/run_solution/run_script свой status исполнения: OK не доказывает правильность ответа.
Автоматических валидаторов всех 10 задач пока нет.

## API

- run(code, language, stdin="", timeout_s=1, memory_mb=256): C++17 (-O2) или Python.
  Постоянный worker, кэш до 32 бинарников (64 МиБ кодированных данных) на worker.
  Сборка C++ не входит в TL. compile_cache_hit показывает повторное использование.
- run_script(code, stdin="", timeout_s=10, memory_mb=256): Python-генератор без сохранения файлов.
- check_test(problem, stdin): сравнение с эталоном и повтор ошибки.
- check_all(problem, stdin, solutions, workers=1): один запуск эталона на вход; параллельная проверка по желанию.
- stress_test(problem, generators, workers=1, max_tests=10000, max_time_s=60, ...):
  несколько доверенных итераторов/фабрик(seed), дедупликация, лимит поиска.
  Параллельный режим завершает текущую группу тестов; общий бюджет мягкий.
- Sandbox(workers=1): контекстный менеджер для пула; run, run_script, run_many(jobs).
  Контейнеры создаются лениво только при одновременных запросах и удаляются при close.
- Workspace(): отдельная опциональная сессия для файлов генератора.

```python
from sandbox import Workspace

with Workspace() as ws:
    ws.run_script("open('data.txt', 'w').write('42')")
    result = ws.run_script("print(open('data.txt').read())")
```

Workspace хранит только данные внутри отдельного контейнера (tmpfs 128 МиБ на весь
контейнер), без доступа к файлам хоста. Обычные run/run_script не сохраняют файлы.
После close или потери worker файлы исчезают. Для проверки решений используй
обычный run, а не Workspace. Передавай данные через stdin/stdout.

## Проверка

Для verified нужен доверенный validator(input) или input_valid=True для конкретного
проверенного входа. Для однозначного ответа установи comparison="tokens";
иначе нужен доверенный checker(input, expected, actual). Не исполняй callbacks LLM
на хосте. Без валидации/эталона ошибка остаётся candidate.
Набор задач: 2 с CPU, 256 МиБ; передавай time_limit_s и memory_limit_mb.
При workers > 1 callbacks должны быть потокобезопасны.

## Ограничения

Контейнер без сети и host mounts; root readonly, дочерний код не root,
лимиты CPU, AS, PIDs, вывода, wall watchdog, очистка всех дочерних процессов
и временной директории. Docker не является hardened VM для враждебного multi-tenant кода.
Cgroup memory ceiling 2112 МиБ на worker (для поддержки разных ML и компиляции);
ML и CPU отдельно ограничиваются на процесс, не на всё дерево.
Пиковый RSS и OOM измеряются приближённо; отказ выделения памяти может быть RE.
Wall guard не считается доказанным CPU TLE. Кэш действует до остановки worker.
Образ не пересобирается на каждый тест; при сбое worker обычный пул создаёт новый
на следующий запрос. Workspace не восстанавливается после сбоя.

## Замер на домашнем ПК (2026-11-28)

20 коротких запусков на язык после прогрева; медиана полного вызова run(),
без первой сборки образа и компиляции C++:

| Язык | Новый контейнер на запуск | Постоянный worker |
|---|---:|---:|
| C++ | 346.07 мс | 7.44 мс |
| Python | 366.57 мс | 17.90 мс |

Это измерение накладных расходов на коротких программах, не ускорение
самого алгоритма. Для повторного замера: python -m sandbox.bench.

## Ручная проверка реальной задачи

```bash
python -m sandbox.manual data/problems/1 -i "1 2 1 1 1" --valid --tokens
python -m sandbox.manual data/problems/1 1 -i "1 2 1 1 1" --valid --tokens
python -m sandbox.manual data/problems/1 1 -i "1 2 1 1 1" --raw
python -m sandbox.manual data/problems/1 correct -i "1 2 1 1 1"
python -m sandbox.manual data/problems/2 --file test.txt --valid --tokens
```

Без -i/-f читает stdin. --json показывает полный результат.
--valid означает ручную проверку допустимости входа, --tokens подтверждает
однозначный ответ с токеновым сравнением. Без этих флагов WA не подтверждается.
Входы и семантика ответов произвольных задач автоматически не валидируются.
По умолчанию 2 с CPU, 256 МиБ; --time, --memory меняют лимиты.

Из Python: `from sandbox import check_folder, run_solution`.
`check_folder(folder, test_input, solution=None, input_valid=True, comparison="tokens")`
проверяет все или одно решение, `run_solution(folder, solution, test_input)`
только запускает выбранный код. Для произвольного формата можно передать
доверенные validator/checker.
