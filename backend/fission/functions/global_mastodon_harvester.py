# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

import re
import html
from datetime import datetime, timezone
import time
import os
from pathlib import Path
import requests
from elasticsearch8 import Elasticsearch
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

servers = ["https://mastodon.social"]

keyword = [
    "immigration", "immigrant", "immigrants","migration", "migrant", "migrants","international student", "international students", "skilled migration","permanent residency", "permanent resident", "permanent residents",
]



HASHTAGS = {
    "australiaimmigration",
    "movetoaustralia",
    "livinginaustralia",
    "newtoaustralia",
    "immigration",
    "migration",
    "skilledmigration",
    "immigrants",
    "permanentresidency",
    "immigrant",
    "migrants",
}

SEARCH_QUERIES = [
    "immigration",
    "migration",
    "skilled migration",
    "permanent residency",
    "immigrants",
    "immigrant",
    "migrants"

]

ES_HOST = "https://elasticsearch-es-http.elastic.svc.cluster.local:9200"
ES_INDEX = "mastodon_posts"
SECRET_DATA_DIR = Path("/secrets/default/shared-secrets")
SHARED_DATA_CONFIG_DIR = Path("/configs/default/shared-data")


def read_setting(key, default=None):
    value = os.environ.get(key)
    if value is not None:
        return value.strip()

    for candidate in (SECRET_DATA_DIR / key, SHARED_DATA_CONFIG_DIR / key):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8").strip()

    return default


def elastic_search_client():
    username = read_setting("ES_USERNAME")
    password = read_setting("ES_PASSWORD")
    if not username or not password:
        raise RuntimeError("Missing Elasticsearch credentials: ES_USERNAME and ES_PASSWORD")

    return Elasticsearch(ES_HOST, basic_auth=(username, password), verify_certs=False)


def get_token(instance):
    key = "MASTODON_TOKEN_" + instance.replace(".", "_").upper()
    return read_setting(key)


def clean(text):
    text = re.sub(r"<[^>]+>", "", text or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def get_matches(text, keywords):
    lower = (text or "").lower()
    return [kw for kw in keywords if re.search(rf"\b{re.escape(kw.lower())}\b", lower)]


def check_if_relevant(text):
    return bool(get_matches(text, keyword))


def convert_to_db_format(status, instance, cleaned_text=None):
    if cleaned_text is None:
        cleaned_text = clean(status.get("content", ""))
    matched = get_matches(cleaned_text, keyword)
    return {
        "post_id": f"mastodon:{instance}:{status.get('id')}",
        "platform": "mastodon",
        "is_processed": False,
        "raw_payload": status,
        "created_at": status.get("created_at"),
        "collected_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
        "username": status.get("account", {}).get("acct"),
        "text": cleaned_text,
        "cleaned_text": cleaned_text,
        "url": status.get("url"),
        "engagement": {
            "likes": status.get("favourites_count", 0),
            "replies": status.get("replies_count", 0),
        },
        "harvest_metadata": {
            "harvester_name": "global_mastodon_harvester",
            "topic": "immigration",
            "matched_keywords": matched,
        },
        "raw_payload": status,
        "is_processed": False,
    }

def fetch_hashtag(server_url, tag, limit=40, pages=15):
    all_statuses = []
    max_id = None

    for _ in range(pages):
        params = {"limit": limit}
        if max_id:
            params["max_id"] = max_id

        resp = requests.get(f"{server_url}/api/v1/timelines/tag/{tag}",params=params,timeout=15,)
        resp.raise_for_status()

        statuses = resp.json()
        if not statuses:
            break

        new_max_id = statuses[-1]["id"]
        if new_max_id == max_id:
            break

        all_statuses.extend(statuses)
        max_id = new_max_id

    return all_statuses


def fetch_public(server_url, token=None,limit=40, pages=10):
    all_statuses = []
    max_id = None
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    for _ in range(pages):
        params = {"limit": limit, "local": "true"}
        if max_id:
            params["max_id"] = max_id

        resp = requests.get(
            f"{server_url}/api/v1/timelines/public",params=params,timeout=15,headers=headers
        )
        resp.raise_for_status()

        statuses = resp.json()
        if not statuses:
            break

        new_max_id = statuses[-1]["id"]
        if new_max_id == max_id:
            break

        all_statuses.extend(statuses)
        max_id = new_max_id

    return all_statuses


def fetch_search(server_url, query, token, limit=40, pages=15):
    all_statuses = []
    max_id = None
    headers = {"Authorization": f"Bearer {token}"}

    for _ in range(pages):
        params = {"q": query, "type": "statuses", "limit": limit}
        if max_id:
            params["max_id"] = max_id

        resp = requests.get(
            f"{server_url}/api/v2/search",
            params=params,
            headers=headers,
            timeout=15,
        )
        resp.raise_for_status()

        data = resp.json()
        statuses = data.get("statuses", [])
        if not statuses:
            break

        new_max_id = statuses[-1]["id"]
        if new_max_id == max_id:
            break

        all_statuses.extend(statuses)
        max_id = new_max_id

    return all_statuses


def process_server(server_url):
    server = server_url.replace("https://", "").replace("http://", "")
    docs = []
    token = get_token(server)
    for tag in HASHTAGS:
        try:
            statuses = fetch_hashtag(server_url, tag)
            for status in statuses:
                if status.get("reblog"):
                    continue
                cleaned = clean(status.get("content", ""))
                if check_if_relevant(cleaned):
                    docs.append(convert_to_db_format(status, server, cleaned_text=cleaned))
        except Exception as e:
            print(f"Failed on {server_url} tag #{tag}: {e}")
        time.sleep(1.5)    

    try:
        statuses = fetch_public(server_url,token=token)
        for status in statuses:
            if status.get("reblog"):
                continue
            cleaned = clean(status.get("content", ""))
            if check_if_relevant(cleaned):
                docs.append(convert_to_db_format(status, server, cleaned_text=cleaned))
    except Exception as e:
        print(f"Failed on {server_url} public: {e}")
    time.sleep(1.5)
   
    if token:
        for query in SEARCH_QUERIES:
            try:
                statuses = fetch_search(server_url, query, token)
                for status in statuses:
                    if status.get("reblog"):
                        continue
                    cleaned = clean(status.get("content", ""))
                    docs.append(convert_to_db_format(status, server, cleaned_text=cleaned))
            except Exception as e:
                print(f"Failed on {server_url} search '{query}': {e}")
            time.sleep(1.5)
    else:
        print(f"No token for {server}, skipping search API")
        
    return docs


def harvest():
    all_docs = []
    for server_url in servers:
        try:
            docs = process_server(server_url)
            all_docs.extend(docs)
            print(f"Harvested {len(docs)} posts from {server_url}")
        except Exception as e:
            print(f"Failed on {server_url}: {e}")

    return all_docs


def insert_document(es, doc):
    try:
        es.index(index=ES_INDEX, id=doc["post_id"], document=doc)
        return True
    except Exception as e:
        print(f"Failed to insert document - {doc['post_id']}: {e}")
        return False


def insert_all_docs(es, documents):
    success = sum(insert_document(es, doc) for doc in documents)
    print(f"Inserted {success}/{len(documents)} documents")


def main():
    docs = harvest()
    print(f"Total documents collected  {len(docs)}")

    if docs:
        es = elastic_search_client()
        insert_all_docs(es, docs)

    return "OK", 200
