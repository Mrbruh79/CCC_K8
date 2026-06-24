# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

import html
import json
import os
import random
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import requests
import urllib3
from elasticsearch8 import Elasticsearch

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

PUBLIC_BSKY_SEARCH_URL = "https://public.api.bsky.app/xrpc/app.bsky.feed.searchPosts"
BSKY_APPVIEW_PROXY = "did:web:api.bsky.app#bsky_appview"
BSKY_PDS_URL_DEFAULT = "https://bsky.social"
USER_AGENT = "comp90024-harvester/0.1"
ES_HOST_DEFAULT = "https://elasticsearch-es-http.elastic.svc.cluster.local:9200"
BLUESKY_POSTS_INDEX = "bluesky_posts"
CHECKPOINT_INDEX = "harvester_checkpoints"
SECRET_DATA_DIR = Path("/secrets/default/shared-secrets")
SHARED_DATA_CONFIG_DIR = Path("/configs/default/shared-data")
TRANSIENT_BSKY_STATUS_CODES = {429, 500, 502, 503, 504}


def read_bool(key: str, default: bool) -> bool:
    value = mount(key)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def read_int(key: str, default: int) -> int:
    value = mount(key)
    if value is None or value == "":
        return default
    return int(value)


def read_float(key: str, default: float) -> float:
    value = mount(key)
    if value is None or value == "":
        return default
    return float(value)


def mount(key: str, default: Optional[str] = None) -> Optional[str]:
    environment = os.environ.get(key)
    if environment is not None:
        return environment.strip()

    preferred_candidates = (SECRET_DATA_DIR / key, SHARED_DATA_CONFIG_DIR / key)
    for candidate in preferred_candidates:
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8").strip()

    for root in (Path("/secrets/default"), Path("/configs/default")):
        if not root.exists():
            continue

        for candidate in root.glob(f"*/{key}"):
            if candidate in preferred_candidates:
                continue
            if candidate.is_file():
                return candidate.read_text(encoding="utf-8").strip()

    return default


def required(key: str) -> str:
    value = mount(key)
    if not value:
        raise RuntimeError(f"Missing required config value: {key}")
    return value


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def get_date(value: str) -> datetime:
    value = value.strip()
    if len(value) == 10:
        return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
    if value.endswith("Z"):
        value = value.replace("Z", "+00:00")
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def process_tweet(raw_text: str) -> List[str]:
    values: List[str] = []
    for line in raw_text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            values.append(line)
    return values


