# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

import importlib.util
import os
import sys
import types

import pytest


ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

FUNCTION_DIR = os.path.join(ROOT_DIR, "backend", "fission", "functions")


class FakeApiError(Exception):
    def __init__(self, status_code=None):
        super().__init__(status_code)
        self.status_code = status_code


class FakeConflictError(FakeApiError):
    pass

def install_elasticsearch_stub():


    fake_elasticsearch = types.ModuleType("elasticsearch8")
    fake_elasticsearch.Elasticsearch = object

    fake_elasticsearch.helpers = types.SimpleNamespace(
        bulk=lambda *args, **kwargs: None,
        scan=lambda *args, **kwargs: iter(()),
        streaming_bulk=lambda *args, **kwargs: iter(()),
    )

    fake_exceptions = types.ModuleType("elasticsearch8.exceptions")
    fake_exceptions.ApiError = FakeApiError
    fake_exceptions.ConflictError = FakeConflictError

    sys.modules["elasticsearch8"] = fake_elasticsearch
    sys.modules["elasticsearch8.exceptions"] = fake_exceptions


def install_flask_stub():

    fake_flask = types.ModuleType("flask")
    fake_flask.request = types.SimpleNamespace(args={})
    fake_flask.jsonify = lambda payload: payload
    sys.modules["flask"] = fake_flask


def load_function_module(module_name, directory=FUNCTION_DIR):

    path = os.path.join(directory, f"{module_name}.py")
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)

    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


install_elasticsearch_stub()
install_flask_stub()

sentiment_enrich = load_function_module("sentiment_enrich")
sentiment_analyze = load_function_module("sentiment_analyze")
sentiment_api = load_function_module("sentiment_api")


def write_sentiment_config(directory, **overrides):

    values = {
        "ES_HOST": "https://elasticsearch.example:9200",
        "SOURCE_TARGET_INDEX_PAIRS": "bluesky_posts:bluesky_posts_sentiment,mastodon_posts:mastodon_posts_sentiment",
        "TEXT_FIELDS": "cleaned_text",
        "SENTIMENT_ANALYZE_URL": "http://router.fission.svc.cluster.local/sentiment-analyze",
        "BATCH_SIZE": "20000",
        "ANALYZE_BATCH_SIZE": "200",
        "ANALYZE_PARALLELISM": "50",
        "SOURCE_CANDIDATE_SIZE": "10000",
        "SOURCE_SCAN_ALL": "true",
        "ENABLE_MAX_SOURCE_SCAN": "false",
        "MAX_SOURCE_SCAN": "10000",
        "SOURCE_SCAN_BATCH_SIZE": "2000",
        "REQUEST_TIMEOUT_SECONDS": "1800",
    }
    values.update(overrides)

    for name, value in values.items():
        if value is None:
            continue
        (directory / name).write_text(value, encoding="utf-8")

def test_settings_requires_index_pairs(monkeypatch, tmp_path):

    monkeypatch.setattr(sentiment_enrich, "CONFIG_DIRS", (tmp_path,))
    write_sentiment_config(tmp_path, SOURCE_TARGET_INDEX_PAIRS=None)

    with pytest.raises(RuntimeError, match="SOURCE_TARGET_INDEX_PAIRS"):
        sentiment_enrich.settings()


def test_settings_requires_es_host(monkeypatch, tmp_path):

    monkeypatch.setattr(sentiment_enrich, "CONFIG_DIRS", (tmp_path,))
    write_sentiment_config(tmp_path, ES_HOST=None)

    with pytest.raises(RuntimeError, match="ES_HOST"):
        sentiment_enrich.settings()


def test_settings_reads_index_pairs_from_configmap(monkeypatch, tmp_path):

    monkeypatch.setattr(sentiment_enrich, "CONFIG_DIRS", (tmp_path,))
    write_sentiment_config(tmp_path)

    cfg = sentiment_enrich.settings()

    assert cfg["es_host"] == "https://elasticsearch.example:9200"
    assert cfg["index_pairs"] == [
        ("bluesky_posts", "bluesky_posts_sentiment"),
        ("mastodon_posts", "mastodon_posts_sentiment"),
    ]
    assert cfg["text_field"] == "cleaned_text"
    assert cfg["analyze_url"] == "http://router.fission.svc.cluster.local/sentiment-analyze"
    assert cfg["batch_size"] == 20000
    assert cfg["analyze_batch_size"] == 200
    assert cfg["analyze_parallelism"] == 50
    assert cfg["candidate_size"] == 10000
    assert cfg["scan_all"] is True
    assert cfg["max_scan"] is None
    assert cfg["scan_batch_size"] == 2000
    assert cfg["timeout"] == 1800


