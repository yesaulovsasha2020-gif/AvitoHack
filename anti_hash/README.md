# Anti-hash — математические контртесты

Модуль помогает находить ошибки в олимпиадных решениях, которые сравнивают хеши вместо самих строк или множеств. Работает локально, без Docker, API, сети и дополнительных библиотек. Не выполняет код участника.

## Что добавлено

| Инструмент | Что делает |
|---|---|
| `detect(code, statement)` | По ключевым словам выбирает подходящие подсказки из `strategies.json` (6 стратегий). Это эвристика, не доказательство ошибки. |
| `find_hash_collision` | Ищет две разные строки одинаковой длины с одним хешем: перебор/парадокс дней рождения, для переполнения — Туэ — Морс. |
| `find_double_hash_collision` | Ищет строки, у которых совпадают **оба** полиномиальных хеша: прямой поиск или композиция блоков. |
| `aggregate_examples` | Строит разные мультимножества с одинаковой суммой или XOR. |
| `TOOLS / tool_call(name, args)` | JSON-контракт для подключения к LLM-агенту. |

## Быстрая проверка

Из корня проекта:

```bash
python -m unittest discover -s anti_hash -v
python -m anti_hash inspect data/problems/3/3-4.cpp
echo '{"base":31,"mod":101,"length":8}' | python -m anti_hash collision
echo '{"base1":31,"mod1":1000000007,"base2":37,"mod2":1000000009,"length":192,"seed":7}' | python -m anti_hash double
echo '{"low":1,"high":100}' | python -m anti_hash aggregates
```

## Как устроен двойной поиск

Сначала находятся два одинаковых по длине блока A и B с одинаковым первым хешем. Любые строки из одинакового числа таких блоков имеют один первый хеш. По второму хешу ищутся две разные комбинации блоков с совпадающим значением. Оба хеша готовой пары пересчитываются перед возвратом. Для коротких строк и маленьких модулей используется прямой поиск пары хешей.

Композиции нужна достаточная длина: для модулей порядка 10^9 разумно начать с 192–256 символов, только если условие это допускает. Для очень коротких строк или двух больших 64-битных модулей поиск может ничего не найти. LLL и сторонний Rust-генератор не подключены.

## Контракт для агента

```python
from anti_hash import TOOLS, detect, tool_call

hints = detect(problem["code"], problem.get("statement", ""))
result = tool_call("find_double_hash_collision", {
    "base1": 31, "mod1": 1000000007,
    "base2": 37, "mod2": 1000000009,
    "alphabet": "abcdefghijklmnopqrstuvwxyz",
    "length": 192, "budget": 200000, "seed": 7,
    "different_first": True, "suffix": "abc"
})
```

- Формула каждого хеша: h = (base*h + ord(c)) % mod, начальное h=0. Постоянное смещение кодировки символов не меняет равенство хешей строк равной длины при той же арифметике. Для иной формулы нужен отдельный пересчёт.
- Параметры: base 0..2^64-1, mod 2..2^64, alphabet 2..95 различных печатных ASCII-символов, length 1..4096 (включает suffix), budget 1..200000 попыток, seed 0..2^64-1. Для unsigned 64-bit overflow mod=18446744073709551616.
- `different_first` требует разных первых символов; `suffix` фиксирует общий суффикс. Один хеш: method auto/birthday/thue_morse. Два: auto/direct/compose. Поиск ограничен также рабочим бюджетом (8 млн символов/блоковых шагов) и мягким дедлайном (4 с на одиночный цикл; 8 с на двойной поиск). Это не жёсткий лимит ОС.
- Ответы: `found` содержит strings, hashes, attempts, method, verified_collision; `not_found` означает только исчерпание выбранного поиска; `invalid` — ошибка параметров. У двойного поиска hashes = [[h1(A),h2(A)],[h1(B),h2(B)]].
- `aggregate_examples` может возвращать повторяющиеся элементы; проверяй допустимость и семантику задачи.

