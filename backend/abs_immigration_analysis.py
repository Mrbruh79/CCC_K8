# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

import os
import re
import zipfile
import pandas as pd
import openpyxl
import urllib3
from elasticsearch8 import Elasticsearch, helpers
from pathlib import Path


urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

ES_HOST = "https://elasticsearch-es-http.elastic.svc.cluster.local:9200"
INDEX_NAME = "abs_migration_arrivals"

base_dir = Path(__file__).resolve().parent.parent
DATA_DIR = base_dir / "data" / "abs_immigration_stats"

XLSX_FILE = "34070DO002_202425.xlsx"
ZIP_FILE = "Time-series-spreadsheets-all.zip"

SHEET_TO_STATE = {
    "Table 2.1": "Australia",
    "Table 2.2": "New South Wales",
    "Table 2.3": "Victoria",
    "Table 2.4": "Queensland",
    "Table 2.5": "South Australia",
    "Table 2.6": "Western Australia",
    "Table 2.7": "Tasmania",
    "Table 2.8": "Northern Territory",
    "Table 2.9": "Australian Capital Territory",
}


def elastic_search_client():
    config_map_path = "/configs/default/shared-data"

    try:
        with open(f"{config_map_path}/ES_USERNAME") as f:
            username = f.read().strip()
        with open(f"{config_map_path}/ES_PASSWORD") as f:
            password = f.read().strip()
    except FileNotFoundError:
        raise RuntimeError("Missing Elasticsearch credentials: ES_USERNAME and ES_PASSWORD")

    return Elasticsearch(
        ES_HOST,
        basic_auth=(username, password),
        verify_certs=False
    )


def create_index_if_needed(es):
    """
    Creates the Elasticsearch index with explicit mappings.

    financial_year is a keyword because values are financial-year labels,
    for example "2024-25", not normal date values.
    """

    if es.indices.exists(index=INDEX_NAME):
        print(f"Index '{INDEX_NAME}' already exists.")
        return

    mapping = {
        "mappings": {
            "properties": {
                "source": {"type": "keyword"},
                "dataset": {"type": "keyword"},
                "table": {"type": "keyword"},
                "state": {"type": "keyword"},
                "financial_year": {"type": "keyword"},
                "financial_year_start": {"type": "integer"},
                "financial_year_end": {"type": "integer"},
                "sacc_code": {"type": "keyword"},
                "country_of_birth": {"type": "keyword"},
                "record_type": {"type": "keyword"},
                "measure": {"type": "keyword"},
                "value": {"type": "integer"},
            }
        }
    }

    es.indices.create(index=INDEX_NAME, body=mapping)
    print(f"Created index '{INDEX_NAME}' with explicit mapping.")


def get_migration_file():
    xlsx_path = DATA_DIR / XLSX_FILE
    zip_path = DATA_DIR / ZIP_FILE

    if xlsx_path.exists():
        return xlsx_path

    if zip_path.exists():
        with zipfile.ZipFile(zip_path, "r") as zip_ref:
            zip_ref.extract(XLSX_FILE, DATA_DIR)
        return xlsx_path

    raise FileNotFoundError(
        f"Could not find {XLSX_FILE} or {ZIP_FILE} in {DATA_DIR}"
    )


def clean_name(value):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None

    value = str(value).strip()
    value = re.sub(r"\([a-z]+\)", "", value).strip()
    value = re.sub(r"\s+", " ", value).strip()

    return value if value else None


def is_year(value):
    value = clean_name(value)

    if value is None:
        return False

    return bool(re.match(r"20\d{2}[–\-]\d{2}", value))


def parse_year(value):
    value = clean_name(value)

    if not is_year(value):
        return None, None, None

    match = re.match(r"(20\d{2})[–\-](\d{2})", value)

    if not match:
        return None, None, None

    start_year = int(match.group(1))
    end_year = int("20" + match.group(2))

    return value, start_year, end_year


def is_sacc_code(value):
    if value is None:
        return False

    return bool(re.match(r"^\d+$", str(value).strip()))


def is_footer(value):
    if not value:
        return False

    lower = str(value).lower()

    return any(x in lower for x in [
        "source",
        "note",
        "commonwealth",
        "np =",
        "na =",
        "cells in",
        "standard australian classification",
    ])


def is_excluded_australian_origin(country):
    country = clean_name(country)

    if not country:
        return False

    country_lower = country.lower()

    excluded = {
        "australia",
        "australian a t",
        "aust e t, nec",
        "norfolk island",
        "christmas island",
        "cocos (keeling) islands",
        "total australian-born",
        "total",
    }

    return country_lower in excluded


