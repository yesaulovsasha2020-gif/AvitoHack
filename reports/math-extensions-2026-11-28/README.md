# Additional mathematical tools — verification

## Интеграция с параллельным поиском

Ветка math-extensions `18b3d7d` объединена с main `4fd5c92`, содержащим параллельный Qwen/CPU-поиск. Предыдущие удаления Code Mode/Codeflaws и обновления RAG сохранены; папки и основные точки входа не перемещались. Все три инструмента (`math_operation`, `hashmap_attack`, `hash_preimage`) доступны только по релевантности и остаются advisory.

При интеграции исправлено скрытие новых инструментов режимом `--compact-tools`: его фильтр теперь использует общий набор MATH. Добавлена проверка всех трёх инструментов в основном и quick-контексте, с compact-tools и без него. Она проверяет сохранение pending_evidence и отсутствие judge-записей после вычислений; затем контртест проходит обычный судья. Результаты арифметики и коллизий сами не повышаются до verified.

| Проверка объединённой версии | Результат |
|---|---|
| Основной набор, включая реальные Docker-проверки и mock API | 211 тестов: 210 passed, 1 skip |
| Sandbox | 18/18 |
| Coverage | 6 passed, 1 skip |
| Retrieval | 10/10 |
| Anti-hash, включая новые property tests | 28/28 |
| Fingerprints | Все 50 прежние |
| Повторная проверка прежнего корпуса | 39 пар solution/input подтверждены, ZIP на 36 решений |

Логи и метаданные: [integration-validation](integration-validation/). Пропуски относятся к отсутствию OpenAI SDK и host GNU gcov. Полный Docker-набор выполнен в доступном окружении; ограничение первоначальной проверки ветки ниже здесь устранено.

Реальный API не вызывался, токенов потрачено 0; действующая quota не менялась. Нового автономного benchmark/A/B не было. Перепроверка 36 подтверждает совместимость прежних находок, а не увеличение score. Исторический отчёт исходной ветки сохранён ниже.

## Первоначальная проверка отдельной ветки

Baseline: c178fea (origin/main at branch creation). No API calls; no quota
changes; no target dataset, validator, sandbox or fingerprint changes.
New tools: math_operation, hashmap_attack, hash_preimage. Existing
anti_hash tools retained. Added 11 pure math/property tests and 4
Session/mock-model regression tests.

| Suite | Baseline | New branch |
|---|---|---|
| core tests | 190: 145 pass, 33 fail, 3 error, 9 skip | 194: 149 pass, 33 fail, 3 error, 9 skip |
| sandbox | 18: 15 fail, 3 error | same |
| coverage (sandbox opt-in) | 7: 4 pass, 2 fail, 1 skip | same |
| retrieval | 10 pass | 10 pass |
| anti_hash | 17 pass | 28 pass |

Failure/error test identities identical in every suite. Docker daemon
unavailable on Mac Control (missing socket); full actual sandbox
integration is not verified here. All 15 new tests pass, including
exhaustive small signed arithmetic, generalized CRT, factors, 64-bit
primality, fixed-bucket arithmetic, bounded preimage status, availability,
next mock API request and exact artifact recovery after resume.
Mock model responses do not establish improved real-Qwen performance.

Local raw logs: math-extension-audit.5q0djo (not committed). No
live benchmark or score increase claimed.
