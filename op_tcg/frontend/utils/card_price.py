import os
import re
from urllib.parse import quote, quote_plus, urlparse, parse_qs
from op_tcg.backend.models.cards import LatestCardPrice, CardCurrency, ExtendedCardData


TCGPLAYER_AFFILIATE_LINK = "https://partner.tcgplayer.com/6yRDbV"
# CardNexus media partner id for affiliate links, configured per environment; CardNexus links are hidden when unset
CARDNEXUS_MEDIA_PARTNER_ID_ENV = "CARDNEXUS_MEDIA_PARTNER_ID"


def _tcgplayer_affiliate_url(target_url: str) -> str:
    return f"{TCGPLAYER_AFFILIATE_LINK}?u={quote_plus(target_url)}"


def cardmarket_product_url(cardmarket_id: str) -> str:
    return f"https://www.cardmarket.com/en/OnePiece/Products?idProduct={cardmarket_id}"


def cardmarket_search_url(search: str) -> str:
    return f"https://www.cardmarket.com/en/OnePiece/Products/Search?searchString={quote_plus(search)}&category=-1&mode=gallery"


def tcgplayer_product_url(tcgplayer_id: str) -> str:
    """Direct TCGplayer product page, wrapped in our affiliate link."""
    return _tcgplayer_affiliate_url(f"https://www.tcgplayer.com/product/{tcgplayer_id}")


def tcgplayer_search_url(search: str) -> str:
    """TCGplayer One Piece product search, wrapped in our affiliate link."""
    return f"{TCGPLAYER_AFFILIATE_LINK}?u=https://www.tcgplayer.com/search/one-piece-card-game/product?q={quote_plus(search)}&productLineName=one-piece-card-game"


def _cardnexus_affiliate_url(path: str) -> str | None:
    """CardNexus url via our media partner link, or None if no media partner id is configured."""
    media_partner_id = os.environ.get(CARDNEXUS_MEDIA_PARTNER_ID_ENV)
    if not media_partner_id:
        return None
    return f"https://af.cardnexus.link/{media_partner_id}/{path}"


def cardnexus_product_url(cardnexus_product_id: str) -> str | None:
    """CardNexus product page via our media partner link, or None if no media partner id is configured."""
    return _cardnexus_affiliate_url(f"cn/{quote(str(cardnexus_product_id), safe='')}")


def cardnexus_search_url(search: str) -> str | None:
    """CardNexus search via our media partner link, or None if no media partner id is configured.
    The search terms form a single path segment, so they are percent-encoded (spaces as %20)."""
    return _cardnexus_affiliate_url(quote(search, safe=''))


def get_sealed_current_price(item: dict) -> float | None:
    """Current value of a sealed product row of get_sealed_product_prices: the market price where available,
    otherwise the FROM price (lowest listing)."""
    market_price = item.get('market_price')
    return market_price if market_price is not None else item.get('from_price')


def get_sealed_marketplace_links(item: dict) -> list[tuple[str, str]]:
    """Marketplace links for a sealed product row of get_sealed_product_prices, as (url, marketplace name).

    Cardmarket and TCGplayer prefer the crawled product url of the product's own marketplace, then a direct product
    link from the matched marketplace id, then a marketplace search by product name. CardNexus links the matched
    product, otherwise searches by product name; it is added only when a media partner id is configured.
    """
    name = item.get('name') or item.get('id') or ''
    own_marketplace, own_url = item.get('marketplace'), item.get('url')

    if own_marketplace == 'cardmarket' and own_url:
        cardmarket_url = own_url
    elif item.get('cardmarket_id'):
        cardmarket_url = cardmarket_product_url(item['cardmarket_id'])
    else:
        cardmarket_url = cardmarket_search_url(name)

    if own_marketplace == 'tcgplayer' and own_url:
        tcgplayer_url = own_url
    elif item.get('tcgplayer_id'):
        tcgplayer_url = tcgplayer_product_url(item['tcgplayer_id'])
    else:
        tcgplayer_url = tcgplayer_search_url(name)

    links = [(cardmarket_url, "Cardmarket"), (tcgplayer_url, "TCGplayer")]
    cardnexus_url = (cardnexus_product_url(item['cardnexus_product_id']) if item.get('cardnexus_product_id')
                     else cardnexus_search_url(name))
    if cardnexus_url:
        links.append((cardnexus_url, "CardNexus"))
    return links


def get_marketplace_link(card: ExtendedCardData, currency: CardCurrency) -> tuple[str, str]:
    """
    Generate the marketplace URL and display text for a card based on currency.

    Direct product links built from the CardNexus-listed marketplace ids take precedence,
    then the crawled marketplace urls, then a marketplace search as last resort.

    Args:
        card: The extended card data object (including id, name, release set, etc.)
        currency: The currency (EURO for Cardmarket, US_DOLLAR for TCGplayer)

    Returns:
        A tuple containing (url, display_text)
    """
    if currency == CardCurrency.EURO:
        if card.cardnexus_cardmarket_id:
            url = cardmarket_product_url(card.cardnexus_cardmarket_id)
        elif card.marketplace_url_cardmarket:
            url = card.marketplace_url_cardmarket
            # # Fix version in url if necessary
            # pattern = re.compile(f"{re.escape(card.id)}-V(\\d+)", re.IGNORECASE)
            # match = pattern.search(url)
            # if match:
            #     url_version = int(match.group(1))
            #     if url_version == card.aa_version: # cardmarket uses 1-based versioning, but we 0-based
            #         expected_version = card.aa_version + 1
            #         url = pattern.sub(lambda m: f"{m.group(0)[:m.group(0).rfind(m.group(1))]}{expected_version}", url)
        else:
            url = cardmarket_search_url(card.id)
        text = "View on Cardmarket"
    else:
        if card.cardnexus_tcgplayer_id:
            url = tcgplayer_product_url(card.cardnexus_tcgplayer_id)
        elif card.marketplace_url_tcg_player:
            url = card.marketplace_url_tcg_player
            # If the URL is a partner link, replace it with our affiliate link
            if "partner.tcgplayer.com" in url:
                parsed = urlparse(url)
                qs = parse_qs(parsed.query)
                if 'u' in qs:
                    url = _tcgplayer_affiliate_url(qs['u'][0])
        else:
            # For TCGplayer use name + set name if available
            q_str = f"{card.name} {card.release_set_name}".strip() if card.release_set_name else card.name
            url = tcgplayer_search_url(q_str)
        text = "View on TCGplayer"

    return url, text


def get_decklist_price(decklist: dict[str, int], card_id2card_data: dict[str, LatestCardPrice],
                       currency: CardCurrency = CardCurrency.EURO) -> float:
    """Calculated the euro or us dollar price for a given decklist

    Note: This function is not placed in decklist.py to prevent a circular import error
    """
    deck_price = 0.0
    for card_id, count in decklist.items():
        card_data = card_id2card_data.get(card_id, None)
        if currency == CardCurrency.EURO:
            deck_price += card_data.latest_eur_price * count if card_data and card_data.latest_eur_price else 0.0
        elif currency == CardCurrency.US_DOLLAR:
            deck_price += card_data.latest_usd_price * count if card_data and card_data.latest_usd_price else 0.0
        else:
            raise NotImplementedError
    return deck_price
