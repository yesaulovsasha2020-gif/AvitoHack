# AvitoHack — установка и запуск на macOS с нуля

Подходит для Mac с Apple Silicon (M1/M2/M3/M4 и новее) и Intel, поддерживаемых Docker Desktop. На Mac выполняется управляющий Python-агент; проверяемые решения, эталоны и генераторы запускаются в Linux-контейнерах, а не напрямую в macOS. Нужен интернет для установки пакетов, Git, первого Docker build и API Qwen. RAG полностью входит в репозиторий. GPT/Codex не требуются.

## 1. Установить инструменты

В Terminal:

```bash
xcode-select --install
```

Дождитесь завершения установки. Если Command Line Tools уже установлены, повторная установка не нужна.

Установите Homebrew с официального сайта https://brew.sh/ (выполните также предложенные установщиком команды shellenv). Для Apple Silicon Homebrew обычно находится в /opt/homebrew, для Intel — в /usr/local.

```bash
brew install git python@3.12 coreutils
export PATH="$(brew --prefix coreutils)/libexec/gnubin:$PATH"
git --version
"$(brew --prefix python@3.12)/bin/python3.12" --version
timeout --version
```

GNU timeout нужен для команды contest. Стандартная macOS не содержит его.
В новом окне Terminal повторите export PATH или добавьте его в ~/.zshrc.

Скачайте Docker Desktop для своей архитектуры с https://www.docker.com/products/docker-desktop/ и установите в Applications. Запустите Docker, завершите первичную настройку, дождитесь старта Engine. Разрешите установку CLI в PATH. Если CLI установлен только в ~/.docker/bin, добавьте его в PATH.

```bash
open -a Docker
export PATH="$HOME/.docker/bin:$PATH"
docker version
docker info
```

Обе команды должны показывать Server, а не ошибку соединения. Для 16 ГБ RAM рекомендуем начать с 4–6 CPU и 8 ГБ памяти в настройках Docker Desktop, если ресурсы свободны; два checker worker могут использовать до 2112 МиБ каждый плюс другие компоненты. Не отключайте изоляцию и не меняйте права Docker socket для обхода ошибок.

## 2. Скачать проект

```bash
mkdir -p ~/Projects
cd ~/Projects
git clone --branch main https://github.com/yesaulovsasha2020-gif/AvitoHack.git
cd AvitoHack
git log -1 --oneline
```

Для приватного доступа используйте авторизованный GitHub-аккаунт/SSH. Если репозиторий уже есть, вместо clone выполните в его корне:

```bash
git status --short --branch
git switch main
git pull --ff-only origin main
```

Если есть локальные изменения или конфликт, остановитесь, не применяйте reset --hard.

## 3. Python и RAG

```bash
"$(brew --prefix python@3.12)/bin/python3.12" -m venv .venv
source .venv/bin/activate
export AVITOHACK_PYTHON="$PWD/.venv/bin/python"
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
export AVITOHACK_RETRIEVAL_HOME="$PWD/retrieval/.cache"
python -m retrieval.setup --precomputed
python -m retrieval.install_bundle --verify-only
```

Проверка должна сообщить mode=embedding, 22000 задач, 321500 входов и 22000 векторов (для версии текущего комплекта). Не пересчитывайте эмбеддинги: модель, SQLite и NPZ уже в Git. При несовместимом существующем кэше остановите старые прогоны, затем запустите setup --precomputed --replace-existing (старый кэш будет сохранён) или выберите новый путь. Для нового прогона используйте новый каталог результатов.

## 4. Настройка Qwen и проверка среды

Введите ключ команды в текущем Terminal, не вставляйте его в команды, файлы Git или логи.

```bash
export AVITOHACK_API_PROVIDER=contest
printf 'TEAM_API_KEY: '
read -rs TEAM_API_KEY
printf '\n'
export TEAM_API_KEY
./run-night preflight
```

Эта команда не расходует токены. Первый вызов собирает Docker-образ автоматически. Проверьте api_key_configured=true, sandbox_ok=true, retrieval.mode=embedding, ready=true. Preflight показывает локальный журнал квоты, но не остаток командной квоты на сервере. Убедитесь отдельно, что этап активен и бюджет согласован с командой. Не удаляйте старый quota ledger. Если ранее использовали нестандартный quota-файл, для benchmark укажите существующий --quota-file.

Для проверки конкретно параметров жюри, без Qwen:

```bash
python -m unittest discover -s sandbox/tests -p test_sandbox.py -k test_jury -v
```

## 5. Запуск закрытого этапа

Распакуйте задачи организаторов в отдельную папку (например ~/Downloads/contest-problems). При использовании папки программа ожидает числовые подкаталоги, каждый со statement.md, решениями вида 1-1.py / 1-2.cpp и одним предоставленным эталоном 1-correct.py или 1-correct.cpp. Номера файлов соответствуют номеру задачи. Если организатор даёт готовый manifest.json, используйте его, а не придумывайте отсутствующие эталоны, валидаторы или checker. Дополнительный task.json может содержать предоставленные limits, comparison, samples, validator и checker. Сверяйте реальные лимиты и правила сравнения.

