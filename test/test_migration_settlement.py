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
    fake_exceptions = types.ModuleType("elasticsearch8.exceptions")
    sys.modules.setdefault("elasticsearch8", fake_elasticsearch)
    sys.modules.setdefault("elasticsearch8.exceptions", fake_exceptions)


def install_flask_stub():
    fake_flask = types.ModuleType("flask")
    fake_flask.request = types.SimpleNamespace(args={})
    fake_flask.jsonify = lambda x: x
    sys.modules.setdefault("flask", fake_flask)


def load_backend_module(filename):
    path = os.path.join(BACKEND_DIR, filename)
    name = filename.replace(".py", "")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_function_module(module_name):
    path = os.path.join(FUNCTION_DIR, f"{module_name}.py")
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


install_elasticsearch_stub()
install_flask_stub()

analysis = load_backend_module("abs_migration_outcomes.py")
api = load_function_module("migration_settlement_api")

DATA_FILE = os.path.join(ROOT_DIR, "data", "migration_settlement", "MSODC01_2025.xlsx")


def test_to_float_valid():
    assert analysis.to_float(79482.0) == 79482.0


def test_to_float_np_and_na_return_none():
    assert analysis.to_float("np") is None
    assert analysis.to_float("na") is None


def test_to_float_none_returns_none():
    assert analysis.to_float(None) is None



def test_is_visa_stream_recognises_all_streams():
    assert analysis.is_visa_stream("Permanent Skilled migrants") is True
    assert analysis.is_visa_stream("Permanent Humanitarian migrants") is True
    assert analysis.is_visa_stream("Total population") is True
    assert analysis.is_visa_stream("Decile 1") is False


def test_is_footer_recognises_footer_rows():
    assert analysis.is_footer("Source: ABS") is True
    assert analysis.is_footer("Note: data not available") is True
    assert analysis.is_footer("Permanent Skilled migrants") is False



def test_parse_table_3a_returns_records_with_correct_structure():
    records = analysis.parse_table_3a(DATA_FILE)
    assert len(records) > 0
    record = records[0]
    assert record["dataset"] == "economic_participation"
    assert record["year"] == "2022-23"
    assert "visa_stream" in record
    assert "indicator" in record
    assert "value" in record
    assert "measure" in record


def test_parse_table_3a_has_unemployment_indicator():
    records = analysis.parse_table_3a(DATA_FILE)
    indicators = [r["indicator"] for r in records]
    assert any("unemployment" in i.lower() for i in indicators)


def test_parse_table_3b_skilled_total_income():
    records = analysis.parse_table_3b(DATA_FILE)
    match = [
        r for r in records
        if r["visa_stream"] == "Permanent Skilled migrants"
        and r["arrival_group"] == "Total"
        and r["indicator"] == "Total income (including government payments)"
    ]
    assert len(match) == 1
    assert match[0]["value"] == 79442.0


def test_parse_table_3b_humanitarian_total_income():
    records = analysis.parse_table_3b(DATA_FILE)
    match = [
        r for r in records
        if r["visa_stream"] == "Permanent Humanitarian migrants"
        and r["arrival_group"] == "Total"
        and r["indicator"] == "Total income (including government payments)"
    ]
    assert len(match) == 1
    assert match[0]["value"] == 39423.0


def test_parse_table_3b_total_population_only_has_total_arrival():
    records = analysis.parse_table_3b(DATA_FILE)
    pop = [r for r in records if r["visa_stream"] == "Total population"]
    assert all(r["arrival_group"] == "Total" for r in pop)



def test_parse_table_3c_has_both_years_and_only_deciles():
    records = analysis.parse_table_3c_from_raw(DATA_FILE)
    years = {r["year"] for r in records}
    indicators = {r["indicator"] for r in records}
    assert "2021" in years
    assert "2016" in years
    assert all(i.startswith("Decile") for i in indicators)
    assert "Total" not in indicators


def test_parse_table_3c_total_population_only_total_arrival():
    records = analysis.parse_table_3c_from_raw(DATA_FILE)
    pop = [r for r in records if r["visa_stream"] == "Total population"]
    assert all(r["arrival_group"] == "Total" for r in pop)



def test_api_main_returns_data(monkeypatch):
    class FakeES:
        def ping(self):
            return True

        def search(self, index, body):
            return {
                "hits": {
                    "hits": [
                        {"_source": {"dataset": "median_income", "value": 79442.0}}
                    ]
                }
            }

    monkeypatch.setattr(api, "get_es_client", lambda: FakeES())
    import flask
    fake_request = types.SimpleNamespace(args={"dataset": "median_income"})
    monkeypatch.setattr(flask, "request", fake_request)
    monkeypatch.setattr(api, "request", fake_request)

    result = api.main()
    assert result["total"] == 1
    assert result["data"][0]["dataset"] == "median_income"


def test_api_main_returns_500_on_es_failure(monkeypatch):
    class FakeES:
        def ping(self):
            return True

        def search(self, index, body):
            raise RuntimeError("ES error")

    monkeypatch.setattr(api, "get_es_client", lambda: FakeES())
    import flask
    fake_request = types.SimpleNamespace(args={})
    monkeypatch.setattr(flask, "request", fake_request)
    monkeypatch.setattr(api, "request", fake_request)

    result, status_code = api.main()
    assert status_code == 500
    assert "error" in result