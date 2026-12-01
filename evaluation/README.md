# Локальная оценка Night

Рабочая директория: `~/AvitoNight`, ветка `feature/night`.
Из корня проекта:

```bash
# Все пять решений задачи 2 на одном входе
printf '7\n7\n' | python3 -m evaluation check 2

# Отдельное решение, собственный файл входа
python3 -m evaluation check 3 --solution 3-1 --input /tmp/test.in

# Официальные примеры, все задачи или выбранные номера
python3 -m evaluation examples
python3 -m evaluation examples 3 7

# Сводка и ZIP (последняя команда повторно проверяет тесты)
python3 -m evaluation summary
python3 -m evaluation export
```

По умолчанию используются `results/night/checks.jsonl` и
`results/night/corpus/<problem_id>/<sha256>.in`. Каждый проверенный вход сохраняется
один раз, каждое решение имеет собственную запись с вердиктом, источником,
хешами, временем и сведениями о повторном запуске. Выводы в журнале обрезаны
до 1000 символов; точный stdin сохраняется полностью. Результаты не коммитятся.
Уже проверенный вход с той же версией кода и judge переиспользуется.
`--fresh` принудительно перепроверяет. Не запускать одновременно два писателя
в один каталог. Для независимого эксперимента используй `--run results/<name>`
перед подкомандой.

ZIP содержит только файлы `<номер задачи>-<номер решения>.in` в корне;
один заново подтверждённый WA/RE/TLE на решение. MLE/OLE хранятся, но в
локальный скоринг и ZIP пока не входят. Экспорт из другого каталога:
```bash
python3 -m evaluation --run results/smoke export --output results/smoke/submission.zip
```

Задачи 3 и 7: независимые семантические checkers, не сравнение текста с
эталоном. Остальные: эталон из датасета в Docker. Лимит задачи 3 — 0,5 с CPU,
остальных — 2 с CPU, 256 МиБ. Валидатор задачи 10 консервативен: большие
невыпуклые полигоны пока не сертифицируются. RE/TLE без эталона могут быть
подтверждены только при доверенной валидации входа и повторном запуске;
wall timeout без доказательства превышения CPU остаётся candidate.

## Independent fixture review

`evaluation.fixture_review` reviews explicitly supplied input/output fixtures
offline. It does not run programs, select targets, infer judging rules, generate
inputs, change benchmark scores, or export submissions.

- Supply an independently reviewed validator returning exactly True or False.
  Missing, failing, or non-boolean validators leave validity unknown.
- Select an explicit `ComparisonPolicy`: tokens for exact token sequences;
  numeric for all-numeric output with explicit absolute and/or relative
  tolerance; semantic for an independently reviewed checker; unknown when
  evidence is insufficient. Mixed numerical and structured answers need a
  semantic checker.
- Numeric tolerance uses exact decimal arithmetic. With both tolerances,
  the threshold is max(abs_tol, rel_tol * abs(expected)). Non-finite tokens
  are rejected; values beyond review resource limits stay unknown.
- `review_fixture` returns separate input validity, output correctness for
  each recorded execution, and agreement of correctness classifications.
  Correctness agreement is not a proof of independent execution.
- `review_cpu_times` requires at least two independently recorded CPU
  measurements. Mixed timing is not a stable timeout; missing CPU measurements
  must not be replaced with elapsed/wall time.
- The existing File Manager and Tournament semantic checkers now explicitly
  reject malformed input before evaluating an answer.

Run the independent regression suite:

```bash
PYTHONPATH=tests:. .venv/bin/python -m unittest test_fixture_review test_checkers test_validators -v
```

This module is intentionally not wired into the autonomous search controller.
No generated validator/checker is promoted to trusted evidence by this review.
Existing benchmark archives and scores are unchanged.
