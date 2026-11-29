# AvitoHack

Агент для локальной проверки олимпиадных решений на предоставленных организаторами задачах. Python, Qwen3-Coder-Next и изолированная Docker-песочница.

**macOS (Apple Silicon / Intel):** [полная установка и запуск с нуля](README_MAC.md).

## 1. Установка (Ubuntu 24.04, x86_64 — среда экспертов)

```bash
sudo apt update
sudo apt install -y git ca-certificates python3 python3-venv coreutils docker.io
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"
```

Перезайдите в систему, чтобы применить группу Docker. Если Docker уже установлен и доступен обычному пользователю, повторно устанавливать его и менять группы не требуется. Членство в ней даёт повышенные права; используйте выделенную машину для проверки.

```bash
git clone --branch main https://github.com/yesaulovsasha2020-gif/AvitoHack.git
cd AvitoHack
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m retrieval.setup --precomputed
python -m retrieval.install_bundle --verify-only
docker info
uname -m
python --version
timeout --version
```

RAG-индекс и модель эмбеддингов уже включены в репозиторий. Пересчитывать их не нужно. На Ubuntu 24.04 используется штатный Python 3.12 для управляющего агента. Проверяемый код исполняется в Docker, а не в основной ВМ. Песочница автоматически собирает Linux-образ с CPython 3.12.3, g++ (C++17, -O2 -pipe -fmax-errors=3), PYTHONINTMAXSTRDIGITS=0 и LANG=C.UTF-8. На x86_64 Docker выбирает amd64-вариант образа. Контейнер основан на Debian bookworm; точную версию g++ и конфигурацию CPU/памяти тестирующей системы организаторы не указали.

Проверьте реальное исполнение до начала этапа (интернет нужен для первой сборки Docker-образа, Qwen не вызывается):

```bash
unset AVITOHACK_SANDBOX_IMAGE
python -m unittest discover -s sandbox/tests -p test_sandbox.py -k test_jury -v
```

Ожидаемый результат: Ran 2 tests, OK. Автоматический smoke-тест на Ubuntu 24.04 x86_64: [GitHub Actions](https://github.com/yesaulovsasha2020-gif/AvitoHack/actions/workflows/ubuntu-jury-smoke.yml).

## 2. Запуск

В том же терминале введите выданный организаторами API-ключ (ввод скрыт):

```bash
read -rsp 'TEAM_API_KEY: ' TEAM_API_KEY; echo
export TEAM_API_KEY
export AVITOHACK_API_PROVIDER=contest
./run-night preflight
```

Preflight не расходует токены. Перед запуском убедитесь в api_key_configured=true, sandbox_ok=true, retrieval.mode=embedding и ready=true. Он не подтверждает доступность серверной квоты; проверьте её отдельно.

Распакуйте предоставленный набор задач в отдельную папку. Справка по существующему интерфейсу:

```bash
./run-night contest --help
```

Пример запуска: 500 000 входных токенов, 500 000 выходных токенов, 40 минут, папка задач `~/Downloads/contest-problems`.

```bash
./run-night contest 500000 500000 40 "$HOME/Downloads/contest-problems"
```

Аргументы:

- первый 500000 — лимит входных токенов;
- второй 500000 — лимит выходных токенов;
- 40 — время в минутах;
- последний аргумент — путь к распакованным задачам.

Папка должна содержать числовые подкаталоги задач со statement.md, решениями вида 1-1.py / 1-2.cpp и одним предоставленным эталоном 1-correct.py / 1-correct.cpp на задачу. Если предоставлен готовый доверенный manifest.json, вместо пути к папке задайте AVITOHACK_MANIFEST с абсолютным путём к нему и передайте только три числовых аргумента. Сверьте реальные лимиты и правила сравнения.

Замените значения и путь на свои. Используйте лимиты, выданные организаторами. Манифест создаётся автоматически. API доступен только во время активного этапа.

## 3. Результаты

Путь к каталогу запуска выводится в терминале. Внутри `results/closed-…/`:

- `best-effort.zip` — до одной попытки на каждое решение. В архив входят только новые входы, полученные поиском в этом запуске. Примеры задачи и заглушки исключены. Источник, уровень проверки и отсутствующие решения записаны в `best-effort.json`.
- `submission.zip` — подтверждённые результаты;
- `candidates.zip` — предварительные результаты, требующие дополнительной проверки;
- `unverified.zip` — входы с замеченным сбоем или расхождением для ручной проверки;
- `report.md` и `report.json` — итоговый отчёт.

Архивы сохраняются во время работы. Отсутствие доверенной проверки не означает, что вход подтверждён.

Подробности: [BENCHMARK.md](BENCHMARK.md), [RUN_NIGHT.md](RUN_NIGHT.md), [retrieval/README.md](retrieval/README.md).
