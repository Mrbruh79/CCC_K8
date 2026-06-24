# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

from datetime import datetime, timezone

import pytest

from backend.fission.functions import bluesky_harvester as bsky


def samp():
    return {
        "uri": "at://did:plc:abc/app.bsky.feed.post/3kxyz",
        "record": {
            "text": "Immigration in Australia https://example.com",
            "createdAt": "2026-05-08T10:00:00Z",
        },
        "author": {"handle": "person.bsky.social"},
        "likeCount": 5,
        "replyCount": 2,
        "embed": {
            "images": [
                {
                    "alt": "chart",
                    "fullsize": "https://cdn.example/image.jpg",
                }
            ]
        },
    }


def test_cleaning():
    assert bsky.clean_text("hello&nbsp; world https://example.com/x") == "hello world"


def test_parsing():
    raw = "\n# ignore this\nimmigration lang:en\n\nvisa australia lang:en\n"
    assert bsky.process_tweet(raw) == ["immigration lang:en", "visa australia lang:en"]


def test_filtering():
    query, lang = bsky.lang_filter("immigration australia lang:en")
    assert query == "immigration australia"
    assert lang == "en"


def test_transform(monkeypatch):
    monkeypatch.setattr(
        bsky,
        "utc_now",
        lambda: datetime(2026, 5, 9, 1, 2, 3, tzinfo=timezone.utc),
    )

    raw = samp()
    doc = bsky.transform_post(raw, "bsky-aus-rolling", "immigration-australia", ["immigration", "australia"])

    assert doc["post_id"] == raw["uri"]
    assert doc["platform"] == "bluesky"
    assert doc["is_processed"] is False
    assert doc["raw_payload"] == raw
    assert doc["cleaned_text"] == "Immigration in Australia"
    assert doc["text"] == "Immigration in Australia"
    assert doc["username"] == "person.bsky.social"
    assert doc["url"] == "https://bsky.app/profile/person.bsky.social/post/3kxyz"
    assert doc["engagement"] == {"likes": 5, "replies": 2}
    assert doc["collected_at"] == "2026-05-09T01:02:03Z"
    assert doc["harvest_metadata"]["harvester_name"] == "bsky-aus-rolling"
    assert doc["harvest_metadata"]["topic"] == "immigration-australia"
    assert doc["harvest_metadata"]["matched_keywords"] == ["australia", "immigration"]


def test_missed():
    assert bsky.transform_post({"record": {"text": "immigration"}}, "name", "topic", []) is None


class FakeES:
    def __init__(self):
        self.calls = []

    def index(self, **kwargs):
        self.calls.append(kwargs)


def test_writes():
    es = FakeES()
    count = bsky.index_posts(es, [samp(), {"record": {"text": "bad"}}], "bsky-global", "immigration", ["immigration"])

    assert count == 1
    assert len(es.calls) == 1
    assert es.calls[0]["index"] == bsky.BLUESKY_POSTS_INDEX
    assert es.calls[0]["id"] == samp()["uri"]
    assert es.calls[0]["document"]["raw_payload"]["embed"]["images"][0]["alt"] == "chart"


def test_creds(monkeypatch):
    monkeypatch.setattr(bsky, "mount", lambda key, default=None: "false" if key == "BSKY_AUTH_REQUIRED" else default)
    assert bsky.session() is None

