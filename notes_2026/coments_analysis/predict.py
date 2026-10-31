import json
from argparse import ArgumentParser
import laya
import pandas as pd


def classify(comment: str):
    """
    Чиста функція класифікації.
    Працює виключно зі строками (str), нічого не знає про pandas.
    """
    # Передаємо коментар на класифікацію
    result = agent.predict(comment, questions)
    answer = result["answers"]["label"]

    choice = answer.get("choice", "UNKNOWN")
    confidence = answer.get("confidence", 0.0)

    print(
        f"Коментар: {comment[:30]}... || Категорія: {choice} | Впевненість: {confidence}"
    )
    return choice, confidence


def process_excel(input_file, output_file, text_column="textDisplay"):
    print(f"Зчитування файлу {input_file}...")
    df = pd.read_excel(input_file)

    if text_column not in df.columns:
        raise ValueError(
            f"Колонка '{text_column}' не знайдена в таблиці! Доступні колонки: {list(df.columns)}"
        )

    labels = []
    confidences = []

    print("Початок класифікації коментарів...")
    for item in df[text_column]:
        # Перевіряємо тип даних прямо в циклі обробки таблиці.
        # Якщо клітинка пуста (float в pandas) або не є текстом:
        if not isinstance(item, str) or not item.strip():
            choice, confidence = "UNKNOWN", 0.0
        else:
            # Викликаємо чисту функцію лише для валідних строк
            choice, confidence = classify(item)

        labels.append(choice)
        confidences.append(confidence)

    # Додаємо нові колонки
    df["labels"] = labels
    df["confidence"] = confidences

    # Зберігаємо результат
    df.to_excel(output_file, index=False)
    print(f"Файл успішно оброблено та збережено як: {output_file}")


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--model", help="Path to model snapshot", default="./youtube-comments-model")
    parser.add_argument("--data", help="Path to train data")
    parser.add_argument("--text-column", default="textDisplay")
    args = parser.parse_args()

    # Завантажуємо донавчену модель
    agent = laya.load(args.model)

    # Завантажуємо опис питання
    with open(f"{args.model}/questions.json", "r", encoding="utf-8") as f:
        questions = json.load(f)

    INPUT_FILE_PATH = args.data
    OUTPUT_FILE_PATH = args.data.removesuffix(".xlsx") + "_classified.xlsx"

    process_excel(INPUT_FILE_PATH, OUTPUT_FILE_PATH, text_column=args.text_column)
