# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

import json
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

import requests
import urllib3
from elasticsearch8 import Elasticsearch, helpers
from elasticsearch8.exceptions import ApiError, ConflictError


# The cluster uses an internal HTTPS Elasticsearch endpoint with self-signed certs.
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# set the config file direction.
SECRET_DATA_DIR = Path("/secrets/default/shared-secrets")
SHARED_DATA_CONFIG_DIR = Path("/configs/default/shared-data")
SENTIMENT_CONFIG_DIR = Path("/configs/default/sentiment-enrich-config")
CONFIG_DIRS = (SECRET_DATA_DIR, SHARED_DATA_CONFIG_DIR, SENTIMENT_CONFIG_DIR)

TARGET_MAPPING: Dict[str, Any] = {
    "settings": {"index": {"number_of_shards": 3, "number_of_replicas": 1}},
    "mappings": {
        # Disable dynamic mapping so source-only fields are not copied in.
        "dynamic": False,
        "properties": {
            "post_id": {"type": "keyword"},
            "harvester_name": {"type": "keyword"},
            "cleaned_text": {"type": "text"},
            "sentiment_status": {"type": "keyword"},
            "sentiment_label": {"type": "keyword"},
            "sentiment_score": {"type": "float"},
            "processed_at": {"type": "date"},
            "processing_started_at": {"type": "date"},
            "sentiment_error": {"type": "text"},
        },
    },
}

# the helper function which is helpful to show the time and help to debug or develop
def now_z() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

# load and convert the config value from the mounted configmap.
def required_config(name: str, kind: str = "str") -> Any:
    for config_dir in CONFIG_DIRS:
        candidate = config_dir / name
        if candidate.is_file():
            raw = candidate.read_text(encoding="utf-8").strip()
            if not raw:
                break

            if kind == "str":
                return raw
            if kind == "int":
                try:
                    value = int(raw)
                except ValueError as exc:
                    raise RuntimeError(f"Invalid integer config value: {name}") from exc
                if value <= 0:
                    raise RuntimeError(f"Config value must be a positive integer: {name}")
                return value
            if kind == "bool":
                value = raw.lower()
                if value in {"1", "true", "yes", "y", "on"}:
                    return True
                if value in {"0", "false", "no", "n", "off"}:
                    return False
                raise RuntimeError(f"Invalid boolean config value: {name}")

            raise RuntimeError(f"Unsupported config type: {kind}")
            break
    raise RuntimeError(f"Missing required config value: {name}")

# this is the helper function to parse the config value of SOURCE_TARGET_INDEX_PAIRS in the config map, which is a comma-separated list of source:target index pairs.
def parse_pairs(raw: str) -> List[Tuple[str, str]]:
    pairs = []
    for item in raw.split(","):
        if not item.strip():
            continue

        # Each non-empty item must map exactly one source index to one target.
        source, target = [part.strip() for part in item.split(":", 1)]
        pairs.append((source, target))
    return pairs

# this is the main function using the required_config helperto read the config value and return a dict which will be used in the later function.
def settings() -> Dict[str, Any]:

    return {
        # This project reads source posts and writes sentiment output in one ES cluster.
        "es_host": required_config("ES_HOST"),
        # Required comma-separated source:target pairs, normally Bluesky + Mastodon.
        "index_pairs": parse_pairs(required_config("SOURCE_TARGET_INDEX_PAIRS")),
        # The target schema stores one text value, so only the first field is used.
        "text_field": required_config("TEXT_FIELDS").split(",")[0].strip(),
        # Internal Fission router URL for sentiment_analyze.py.
        "analyze_url": required_config("SENTIMENT_ANALYZE_URL"),
        # Per source index, stop once this many new posts are claimed.
        "batch_size": required_config("BATCH_SIZE", "int"),
        # Split one claimed batch into smaller analyzer requests so newdeploy
        # sentiment-analyze pods can process multiple requests in parallel.
        "analyze_batch_size": required_config("ANALYZE_BATCH_SIZE", "int"),
        "analyze_parallelism": required_config("ANALYZE_PARALLELISM", "int"),
        # Always check a recent sorted window first so fresh posts are processed quickly.
        "candidate_size": required_config("SOURCE_CANDIDATE_SIZE", "int"),
        # Deep scan lets the same function do historical backfill work.
        "scan_all": required_config("SOURCE_SCAN_ALL", "bool"),
        # Optional hard cap for one run. The boolean flag decides whether it is active.
        "max_scan": required_config("MAX_SOURCE_SCAN", "int") if required_config("ENABLE_MAX_SOURCE_SCAN", "bool") else None,
        "scan_batch_size": required_config("SOURCE_SCAN_BATCH_SIZE", "int"),
        "timeout": required_config("REQUEST_TIMEOUT_SECONDS", "int"),
    }

