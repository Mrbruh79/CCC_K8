# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

from flask import request, jsonify
from elasticsearch8 import Elasticsearch
from pathlib import Path


ES_HOST = "https://elasticsearch-es-http.elastic.svc.cluster.local:9200"
INDEX_NAME = "migration_settlement"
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
    dataset = request.args.get("dataset")
    visa_stream = request.args.get("visa_stream")
    measure = request.args.get("measure")
    year = request.args.get("year")
    size = int(request.args.get("size", 1000))

    filters = []
    if dataset:
        filters.append({"term": {"dataset": dataset}})
    if visa_stream:
        filters.append({"term": {"visa_stream.keyword": visa_stream}})
    if measure:
        filters.append({"term": {"measure": measure}})
    if year:
        filters.append({"term": {"year": year}})

    query = {"bool": {"filter": filters}} if filters else {"match_all": {}}

    try:
        es = get_es_client()
        response = es.search(
            index=INDEX_NAME,
            body={"query": query, "size": size},
        )
        records = [hit["_source"] for hit in response["hits"]["hits"]]
        return jsonify({"total": len(records), "data": records})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
