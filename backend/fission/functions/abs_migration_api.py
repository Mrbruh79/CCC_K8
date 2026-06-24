# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

from flask import request, jsonify
from elasticsearch8 import Elasticsearch
from pathlib import Path


#ES_HOST = "https://localhost:9200"
ES_HOST = "https://elasticsearch-es-http.elastic.svc.cluster.local:9200"
INDEX_NAME = "abs_migration_arrivals"
SECRET_DATA_DIR = Path("/secrets/default/shared-secrets")
SHARED_DATA_CONFIG_DIR = Path("/configs/default/shared-data")


def mount(key, default=None):
    import os

    environment = os.environ.get(key)
    if environment is not None:
        return environment.strip()

    for candidate in (SECRET_DATA_DIR / key, SHARED_DATA_CONFIG_DIR / key):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8").strip()

    return default


def get_es_client():
    username = mount("ES_USERNAME")
    password = mount("ES_PASSWORD")
    if not username or not password:
        raise RuntimeError("Missing Elasticsearch credentials: ES_USERNAME and ES_PASSWORD")

    return Elasticsearch(
        ES_HOST,
        basic_auth=(username, password),
        verify_certs=False,
        request_timeout=30,
        max_retries=3,
        retry_on_timeout=True,
    )


def main():
    state = request.args.get("state")
    financial_year = request.args.get("financial_year")
    financial_year_start = request.args.get("financial_year_start")
    financial_year_end = request.args.get("financial_year_end")
    country_of_birth = request.args.get("country_of_birth")
    record_type = request.args.get("record_type")
    measure = request.args.get("measure")
    sort_by = request.args.get("sort_by", "financial_year_start")
    order = request.args.get("order", "asc")
    size = int(request.args.get("size", 1000))

    filters = []

    if state:
        filters.append({"term": {"state": state}})

    if financial_year:
        filters.append({"term": {"financial_year": financial_year}})

    if financial_year_start:
        filters.append({"term": {"financial_year_start": int(financial_year_start)}})

    if financial_year_end:
        filters.append({"term": {"financial_year_end": int(financial_year_end)}})

    if country_of_birth:
        filters.append({"term": {"country_of_birth": country_of_birth}})

    if record_type:
        filters.append({"term": {"record_type": record_type}})

    if measure:
        filters.append({"term": {"measure": measure}})

    query = {"bool": {"filter": filters}} if filters else {"match_all": {}}

    allowed_sort_fields = {
        "financial_year_start",
        "financial_year_end",
        "financial_year",
        "state",
        "country_of_birth",
        "value",
    }

    if sort_by not in allowed_sort_fields:
        sort_by = "financial_year_start"

    if order not in ["asc", "desc"]:
        order = "asc"

    try:
        es = get_es_client()

        response = es.search(
            index=INDEX_NAME,
            body={
                "query": query,
                "size": size,
                "sort": [
                    {sort_by: {"order": order}}
                ],
            },
        )

        records = [hit["_source"] for hit in response["hits"]["hits"]]

        return jsonify({
            "total": len(records),
            "data": records
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500