# Connect to the Elasticsearch cluster using the credentials from the config map. 
# The function reads the ES_USERNAME and ES_PASSWORD from the config map and returns an Elasticsearch client instance.
def es_client(host: str) -> Elasticsearch:
    return Elasticsearch(
        host,
        basic_auth=(required_config("ES_USERNAME"), required_config("ES_PASSWORD")),
        verify_certs=False,
        request_timeout=60,
    )

def ensure_index(es: Elasticsearch, index: str) -> None:
    # If it already exists, ensure it has the required fields in its mapping. 
    if es.indices.exists(index=index):
        ensure_mapping_fields(es, index, TARGET_MAPPING["mappings"]["properties"])
        return
    # if the target index does not exist, create it with the correct mapping. 
    try:
        es.indices.create(index=index, settings=TARGET_MAPPING["settings"], mappings=TARGET_MAPPING["mappings"])
    except ApiError as exc:
        
        # A concurrent timer invocation may create the index first then report 400 error; ignore that race as the index is already created.
        # 
        if getattr(exc, "status_code", None) != 400:
            raise

# If the index already exists, ensure it has the required fields in its mapping. 
# This is great because we can update the mapping instead of deleting and recreating the index
def ensure_mapping_fields(es: Elasticsearch, index: str, required_properties: Dict[str, Any]) -> None:

    current = es.indices.get_mapping(index=index)
    index_mapping = current.get(index, {}).get("mappings", {}).get("properties", {})
    #construct a dict of missing fields by comparing the required properties with the current mapping properties.
    missing = {
        field: definition
        for field, definition in required_properties.items()
        if field not in index_mapping
    }
    if missing:
        es.indices.put_mapping(index=index, properties=missing)


def candidate_stream(es: Elasticsearch, index: str, cfg: Dict[str, Any]):
    query = {"exists": {"field": cfg["text_field"]}}
    result = es.search(index=index, query=query, size=cfg["candidate_size"])
    # this will be a list of document in the source index.
    recent = list(result.get("hits", {}).get("hits", []))
    seen_ids = set()
    # so here one hit is just one document in recent. 
    # and will return an iterator of documents in the source index
    for hit in recent:
        seen_ids.add(hit.get("_id"))
        yield hit

    if not cfg["scan_all"]:
        return

    # For backfill task, continue through older documents using the scroll helper.
    # Already-yielded recent IDs are skipped to avoid duplicate claim attempts.
    query = {"query": {"exists": {"field": cfg["text_field"]}}}
    for hit in helpers.scan(
        es,
        index=index,
        query=query,
        size=cfg["scan_batch_size"],
        scroll="5m",
        preserve_order=False,
    ):
        if hit.get("_id") not in seen_ids:
            yield hit

# extract the harvester name from the source document's metadata.
def harvester_name(source: Dict[str, Any]) -> Optional[str]:
    metadata = source.get("harvest_metadata")
    if not isinstance(metadata, dict):
        return None

    value = metadata.get("harvester_name")
    if value is None or not str(value).strip():
        return None
    return str(value).strip()

