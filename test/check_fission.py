# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

import ast
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
errors = []


def bad(msg):
    errors.append(msg)


def text(path):
    return (ROOT / path).read_text(encoding="utf-8")


def json_file(path):
    with (ROOT / path).open(encoding="utf-8") as f:
        return json.load(f)


def compile_file(path):
    try:
        compile(text(path), path, "exec")
    except SyntaxError as exc:
        bad(f"{path}: compile failed: {exc}")


def parse_file(path):
    try:
        return ast.parse(text(path), filename=path)
    except Exception as exc:
        bad(f"{path}: parse failed: {exc}")
        return ast.Module(body=[], type_ignores=[])


def functions(path):
    tree = parse_file(path)
    return {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}


def local_name_clashes(path):
    tree = parse_file(path)
    builtins = {"dict", "list", "set", "tuple", "int", "float", "str", "bool", "sum", "len", "max", "min"}

    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef):
            continue

        assigned = set()
        called = set()

        for child in ast.walk(node):
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                assigned.add(child.id)
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Name):
                called.add(child.func.id)

        clash = (assigned & called) - builtins
        if clash:
            bad(f"{path}:{node.lineno}: local name reused as function call: {sorted(clash)}")


def check_python():
    expected = {
        "backend/fission/functions/bluesky_harvester.py": {
            "main",
            "run_current",
            "run_oneshot",
            "search_bluesky",
            "transform_post",
            "index_posts",
        },
    }

    for path, names in expected.items():
        compile_file(path)
        missing = names - functions(path)
        if missing:
            bad(f"{path}: missing functions {sorted(missing)}")
        local_name_clashes(path)

    sentiment_api_path = "backend/fission/functions/sentiment_api.py"
    compile_file(sentiment_api_path)
    sentiment_api_functions = functions(sentiment_api_path)
    required = {
        "main",
        "read_config",
        "es_client",
        "sentiment_index",
        "sentiment_distribution",
        "sentiment_score_distribution",
    }
    missing = required - sentiment_api_functions
    if missing:
        bad(f"{sentiment_api_path}: missing functions {sorted(missing)}")

    removed = {"mount", "get_es_client", "get_index", "sentiment_over_time"}
    present = removed & sentiment_api_functions
    if present:
        bad(f"{sentiment_api_path}: old sentiment API helpers should be removed {sorted(present)}")

    body = text(sentiment_api_path)
    if "over_time" in body:
        bad(f"{sentiment_api_path}: over_time query should not be exposed")
    local_name_clashes(sentiment_api_path)

def mapping_body(path, index_name=None):
    doc = json_file(path)
    if "mappings" in doc:
        return doc
    if index_name and index_name in doc and "mappings" in doc[index_name]:
        return doc[index_name]
    bad(f"{path}: missing mappings block")
    return {"mappings": {"properties": {}}}


def check_common_mapping(path, index_name=None):
    doc = mapping_body(path, index_name)
    props = doc.get("mappings", {}).get("properties", {})
    required = [
        "post_id",
        "platform",
        "is_processed",
        "created_at",
        "collected_at",
        "username",
        "text",
        "cleaned_text",
        "url",
        "raw_payload",
        "engagement",
        "harvest_metadata",
    ]

    for field in required:
        if field not in props:
            bad(f"{path}: missing mapping field {field}")

    return props


def check_bluesky_mapping(path):
    props = check_common_mapping(path, "bluesky_posts")
    raw_payload = props.get("raw_payload", {})
    expected = {"type": "object", "enabled": True, "dynamic": True}
    for key, value in expected.items():
        if raw_payload.get(key) != value:
            bad(f"{path}: raw_payload.{key} is {raw_payload.get(key)!r}, expected {value!r}")


def check_mastodon_mapping(path):
    props = check_common_mapping(path, "mastodon_posts")
    raw_payload = props.get("raw_payload", {})
    if raw_payload.get("enabled") is False:
        bad(f"{path}: raw_payload must be indexed")

    raw_props = raw_payload.get("properties", {})
    for field in ["account", "content", "created_at", "emojis", "media_attachments", "url"]:
        if field not in raw_props:
            bad(f"{path}: raw_payload missing {field}")

    account = raw_props.get("account", {}).get("properties", {})
    for field in ["acct", "avatar", "display_name", "emojis", "url", "username"]:
        if field not in account:
            bad(f"{path}: raw_payload.account missing {field}")


