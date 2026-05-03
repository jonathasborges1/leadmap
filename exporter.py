import csv
import json
from pathlib import Path

EXPORT_FILE = Path(__file__).parent / "leads_sem_site_manaus.csv"
EXPORT_JSON_FILE = Path(__file__).parent / "leads_manaus.json"

COLUMNS = [
    "id",
    "nome",
    "endereco",
    "telefone",
    "website",
    "origem",
    "data_coleta",
    "possui_presenca_digital",
]


def export_csv(leads: list[dict], path: Path = EXPORT_FILE) -> Path:
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for lead in leads:
            row = dict(lead)
            row["possui_presenca_digital"] = (
                "sim" if row.get("possui_presenca_digital") else "não"
            )
            writer.writerow(row)
    return path


def export_json(leads: list[dict], path: Path = EXPORT_JSON_FILE) -> Path:
    data = []
    for lead in leads:
        row = dict(lead)
        row["possui_presenca_digital"] = bool(row.get("possui_presenca_digital"))
        row["contatado"] = bool(row.get("contatado"))
        data.append(row)

    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return path
