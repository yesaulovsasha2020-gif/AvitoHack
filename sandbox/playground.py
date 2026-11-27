"""Примеры публичного API. Запусти этот файл в PyCharm или python -m sandbox.playground."""
from pathlib import Path
from pprint import pprint
import sys

# Поддержка запуска файла напрямую из PyCharm.
ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from sandbox import check_folder, run_solution, run_script, Workspace

PROBLEMS = ROOT / "data" / "problems"


def show(results):
    for name, result in results.items():
        execution = result.get("execution", {})
        print(name, result["status"], result.get("verdict") or "-",
              "expected:", repr(result.get("expected")),
              "actual:", repr(result.get("actual")),
              "CPU:", execution.get("cpu_s"))


def example_1():
    """Запуск одного решения и проверка всех решений задачи 1."""
    test = "1 2 1 1 1\n"  # допустимый вход, правильный ответ 1 1
    print("Одно решение без сравнения:")
    pprint(run_solution(PROBLEMS / "1", solution=1, test_input=test))
    print("Все решения с эталоном:")
    show(check_folder(PROBLEMS / "1", test,
                      input_valid=True, comparison="tokens"))


def example_2():
    """Реальный контртест для задачи 2: RE и TLE."""
    test = "1000000000\n1000000000\n"
    show(check_folder(PROBLEMS / "2", test,
                      input_valid=True, comparison="tokens"))
    # Для проверки только одного решения: solution=5.


def validator_1(text):
    """Доверенный валидатор формата задачи 1 (пять чисел от 1 до 10^6)."""
    try:
        lines = text.splitlines()
        values = list(map(int, text.split()))
        return (len(lines) == 1 and len(values) == 5
                and all(1 <= n <= 10**6 for n in values))
    except ValueError:
        return False


def example_3():
    """Валидатор отклоняет неправильный вход до исполнения программ."""
    for test in ("1 2 1 1 1\n", "-1 2 1 1 1\n"):
        print("Input:", repr(test))
        show(check_folder(PROBLEMS / "1", test, solution=1,
                          validator=validator_1, comparison="tokens"))


def example_4():
    """LLM генерирует вход в контейнере; файлы — только по необходимости."""
    generated = run_script("print(1, 2, 1, 1, 1)")
    if generated["status"] == "OK":
        show(check_folder(PROBLEMS / "1", generated["stdout"],
                          validator=validator_1, comparison="tokens"))

    with Workspace() as ws:
        pprint(ws.run_script("open('test.txt', 'w').write('1 2 1 1 1\\n')"))
        test = ws.run_script("print(open('test.txt').read(), end='')")
        if test["status"] == "OK":
            print("Saved input:", repr(test["stdout"]))


if __name__ == "__main__":
    # Оставь нужный пример, остальные можно закомментировать.
    example_1()
    example_2()
    example_3()
    example_4()
