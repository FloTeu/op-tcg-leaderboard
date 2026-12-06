from urllib.parse import parse_qs, urlparse

from op_tcg.backend.models.cards import CardCurrency, ExtendedCardData
from op_tcg.frontend.utils.card_price import TCGPLAYER_AFFILIATE_LINK, get_marketplace_link, get_sealed_marketplace_links


def _card(**overrides) -> ExtendedCardData:
    return ExtendedCardData.from_default({"release_set_name": "Romance Dawn", **overrides})


def _affiliate_target(url: str) -> str:
    assert url.startswith(TCGPLAYER_AFFILIATE_LINK)
    return parse_qs(urlparse(url).query)["u"][0]


def test_cardmarket_prefers_cardnexus_id():
    card = _card(cardnexus_cardmarket_id="714443",
                 marketplace_url_cardmarket="https://www.cardmarket.com/en/OnePiece/Products/Singles/x")
    url, text = get_marketplace_link(card, CardCurrency.EURO)
    assert url == "https://www.cardmarket.com/en/OnePiece/Products?idProduct=714443"
    assert text == "View on Cardmarket"


def test_cardmarket_falls_back_to_crawled_url_then_search():
    crawled = "https://www.cardmarket.com/en/OnePiece/Products/Singles/x"
    assert get_marketplace_link(_card(marketplace_url_cardmarket=crawled), CardCurrency.EURO)[0] == crawled
    assert "Products/Search?searchString=" in get_marketplace_link(_card(), CardCurrency.EURO)[0]


def test_tcgplayer_prefers_cardnexus_id_wrapped_in_affiliate_link():
    card = _card(cardnexus_tcgplayer_id="685325",
                 marketplace_url_tcg_player="https://partner.tcgplayer.com/ONEPIECE?u=https%3A%2F%2Fwww.tcgplayer.com%2Fproduct%2F1")
    url, text = get_marketplace_link(card, CardCurrency.US_DOLLAR)
    assert _affiliate_target(url) == "https://www.tcgplayer.com/product/685325"
    assert text == "View on TCGplayer"


def test_tcgplayer_falls_back_to_crawled_partner_url_with_our_affiliate():
    card = _card(marketplace_url_tcg_player="https://partner.tcgplayer.com/ONEPIECE?u=https%3A%2F%2Fwww.tcgplayer.com%2Fproduct%2F1")
    url, _ = get_marketplace_link(card, CardCurrency.US_DOLLAR)
    assert _affiliate_target(url) == "https://www.tcgplayer.com/product/1"


def test_tcgplayer_falls_back_to_search():
    url, _ = get_marketplace_link(_card(), CardCurrency.US_DOLLAR)
    assert url.startswith(f"{TCGPLAYER_AFFILIATE_LINK}?u=https://www.tcgplayer.com/search/")


_SEALED = {"id": "op03-pillars-of-strength-booster-box", "name": "Pillars of Strength Booster Box",
           "marketplace": "cardmarket", "url": "https://www.cardmarket.com/en/OnePiece/Products/Booster-Boxes/x"}


def test_sealed_links_prefer_own_crawled_url_then_matched_ids():
    links = dict((name, url) for url, name in get_sealed_marketplace_links({**_SEALED, "cardmarket_id": "714443", "tcgplayer_id": "477176"}))
    assert links["Cardmarket"] == _SEALED["url"]
    assert _affiliate_target(links["TCGplayer"]) == "https://www.tcgplayer.com/product/477176"


def test_sealed_links_use_cardmarket_id_without_crawled_cardmarket_url():
    links = dict((name, url) for url, name in get_sealed_marketplace_links({**_SEALED, "url": None, "cardmarket_id": "714443"}))
    assert links["Cardmarket"] == "https://www.cardmarket.com/en/OnePiece/Products?idProduct=714443"


def test_sealed_links_fall_back_to_search_by_name():
    links = dict((name, url) for url, name in get_sealed_marketplace_links({**_SEALED, "url": None}))
    assert "Products/Search?searchString=Pillars+of+Strength+Booster+Box" in links["Cardmarket"]
    assert links["TCGplayer"].startswith(f"{TCGPLAYER_AFFILIATE_LINK}?u=https://www.tcgplayer.com/search/")
    assert "Pillars+of+Strength+Booster+Box" in links["TCGplayer"]


def test_sealed_links_add_cardnexus_affiliate_link_when_partner_id_set(monkeypatch):
    monkeypatch.setenv("CARDNEXUS_MEDIA_PARTNER_ID", "mp123")
    links = dict((name, url) for url, name in get_sealed_marketplace_links({**_SEALED, "cardnexus_product_id": "152375"}))
    assert links["CardNexus"] == "https://af.cardnexus.link/mp123/cn/152375"


def test_sealed_links_cardnexus_falls_back_to_search_by_name(monkeypatch):
    monkeypatch.setenv("CARDNEXUS_MEDIA_PARTNER_ID", "mp123")
    links = dict((name, url) for url, name in get_sealed_marketplace_links(_SEALED))
    assert links["CardNexus"] == "https://af.cardnexus.link/mp123/Pillars%20of%20Strength%20Booster%20Box"


def test_sealed_links_skip_cardnexus_without_partner_id(monkeypatch):
    monkeypatch.delenv("CARDNEXUS_MEDIA_PARTNER_ID", raising=False)
    for item in (_SEALED, {**_SEALED, "cardnexus_product_id": "152375"}):
        assert "CardNexus" not in [name for _, name in get_sealed_marketplace_links(item)]
