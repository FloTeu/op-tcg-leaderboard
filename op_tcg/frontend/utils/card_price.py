import re
from urllib.parse import quote_plus, urlparse, parse_qs
from op_tcg.backend.models.cards import LatestCardPrice, CardCurrency, ExtendedCardData


TCGPLAYER_AFFILIATE_LINK = "https://partner.tcgplayer.com/6yRDbV"


def _tcgplayer_affiliate_url(target_url: str) -> str:
    return f"{TCGPLAYER_AFFILIATE_LINK}?u={quote_plus(target_url)}"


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
            url = f"https://www.cardmarket.com/en/OnePiece/Products?idProduct={card.cardnexus_cardmarket_id}"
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
            query = quote_plus(card.id)
            url = f"https://www.cardmarket.com/en/OnePiece/Products/Search?searchString={query}&category=-1&mode=gallery"
        text = "View on Cardmarket"
    else:
        if card.cardnexus_tcgplayer_id:
            url = _tcgplayer_affiliate_url(f"https://www.tcgplayer.com/product/{card.cardnexus_tcgplayer_id}")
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
            query = quote_plus(q_str)
            url = f"{TCGPLAYER_AFFILIATE_LINK}?u=https://www.tcgplayer.com/search/one-piece-card-game/product?q={query}&productLineName=one-piece-card-game"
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
