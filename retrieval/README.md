# Retrieval (RAG)

Новые векторные индексы используют до 512 токенов вместо 192 и сохраняют версию
эмбеддингов/длину токенизации в NPZ. Старые индексы читаются совместимо: их запросы
тоже остаются 192-токенными до явной перестройки. Чтобы включить 512 токенов в
существующем кэше: `python -m retrieval.rag embed --rebuild`. Не смешивайте старые
passage-векторы с новой токенизацией query. Результат поиска показывает
embedding_max_tokens. Прирост качества от 512 токенов требует отдельного измерения.

Ищет исторические контртесты и похожие ошибки, чтобы LLM не начинала поиск с нуля.
- **Codehacks:** 4 177 задач в индексе, 288 243 связанных исторических контртеста. Поиск по условию: multilingual-E5-small (384-мерные эмбеддинги), ключевые слова и теги.
- SQLite + NumPy; локальный поиск без запросов к LLM API.

## Установка (из корня репозитория)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r retrieval/requirements.txt
python -m retrieval.setup
```

Setup скачивает обе базы и модель (~440 МБ), проверяет контрольные суммы и строит индексы. Сделать до начала задачи. Кэш игнорируется Git; повторный запуск использует готовые файлы. На Mac с уже подготовленной базой:
```bash
export AVITOHACK_RETRIEVAL_HOME=/Users/Shared/GPT-Projects/countertest_rag
```

## Интеграция

```python
from retrieval import search_examples, search_context

# problem = {"statement": "...", "code": "...", "language": "cpp"}
task_examples = search_examples(problem, max_result_chars=2500)  # один раз на задачу
context = search_context(problem, task_examples=task_examples,
                         hypothesis="", max_result_chars=5000)  # на каждый исходник
# Передать context в LLM как JSON: task_examples и bug_examples.
```



## Проверка

```bash
python -m unittest discover -s retrieval -p 'test_*.py' -v
python -m retrieval.demo
python -m retrieval.rag search --file data/problems/4/statement.md
```


## Lightweight setup (tested on Python 3.14)

If the pinned ONNX/tokenizer packages cannot be installed, use the core
requirements (numpy + openai) and build the real SQLite index without vectors:

```bash
python -m pip install -r requirements.txt
python -m retrieval.setup --lexical-only
```

Search automatically uses lexical ranking plus bilingual algorithm hints when
the embedding files/dependencies are absent. Results identify their
search_mode. The actual Codehacks archive is checksum-verified; the local
database contains 4,177 matched problems and 288,243 matched countertests.
Historical tests are suggestions only, never verified inputs for a new task.