# what it does is to claim one document place in the target index so that if another invocation of the enrichment function tries to claim the same source document, 
# it will see that the target document already exists and skip it.
def claim(
    es: Elasticsearch,
    source_index: str,
    target_index: str,
    hit: Dict[str, Any],
    text_field: str,
) -> Tuple[Optional[Dict[str, Any]], str]:

    source_id = str(hit.get("_id", ""))
    source = hit.get("_source") or {}
    text = source.get(text_field)
    if not isinstance(text, str) or not text.strip():
        # Keep empty or malformed text out of the target sentiment index.
        return None, "no_text"

    # get the post id
    post_id = source.get("post_id")
    if post_id is not None and str(post_id).strip():
        doc_id = str(post_id).strip()
        post_id = doc_id
    else:
        doc_id = f"{source_index}__{source_id}"
        post_id = None

    # Store a small placeholder first. The later analyzer result updates this
    document = {
        "post_id": post_id or doc_id,
        "harvester_name": harvester_name(source),
        "cleaned_text": text.strip(),
        "sentiment_status": "processing",
        "sentiment_error": None,
        "processing_started_at": now_z(),
    }

    # op_type=create is the deduplication lock.
    try:
        es.index(index=target_index, id=doc_id, document=document, op_type="create")
    except ConflictError:
        return None, "existing"
    except ApiError as exc:
        if getattr(exc, "status_code", None) == 409:
            return None, "existing"
        raise

    # Keep only the small amount of state needed for the later update call.
    return {"index": target_index, "id": doc_id, "text": text.strip(), "post_id": post_id}, "claimed"

# it takes in a sequence of claimed documents from the last function claim() and return an iterator of batched documents.
def claim_batches(
    claims: Sequence[Dict[str, Any]],
    batch_size: int,
) -> Iterator[Tuple[int, Sequence[Dict[str, Any]]]]:

    safe_size = max(1, int(batch_size))
    for offset in range(0, len(claims), safe_size):
        yield offset, claims[offset : offset + safe_size]


# post the http request to the sentiment analyzer function. validate the returns from the analyzer and format them into a clean list
def analyze_batch(claims: Sequence[Dict[str, Any]], url: str, timeout: int) -> List[Dict[str, Any]]:

    response = requests.post(url, json={"texts": [item["text"] for item in claims]}, timeout=timeout)
    response.raise_for_status()

    results = response.json().get("results")
    if not isinstance(results, list) or len(results) != len(claims):
        raise ValueError("sentiment-analyze returned an invalid result count")

    clean_results = []
    for item in results:
        # Normalize labels to lowercase and reject anything outside the target schema.
        label = str(item.get("label", "")).strip().lower()
        score = float(item.get("score"))
        if label not in {"positive", "neutral", "negative"} or not math.isfinite(score):
            raise ValueError("sentiment-analyze returned an invalid label or score")
        clean_results.append({"label": label, "score": score})
    return clean_results

# this is the general control function which calls the analyze_batch and claim_batches to run the analysis
def analyze(
    claims: Sequence[Dict[str, Any]],
    url: str,
    timeout: int,
    batch_size: int = 100,
    parallelism: int = 5,
) -> List[Dict[str, Any]]:

    if not claims:
        return []

    batches = list(claim_batches(claims, batch_size))
    if len(batches) == 1 or parallelism <= 1:
        return analyze_batch(claims, url, timeout)

    results_by_offset: Dict[int, List[Dict[str, Any]]] = {}
    max_workers = min(max(1, int(parallelism)), len(batches))

    # parallelism with threads
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(analyze_batch, batch, url, timeout): offset
            for offset, batch in batches
        }
        for future in as_completed(futures):
            offset = futures[future]
            results_by_offset[offset] = future.result()
    # Reassemble results in the original claim order based on batch offsets.
    results: List[Dict[str, Any]] = []
    for offset, _batch in batches:
        results.extend(results_by_offset[offset])
    return results

# this is the helper function to do the bulk update to the target index after we get the analysis result
# the mark_done and mark_failed functions will call this bottom-level function to update the target documents
def bulk_update(es: Elasticsearch, claims: Sequence[Dict[str, Any]], docs: Sequence[Dict[str, Any]]) -> None:
    # Each update targets the placeholder document created during claim().
    actions = [
        {"_op_type": "update", "_index": claim["index"], "_id": claim["id"], "doc": doc}
        for claim, doc in zip(claims, docs)
    ]
    if actions:
        helpers.bulk(es, actions, raise_on_error=True)

