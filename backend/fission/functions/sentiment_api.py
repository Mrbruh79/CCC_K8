# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

import os
from pathlib import Path

import urllib3
from elasticsearch8 import Elasticsearch
from flask import jsonify, request


urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

ES_HOST = "https://elasticsearch-es-http.elastic.svc.cluster.local:9200"
BLUESKY_INDEX = "bluesky_posts_sentiment"
MASTODON_INDEX = "mastodon_posts_sentiment"
SECRET_DATA_DIR = Path("/secrets/default/shared-secrets")
SHARED_DATA_CONFIG_DIR = Path("/configs/default/shared-data")

HARVESTER_NAMES = {
    "bluesky": {
        "australia": "bsky-aus-historical",
        "global": "bsky-global-rolling",
    },
    "mastodon": {
        "australia": "mastodon_harvester",
        "global": "global_mastodon_harvester",
    },
}

SENTIMENT_INDICES = {
    "bluesky": BLUESKY_INDEX,
    "mastodon": MASTODON_INDEX,
}

QUERY_TYPES = {"distribution", "score_distribution"}


def read_config(name):

    value = os.environ.get(name)
    if value:
        return value.strip()

    for candidate in (SECRET_DATA_DIR / name, SHARED_DATA_CONFIG_DIR / name):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8").strip()

    raise RuntimeError(f"Missing required config value: {name}")


def es_client():
    """Create an Elasticsearch client using credentials from shared-data."""

    return Elasticsearch(
        ES_HOST,
        basic_auth=(read_config("ES_USERNAME"), read_config("ES_PASSWORD")),
        verify_certs=False,
        request_timeout=30,
        max_retries=3,
        retry_on_timeout=True,
    )


def sentiment_index(platform):

    if platform not in SENTIMENT_INDICES:
        allowed = ", ".join(sorted(SENTIMENT_INDICES))
        raise ValueError(f"platform must be one of: {allowed}")
    return SENTIMENT_INDICES[platform]

def build_query(platform, scope):
    filters = [{"term": {"sentiment_status": "done"}}]
    harvester_name = HARVESTER_NAMES.get(platform, {}).get(scope)
    if harvester_name:
        filters.append({"term": {"harvester_name": harvester_name}})
    return {"bool": {"must": filters}}


def sentiment_distribution(es, index, query):

    response = es.search(
        index=index,
        body={
            "size": 0,
            "query": query,
            "aggs": {
                "by_label": {
                    "terms": {"field": "sentiment_label", "size": 10},
                }
            },
        },
    )

    return {
        bucket["key"]: bucket["doc_count"]
        for bucket in response["aggregations"]["by_label"]["buckets"]
    }


def sentiment_score_distribution(es, index, query):

    response = es.search(
        index=index,
        body={
            "size": 0,
            "query": query,
            "aggs": {
                "by_label": {
                    "terms": {"field": "sentiment_label", "size": 10},
                    "aggs": {
                        "score_ranges": {
                            "histogram": {
                                "field": "sentiment_score",
                                "interval": 0.1,
                            }
                        }
                    },
                }
            },
        },
    )

    results = {}
    for label_bucket in response["aggregations"]["by_label"]["buckets"]:
        label = label_bucket["key"]
        results[label] = [
            {"score_range": round(score_bucket["key"], 1), "count": score_bucket["doc_count"]}
            for score_bucket in label_bucket["score_ranges"]["buckets"]
        ]
    return results


def main():

    platform = request.args.get("platform", "bluesky").strip().lower()
    query_type = request.args.get("type", "distribution").strip().lower()
    scope = request.args.get("scope", "").strip().lower() or None


    try:
        if query_type not in QUERY_TYPES:
            allowed = ", ".join(sorted(QUERY_TYPES))
            return jsonify({"error": f"type must be one of: {allowed}"}), 400

        index = sentiment_index(platform)
        es = es_client()
        query = build_query(platform, scope)

        if query_type == "distribution":
            data = sentiment_distribution(es, index, query)
        else:
            data = sentiment_score_distribution(es, index, query)

        return jsonify({"platform": platform, "type": query_type, "scope": scope, "data": data})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": " ".join(str(exc).split())[:500]}), 500
