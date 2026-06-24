# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

import json
from typing import Any, Dict, List
from flask import request

ANALYZER = None
LOAD_ERROR = None
try:
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
    ANALYZER = SentimentIntensityAnalyzer()
except Exception as exc:
    LOAD_ERROR = exc

def compact_error(exc: Exception) -> str:
    return " ".join(str(exc).split())[:500]


def get_payload() -> Dict[str, Any]:
    # Prefer Flask's JSON parser so standard content-type handling is respected.
    payload = request.get_json(silent=True)
    if payload is not None:
        return payload

    # Fall back to raw body parsing for simple `fission fn test --body` calls.
    body = request.get_data(as_text=True)
    return json.loads(body) if body else {}


def get_texts(payload: Dict[str, Any]) -> List[str]:
    texts = payload.get("texts")
    # check
    if not isinstance(texts, list):
        raise ValueError("request body must contain a texts list")

    cleaned = []
    for index, text in enumerate(texts):
        # check
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"texts[{index}] must be a non-empty string")

        cleaned.append(text.strip())
    return cleaned


def classify(text: str) -> Dict[str, Any]:
    if ANALYZER is None:
        raise RuntimeError(f"sentiment analyzer failed to load: {compact_error(LOAD_ERROR)}")
    compound = float(ANALYZER.polarity_scores(text)["compound"])
    if compound >= 0.05:
        label = "positive"
    elif compound <= -0.05:
        label = "negative"
    else:
        label = "neutral"
    return {"label": label, "score": abs(compound)}


def main():
    try:
        # Validate first, then classify in the same order as the input texts.
        texts = get_texts(get_payload())

        # The `backend` field makes it clear which analyzer produced the results.
        response = {
            "backend": "vader",
            "results": [classify(text) for text in texts],
        }
        return json.dumps(response), 200, {"Content-Type": "application/json"}
    except ValueError as exc:
        # Bad request body: caller can fix this without changing the function.
        return json.dumps({"error": compact_error(exc)}), 400, {"Content-Type": "application/json"}
    except Exception as exc:
        # Runtime failure: dependency load issue, unexpected analyzer failure, etc.
        return json.dumps({"error": compact_error(exc)}), 500, {"Content-Type": "application/json"}