Интеграция: добавить TOOLS в реестр Session, диспетчеризировать соответствующие имена в tool_call и передать модели релевантные detect-подсказки. Учитывать call budget, не списывать judge-тест до фактической проверки. LLM извлекает параметры из исходника, выбирает допустимую длину и форматирует полный stdin. Для prefix hash совпадение должно быть на реально сравниваемой длине префикса. Затем существующий judge проверяет валидность и воспроизводимый WA/RE/CPU TLE. **Коллизия хешей сама по себе не является verified контртестом.** В codex/integrated-agent Session/loop уже подключены: релевантные инструменты предлагаются по detect, компактные math_hints передаются модели, call/time budget учитывается. Математический поиск не создаёт judge-записей и не расходует test budget.

## Источники и ограничения

- https://codeforces.com/blog/entry/60442 — полиномиальные хеши, Туэ — Морс.
- https://cp-algorithms.com/string/string-hashing.html — свойства строковых хешей.
- https://codeforces.com/blog/entry/129538 и https://github.com/Heltion/anti-hash — дополнительные подходы, код не заимствован.
- https://codeforces.com/blog/entry/62393 — производительность хеш-таблиц; пока только подсказка, без отдельного генератора.

Не реализовано: точное извлечение параметров из любого кода, LLL, генератор коллизий unordered_map, универсальный анализ фактической арифметики исходника. Автотесты проверяют пары независимым пересчётом, а не прогоном Qwen.

## Redundant double hashes

Auto mode detects when one hash implies the other (modulus divisibility and congruent bases). It searches one sufficiently long prefix and appends the common tail, then independently recomputes both original hashes. Overflow hashes retain the full available length for Thue–Morse. Explicit direct/compose modes are unchanged. This optimization does not imply a judge failure and does not improve independent hash pairs by itself.

## Number theory, fixed bucket model and preimage tools

`math_operation`, `hashmap_attack` and `hash_preimage` are additional
deterministic, bounded, advisory tools. Existing single/double collision
search, suffix support and aggregate examples are unchanged.

- `math_operation`: gcd, lcm, extended_gcd, powmod, inverse,
  solve_congruence (ax=b mod m), diophantine (ax+by=c), generalized crt,
  is_prime (deterministic unsigned 64-bit Miller–Rabin), factorize
  (signed integers of magnitude up to 10^12, zero rejected). Integer input
  magnitude at most 4096 bits; combined CRT modulus at most 4096 bits;
  exponent at most 10^12. No inverse/no solution are explicit statuses.
  Congruence families use first, step, count and a bounded preview.
- `hashmap_attack`: fixed identity-hash model, modulo or power-of-two mask.
  Returns first_key, step, count, last_key and at most 32 preview keys.
  Optional max_key enforces a legal nonnegative signed-64-bit upper bound.
  At most 100000 synthetic keys; no full list is allocated. Does not
  determine actual library bucket counts, resizing, custom hash functions
  or CPU TLE; only construct local contest input fragments.
- `hash_preimage`: exact polynomial hash (base*h+ord(c)) modulo modulus;
  searches printable ASCII alphabet, lengths 1..12 (optional min_length),
  at most 100000 candidates, 1000000 character steps and a 2-second soft
  deadline. Up to 32 whole matches; searched, total_candidates, truncated,
  match_count and matches_truncated distinguish incomplete search from
  exhaustion. Not finding a match in a truncated search proves nothing.

Examples via `anti_hash.tool_call(name,args)`:

```json
{"op":"solve_congruence","a":6,"b":8,"modulus":14}
{"bucket_count":17,"count":10,"max_key":200}
{"base":31,"modulus":101,"alphabet":"ab","target":97,"max_length":1}
```

Source hints determine availability (including number-theory keywords,
unordered containers and polynomial hashes). These are not universal
parsers. Relevant new tools remain available even when four older hints
fill the displayed hint list. Results and whole parameter groups survive
compact feedback or are available via paged get_artifact; successful
preparations enter pending_evidence, not a judge verdict. Calls use the
existing call/time budget, but no judge-test budget or provider requests.
All generated stdin must still pass the ordinary validator and judge.