def test_settings_enables_max_scan_when_flag_is_true(monkeypatch, tmp_path):

    monkeypatch.setattr(sentiment_enrich, "CONFIG_DIRS", (tmp_path,))
    write_sentiment_config(tmp_path, ENABLE_MAX_SOURCE_SCAN="true", MAX_SOURCE_SCAN="123")

    cfg = sentiment_enrich.settings()

    assert cfg["max_scan"] == 123


def test_claim_creates_compact_placeholder():

    class FakeES:
        def __init__(self):
            self.calls = []

        def index(self, **kwargs):
            self.calls.append(kwargs)

    es = FakeES()
    hit = {
        "_id": "source-1",
        "_source": {
            "post_id": "mastodon:aus.social:123",
            "cleaned_text": " Visa delays are frustrating. ",
            "harvest_metadata": {"harvester_name": "mastodon_harvester"},
        },
    }

    item, status = sentiment_enrich.claim(
        es,
        "mastodon_posts",
        "mastodon_posts_sentiment",
        hit,
        "cleaned_text",
    )

    assert status == "claimed"
    assert item == {
        "index": "mastodon_posts_sentiment",
        "id": "mastodon:aus.social:123",
        "text": "Visa delays are frustrating.",
        "post_id": "mastodon:aus.social:123",
    }

    assert es.calls[0]["index"] == "mastodon_posts_sentiment"
    assert es.calls[0]["id"] == "mastodon:aus.social:123"
    assert es.calls[0]["op_type"] == "create"
    assert es.calls[0]["document"]["harvester_name"] == "mastodon_harvester"
    assert es.calls[0]["document"]["cleaned_text"] == "Visa delays are frustrating."
    assert es.calls[0]["document"]["sentiment_status"] == "processing"


def test_claim_falls_back_to_source_based_id_when_post_id_is_missing():
    class FakeES:
        def __init__(self):
            self.calls = []

        def index(self, **kwargs):
            self.calls.append(kwargs)

    es = FakeES()
    hit = {
        "_id": "source-1",
        "_source": {
            "cleaned_text": " Migration policy update ",
            "harvest_metadata": {"harvester_name": "bsky_harvester"},
        },
    }

    item, status = sentiment_enrich.claim(
        es,
        "bluesky_posts",
        "bluesky_posts_sentiment",
        hit,
        "cleaned_text",
    )

    assert status == "claimed"
    assert item == {
        "index": "bluesky_posts_sentiment",
        "id": "bluesky_posts__source-1",
        "text": "Migration policy update",
        "post_id": None,
    }
    assert es.calls[0]["id"] == "bluesky_posts__source-1"
    assert es.calls[0]["document"]["post_id"] == "bluesky_posts__source-1"


def test_claim_skips_empty_cleaned_text():
    class FakeES:
        def index(self, **kwargs):
            raise AssertionError("empty text should not be indexed")

    item, status = sentiment_enrich.claim(
        FakeES(),
        "bluesky_posts",
        "bluesky_posts_sentiment",
        {"_id": "source-1", "_source": {"cleaned_text": "   "}},
        "cleaned_text",
    )

    assert item is None
    assert status == "no_text"


def test_analyze_posts_to_sentiment_service(monkeypatch):
    class FakeResponse:
        """Fake HTTP response with the two methods analyze() uses."""

        def raise_for_status(self):
            pass

        def json(self):
            return {
                "results": [
                    {"label": "positive", "score": 0.8},
                    {"label": "negative", "score": 0.6},
                ]
            }

    def fake_post(url, json, timeout):
        # Verify request shape before returning a fake analyzer response.
        assert url == "http://router.fission.svc.cluster.local/sentiment-analyze"
        assert json == {"texts": ["I love Melbourne", "Visa delays are frustrating"]}
        assert timeout == 120
        return FakeResponse()

    monkeypatch.setattr(sentiment_enrich.requests, "post", fake_post)

    # Result order should match claim order exactly.
    results = sentiment_enrich.analyze(
        [
            {"text": "I love Melbourne"},
            {"text": "Visa delays are frustrating"},
        ],
        "http://router.fission.svc.cluster.local/sentiment-analyze",
        120,
    )

    assert results == [
        {"label": "positive", "score": 0.8},
        {"label": "negative", "score": 0.6},
    ]


