import pandas as pd
from sklearn.model_selection import train_test_split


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


columns = {"comment": "textDisplay",
           "category": "lables"}

df = pd.read_excel("comments/labled_data.xlsx",
                   usecols=list(columns.values()))
df = df.rename(columns={v: k for k, v in columns.items()})

df = df.dropna(subset=["comment", "category"])
df["comment"] = df["comment"].astype(str).str.strip()
df["category"] = df["category"].astype(str).str.strip()
df = df[(df["comment"] != "") & (df["category"] != "")]

# Для стратифікації кожна категорія повинна мати достатньо прикладів.
train_df, test_df = train_test_split(
    df,
    test_size=0.2,
    random_state=42,
    stratify=df["category"],
)

train_df.to_csv("train.csv", index=False, encoding="utf-8")
test_df.to_csv("test.csv", index=False, encoding="utf-8")

print(f"Навчальних прикладів: {len(train_df)}")
print(f"Тестових прикладів: {len(test_df)}")

check_dataset("train.csv")
check_dataset("test.csv")
