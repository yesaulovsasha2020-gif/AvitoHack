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

Используйте то же виртуальное окружение, что и агент:

```bash
python -m pip install -r requirements.txt
python -m retrieval.setup --precomputed --replace-existing
python -m retrieval.install_bundle --verify-only
```

Полный готовый комплект в retrieval/precomputed: расширенная SQLite-база,
вектора, ONNX-модель и токенизатор. Сжатые части проверяются по SHA256,
после распаковки проверяются база, соответствие ID/текста, матрица и
реальная ONNX-инференция. Не требуется пересчитывать вектора или заново
скачивать датасеты/модель. Pip устанавливает платформенные зависимости.
Без --replace-existing несовместимый кэш не перезаписывается; с флагом
старая папка сохраняется как резервная копия после проверки новой.
Остановите активные прогоны перед заменой; запускайте новый benchmark run.
Путь по умолчанию retrieval/.cache, либо AVITOHACK_RETRIEVAL_HOME.
Для независимой пересборки из источников используйте --build-from-source
с новым путём. Подробнее: [precomputed/README.md](precomputed/README.md).

На Mac Control подготовлен расширенный кэш из 22 000 задач (проверка ниже):

```bash
export AVITOHACK_RETRIEVAL_HOME=/Users/Shared/GPT-Projects/countertest_rag_22k
./run-night preflight
```

Текущий комплект содержит 22 000 задач и 321 500 связанных исторических/дополнительных входов; текст задач и векторы совпадают с manifest в retrieval/precomputed. 4 384 прежних вектора переиспользованы побитово. Query остаётся 192-токенным, как опубликованная матрица. Git pull доставляет сжатый комплект, но не распаковывает и не выбирает runtime-кэш. Изменение кэша требует нового каталога benchmark, прежний resume snapshot менять нельзя. На другом компьютере используйте --precomputed из инструкции выше; пересборка из расширенного архива нужна только для изменения набора.

## Интеграция

```python
from retrieval import search_examples

# problem = {"statement": "...", "code": "...", "language": "cpp"}
task_examples = search_examples(problem, max_result_chars=2500)
# Передать примеры в LLM как JSON; входы проверять текущим судьёй.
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

## Расширенный публичный архив (opt-in)

`retrieval.extra_sources` загружает ограниченные страницы публичных **train**
данных из [CodeContests](https://huggingface.co/datasets/deepmind/code_contests)
(CC-BY-4.0) и [HardTests Problems](https://huggingface.co/datasets/sigcp/hardtests_problems)
(MIT согласно карточке датасета). CodeContests: generated/public stdin;
HardTests Problems: только public stdin (это не его полный 379-ГБ набор тестов).
Новые входы **не являются подтверждёнными контртестами**. В существующей
схеме они имеют отдельные verdict-метки источника, отрицательные стабильные
ID и provenance; ожидаемые ответы, private_tests и код решений не импортируются.
Строки, отмеченные API как усечённые, не используются. Размер входа ограничен
256 KiB, выборка распределяется по длинам, максимум 64 входа из одной группы.

Данные и индексы остаются вне Git. Rows API не является pinned-revision
endpoint: проверяем наблюдаемый revision до и после скачивания, сохраняем
хеши страниц и нормализованного JSONL. Используйте опубликованные архивы,
соблюдайте условия их лицензий и правила соревнования.

Пример подготовки до соревнования (существующий base cache не меняется):

```bash
BASE="${AVITOHACK_RETRIEVAL_HOME:-$PWD/retrieval/.cache}"
ARCHIVES="$HOME/avitohack-rag-archives"
mkdir -p "$ARCHIVES"
python -m retrieval.extra_sources fetch codecontests --rows 40 \
  --out "$ARCHIVES/cc-0.jsonl"
python -m retrieval.extra_sources fetch hardtests --rows 200 \
  --out "$ARCHIVES/ht-0.jsonl"
python -m retrieval.extra_sources build --base "$BASE" \
  --out "$HOME/avitohack-rag-expanded" \
  --archive "$ARCHIVES/cc-0.jsonl" --archive "$ARCHIVES/ht-0.jsonl"
export AVITOHACK_RETRIEVAL_HOME="$HOME/avitohack-rag-expanded"
./run-night preflight
```

Для увеличения выборки загружайте следующие диапазоны через `--offset`,
например 40, 80, 120 для CodeContests и 200, 400 для HardTests. Передайте все
архивы новой команде build. При тайм-ауте не используйте файл .part: новый
запрос требует нового имени или явного удаления своего неполного файла.
Новые данные и вектора публикуются одним новым каталогом. Совпадающие
входы внутри задачи дедуплицируются; привязка CF по явному ID/URL.
Существующие вектора переиспользуются по ID с той же длиной токенизации,
недостающие строятся и сортируются в порядке SQLite. Если исходная база
не имеет полной совместимой векторной матрицы, можно явно выбрать
`--lexical-only`. Manifest расширения включён в snapshot для resume.
Используйте новый benchmark run, не меняйте RAG в середине существующего.

Исторический результат первой версии на Mac Control: 40 строк CodeContests (1994 входа)
и 200 строк HardTests (178 пригодных задач, 506 входов). Объединённая база
4384 задачи / 290743 входа, 4384 вектора при legacy max_length=192.
Это +207 задач и +2500 входов, а не +2500 доказанных WA.
Проверены реальная ONNX-выборка и возврат новой записи.
Каталог: `/Users/Shared/GPT-Projects/countertest_rag_expanded`;
исходный cache `countertest_rag` оставлен без изменений.

Дополнительные источники для дальнейшего расширения:
[TrickyBugs](https://zenodo.org/records/10252289) (324 задачи, архив 1.6 GB,
реальные выявляющие ошибки тесты; текущий доступ к Zenodo 403);
[CodeContests+](https://huggingface.co/datasets/HexQuant/Code-Contests-Plus)
(11690 задач, дополнительная проверенная генерация; не импортирован).
Полный [HardTests Tests](https://huggingface.co/datasets/sigcp/hardtests_tests)
не импортирован: очень большой, использует pickle-encoded test cases.
Не десериализуйте недоверенный pickle и не запускайте архивные программы
на хосте. TACO/другие датасеты требуют отдельного безопасного адаптера.

## Версия на 22 000 задач

Добавлены 17 616 задач и 30 757 публичных stdin из pinned HardTests train.
Дедупликация по canonical URL, ID и нормализованному тексту (не гарантирует
устранения всех смысловых дублей). Вектора float32, 384 измерения,
max_length=192. Старый cache не удалён. Дополнительные входы — кандидаты,
не подтверждённые контртесты. См. provenance в precomputed/assets/extra-sources.json.
Для самостоятельного расширения исходной версии на 4384 задачи доступен
retrieval.expand_public (pyarrow нужен только для импорта Parquet, не для
установки готового комплекта). Используйте отдельный cache и pinned train shards.
