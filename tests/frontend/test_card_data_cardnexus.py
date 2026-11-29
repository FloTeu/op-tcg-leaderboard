from datetime import date

import pytest

from op_tcg.backend.etl.views import MANAGED_VIEWS
from op_tcg.backend.models.bq_enums import BQDataset
from op_tcg.backend.models.cardnexus import LatestCardNexusPrice, CardNexusPriceView, CardNexusSealedPriceView
from op_tcg.backend.models.cards import CardCurrency, ExtendedCardData
from op_tcg.frontend.utils import extract


def test_latest_card_nexus_price_model_addresses_managed_view():
    assert LatestCardNexusPrice.get_dataset_id() == BQDataset.CARDS
    assert (BQDataset.CARDS, LatestCardNexusPrice.__tablename__) in MANAGED_VIEWS


def test_extended_card_data_cardnexus_fields_default_to_none():
    card = ExtendedCardData.from_default({"release_set_name": "Romance Dawn"})
    assert card.cardnexus_cardmarket_eur is None
    assert card.cardnexus_tcgplayer_usd is None
    assert card.cardnexus_price_date is None
    assert card.cardnexus_tcgplayer_id is None
    assert card.cardnexus_cardmarket_id is None


def test_get_card_data_joins_cardnexus_prices(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "proj")
    queries: list[str] = []
    row = ExtendedCardData.from_default({
        "release_set_name": "Romance Dawn",
        "cardnexus_cardmarket_eur": 1.5, "cardnexus_tcgplayer_usd": 2.0,
        "cardnexus_price_date": date(2026, 11, 27),
        "cardnexus_tcgplayer_id": "685325", "cardnexus_cardmarket_id": "714443",
    }).model_dump()

    def fake_run_bq_query(query, ttl_hours=None):
        queries.append(query)
        return [row]

    monkeypatch.setattr(extract, "run_bq_query", fake_run_bq_query)
    cards = extract.get_card_data()

    assert "`proj.cards.latest_card_nexus_price`" in queries[0]
    assert cards[0].cardnexus_cardmarket_eur == 1.5
    assert cards[0].cardnexus_tcgplayer_usd == 2.0
    assert cards[0].cardnexus_price_date == date(2026, 11, 27)
    assert (cards[0].cardnexus_tcgplayer_id, cards[0].cardnexus_cardmarket_id) == ("685325", "714443")


def _capture_query(monkeypatch, rows):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "proj")
    queries: list[str] = []

    def fake_run_bq_query(query, ttl_hours=None):
        queries.append(query)
        return rows

    monkeypatch.setattr(extract, "run_bq_query", fake_run_bq_query)
    return queries


def test_cardnexus_price_view_model_addresses_managed_view():
    assert (BQDataset.CARDS, CardNexusPriceView.__tablename__) in MANAGED_VIEWS


def test_cardnexus_price_development_maps_marketplaces_to_currencies(monkeypatch):
    queries = _capture_query(monkeypatch, [
        {"marketplace": "cardmarket", "price_date": date(2026, 11, 24), "price": 1.5},
        {"marketplace": "cardmarket", "price_date": date(2026, 11, 27), "price": 1.75},
        {"marketplace": "tcgplayer", "price_date": date(2026, 11, 27), "price": 2.0},
    ])
    result = extract.get_cardnexus_price_development_data("OP01-025", days=30)

    assert result == {
        "eur": [{"date": "2026-11-24", "price": 1.5}, {"date": "2026-11-27", "price": 1.75}],
        "usd": [{"date": "2026-11-27", "price": 2.0}],
    }
    assert "`proj.cards.card_nexus_price_view`" in queries[0]
    assert "COALESCE(market_value, low)" in queries[0]
    assert "AND aa_version = 0" in queries[0]


def test_cardnexus_price_development_alt_art_filters(monkeypatch):
    queries = _capture_query(monkeypatch, [])
    extract.get_cardnexus_price_development_data("OP01-025", aa_version=2)
    extract.get_cardnexus_price_development_data("OP01-025", include_alt_art=True)
    assert "AND aa_version = 2" in queries[0]
    assert "aa_version" not in queries[1].split("WHERE", 1)[1]


def test_cardnexus_price_development_rejects_unsafe_card_id(monkeypatch):
    queries = _capture_query(monkeypatch, [])
    assert extract.get_cardnexus_price_development_data("OP01-025' OR '1'='1") == {"eur": [], "usd": []}
    assert queries == []


def test_cardnexus_sealed_price_view_model_addresses_managed_view():
    assert (BQDataset.SEALED, CardNexusSealedPriceView.__tablename__) in MANAGED_VIEWS


@pytest.mark.parametrize("currency, marketplace", [
    (CardCurrency.EURO, "cardmarket"), (CardCurrency.US_DOLLAR, "tcgplayer"),
])
def test_cardnexus_sealed_price_history_marketplace_follows_currency(monkeypatch, currency, marketplace):
    queries = _capture_query(monkeypatch, [
        {"price_date": date(2026, 11, 24), "price": 95.0},
        {"price_date": date(2026, 11, 27), "price": 99.5},
    ])
    result = extract.get_cardnexus_sealed_price_history("op01-romance-dawn-booster-box", currency, days=30)

    assert result == [{"date": "2026-11-24", "price": 95.0}, {"date": "2026-11-27", "price": 99.5}]
    assert "`proj.sealed.card_nexus_sealed_price_view`" in queries[0]
    assert "sealed_product_id = 'op01-romance-dawn-booster-box'" in queries[0]
    assert f"marketplace = '{marketplace}'" in queries[0]
    assert "COALESCE(market_value, low)" in queries[0]


def test_cardnexus_sealed_price_history_rejects_unsafe_product_id(monkeypatch):
    queries = _capture_query(monkeypatch, [])
    assert extract.get_cardnexus_sealed_price_history("x' OR '1'='1", CardCurrency.EURO) == []
    assert queries == []
