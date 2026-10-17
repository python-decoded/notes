import pandas as pd
from sklearn.model_selection import train_test_split

df = pd.read_csv("comments.csv", encoding="utf-8")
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
