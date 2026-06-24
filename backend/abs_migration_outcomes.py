# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

import re
import pandas as pd
import openpyxl
from elasticsearch8 import Elasticsearch, helpers
from pathlib import Path


ES_HOST = "https://elasticsearch-es-http.elastic.svc.cluster.local:9200"
INDEX_NAME = "migration_settlement"

base_dir = Path(__file__).resolve().parent.parent
DATA_DIR = base_dir / "data" / "migration_settlement"

FILE = "MSODC01_2025.xlsx"

ARRIVAL_GROUPS = {
    1: "Arrived within 5 years",
    2: "5-10 years since arrival",
    3: "More than 10 years since arrival",
    4: "Total",
}

VISA_STREAMS = [
    "Permanent Skilled migrants",
    "Permanent Family migrants",
    "Permanent Humanitarian migrants",
    "Total permanent migrants",
    "Total population",
]


def get_es_client():
    config_path = "/configs/default/shared-data"
    try:
        with open(f"{config_path}/ES_USERNAME") as f:
            username = f.read().strip()
        with open(f"{config_path}/ES_PASSWORD") as f:
            password = f.read().strip()
    except FileNotFoundError:
        raise RuntimeError("Missing Elasticsearch credentials: ES_USERNAME and ES_PASSWORD")

    return Elasticsearch(ES_HOST,
                        basic_auth=(username, password),
                        verify_certs=False,
                        request_timeout=30,
                        max_retries=3,
                        retry_on_timeout=True)


def to_float(value):
    if value is None or value == "na" or value == "np":
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def is_visa_stream(value):
    if not value:
        return False
    return any(v in str(value) for v in VISA_STREAMS)


def is_footer(value):
    if not value:
        return False
    lower = str(value).lower()
    return any(x in lower for x in ["commonwealth", "source", "note"])


def parse_table_3a(file_path):
    wb = openpyxl.load_workbook(file_path, read_only=True)
    ws = wb["Table 3a"]
    rows = list(ws.iter_rows(max_row=50, values_only=True))
    wb.close()

    records = []
    current_visa_stream = None

    for row in rows[8:]:
        col_a = str(row[0]).strip() if row[0] else None

        if not col_a:
            continue
        if is_footer(col_a):
            break
        if is_visa_stream(col_a):
            current_visa_stream = col_a
            continue
        if col_a.startswith("Total aged"):
            continue

        indicator = col_a

        for col_idx, arrival_group in ARRIVAL_GROUPS.items():
            count = to_float(row[col_idx])
            proportion = to_float(row[col_idx + 4])

            if count is not None:
                records.append({
                    "source": "ABS",
                    "dataset": "economic_participation",
                    "table": "Table 3a",
                    "year": "2022-23",
                    "visa_stream": current_visa_stream,
                    "arrival_group": arrival_group,
                    "indicator": indicator,
                    "value": count,
                    "measure": "persons",
                })

            if proportion is not None:
                records.append({
                    "source": "ABS",
                    "dataset": "economic_participation",
                    "table": "Table 3a",
                    "year": "2022-23",
                    "visa_stream": current_visa_stream,
                    "arrival_group": arrival_group,
                    "indicator": indicator,
                    "value": proportion,
                    "measure": "proportion_pct",
                })

    return records


def parse_table_3b(file_path):
    wb = openpyxl.load_workbook(file_path, read_only=True)
    ws = wb["Table 3b"]
    rows = list(ws.iter_rows(max_row=25, values_only=True))
    wb.close()

    records = []
    current_income_type = None

    for row in rows[8:]:
        col_a = str(row[0]).strip() if row[0] else None

        if not col_a:
            continue
        if is_footer(col_a):
            break

        if col_a in ("Total income (including government payments)", "Personal income"):
            current_income_type = col_a
            continue

        if is_visa_stream(col_a):
            visa_stream = col_a

            for col_idx, arrival_group in ARRIVAL_GROUPS.items():
                value = to_float(row[col_idx])
                if value is not None:
                    records.append({
                        "source": "ABS",
                        "dataset": "median_income",
                        "table": "Table 3b",
                        "year": "2022-23",
                        "visa_stream": visa_stream,
                        "arrival_group": arrival_group,
                        "indicator": current_income_type,
                        "value": value,
                        "measure": "median_aud",
                    })

    return records


def parse_table_3c_from_raw(file_path):
    wb = openpyxl.load_workbook(file_path, read_only=True)
    records = []

    for year, sheet_name, data_start_row in [("2021", "2021", 250), ("2016", "2016", 250)]:
        ws = wb[sheet_name]
        rows = list(ws.iter_rows(max_row=315, values_only=True))

        current_visa_stream = None

        for i, row in enumerate(rows):
            if i < data_start_row:
                continue

            col_a = str(row[0]).strip() if row[0] else None

            if not col_a:
                continue
            if is_footer(col_a):
                continue

            if is_visa_stream(col_a):
                current_visa_stream = col_a
                continue

            if not re.match(r"^Decile \d+$", col_a):
                continue

            for col_idx, arrival_group in ARRIVAL_GROUPS.items():
                if current_visa_stream == "Total population" and arrival_group != "Total":
                    continue

                count = to_float(row[col_idx])
                proportion = to_float(row[col_idx + 5])

                if count is not None:
                    records.append({
                        "source": "ABS",
                        "dataset": "seifa_socioeconomic",
                        "table": "Table 3c",
                        "year": year,
                        "visa_stream": current_visa_stream,
                        "arrival_group": arrival_group,
                        "indicator": col_a,
                        "value": count,
                        "measure": "persons",
                    })

                if proportion is not None:
                    records.append({
                        "source": "ABS",
                        "dataset": "seifa_socioeconomic",
                        "table": "Table 3c",
                        "year": year,
                        "visa_stream": current_visa_stream,
                        "arrival_group": arrival_group,
                        "indicator": col_a,
                        "value": proportion,
                        "measure": "proportion_pct",
                    })

    wb.close()
    return records


def load_all_records():
    file_path = DATA_DIR / FILE
    all_records = []

    records = parse_table_3a(file_path)
    all_records.extend(records)
    print(f"[Table 3a] Economic participation: {len(records)} records")

    records = parse_table_3b(file_path)
    all_records.extend(records)
    print(f"[Table 3b] Median income: {len(records)} records")

    records = parse_table_3c_from_raw(file_path)
    all_records.extend(records)
    print(f"[Table 3c] SEIFA socioeconomic: {len(records)} records")

    return all_records


def upload_to_elasticsearch(records):
    es = get_es_client()

    if not es.ping():
        print("Cannot connect to Elasticsearch")
        return

    print(f"Connected to Elasticsearch at {ES_HOST}")

    actions = [
        {"_index": INDEX_NAME, "_source": record}
        for record in records
    ]

    success, errors = helpers.bulk(es, actions, raise_on_error=False)
    print(f"Uploaded: {success} records")
    if errors:
        print(f"Errors: {errors}")


if __name__ == "__main__":
    records = load_all_records()

    df = pd.DataFrame(records)
    print(f"\nTotal records: {len(df)}")
    print(df.head(10))
    print("\nDatasets breakdown:")
    print(df["dataset"].value_counts())

    processed_dir = base_dir / "data" / "processed"
    processed_dir.mkdir(parents=True, exist_ok=True)
    df.to_csv(processed_dir / "migration_settlement.csv", index=False)
    df.to_json(processed_dir / "migration_settlement.json", orient="records", indent=2)
    print(f"\nSaved CSV and JSON to {processed_dir}")

    upload_to_elasticsearch(records)
