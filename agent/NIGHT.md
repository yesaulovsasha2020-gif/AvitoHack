# Night Agent

Один registry для ручной имитации и Qwen. Запуск из ~/AvitoNight.
Используй python3 либо готовый SDK из ~/Development/AvitoHack/.venv/bin/python.

```bash
# Ручной режим, никаких запросов к API:
python3 -m agent.night context 4-1
python3 -m agent.night call 4-1 try_test --json '{"stdin":"2 1\n1 1\n1 9\n"}'
python3 -m agent.night call 4-1 generate_and_test --json '{"code":"import json; print(json.dumps([\"2 1\\n1 1\\n1 9\\n\"]))"}'
python3 -m agent.night call 4-1 history --json '{}'

# Сводка и архив ручного эксперимента:
python3 -m evaluation --run results/manual summary
python3 -m evaluation --run results/manual export --output results/manual/submission.zip

# Токены (без API):
python3 -m agent.night quota

# Выборочный РЕАЛЬНЫЙ Qwen-прогон, расходует квоту:
~/Development/AvitoHack/.venv/bin/python -m agent.night --run results/qwen-pilot qwen 4-1 7-5 --max-rounds 5 --max-tokens 800 --output-budget 30000

# Полный прогон, запускает пользователь при необходимости:
~/Development/AvitoHack/.venv/bin/python -m agent.night --run results/qwen-full qwen --all --max-rounds 10 --output-budget 200000
python3 -m evaluation --run results/qwen-full export --output results/qwen-full/submission.zip
```

Qwen получает условие, исходник одного решения, бюджет и короткий feedback.
Не получает эталон. JSON-протокол вместо зависимости от native tool calling.
Генератор печатает JSON-массив строк stdin (до 64), выполняется в Docker.
Тесты сохраняются сразу, можно передавать input_id вместо больших строк.
По умолчанию тест проверяется на всех пяти решениях задачи.
`--no-share` отключает это для независимого эксперимента.
`--no-rag` / `--no-coverage` отключают соответствующие инструменты Qwen.
Разные конфигурации — разные --run. CLI возобновляет состояние, не сбрасывая
бюджеты. Сессии и trace находятся в results/<run>/sessions/.

Квота общая для Night CLI на компьютере, не сбрасывается между run-dir:
~/.local/state/avitohack/night-quota.json. Суммарный потолок 200k выходных
токенов, max_tokens ограничивается до каждого запроса, фактический usage
заменяет резерв. Неизвестный usage учитывается консервативно. Часовая входная
квота проверяется с запасом; расходы остальных участников не видны.
При quota_exceeded или api_error прогон останавливается, повторный запуск
не сбрасывает историю. Не запускай agent.model/playground для расходных
запросов в обход этого учёта. Ключ не хранится в проекте.

Ограничения: текущий Night CLI рассчитан на локальный номерной датасет с
доверенными validators/oracle. Generic API для неизвестных задач — следующий
этап. RAG при отсутствии индекса отдаёт unavailable; Coverage только подсказка.
Реальный Qwen API через этот цикл пока не проверен.
