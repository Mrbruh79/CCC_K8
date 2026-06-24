# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))
from backend.fission.functions.mastodon_harvester import (clean,get_matches,check_if_relevant,convert_to_db_format,process_server,keyword)

def test_clean_text_processing():
    assert clean("<p>International students</p>") == "International students"



def test_get_matches_for_immigrations_words():
    matches = get_matches("immigration is excessive", keyword)
    assert "immigration" in matches


def test_get_matches_no_match():
    assert get_matches("The weather is soooo good today", keyword) == []


def test_check_if_relevant_both():
    assert check_if_relevant("immigration is excessive in australia") is True


def test_check_if_relevant_missing_country_keyword():
    assert check_if_relevant("The weather is soooo good today") is False


def test_check_if_relevant_missing_immigration_keyword():
    assert check_if_relevant("australia is such a lovely place") is False


def test_check_if_relevant_empty():
    assert check_if_relevant("") is False


def test_convert_to_db_format():
    raw = {
        "id": "123",
        "created_at": "2026-05-08T10:00:00.000Z",
        "url": "https://aus.social/@user/123",
        "content": "<p>Immigration is exploding in Australia</p>",
        "account": {"acct": "dummyuser"},
        "favourites_count": 5,
        "replies_count": 3,
    }

    doc = convert_to_db_format(raw, "aus.social")

    assert doc["post_id"] == "mastodon:aus.social:123"
    assert doc["platform"] == "mastodon"
    assert doc["username"] == "dummyuser"
    assert doc["cleaned_text"] == "Immigration is exploding in Australia"
    assert doc["engagement"]["likes"] == 5
    assert doc["engagement"]["replies"] == 3
    assert doc["harvest_metadata"]["topic"] == "immigration"
    assert "immigration" in doc["harvest_metadata"]["matched_keywords"]



def test_process_server_filters_working(requests_mock):
    requests_mock.get(
        "https://aus.social/api/v1/timelines/public",
        json=[
            {
                "id": "1",
                "content": "<p>Australia won the cricket</p>",
                "created_at": "2026-05-07T10:00:00.000Z",
                "url": "https://aus.social/@user/1",
                "account": {"acct": "user1"},
                "favourites_count": 0,
                "replies_count": 0,

            }
        ],
    )
    docs = process_server("https://aus.social")
    assert docs == []


def test_process_server_keeps_relevant(requests_mock):
    requests_mock.get("https://aus.social/api/v1/timelines/public", json=[
            {
                "id": "2",
                "content": "<p>Immigration is rising in Australia</p>",
                "created_at": "2026-05-07T10:00:00.000Z",
                "url": "https://aus.social/@user/2",
                "account": {"acct": "user2"},
                "favourites_count": 5,
                "replies_count": 1,
            }
        ],
    )
    docs = process_server("https://aus.social")
    assert len(docs) == 1
    assert docs[0]["post_id"] == "mastodon:aus.social:2"