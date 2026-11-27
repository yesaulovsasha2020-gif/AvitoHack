"""Примеры обращения к Qwen. Запускай только во время активного этапа."""
from pathlib import Path
import sys

# Можно запускать прямо из PyCharm.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.model import ask, chat


def example_1():
    # Самый простой запрос: получаем строку с ответом.
    answer = ask("Ответь одним словом: OK", max_tokens=32)
    print(answer)


def example_2():
    # История сообщений, системный промпт и статистика токенов.
    response = chat(
        messages=[
            {"role": "system", "content": "Ты эксперт по олимпиадному программированию."},
            {"role": "user", "content": "Придумай граничный тест для алгоритма Евклида."},
        ],
        max_tokens=256,
    )
    print(response.choices[0].message.content)
    print("Usage:", response.usage)


def example_3():
    # Потоковый ответ: печатаем текст по мере получения.
    with chat(
        [{"role": "user", "content": "Кратко объясни, что такое контртест."}],
        max_tokens=128,
        stream=True,
    ) as stream:
        for chunk in stream:
            if chunk.choices:
                print(chunk.choices[0].delta.content or "", end="", flush=True)
    print()


if __name__ == "__main__":
    # Каждый пример отправляет отдельный запрос и расходует квоту.
    example_1()
    # example_2()
    # example_3()
