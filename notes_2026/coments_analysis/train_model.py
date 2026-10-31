from argparse import ArgumentParser
from pathlib import Path
import pandas as pd
import laya.train
from sklearn.model_selection import train_test_split


MODEL_DIR = "./youtube-comments-model"
# DATA = r"C:\Users\1\PycharmProjects\notes\notes_2026\coments_analysis\comments\comments_6-2S_uAhmzg_classified.xlsx"
TEXT_COLUMN = "textDisplay"
LABEL_COLUMN = "labels"
RANDOM_STATE = 42


def check_dataset(file_path):
    df = pd.read_csv(file_path, encoding="utf-8")

    required = {"comment", "category"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Не знайдено колонок: {sorted(missing)}")

    df = df.dropna(subset=["comment", "category"])
    df["comment"] = df["comment"].astype(str).str.strip()
    df["category"] = df["category"].astype(str).str.strip()
    df = df[(df["comment"] != "") & (df["category"] != "")]

    print(f"\n============== ДАТАСЕТ {file_path} ==============================:")
    print("Кількість рядків:", len(df))
    print("\nКількість прикладів за категоріями:")
    print(df["category"].value_counts())


def train_model():
    print("Початок навчання моделі Laya...")

    if Path(MODEL_DIR).exists():
        model = MODEL_DIR
    else:
        model = "multilingual"

    laya.train.finetune(
        data="train.csv",
        config=laya.train.TrainConfig(eval_data="test.csv",
                                      text_column="comment",
                                      label_column="category"),
        model_dir=model,
        output_dir=MODEL_DIR
    )

    print("Навчання успішно завершено!")


parser = ArgumentParser()
parser.add_argument("--model", help="Path to model snapshot", default=MODEL_DIR)
parser.add_argument("--data", help="Path to train data")
parser.add_argument("--text-column", default=TEXT_COLUMN)
parser.add_argument("--label-column", default=LABEL_COLUMN)
args = parser.parse_args()



columns = {"comment": args.text_column,
           "category": args.label_column}

if args.data.endswith(".xlsx"):
    df = pd.read_excel(args.data, usecols=list(columns.values()))
elif args.data.endswith(".csv"):
    df = pd.read_csv(args.data, usecols=list(columns.values()))

df = df.rename(columns={v: k for k, v in columns.items()})
df = df.dropna(subset=["comment", "category"])
df["comment"] = df["comment"].astype(str).str.strip()
df["category"] = df["category"].astype(str).str.strip()
df = df[(df["comment"] != "") & (df["category"] != "")]

# Для стратифікації кожна категорія повинна мати достатньо прикладів.
train_df, test_df = train_test_split(
    df,
    test_size=0.2,
    random_state=RANDOM_STATE,
    stratify=df["category"],
)

train_df.to_csv("train.csv", index=False, encoding="utf-8")
test_df.to_csv("test.csv", index=False, encoding="utf-8")

print(f"Навчальних прикладів: {len(train_df)}")
print(f"Тестових прикладів: {len(test_df)}")

check_dataset("train.csv")
check_dataset("test.csv")
train_model()
