# Запуск Night

На домашнем ПК: `cd ~/AvitoNight`. Ветка `feature/night`.
Ни одна команда, кроме `run`, не обращается к Qwen.

## Полный независимый benchmark

```bash
./run-night preflight
./run-night plan --run results/full-qwen
./run-night run --run results/full-qwen --wall-seconds 1800 --export
```

Команда run запускает все 50 решений из локального датасета, но останавливается
при достижении лимитов, HTTP 429/API error или конца заданного времени.
Не смешивает ручные результаты с автономным экспериментом. Это не гарантия
50/50: модель в пилоте показала существенно меньший скоринг, чем ручной поиск.

Повтор той же команды продолжает существующую сессию. Можно менять
`--wall-seconds` и `--output-budget`, но не список целей, экспериментальные
флаги, лимиты раундов/тестов или датасет. Для нового эксперимента — новый
каталог. Лимит output-budget **суммарный** для всех запусков Night, максимум
200000, включая предыдущие пилоты и резервы неопределённых запросов.
Локальный журнал не знает расход других участников команды. При HTTP 429
не повторять запросы немедленно; проверить доступную квоту и время этапа.
Wall-seconds — мягкий предел (уже запущенный sandbox tool может завершиться позже).

```bash
./run-night status --run results/full-qwen
./run-night export --run results/full-qwen
```

`results/full-qwen/progress.json` обновляется после каждого решения; во время
работы его можно читать напрямую. `plan.json` хранит настройки и отпечаток
датасета. Журнал и сессии обновляются по ходу вызовов. Экспорт повторно
проверяет каждый выбранный контртест и пишет `submission.zip` и
`submission.report.json`. ZIP содержит только плоские файлы вида 4-1.in.

Для части задач укажи их номера или ID решений после параметров запуска,
например:

```bash
./run-night run --run results/selected --max-rounds 6 --wall-seconds 900 4 7-5
```

## Новый набор задач

Конвертер поддерживает текущий формат каталогов:
```
problems/
  1/statement.md
  1/1-1.py
  1/1-2.cpp
  1/task.json   # необязательно
  2/statement.md
  ...
```

Файлы *-correct.* намеренно не импортируются. Для каждой задачи task.json
может задавать time_limit_s, memory_limit_mb, comparison и samples. Лимиты
из явно распознанного заголовка условия используются вместо defaults.
Сверь подготовленный manifest с реальными условиями этапа: новый формат
организатора ещё не предоставлен. comparison по умолчанию unknown, чтобы
не принять неверное текстовое сравнение для конструктивной задачи.

```bash
./run-night prepare /absolute/path/problems results/final-manifest.json --default-time 2 --default-memory 256
./run-night plan --run results/final --manifest results/final-manifest.json
./run-night run --run results/final --manifest results/final-manifest.json --wall-seconds 1800 --export
./run-night export --run results/final --manifest results/final-manifest.json --include-candidates
```

Последняя команда формирует **отдельный** candidates.zip с доказуемо
воспроизводимыми, но не полностью подтверждёнными кандидатами; JSON-отчёт
содержит уровень доказательств. Обычный submission.zip включает только
verified. Сгенерированный LLM judge не считается доверенным автоматически.
Не отправлять кандидатный архив без проверки отчёта.

## Окружение

run-night использует AVITOHACK_PYTHON, если задан, затем рабочий локальный
venv, существующий venv проекта на домашнем ПК или python3. Для чистой
установки: python3 -m venv .venv; .venv/bin/pip install -r requirements.txt.
RAG SQLite уже построен на домашнем ПК; если нужно восстановить:
.venv/bin/python -m retrieval.setup --lexical-only --skip-codeflaws.
Полноценные embedding и Codeflaws необязательны и пока не готовы.

Проверка API-ключа в preflight локальная: не выводит ключ и не проверяет
активность этапа. Содержимое ключа не коммитится. Все результаты, кэш и
виртуальные окружения остаются вне Git.

## Поиск до обращения к модели (опционально)

```bash
./run-night run --run results/full-qwen-boot --bootstrap-tests 24 --wall-seconds 1800 --export
```

Сначала автоматически строятся до 24 новых валидных входов на задачу
из публичных примеров. Используются универсальные числовые и структурные
изменения: изменение размера списков, сохранение сумм, перестановки,
изменение строк. Проверяются только несломанные решения. Состояние
bootstrap.json сохраняется после каждого входа; при возобновлении
используй тот же флаг. Модель не вызывается для уже сломанных решений.
Этот режим требует локального доверенного judge, совместной проверки
решений и отдельного run-dir; внешние manifest пока не поддерживаются.

Офлайн-сравнение с нуля (без Qwen):
```bash
python3 -m agent.offline --run results/mutation-numeric --method numeric --limit 24
python3 -m agent.offline --run results/mutation-mixed --method mixed --limit 24
```

На локальном наборе: numeric 15/50 за 757 проверок, mixed 19/50 за
832 проверки. Одинаковый предел 24 предложения на задачу, фактическое
число проверок разное. Это не оценка на скрытых задачах и не результат Qwen.
