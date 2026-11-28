# Codex · eligibility предварительного кандидата

На AvitoHack 1256fb0 `agent.external.candidate_rows` выбирает исторический candidate даже после более позднего passed с тем же fingerprint, stdin и judge_revision. Это видно в `audit-experiments/probes.py::provisional_cache`. При stop_on_candidate такой результат влияет на выбор целей и экспорт.

Прочитай `agent/external.py::candidate_rows/ExternalSession._check/has_candidate`, `agent/bench.py::eligible_candidates/remaining`, `agent/contest.py::summarize/export`, `evaluation/storage.py`. Разведи append-only историю, latest authoritative state и search-eligibility. Ключ — solution + fingerprint + input hash + judge_revision. Replay информативный только при соответствующей ревизии. Новая доверенная/доказательная запись, опровергающая candidate, гасит право остановки и активный export. Infra error получает отдельное retryable состояние, не превращается в passed и не переопределяет доверие. После смены ревизии сохраняй историю; для прежнего кандидата явно обозначь старую ревизию и требования к recheck. Сделай быстрый индекс, если существующий cache недостаточен, сохрани эквивалентность при load.

Проверь mock последовательности candidate→passed, candidate→invalid, candidate→error, revA→revB, fingerprint mismatch, restart, stop_on_candidate и strict-only. Независимым Docker fixture проверь уникальный vs семантический ответ, воспроизводимость и отсутствие ложного verified у generated validator/checker. Можно показывать candidate отдельно; не добавляй его в submission.zip.

Работай в отдельной ветке, не меняй эталон, trust, лимиты или API. Готовность: прежний журнал читается, позднее опровержение возвращает цель в работу, историю можно объяснить.
