import json
import laya

DIR = "./youtube-comments-model"

# Завантажуємо саме донавчену модель
agent = laya.load(DIR)

# Завантажуємо опис питання, який створив laya-train
with open(f"{DIR}/questions.json", "r", encoding="utf-8") as f:
    questions = json.load(f)


def classify(comment):
    # Передаємо коментар на класифікацію
    result = agent.predict(comment, questions)

    # print(json.dumps(
    #     result["answers"],
    #     ensure_ascii=False,
    #     indent=2
    # ))

    answer = result["answers"]["label"]
    print(comment, "   ||   Категорія:", answer["choice"], "Впевненість:", answer.get("confidence"))


classify("Дякую за відео! Дуже зрозуміло пояснив.")
classify("Автор щось наплутав")
