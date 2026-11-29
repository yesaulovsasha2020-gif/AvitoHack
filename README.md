# AvitoHack

Агент для локальной проверки олимпиадных решений на предоставленных организаторами задачах. Python, Qwen3-Coder-Next и изолированная Docker-песочница.

**macOS (Apple Silicon / Intel):** [полная установка и запуск с нуля](README_MAC.md).

## 1. Установка (Ubuntu/Debian)

```bash
sudo apt update
sudo apt install -y git python3 python3-venv docker.io
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"
```

Перезайдите в систему, чтобы применить группу Docker. Членство в ней даёт повышенные права; используйте выделенную машину для проверки.

```bash
git clone --branch main https://github.com/yesaulovsasha2020-gif/AvitoHack.git
cd AvitoHack
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m retrieval.setup --precomputed
python -m retrieval.install_bundle --verify-only
docker info
```

RAG-индекс и модель эмбеддингов уже включены в репозиторий. Пересчитывать их не нужно.

## 2. Запуск

В том же терминале введите выданный организаторами API-ключ (ввод скрыт):

```bash
read -rsp 'TEAM_API_KEY: ' TEAM_API_KEY; echo
export TEAM_API_KEY
```

Распакуйте предоставленный набор задач в отдельную папку. Справка по существующему интерфейсу:

```bash
./run-night contest --help
```

Пример запуска: 500 000 входных токенов, 500 000 выходных токенов, 40 минут, папка задач `~/Downloads/contest-problems`.

```bash
./run-night contest 500000 500000 40 "$HOME/Downloads/contest-problems"
```

Аргументы: лимит входных токенов, лимит выходных токенов, время в минутах и путь к папке задач. Замените значения и путь на свои. Используйте лимиты, выданные организаторами. Манифест создаётся автоматически. API доступен только во время активного этапа.

## 3. Результаты

Путь к каталогу запуска выводится в терминале. Внутри `results/closed-…/`:

- `best-effort.zip` — до одной попытки на каждое решение. В архив входят только новые входы, полученные поиском в этом запуске. Примеры задачи и заглушки исключены. Источник, уровень проверки и отсутствующие решения записаны в `best-effort.json`.
- `submission.zip` — подтверждённые результаты;
- `candidates.zip` — предварительные результаты, требующие дополнительной проверки;
- `unverified.zip` — входы с замеченным сбоем или расхождением для ручной проверки;
- `report.md` и `report.json` — итоговый отчёт.

Архивы сохраняются во время работы. Количество файлов в `best-effort.zip` не является баллом. Неподтверждённые входы могут нарушать ограничения задачи или не выявлять ошибку. В `best-effort.json` поле `quality` отдельно показывает число неподтверждённых входов, неизвестную валидность и отсутствие вердикта об ошибке.

Подробности: [BENCHMARK.md](BENCHMARK.md), [RUN_NIGHT.md](RUN_NIGHT.md), [retrieval/README.md](retrieval/README.md).