```bash
./run-night contest --help
```

Пример запуска на 40 минут, с согласованным бюджетом 500000 входных и 500000 выходных токенов:

```bash
mkdir -p results
caffeinate -i ./run-night contest 500000 500000 40 "$HOME/Downloads/contest-problems" 2>&1 | tee "results/console-$(date +%Y%m%d-%H%M%S).log"
```

Замените путь, время и лимиты фактически доступными на этапе. Это реальные запросы к Qwen. Локальные явные лимиты не заменяют серверные ограничения и не учитывают запросы других участников. Не используйте отдельные прогоны для обхода квоты. caffeinate предотвращает сон во время работы при открытой крышке; не выключайте компьютер, не закрывайте Docker Desktop. Контроллер резервирует время на сохранение результатов.

Для готового доверенного manifest организаторов вместо аргумента папки:

```bash
export AVITOHACK_MANIFEST="$HOME/Downloads/manifest.json"
caffeinate -i ./run-night contest 500000 500000 40
```

Не передавайте пользовательский/сгенерированный judge как доверенный. Launcher contest использует доверие только к реально предоставленным компонентам организатора; при сомнениях проверьте manifest и воспользуйтесь явным benchmark --manifest без --trust-manifest-judge. Предварительные результаты остаются отдельными.

## 6. Пробный benchmark на публичных задачах

Только при наличии разрешённого API-бюджета. Без API сначала выполните plan:

```bash
./run-night benchmark plan --run results/mac-smoke 8 3 9 6
```

Реальный прогон, если командная квота и прежний накопительный ledger позволяют:

```bash
RUN="results/mac-public-$(date +%Y%m%d-%H%M%S)"
caffeinate -i ./run-night benchmark run --run "$RUN" --wall-seconds 2400 --export 8 3 9 6
```

## 7. Логи и архивы

Точный путь выводится как Run directory: results/closed-... . Во втором Terminal из корня проекта:

```bash
cd ~/Projects/AvitoHack
RUN="$(ls -td results/closed-* | head -n 1)"
tail -f "$RUN/events.jsonl"
```

Во втором окне можно также смотреть tail -f "$RUN/checks.jsonl" после появления файла. После завершения:

```bash
open "$RUN"
open "$RUN/report.md"
open "$RUN/timeline.md"
```

submission.zip — только подтверждённые контртесты; candidates.zip — предварительные; best-effort.zip — лучшие доступные попытки, не гарантия валидности. Проверьте best-effort.json и report.md. Платформа сама подтверждает взлом. Отправка на платформу не выполняется автоматически.

## 8. Совпадение с параметрами жюри

| Настройка | Обычная проверка в Docker |
|---|---|
| C++ | g++ -std=c++17 -O2 -pipe -fmax-errors=3 solution.cpp -o program |
| Запуск C++ | program без аргументов |
| Python | CPython 3.12.3, /usr/bin/python3 -B solution.py |
| PYTHONINTMAXSTRDIGITS | 0 |
| LANG | C.UTF-8 |

Хостовый Python может быть 3.12.x: версия решений задаётся Dockerfile, не macOS. Тег образа закреплён multi-arch digest, версия Python проверяется при сборке. Диагностика использует отдельные флаги, не считается verdict. Ограничения CPU и памяти берутся из задачи. Не запускайте недоверенный код на хосте. Точная версия g++ и архитектура жюри не указаны; нативный arm64 Docker на Apple Silicon может отличаться по скорости и ABI от x86_64. Не считать CPU TLE/MLE гарантированно совпадающими с сервером.

После изменения Dockerfile/worker.py новый образ собирается автоматически. Старые результаты имеют другой fingerprint; для новых тестов создайте новый run, не отключайте проверку fingerprint. Если выставлен AVITOHACK_SANDBOX_IMAGE на старый образ, уберите override перед preflight: unset AVITOHACK_SANDBOX_IMAGE.

## 9. Повторный запуск в новом Terminal

```bash
cd ~/Projects/AvitoHack
source .venv/bin/activate
export AVITOHACK_PYTHON="$PWD/.venv/bin/python"
export PATH="$(brew --prefix coreutils)/libexec/gnubin:$HOME/.docker/bin:$PATH"
export AVITOHACK_RETRIEVAL_HOME="$PWD/retrieval/.cache"
export AVITOHACK_API_PROVIDER=contest
unset AVITOHACK_SANDBOX_IMAGE
```

Введите TEAM_API_KEY заново скрытым вводом, проверьте Docker и preflight. Для продолжения существующего benchmark используйте его исходные параметры, каталог, commit и quota ledger. Не меняйте параметры resume.