def test_analyze_splits_claims_into_parallel_batches(monkeypatch):
    calls = []

    class FakeResponse:
        """Fake response that turns each requested text into one result."""

        def __init__(self, texts):
            self.texts = texts

        def raise_for_status(self):
            pass

        def json(self):
            return {
                "results": [
                    {"label": "neutral", "score": float(text.rsplit("-", 1)[1]) / 10}
                    for text in self.texts
                ]
            }

    def fake_post(url, json, timeout):
        assert url == "http://router.fission.svc.cluster.local/sentiment-analyze"
        assert timeout == 120
        texts = list(json["texts"])
        calls.append(tuple(texts))
        return FakeResponse(texts)

    monkeypatch.setattr(sentiment_enrich.requests, "post", fake_post)

    results = sentiment_enrich.analyze(
        [{"text": f"text-{index}"} for index in range(5)],
        "http://router.fission.svc.cluster.local/sentiment-analyze",
        120,
        batch_size=2,
        parallelism=3,
    )

    assert sorted(calls) == [
        ("text-0", "text-1"),
        ("text-2", "text-3"),
        ("text-4",),
    ]
    assert results == [
        {"label": "neutral", "score": 0.0},
        {"label": "neutral", "score": 0.1},
        {"label": "neutral", "score": 0.2},
        {"label": "neutral", "score": 0.3},
        {"label": "neutral", "score": 0.4},
    ]


def test_get_texts_cleans_valid_request_payload():

    texts = sentiment_analyze.get_texts({"texts": [" I love Melbourne ", " Visa delays "]})

    assert texts == ["I love Melbourne", "Visa delays"]


def test_get_texts_rejects_missing_texts_list():

    with pytest.raises(ValueError):
        sentiment_analyze.get_texts({"text": "I love Melbourne"})


def test_classify_uses_vader_thresholds(monkeypatch):

    class FakeAnalyzer:

        def polarity_scores(self, text):
            scores = {
                "positive": 0.7,
                "neutral": 0.0,
                "negative": -0.6,
            }
            return {"compound": scores[text]}

    monkeypatch.setattr(sentiment_analyze, "ANALYZER", FakeAnalyzer())
    monkeypatch.setattr(sentiment_analyze, "LOAD_ERROR", None)

    assert sentiment_analyze.classify("positive") == {"label": "positive", "score": 0.7}
    assert sentiment_analyze.classify("neutral") == {"label": "neutral", "score": 0.0}
    assert sentiment_analyze.classify("negative") == {"label": "negative", "score": 0.6}


def test_sentiment_api_resolves_supported_platforms():

    assert sentiment_api.sentiment_index("bluesky") == "bluesky_posts_sentiment"
    assert sentiment_api.sentiment_index("mastodon") == "mastodon_posts_sentiment"

    with pytest.raises(ValueError):
        sentiment_api.sentiment_index("twitter")


def test_sentiment_api_distribution_aggregation():
    query = sentiment_api.build_query("bluesky", None)

    class FakeES:
        def search(self, index, body):
            assert index == "bluesky_posts_sentiment"
            
            assert body["query"] == query
            return {
                "aggregations": {
                    "by_label": {
                        "buckets": [
                            {"key": "positive", "doc_count": 7},
                            {"key": "negative", "doc_count": 3},
                        ]
                    }
                }
            }

    assert sentiment_api.sentiment_distribution(FakeES(), "bluesky_posts_sentiment", query) == {
        "positive": 7,
        "negative": 3,
    }


def test_sentiment_api_score_distribution_aggregation():

    query = sentiment_api.build_query("bluesky", None)
    class FakeES:
        def search(self, index, body):
            assert index == "mastodon_posts_sentiment"
            assert body["query"] == query
            assert "score_ranges" in body["aggs"]["by_label"]["aggs"]
            return {
                "aggregations": {
                    "by_label": {
                        "buckets": [
                            {
                                "key": "neutral",
                                "score_ranges": {
                                    "buckets": [
                                        {"key": 0.0, "doc_count": 4},
                                        {"key": 0.1, "doc_count": 2},
                                    ]
                                },
                            }
                        ]
                    }
                }
            }

    assert sentiment_api.sentiment_score_distribution(FakeES(), "mastodon_posts_sentiment", query) == {
        "neutral": [
            {"score_range": 0.0, "count": 4},
            {"score_range": 0.1, "count": 2},
        ]
    }
