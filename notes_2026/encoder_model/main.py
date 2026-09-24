# pip install laya
import laya

agent = laya.load("convaiinnovations/laya",
                  subfolder="multilingual")
print("Model downloaded")


state = {
    "body": "Хотів би придбати вашу праску останньої моделі!"
}


questions = {
    "department": {
        "type": "choice",
        "instructions": "Який відділ має займатися цим питанням?",
        "criteria": {
            "billing": "платежі та повернення коштів",
            "technical": "помилки та збої в роботі",
            "sales": "купівля продукту"
        }
    },

    "refund_requested": {
        "type": "noul",
        "instructions": "Чи запитує користувач явно повернення коштів?"
    },

    "urgency": {
        "type": "score",
        "instructions": "Наскільки це терміново?",
        "criteria": ["не терміново",
                     "найближчим часом",
                     "критично (блокує роботу)"]
    }
}

result = agent.predict(state, questions)

print("Департамент:  ", result["answers"]["department"]["choice"])
print("Як критично 0 - 2:  ",result["answers"]["urgency"]["score"])
print("Вимога повернення: ", result["answers"]["refund_requested"]["noul"])


import json
pretty_json = json.dumps(result["answers"], indent=4, ensure_ascii=False)
print(pretty_json)