def clean_text(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def matched_keywords(text: str, keywords: Iterable[str]) -> List[str]:
    lower = (text or "").lower()
    found = []
    for keyword in keywords:
        keyword = keyword.strip().lower()
        if keyword and keyword in lower:
            found.append(keyword)
    return sorted(set(found))


def post_web_url(post: Dict[str, Any]) -> Optional[str]:
    uri = post.get("uri")
    handle = (post.get("author") or {}).get("handle")
    if not uri or not handle:
        return None
    rkey = uri.split("/")[-1]
    return f"https://bsky.app/profile/{handle}/post/{rkey}"


def elasti() -> Elasticsearch:
    es_host = mount("ES_HOST", ES_HOST_DEFAULT)
    username = required("ES_USERNAME")
    password = required("ES_PASSWORD")

    return Elasticsearch(
        es_host,
        basic_auth=(username, password),
        verify_certs=False,
        request_timeout=30,
        max_retries=3,
        retry_on_timeout=True,
    )


def lang_filter(base_query: str) -> tuple[str, Optional[str]]:
    match = re.search(r"(?:^|\s)lang:([A-Za-z0-9-]+)(?=\s|$)", base_query)
    if not match:
        return base_query.strip(), None

    query = (base_query[:match.start()] + " " + base_query[match.end():]).strip()
    query = re.sub(r"\s+", " ", query)
    return query, match.group(1)


def session() -> Optional[str]:
    identifier = mount("BSKY_IDENTIFIER")
    password = mount("BSKY_APP_PASSWORD")
    if not identifier or not password:
        if read_bool("BSKY_AUTH_REQUIRED", True):
            raise RuntimeError(
                "Missing Bluesky auth config. Set BSKY_IDENTIFIER and BSKY_APP_PASSWORD "
                "in the shared-data Fission/Kubernetes configmap, or set BSKY_AUTH_REQUIRED=false."
            )
        return None

    pds_url = mount("BSKY_PDS_URL", BSKY_PDS_URL_DEFAULT).rstrip("/")
    response = requests.post(
        f"{pds_url}/xrpc/com.atproto.server.createSession",
        json={
            "identifier": identifier,
            "password": password,
        },
        headers={
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        timeout=30,
    )

    if response.status_code >= 400:
        raise RuntimeError(f"Bluesky auth error {response.status_code}: {response.text[:500]}")

    token = response.json().get("accessJwt")
    if not token:
        raise RuntimeError("Bluesky auth response did not include accessJwt")
    return token


def bluesky_search_url(auth_token: Optional[str]) -> str:
    if auth_token:
        pds_url = mount("BSKY_PDS_URL", BSKY_PDS_URL_DEFAULT).rstrip("/")
        return f"{pds_url}/xrpc/app.bsky.feed.searchPosts"
    return mount("BSKY_SEARCH_URL", PUBLIC_BSKY_SEARCH_URL)


def request_bluesky_page(
    url: str,
    params: Dict[str, Any],
    headers: Dict[str, str],
) -> requests.Response:
    max_retries = max(0, read_int("SEARCH_MAX_RETRIES", 5))
    base_delay_seconds = max(0.0, read_float("SEARCH_RETRY_BASE_DELAY_SECONDS", 2.0))

    for attempt in range(max_retries + 1):
        response = requests.get(
            url,
            params=params,
            headers=headers,
            timeout=30,
        )

        if response.status_code not in TRANSIENT_BSKY_STATUS_CODES:
            return response

        if attempt >= max_retries:
            return response

        retry_after = response.headers.get("Retry-After")
        if retry_after:
            delay = float(retry_after)
        else:
            delay = base_delay_seconds * (2 ** attempt) + random.uniform(0, 1)
        time.sleep(delay)

    return response


def search_bluesky(
    base_query: str,
    since: datetime,
    until: datetime,
    limit: int,
    auth_token: Optional[str],
) -> Dict[str, Any]:
    headers = {
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"
        headers["atproto-proxy"] = mount("BSKY_APPVIEW_PROXY", BSKY_APPVIEW_PROXY)

    query, post_lang = lang_filter(base_query)
    max_pages = max(1, read_int("SEARCH_MAX_PAGES", 10))
    page_delay_seconds = max(0.0, read_float("SEARCH_PAGE_DELAY_SECONDS", 0.2))
    search_url = bluesky_search_url(auth_token)

    all_posts: List[Dict[str, Any]] = []
    cursor = None
    hits_total = None
    pages_fetched = 0

    for _ in range(max_pages):
        params = {
            "q": query,
            "sort": "latest",
            "limit": limit,
            "since": iso_z(since),
            "until": iso_z(until),
        }
        if post_lang:
            params["lang"] = post_lang
        if cursor:
            params["cursor"] = cursor

        response = request_bluesky_page(search_url, params, headers)

        if response.status_code == 429:
            raise RuntimeError("Bluesky API rate-limited this request: HTTP 429")
        if response.status_code >= 400:
            raise RuntimeError(f"Bluesky API error {response.status_code}: {response.text[:500]}")

        data = response.json()
        posts = data.get("posts", [])
        all_posts.extend(posts)
        cursor = data.get("cursor")
        hits_total = data.get("hitsTotal", hits_total)
        pages_fetched += 1

        if not posts or not cursor:
            break
        if page_delay_seconds:
            time.sleep(page_delay_seconds)

    return {
        "posts": all_posts,
        "pages_fetched": pages_fetched,
        "has_more": bool(cursor),
        "hits_total": hits_total,
    }


def transform_post(
    post: Dict[str, Any],
    harvester_name: str,
    topic: str,
    keyword_list: List[str],
) -> Optional[Dict[str, Any]]:
    record = post.get("record") or {}
    author = post.get("author") or {}

    post_id = post.get("uri")
    text = record.get("text") or ""
    created_at = record.get("createdAt")

    if not post_id or not created_at:
        return None

    cleaned = clean_text(text)

    return {
        "post_id": post_id,
        "platform": "bluesky",
        "is_processed": False,
        "raw_payload": post,

        "created_at": created_at,
        "collected_at": iso_z(utc_now()),

        "username": author.get("handle"),

        "text": cleaned,
        "cleaned_text": cleaned,

        "url": post_web_url(post),

        "engagement": {
            "likes": int(post.get("likeCount") or 0),
            "replies": int(post.get("replyCount") or 0),
        },

        "harvest_metadata": {
            "harvester_name": harvester_name,
            "topic": topic,
            "matched_keywords": matched_keywords(cleaned, keyword_list),
        },
    }


def index_posts(
    es: Elasticsearch,
    posts: List[Dict[str, Any]],
    harvester_name: str,
    topic: str,
    keyword_list: List[str],
) -> int:
    indexed = 0
    for post in posts:
        doc = transform_post(post, harvester_name, topic, keyword_list)
        if not doc:
            continue

        es.index(index=BLUESKY_POSTS_INDEX, id=doc["post_id"], document=doc)
        indexed += 1

    return indexed


def chk(es: Elasticsearch, harvester_name: str) -> Optional[datetime]:
    try:
        result = es.get(index=CHECKPOINT_INDEX, id=harvester_name)
        value = (result.get("_source") or {}).get("next_since")
        if value:
            return get_date(value)
    except Exception:
        return None
    return None


def save_chk(es: Elasticsearch, harvester_name: str, next_since: datetime, complete: bool) -> None:
    es.index(
        index=CHECKPOINT_INDEX,
        id=harvester_name,
        document={
            "harvester_name": harvester_name,
            "next_since": iso_z(next_since),
            "complete": complete,
            "updated_at": iso_z(utc_now()),
        },
    )


def run_current(
    es: Elasticsearch,
    harvester_name: str,
    topic: str,
    queries: List[str],
    keywords: List[str],
    auth_token: Optional[str],
) -> Dict[str, Any]:
    lookback_minutes = int(mount("LOOKBACK_MINUTES", "45"))
    limit = int(mount("LIMIT", "100"))

    until = utc_now()
    since = until - timedelta(minutes=lookback_minutes)

    total_indexed = 0
    details = []

    for base_query in queries:
        search_result = search_bluesky(base_query, since, until, limit, auth_token)
        posts = search_result["posts"]
        indexed = index_posts(es, posts, harvester_name, topic, keywords)

        total_indexed += indexed
        details.append({
            "query": base_query,
            "returned": len(posts),
            "indexed": indexed,
            "pages_fetched": search_result["pages_fetched"],
            "has_more": search_result["has_more"],
            "hits_total": search_result["hits_total"],
        })

    return {
        "mode": "rolling",
        "harvester_name": harvester_name,
        "since": iso_z(since),
        "until": iso_z(until),
        "indexed": total_indexed,
        "details": details,
    }


def run_oneshot(
    es: Elasticsearch,
    harvester_name: str,
    topic: str,
    queries: List[str],
    keywords: List[str],
    auth_token: Optional[str],
) -> Dict[str, Any]:
    limit = int(mount("LIMIT", "100"))
    window_days = int(mount("HISTORICAL_WINDOW_DAYS", "14"))
    max_windows = read_int("HISTORICAL_MAX_WINDOWS", 0)
    max_runtime_seconds = read_int("HISTORICAL_MAX_RUNTIME_SECONDS", 540)

    hard_start = get_date(mount("HISTORICAL_START_DATE", "2021-01-01"))
    hard_end_raw = mount("HISTORICAL_END_DATE", "")
    hard_end = get_date(hard_end_raw) if hard_end_raw else utc_now()

    checkpoint = chk(es, harvester_name)
    since = max(checkpoint, hard_start) if checkpoint else hard_start
    started_at = time.monotonic()

    if since >= hard_end:
        save_chk(es, harvester_name, hard_end, complete=True)
        return {
            "mode": "historical",
            "harvester_name": harvester_name,
            "complete": True,
            "message": "Historical backfill has reached end date.",
        }

    until = min(since + timedelta(days=window_days), hard_end)

    total_indexed = 0
    details = []
    windows_processed = 0
    stopped_reason = None
    query_delay_seconds = max(0.0, read_float("HISTORICAL_QUERY_DELAY_SECONDS", 0.5))

    while since < hard_end:
        until = min(since + timedelta(days=window_days), hard_end)

        for base_query in queries:
            detail = {
                "query": base_query,
                "since": iso_z(since),
                "until": iso_z(until),
                "returned": 0,
                "indexed": 0,
                "pages_fetched": 0,
                "has_more": False,
                "hits_total": None,
            }

            try:
                search_result = search_bluesky(base_query, since, until, limit, auth_token)
                posts = search_result["posts"]
                indexed = index_posts(es, posts, harvester_name, topic, keywords)

                total_indexed += indexed
                detail.update({
                    "returned": len(posts),
                    "indexed": indexed,
                    "pages_fetched": search_result["pages_fetched"],
                    "has_more": search_result["has_more"],
                    "hits_total": search_result["hits_total"],
                })
            except Exception as exc:
                detail["error"] = str(exc)[:500]

            details.append(detail)

            if query_delay_seconds:
                time.sleep(query_delay_seconds)

        windows_processed += 1
        save_chk(es, harvester_name, until, until >= hard_end)
        since = until

        if since >= hard_end:
            break
        if max_windows and windows_processed >= max_windows:
            stopped_reason = "max_windows"
            break
        if max_runtime_seconds and time.monotonic() - started_at >= max_runtime_seconds:
            stopped_reason = "max_runtime_seconds"
            break

    complete = since >= hard_end
    save_chk(es, harvester_name, until, complete)

    return {
        "mode": "historical",
        "harvester_name": harvester_name,
        "next_since": iso_z(since),
        "until": iso_z(until),
        "complete": complete,
        "windows_processed": windows_processed,
        "stopped_reason": stopped_reason,
        "indexed": total_indexed,
        "details": details,
    }


def main():
    harvester_name = required("HARVESTER_NAME")
    topic = mount("TOPIC", "immigration")
    mode = mount("MODE", "rolling").lower()

    queries = process_tweet(required("QUERIES"))

    raw_keywords = mount(
        "KEYWORDS",
        "immigration,immigrant,immigrants,migrant,migrants,refugee,refugees,asylum seeker,visa,australia,aus,aussie,aussies",
    )
    keywords = [k.strip() for k in raw_keywords.split(",") if k.strip()]

    es = elasti()
    auth_token = session()

    if mode == "rolling":
        result = run_current(es, harvester_name, topic, queries, keywords, auth_token)
    elif mode == "historical":
        result = run_oneshot(es, harvester_name, topic, queries, keywords, auth_token)
    else:
        raise RuntimeError(f"Unknown MODE: {mode}")

    output = json.dumps(result, indent=2)
    print(output)
    return output