def to_int(value):
    if value is None:
        return None

    value_as_string = str(value).strip().lower()

    if value_as_string in ["np", "na"]:
        return None

    try:
        return int(float(value))
    except (ValueError, TypeError):
        return None


def get_record_type(sacc_code, country):
    country = clean_name(country)

    if not country:
        return None

    country_lower = country.lower()

    # Exclude Australian-born / Australian territory rows because they are not the focus of this analysis.
    if is_excluded_australian_origin(country):
        return None

    # Keep total overseas-born because I want to use it for yearly/state totals.
    if country_lower.startswith("total overseas-born"):
        return "total_overseas_born"

    # Keep normal country-of-birth rows.
    if is_sacc_code(sacc_code):
        return "country_of_birth"

    return None


def parse_migration_sheet(file_path, sheet_name, state):
    wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    ws = wb[sheet_name]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    header_row_index = None

    for i, row in enumerate(rows):
        col_a = clean_name(row[0]) if len(row) > 0 else None
        col_b = clean_name(row[1]) if len(row) > 1 else None

        if col_a and col_b:
            if "sacc code" in col_a.lower() and "country of birth" in col_b.lower():
                header_row_index = i
                break

    if header_row_index is None:
        print(f"Could not find header row in {sheet_name}")
        return []

    header = rows[header_row_index]

    year_cols = []

    for i in range(2, len(header)):
        year, start_year, end_year = parse_year(header[i])

        if year:
            year_cols.append((i, year, start_year, end_year))

    records = []

    for row in rows[header_row_index + 1:]:
        sacc_code = row[0] if len(row) > 0 else None
        country = clean_name(row[1]) if len(row) > 1 else None

        if not country:
            continue

        if is_footer(country):
            continue

        record_type = get_record_type(sacc_code, country)

        if record_type is None:
            continue

        clean_sacc_code = str(sacc_code).strip() if is_sacc_code(sacc_code) else None

        for col_idx, financial_year, start_year, end_year in year_cols:
            value = to_int(row[col_idx]) if col_idx < len(row) else None

            if value is None:
                continue

            records.append({
                "source": "ABS",
                "dataset": "migration_arrivals_by_country_of_birth",
                "table": sheet_name,
                "state": state,
                "financial_year": financial_year,
                "financial_year_start": start_year,
                "financial_year_end": end_year,
                "sacc_code": clean_sacc_code,
                "country_of_birth": country,
                "record_type": record_type,
                "measure": "arrivals_count",
                "value": value,
            })

    return records


def load_all_records():
    all_records = []
    migration_path = get_migration_file()

    for sheet, state in SHEET_TO_STATE.items():
        records = parse_migration_sheet(migration_path, sheet, state)
        all_records.extend(records)

    return all_records


def upload_to_elasticsearch(records):
    es = elastic_search_client()

    if not es.ping():
        print("Cannot connect to Elasticsearch. Check host, credentials, and cluster.")
        return

    print("Connected to Elasticsearch")

    create_index_if_needed(es)

    actions = []

    for record in records:
        doc_id = (
            f"{record['dataset']}|"
            f"{record['state']}|"
            f"{record['sacc_code']}|"
            f"{record['country_of_birth']}|"
            f"{record['financial_year']}"
        )

        actions.append({
            "_index": INDEX_NAME,
            "_id": doc_id,
            "_source": record,
        })

    success, errors = helpers.bulk(es, actions, raise_on_error=False)

    print(f"Uploaded {success} records to Elasticsearch index '{INDEX_NAME}'.")

    if errors:
        print(f"Upload finished with {len(errors)} errors. First 5 errors:")
        for error in errors[:5]:
            print(error)


if __name__ == "__main__":
    records = load_all_records()
    df = pd.DataFrame(records)

    processed_dir = base_dir / "data" / "processed"
    processed_dir.mkdir(parents=True, exist_ok=True)

    csv_path = processed_dir / "abs_migration_arrivals.csv"
    json_path = processed_dir / "abs_migration_arrivals.json"

    df.to_csv(csv_path, index=False)
    df.to_json(json_path, orient="records", indent=2)

    total_records = len(df)
    country_records = len(df[df["record_type"] == "country_of_birth"])
    total_overseas_born_records = len(df[df["record_type"] == "total_overseas_born"])

    print(f"Cleaned {total_records} migration records.")
    print(f"Country-of-birth records: {country_records}")
    print(f"Total overseas-born records: {total_overseas_born_records}")
    print(f"Saved CSV to: {csv_path}")
    print(f"Saved JSON to: {json_path}")

    upload_to_elasticsearch(records)
