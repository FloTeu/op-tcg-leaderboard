"""
Free-text values (ids, names, search terms) interpolated into BigQuery SQL must not be able to end their string literal.
"""
import pytest

from op_tcg.backend.models.cards import CardCurrency
from op_tcg.frontend.utils import extract
from op_tcg.frontend.utils.utils import bq_string_literal

# Ends the literal both with a quote and with a trailing backslash (which would escape a naively added closing quote)
PAYLOAD = "x\\' OR 1=1 --\\"


def test_bq_string_literal_escapes_backslash_quote_and_line_breaks():
    assert bq_string_literal("O'Neil") == "'O\\'Neil'"
    assert bq_string_literal("a\\") == "'a\\\\'"
    assert bq_string_literal("a\\'b") == "'a\\\\\\'b'"
    assert bq_string_literal("a\nb\rc") == "'a\\nb\\rc'"


def test_bq_string_literal_keeps_plain_values_unchanged():
    assert bq_string_literal("OP01-025") == "'OP01-025'"
    assert bq_string_literal("Bandai_Store Championship_DE_2026-11-27") == "'Bandai_Store Championship_DE_2026-11-27'"


@pytest.fixture
def queries(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "proj")
    captured: list[str] = []

    def fake_run_bq_query(query, ttl_hours=None):
        captured.append(query)
        return []

    monkeypatch.setattr(extract, "run_bq_query", fake_run_bq_query)
    return captured


@pytest.mark.parametrize("call", [
    lambda: extract.get_tournament_match_data(PAYLOAD),
    lambda: extract.get_card_price_development_data(PAYLOAD),
    lambda: extract.get_cardnexus_price_development_data(PAYLOAD),
    lambda: extract.get_sealed_product_price_history(PAYLOAD, CardCurrency.EURO),
    lambda: extract.get_cardnexus_sealed_price_history(PAYLOAD, CardCurrency.EURO),
    lambda: extract.get_watchlist_price_changes([(PAYLOAD, 0)]),
    lambda: extract.get_watchlist_aggregate_price_data([(PAYLOAD, 0, 2)]),
    lambda: extract.get_sealed_watchlist_aggregate_price_data([(PAYLOAD, PAYLOAD, 1)]),
    lambda: extract.get_top_current_prices(CardCurrency.EURO, 1, 10, 0.0, None, language=PAYLOAD),
], ids=[
    "tournament_match", "card_price_development", "cardnexus_price_development", "sealed_price_history",
    "cardnexus_sealed_price_history", "watchlist_price_changes", "watchlist_aggregate", "sealed_watchlist_aggregate",
    "top_current_prices_language",
])
def test_id_values_are_escaped(queries, call):
    call()
    assert any(bq_string_literal(PAYLOAD) in q for q in queries)
    assert not any(f"'{PAYLOAD}'" in q for q in queries)


@pytest.mark.parametrize("kwargs, expected", [
    ({"rarity": PAYLOAD}, bq_string_literal(PAYLOAD)),
    ({"artist": [PAYLOAD, "Oda"]}, f"IN ({bq_string_literal(PAYLOAD)}, 'Oda')"),
    # the search is split into whitespace-separated tokens, so use a single-token payload
    ({"query_text": "x\\'--\\"}, bq_string_literal("%x\\'--\\%")),
])
def test_price_change_filters_are_escaped(queries, kwargs, expected):
    extract.get_price_change_data(1, 30, CardCurrency.EURO, 0.0, None, 1, 10, **kwargs)
    assert expected in queries[0]


def test_top_current_prices_search_is_escaped(queries):
    extract.get_top_current_prices(CardCurrency.EURO, 1, 10, 0.0, None, query_text=PAYLOAD)
    assert bq_string_literal(f"%{PAYLOAD}%") in queries[0]
