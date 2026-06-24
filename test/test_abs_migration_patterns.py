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
BACKEND_DIR = os.path.join(ROOT_DIR, "backend")
FUNCTION_DIR = os.path.join(ROOT_DIR, "backend", "fission", "functions")


def install_elasticsearch_stub():
    fake_elasticsearch = types.ModuleType("elasticsearch8")
    fake_elasticsearch.Elasticsearch = object
    fake_elasticsearch.helpers = types.SimpleNamespace(
        bulk=lambda *args, **kwargs: (0, []),
    )
    sys.modules.setdefault("elasticsearch8", fake_elasticsearch)


def install_flask_stub():
    fake_flask = types.ModuleType("flask")
    fake_flask.request = types.SimpleNamespace(args={})
    fake_flask.jsonify = lambda x: x
    sys.modules.setdefault("flask", fake_flask)


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


install_elasticsearch_stub()
install_flask_stub()

analysis = load_module(
    os.path.join(BACKEND_DIR, "abs_immigration_analysis.py"),
    "abs_immigration_analysis",
)

api = load_module(
    os.path.join(FUNCTION_DIR, "abs_migration_api.py"),
    "abs_migration_api",
)

DATA_FILE = os.path.join(
    ROOT_DIR,
    "data",
    "abs_immigration_stats",
    "34070DO002_202425.xlsx",
)


def require_data_file():
    if not os.path.exists(DATA_FILE):
        pytest.skip(f"ABS migration file not found: {DATA_FILE}")


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("  India   ", "India"),
        ("China (a)", "China"),
        ("New   Zealand", "New Zealand"),
        (None, None),
    ],
)
def test_clean_name(raw, expected):
    assert analysis.clean_name(raw) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("2024-25", ("2024-25", 2024, 2025)),
        ("2004-05", ("2004-05", 2004, 2005)),
        ("Total", (None, None, None)),
    ],
)
def test_parse_year(raw, expected):
    assert analysis.parse_year(raw) == expected


@pytest.mark.parametrize(
    "value, expected",
    [
        ("7103", True),
        (7103, True),
        ("India", False),
        (None, False),
    ],
)
def test_is_sacc_code(value, expected):
    assert analysis.is_sacc_code(value) is expected


@pytest.mark.parametrize(
    "value, expected",
    [
        (150, 150),
        (150.0, 150),
        ("150", 150),
        ("np", None),
        ("na", None),
        (None, None),
    ],
)
def test_to_int(value, expected):
    assert analysis.to_int(value) == expected


def test_footer_and_australian_origin_detection():
    assert analysis.is_footer("Source: ABS") is True
    assert analysis.is_footer("Note: data not available") is True
    assert analysis.is_footer("India") is False

    excluded = [
        "Australia",
        "Australian A T",
        "Aust E T, nec",
        "Norfolk Island",
        "Christmas Island",
        "Cocos (Keeling) Islands",
        "Total Australian-born",
        "Total",
    ]

    for country in excluded:
        assert analysis.is_excluded_australian_origin(country) is True

    assert analysis.is_excluded_australian_origin("India") is False


def test_get_record_type():
    assert analysis.get_record_type("7103", "India") == "country_of_birth"
    assert analysis.get_record_type(None, "Total overseas-born") == "total_overseas_born"

    assert analysis.get_record_type("1101", "Australia") is None
    assert analysis.get_record_type(None, "Total Australian-born") is None
    assert analysis.get_record_type(None, "Total") is None


def test_parse_migration_sheet_structure_and_exclusions():
    require_data_file()

    records = analysis.parse_migration_sheet(DATA_FILE, "Table 2.1", "Australia")

    assert len(records) > 0

    record = records[0]

    expected_keys = {
        "source",
        "dataset",
        "table",
        "state",
        "financial_year",
        "financial_year_start",
        "financial_year_end",
        "sacc_code",
        "country_of_birth",
        "record_type",
        "measure",
        "value",
    }

    assert expected_keys.issubset(record.keys())
    assert record["source"] == "ABS"
    assert record["dataset"] == "migration_arrivals_by_country_of_birth"
    assert record["measure"] == "arrivals_count"

    countries = {r["country_of_birth"] for r in records}

    assert "Australia" not in countries
    assert "Total Australian-born" not in countries
    assert "Total overseas-born" in countries


def test_parse_migration_sheet_has_recent_total():
    require_data_file()

    records = analysis.parse_migration_sheet(DATA_FILE, "Table 2.1", "Australia")

    matches = [
        r for r in records
        if r["record_type"] == "total_overseas_born"
        and r["financial_year"] == "2024-25"
    ]

    assert len(matches) == 1
    assert matches[0]["value"] > 0


def test_load_all_records_includes_expected_states():
    require_data_file()

    records = analysis.load_all_records()
    states = {r["state"] for r in records}

    expected_states = {
        "Australia",
        "New South Wales",
        "Victoria",
        "Queensland",
        "South Australia",
        "Western Australia",
        "Tasmania",
        "Northern Territory",
        "Australian Capital Territory",
    }

    assert expected_states.issubset(states)


def test_api_main_returns_data(monkeypatch):
    class FakeES:
        def search(self, index, body):
            assert index == "abs_migration_arrivals"

            return {
                "hits": {
                    "hits": [
                        {
                            "_source": {
                                "state": "Australia",
                                "record_type": "total_overseas_born",
                                "financial_year": "2024-25",
                                "value": 568000,
                            }
                        }
                    ]
                }
            }

    fake_request = types.SimpleNamespace(
        args={
            "record_type": "total_overseas_born",
            "state": "Australia",
            "size": "5",
        }
    )

    monkeypatch.setattr(api, "get_es_client", lambda: FakeES())
    monkeypatch.setattr(api, "request", fake_request)

    result = api.main()

    assert result["total"] == 1
    assert result["data"][0]["state"] == "Australia"
    assert result["data"][0]["record_type"] == "total_overseas_born"


def test_api_main_builds_filters_and_sort(monkeypatch):
    captured_body = {}

    class FakeES:
        def search(self, index, body):
            captured_body.update(body)
            return {"hits": {"hits": []}}

    fake_request = types.SimpleNamespace(
        args={
            "state": "Victoria",
            "record_type": "country_of_birth",
            "financial_year_start": "2024",
            "sort_by": "value",
            "order": "desc",
            "size": "10",
        }
    )

    monkeypatch.setattr(api, "get_es_client", lambda: FakeES())
    monkeypatch.setattr(api, "request", fake_request)

    result = api.main()

    assert result["total"] == 0
    assert captured_body["size"] == 10
    assert captured_body["sort"] == [{"value": {"order": "desc"}}]

    filters = captured_body["query"]["bool"]["filter"]

    assert {"term": {"state": "Victoria"}} in filters
    assert {"term": {"record_type": "country_of_birth"}} in filters
    assert {"term": {"financial_year_start": 2024}} in filters


def test_api_main_returns_500_on_es_failure(monkeypatch):
    class FakeES:
        def search(self, index, body):
            raise RuntimeError("ES error")

    fake_request = types.SimpleNamespace(args={})

    monkeypatch.setattr(api, "get_es_client", lambda: FakeES())
    monkeypatch.setattr(api, "request", fake_request)

    result, status_code = api.main()

    assert status_code == 500
    assert "error" in result