# After processing, update the target documents with the analyzer results or error state.
def mark_done(es: Elasticsearch, claims: Sequence[Dict[str, Any]], results: Sequence[Dict[str, Any]]) -> None:
    processed_at = now_z()
    docs = [
        {
            "sentiment_status": "done",
            "sentiment_label": result["label"],
            "sentiment_score": result["score"],
            "sentiment_error": None,
            "processed_at": processed_at,
        }
        for result in results
    ]
    bulk_update(es, claims, docs)

# If the analyzer call or any part of the processing fails, mark the claimed documents with failed
def mark_failed(es: Elasticsearch, claims: Sequence[Dict[str, Any]], error: str) -> None:
    processed_at = now_z()
    docs = [
        {
            "sentiment_status": "failed",
            "sentiment_error": error[:500],
            "processed_at": processed_at,
        }
        for _ in claims
    ]
    bulk_update(es, claims, docs)



# linking the worker functions together, this is the main function to process one source-target index pair.
# giving a whole workflow of claiming, analyzing, and marking done or failed for one source-target pair, and return a summary
def process_pair(
    es: Elasticsearch,
    source: str,
    target: str,
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    max_scan = cfg["max_scan"]

    summary = {
        "status": "ok",
        "source_index": source,
        "target_index": target,
        "source_total": max_scan,
        "scan_limit": max_scan,
        "candidates_found": 0,
        "claimed": 0,
        "skipped_existing": 0,
        "skipped_no_text": 0,
        "processed": 0,
        "failed": 0,
    }
    claims: List[Dict[str, Any]] = []

    try:
        ensure_index(es, target)

        # scan the source index and return all the post with text field.
        for hit in candidate_stream(es, source, cfg):
            summary["candidates_found"] += 1

            # Stop once this invocation has enough work to send to the analyzer.
            if len(claims) >= cfg["batch_size"]:
                break
            # when we want to inspect a small window without scanning the whole index.
            if max_scan is not None and summary["candidates_found"] > max_scan:
                break
            
            # item is either None or the dict with the claim doc info
            # status is either "claimed", "existing", or "no_text"
            item, status = claim(es, source, target, hit, cfg["text_field"])
            if status == "claimed" and item:
                claims.append(item)
            elif status == "existing":
                summary["skipped_existing"] += 1
            elif status == "no_text":
                summary["skipped_no_text"] += 1

        summary["claimed"] = len(claims)
        if not claims:
            summary["message"] = "no new unprocessed posts"
            return summary

        # Only call the analyzer after all claims for this source index are made.
        results = analyze(
            claims,
            cfg["analyze_url"],
            cfg["timeout"],
            cfg["analyze_batch_size"],
            cfg["analyze_parallelism"],
        )
        mark_done(es, claims, results)
        summary["processed"] = len(results)
        return summary
    except Exception as exc:
        # If anything fails after claiming, the target docs are left in a visible
        # failed state rather than being deleted or silently retried.
        error = " ".join(str(exc).split())
        if claims:
            mark_failed(es, claims, error)
        summary.update({"status": "error", "failed": len(claims), "error": error[:500]})
        return summary


def run() -> Dict[str, Any]:
    cfg = settings()
    es = es_client(cfg["es_host"])
    # call the processing function for each source-target pair
    indices = [process_pair(es, source, target, cfg) for source, target in cfg["index_pairs"]]

    return {
        "status": "error" if any(item["status"] == "error" for item in indices) else "ok",
        "es_host": cfg["es_host"],
        "indices": indices,
        "total_candidates_found": sum(item["candidates_found"] for item in indices),
        "total_claimed": sum(item["claimed"] for item in indices),
        "total_skipped_existing": sum(item["skipped_existing"] for item in indices),
        "total_processed": sum(item["processed"] for item in indices),
        "total_failed": sum(item["failed"] for item in indices),
    }


def main():
    result = run()
    return json.dumps(result), 500 if result["status"] == "error" else 200, {"Content-Type": "application/json"}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
