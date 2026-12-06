import json
import re

import pytest
from fasthtml.common import to_xml

from op_tcg.backend.models.cards import CardCurrency
from op_tcg.frontend.components.prices import create_sealed_product_modal, sealed_product_tile
from op_tcg.frontend.utils import extract
from op_tcg.frontend.utils.charts import create_sealed_price_development_chart


def _capture_query(monkeypatch, rows):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "proj")
    queries: list[str] = []

    def fake_run_bq_query(query, ttl_hours=None):
        queries.append(query)
        return rows

    monkeypatch.setattr(extract, "run_bq_query", fake_run_bq_query)
    return queries


@pytest.mark.parametrize("currency, marketplace", [
    (CardCurrency.EURO, "cardmarket"), (CardCurrency.US_DOLLAR, "tcgplayer"),
])
def test_sealed_product_prices_join_latest_cardnexus_market_price(monkeypatch, currency, marketplace):
    queries = _capture_query(monkeypatch, [])
    extract.get_sealed_product_prices(currency)

    query = queries[0]
    assert "`proj.sealed.card_nexus_sealed_price_view`" in query
    assert f"marketplace = '{marketplace}'" in query
    assert "COALESCE(market_value, low)" in query
    assert "cn.market_price" in query
    # Matched on both product id and language, so EN and JP prints don't mix
    assert "p.id = cn.sealed_product_id" in query
    assert "p.language = cn.language" in query
    # Marketplace ids for direct product links
    assert "`proj.sealed.card_nexus_sealed_product_mapping`" in query
    assert "ids.cardmarket_id" in query and "ids.tcgplayer_id" in query
    assert "ids.cardnexus_product_id" in query


def _chart_config(chart: object) -> dict:
    html = to_xml(chart)
    match = re.search(r"createSealedPriceChart\(\{", html)
    assert match, "chart script not rendered"
    config, _ = json.JSONDecoder().raw_decode(html, match.end() - 1)
    return config


def test_sealed_chart_shows_only_market_lines_for_both_marketplaces():
    chart = create_sealed_price_development_chart(
        "c",
        {"from": [{"date": "2026-11-24", "price": 90.0}], "trend": [{"date": "2026-11-24", "price": 92.0}]},
        market_data={"eur": [{"date": "2026-11-25", "price": 98.0}],
                     "usd": [{"date": "2026-11-25", "price": 108.0}, {"date": "2026-11-27", "price": 109.0}]},
    )
    assert _chart_config(chart)["data"] == [
        {"date": "2026-11-25", "market_eur_price": 98.0, "market_usd_price": 108.0},
        # No Cardmarket price on this day: the last known one is carried forward
        {"date": "2026-11-27", "market_eur_price": 98.0, "market_usd_price": 109.0},
    ]


def test_sealed_chart_keeps_none_before_first_price_of_a_series():
    chart = create_sealed_price_development_chart(
        "c", {}, market_data={"eur": [{"date": "2026-11-27", "price": 98.0}],
                              "usd": [{"date": "2026-11-24", "price": 108.0}]},
    )
    assert _chart_config(chart)["data"] == [
        {"date": "2026-11-24", "market_eur_price": None, "market_usd_price": 108.0},
        {"date": "2026-11-27", "market_eur_price": 98.0, "market_usd_price": 108.0},
    ]


@pytest.mark.parametrize("market_data", [None, {"eur": [], "usd": []}])
def test_sealed_chart_without_market_data_shows_from_trend(market_data):
    chart = create_sealed_price_development_chart(
        "c", {"from": [{"date": "2026-11-24", "price": 90.0}], "trend": [{"date": "2026-11-24", "price": 92.0}]},
        market_data=market_data,
    )
    assert _chart_config(chart)["data"] == [{"date": "2026-11-24", "from_price": 90.0, "trend_price": 92.0}]


_ITEM = {
    "id": "op01-romance-dawn-booster-box", "name": "Romance Dawn Booster Box", "product_type": "Booster Box",
    "language": "en", "marketplace": "cardmarket", "url": "https://example.com",
    "from_price": 90.0, "trend_price": 92.5, "market_price": 98.25, "market_price_date": "2026-11-27",
    "cardmarket_id": "714443", "tcgplayer_id": "477176",
}


def test_sealed_tile_shows_market_price():
    html = to_xml(sealed_product_tile(_ITEM, "€"))
    assert "MARKET" in html
    assert "€98.25" in html


def test_sealed_tile_without_market_price_shows_dash():
    html = to_xml(sealed_product_tile({**_ITEM, "market_price": None}, "€"))
    assert "MARKET" in html
    assert "€98.25" not in html


def test_sealed_modal_shows_market_value_with_date(monkeypatch):
    # Without a media partner id there is no CardNexus marketplace button, so any mention would be the data source
    monkeypatch.delenv("CARDNEXUS_MEDIA_PARTNER_ID", raising=False)
    html = to_xml(create_sealed_product_modal(_ITEM, CardCurrency.EURO))
    assert "MARKET VALUE" in html
    assert "€98.25" in html
    assert "as of 2026-11-27" in html
    assert "CardNexus" not in html


def test_sealed_tile_does_not_mention_data_source():
    assert "CardNexus" not in to_xml(sealed_product_tile(_ITEM, "€"))


def test_sealed_modal_links_to_cardmarket_and_tcgplayer():
    html = to_xml(create_sealed_product_modal(_ITEM, CardCurrency.EURO))
    assert 'href="https://example.com"' in html  # own crawled Cardmarket url
    assert "Cardmarket →" in html
    assert "TCGplayer →" in html
    assert "tcgplayer.com%2Fproduct%2F477176" in html


def test_sealed_current_price_prefers_market_price():
    from op_tcg.frontend.utils.card_price import get_sealed_current_price
    assert get_sealed_current_price({"from_price": 90.0, "market_price": 98.0}) == 98.0
    assert get_sealed_current_price({"from_price": 90.0, "market_price": None}) == 90.0
    assert get_sealed_current_price({}) is None


def test_sealed_watchlist_totals_use_market_price_and_quantity(monkeypatch):
    rows = {
        CardCurrency.EURO: [
            {"id": "box-a", "marketplace": "cardmarket", "from_price": 90.0, "market_price": 100.0},
            {"id": "box-b", "marketplace": "cardmarket", "from_price": 50.0, "market_price": None},
            {"id": "box-c", "marketplace": "cardmarket", "from_price": None, "market_price": None},
        ],
        CardCurrency.US_DOLLAR: [
            {"id": "box-a", "marketplace": "cardmarket", "from_price": 95.0, "market_price": 110.0},
        ],
    }
    monkeypatch.setattr(extract, "get_sealed_product_prices", lambda currency: rows[currency])
    entries = [
        {"product_id": "box-a", "marketplace": "cardmarket", "quantity": 2},
        {"product_id": "box-b", "marketplace": "cardmarket"},
        {"product_id": "box-c", "marketplace": "cardmarket"},
    ]
    assert extract.get_sealed_watchlist_totals(entries) == (250.0, 220.0)
    assert extract.get_sealed_watchlist_totals([]) == (0.0, 0.0)


def test_sealed_watchlist_aggregate_prefers_market_price(monkeypatch):
    queries = _capture_query(monkeypatch, [])
    extract.get_sealed_watchlist_aggregate_price_data([("box-a", "cardmarket", 2)], days=30)

    query = queries[0]
    assert "`proj.sealed.card_nexus_sealed_price_view`" in query
    assert "COALESCE(MAX(IF(source = 'market', price, NULL)), MAX(IF(source = 'from', price, NULL)))" in query