def check_mappings():
    check_bluesky_mapping("database/mappings/bluesky_posts.json")
    check_mastodon_mapping("database/mappings/mastodon_posts.json")


def check_index_script(path, index_name, mapping_name, allow_delete=False, exported_mapping=False):
    if not (ROOT / path).is_file():
        bad(f"{path}: missing")
        return

    body = text(path)
    checks = {
        f"../mappings/{mapping_name}": "mapping file",
        f'${{es_url}}/{index_name}': "index url",
        "auth_args=()": "optional auth args",
        "ES_USER and ES_PASSWORD must be set together": "paired auth guard",
    }
    for needle, name in checks.items():
        if needle not in body:
            bad(f"{path}: missing {name}")

    if not allow_delete and "XDELETE" in body:
        bad(f"{path}: create script should not delete an index")

    if exported_mapping and f".{index_name}" not in body:
        bad(f"{path}: exported mapping wrapper is not handled")


def check_specs():
    bluesky_specs = [
        "backend/fission/specs/function-bsky-aus-historical.yaml",
        "backend/fission/specs/function-bsky-aus-rolling.yaml",
        "backend/fission/specs/function-bsky-global-historical.yaml",
        "backend/fission/specs/function-bsky-global-rolling.yaml",
    ]

    for path in bluesky_specs:
        spec = text(path)
        if "./functions/bluesky_harvester.py" not in spec:
            bad(f"{path}: missing Bluesky source include")
        if "functionName: bluesky_harvester.main" not in spec:
            bad(f"{path}: missing Bluesky entrypoint")
        if "name: shared-data" not in spec:
            bad(f"{path}: missing shared-data configmap")
        if "name: harvester-es-credentials" not in spec:
            bad(f"{path}: missing Elasticsearch secret")

    old_timers = [
        "backend/fission/specs/timetrigger-bsky-global-historical-timer.yaml",
        "backend/fission/specs/timetrigger-bsky-aus-historical-timer.yaml",
    ]
    for path in old_timers:
        if (ROOT / path).exists():
            bad(f"{path}: historical timer should not be committed")


def check_files():
    check_index_script(
        "database/index_creation_scripts/create_bluesky_posts.sh",
        "bluesky_posts",
        "bluesky_posts.json",
    )
    check_index_script(
        "database/index_creation_scripts/recreate_bluesky_posts.sh",
        "bluesky_posts",
        "bluesky_posts.json",
        allow_delete=True,
    )
    check_index_script(
        "database/index_creation_scripts/create_mastodon_posts.sh",
        "mastodon_posts",
        "mastodon_posts.json",
        exported_mapping=True,
    )


def check_no_repo_credentials():
    paths = sorted(ROOT.glob("database/index_creation_scripts/*.sh"))
    blocked = ["elastic" + ":" + "elastic"]
    for path in paths:
        body = path.read_text(encoding="utf-8")
        for value in blocked:
            if value in body:
                bad(f"{path.relative_to(ROOT)}: contains credential default {value}")


def check_bluesky_code():
    path = "backend/fission/functions/bluesky_harvester.py"
    body = text(path)
    required = [
        'BLUESKY_POSTS_INDEX = "bluesky_posts"',
        "app.bsky.feed.searchPosts",
        "BSKY_IDENTIFIER",
        "BSKY_APP_PASSWORD",
        '"is_processed": False',
        '"raw_payload": post',
        '"cleaned_text": cleaned',
    ]
    for needle in required:
        if needle not in body:
            bad(f"{path}: missing {needle}")

    if '"raw_posts"' in body or "'raw_posts'" in body:
        bad(f"{path}: should not write Bluesky data to raw_posts")


def main():
    check_python()
    check_bluesky_code()
    check_mappings()
    check_specs()
    check_files()
    check_no_repo_credentials()

    if errors:
        for msg in errors:
            print(f"FAIL {msg}")
        return 1

    print("fission checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
