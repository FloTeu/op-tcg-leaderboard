from datetime import date

from op_tcg.backend.etl.views import MANAGED_VIEWS
from op_tcg.backend.models.bq_enums import BQDataset
from op_tcg.backend.models.cardnexus import LatestCardNexusPrice
from op_tcg.backend.models.cards import ExtendedCardData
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
