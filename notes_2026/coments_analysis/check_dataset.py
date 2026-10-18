import pandas as pd

df = pd.read_csv("comments.csv", encoding="utf-8")

required = {"comment", "category"}
missing = required - set(df.columns)
if missing:
    raise ValueError(f"Не знайдено колонок: {sorted(missing)}")

df = df.dropna(subset=["comment", "category"])
df["comment"] = df["comment"].astype(str).str.strip()
df["category"] = df["category"].astype(str).str.strip()
df = df[(df["comment"] != "") & (df["category"] != "")]

print("Кількість рядків:", len(df))
print("\nКількість прикладів за категоріями:")
print(df["category"].value_counts())
print("\nПриклади:")
print(df.head(10).to_string(index=False))
