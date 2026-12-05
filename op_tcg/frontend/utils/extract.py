import logging
import os
import re
import threading
from collections import Counter, defaultdict
from collections.abc import Collection

from cachetools import TTLCache, cached

from op_tcg.backend.etl.load import get_or_create_table, table_exists
from op_tcg.backend.models.bq_classes import BQTableBaseModel
from op_tcg.backend.models.cards import LatestCardPrice, CardPopularity, Card, CardReleaseSet, ExtendedCardData, \
    CardCurrency, CardPrice, OPTcgLanguage, CardMarketplaceUrl
from op_tcg.backend.models.cardnexus import LatestCardNexusPrice, CardNexusPriceView, CardNexusSealedPriceView, \
    CardNexusSealedProductMapping
from op_tcg.backend.models.decklists import Decklist
from op_tcg.backend.models.input import MetaFormat, MetaFormatRegion
from op_tcg.backend.models.leader import Leader, TournamentWinner, LeaderElo, LeaderExtended
from op_tcg.backend.models.matches import Match, LeaderWinRate
from op_tcg.backend.models.tournaments import TournamentStanding, Tournament, TournamentStandingExtended, \
    TournamentDecklist, TournamentExtended
from op_tcg.backend.utils.utils import timeit
from op_tcg.frontend.utils.card_price import get_decklist_price, get_sealed_current_price
from op_tcg.frontend.utils.utils import run_bq_query, bq_string_literal



def get_bq_table_id(table: type[BQTableBaseModel]) -> str:
    # Get project ID from environment variable
    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT")
    if not project_id:
        raise ValueError("GOOGLE_CLOUD_PROJECT environment variable is not set")
    return f'{project_id}.{table.get_dataset_id()}.{table.__tablename__}'

def get_leader_data() -> list[Leader]:
    # Leader data is relatively static - cache for 24 hours
    leader_data_rows = run_bq_query(f"""SELECT * FROM `{get_bq_table_id(Leader)}`""", ttl_hours=24.0)
    bq_leaders = [Leader(**d) for d in leader_data_rows]
    return bq_leaders


def get_leader_win_rate(meta_formats: list[MetaFormat], leader_ids: list[str] | None = None) -> list[LeaderWinRate]:
    bq_win_rates: list[LeaderWinRate] = []
    for meta_format in meta_formats:
        # Win rates update daily - cache for 6 hours (default)
        win_rate_data_rows = run_bq_query(f"""SELECT * FROM `{get_bq_table_id(LeaderWinRate)}` where meta_format = '{meta_format}'""", ttl_hours=24.0)
        bq_win_rates.extend([LeaderWinRate(**d) for d in win_rate_data_rows])

    if leader_ids:
        return [bqwr for bqwr in bq_win_rates if (bqwr.leader_id in leader_ids)]
    else:
        return bq_win_rates

def get_leader_extended(meta_formats: list[MetaFormat] | None = None, leader_ids: list[str] | None = None, meta_format_region: MetaFormatRegion = MetaFormatRegion.ALL, only_official: bool | None = None) -> list[LeaderExtended]:
    # ensure only available meta formats are used per default
    meta_formats = meta_formats or MetaFormat.to_list()
    bq_leader_data: list[LeaderExtended] = []
    # Extended leader data is computed, cache for 6 hours (default)
    leader_data_rows = run_bq_query(
        f"""SELECT * FROM `{get_bq_table_id(LeaderExtended)}`""", ttl_hours=6.0)
    bq_leader_data.extend([LeaderExtended(**d) for d in leader_data_rows])

    # Apply filters
    if leader_ids:
        bq_leader_data = [bql for bql in bq_leader_data if (bql.id in leader_ids)]
    if meta_format_region:
        bq_leader_data = [bql for bql in bq_leader_data if (bql.meta_format_region == meta_format_region)]
    if meta_formats:
        bq_leader_data = [bql for bql in bq_leader_data if (bql.meta_format in meta_formats)]
    if only_official is not None:
        bq_leader_data = [l for l in bq_leader_data if l.only_official == only_official]

    return bq_leader_data


def get_tournament_decklist_data(meta_formats: list[MetaFormat], leader_ids: list[str] | None = None, meta_format_region: MetaFormatRegion = MetaFormatRegion.ALL) -> list[TournamentDecklist]:
    leader_ids = leader_ids or []
    bq_decklists = get_all_tournament_decklist_data()
    if leader_ids:
        bq_decklists = [ts for ts in bq_decklists if ts.leader_id in leader_ids]
    if meta_formats:
        bq_decklists = [ts for ts in bq_decklists if ts.meta_format in meta_formats]
    if meta_format_region != MetaFormatRegion.ALL:
        bq_decklists = [ts for ts in bq_decklists if ts.meta_format_region == meta_format_region]
    return bq_decklists

@cached(cache=TTLCache(maxsize=1024, ttl=60*60*24), condition=threading.Condition())
def get_all_tournament_decklist_data() -> list[TournamentDecklist]:
    """Function is cached since data processing is expensive."""
    card_id2card_data = get_card_id_card_data_lookup()
    # cached for each session
    tournament_standing_rows = run_bq_query(f"""
SELECT COALESCE(t1.leader_id,t3.leader_id) as leader_id, t1.tournament_id, COALESCE(t3.decklist, t1.decklist) AS decklist, t1.placing, t1.player_id, t2.meta_format, COALESCE(t2.meta_format_region, 'west') AS meta_format_region, t2.tournament_timestamp, t1.decklist_id
FROM `{get_bq_table_id(TournamentStanding)}` t1
left join `{get_bq_table_id(Tournament)}` t2 on t1.tournament_id = t2.id
left join `{get_bq_table_id(Decklist)}` t3 on t1.decklist_id = t3.id
where
t1.decklist IS NOT NULL
OR t3.decklist IS NOT NULL""", ttl_hours=None)
    tournament_decklists: list[TournamentDecklist] = []
    leader_ids = [l.id for l in get_leader_data()]
    seen_decklists = set()
    # To track unique combinations of leader_id, tournament_id, player_id, and placing
    for ts in tournament_standing_rows:
        key = (ts['leader_id'], ts['tournament_id'], ts['player_id'], ts['placing'])
        if key not in seen_decklists:
            tournament_decklist = TournamentDecklist(**ts)
            tournament_decklist.price_usd = get_decklist_price(tournament_decklist.decklist, card_id2card_data, currency=CardCurrency.US_DOLLAR)
            tournament_decklist.price_eur = get_decklist_price(tournament_decklist.decklist, card_id2card_data, currency=CardCurrency.EURO)
            tournament_decklists.append(tournament_decklist)
            seen_decklists.add(key)  # Mark this combination as seen
    return tournament_decklists

@timeit
def get_all_tournament_extened_data(meta_formats: list[MetaFormat] | None = None) -> list[TournamentExtended]:
    tournament_extended_rows = run_bq_query(f"""SELECT * FROM `{get_bq_table_id(TournamentExtended)}` order by tournament_timestamp desc""", ttl_hours=24.0)
    tournaments: list[TournamentExtended] = []
    for te in tournament_extended_rows:
        tournaments.append(TournamentExtended(**te))

    if meta_formats:
        tournaments = [t for t in tournaments if t.meta_format in meta_formats]
    return tournaments


def get_card_data(default_language: OPTcgLanguage = OPTcgLanguage.EN) -> list[LatestCardPrice]:
    # default to english, but if card_id has not english language, the japanese version is used
    latest_card_rows = run_bq_query(
            f"""WITH ranked_cards AS (
                SELECT t0.*, t1.* except(id, name, language, create_timestamp), t1.name as release_set_name,
                       ROW_NUMBER() OVER (PARTITION BY t0.id, t0.aa_version ORDER BY 
                           CASE WHEN t0.language = '{default_language}' THEN 1 ELSE 2 END) as rn
                FROM `{get_bq_table_id(LatestCardPrice)}` t0
                LEFT JOIN `{get_bq_table_id(CardReleaseSet)}` t1 on t0.release_set_id = t1.id and t0.language = t1.language
            ),
            marketplace_urls AS (
              SELECT 
                card_id, 
                language, 
                aa_version,
                MAX(CASE WHEN marketplace = 'cardmarket' THEN url END) as marketplace_url_cardmarket,
                MAX(CASE WHEN marketplace = 'tcgplayer' THEN url END) as marketplace_url_tcg_player
              FROM `{get_bq_table_id(CardMarketplaceUrl)}`
              GROUP BY card_id, language, aa_version
            )
            SELECT rc.* except(rn), mu.marketplace_url_cardmarket, mu.marketplace_url_tcg_player,
                   cn.* except(card_id, language, aa_version)
            FROM ranked_cards rc
            LEFT JOIN marketplace_urls mu
                ON rc.id = mu.card_id
                AND rc.language = mu.language
                AND rc.aa_version = mu.aa_version
            LEFT JOIN `{get_bq_table_id(LatestCardNexusPrice)}` cn
                ON rc.id = cn.card_id
                AND rc.language = cn.language
                AND rc.aa_version = cn.aa_version
            WHERE rc.rn = 1
    """, ttl_hours=None)
    return [ExtendedCardData(**d) for d in latest_card_rows]

def get_card_popularity_data() -> list[CardPopularity]:
    # Card popularity is computed daily - cache for 24 hours
    latest_card_rows = run_bq_query(
            f"""SELECT * FROM `{get_bq_table_id(CardPopularity)}`""", ttl_hours=24.0)
    return [CardPopularity(**d) for d in latest_card_rows]

def get_card_popularity_by_meta(card_id: str, until_meta_format: MetaFormat | None = None) -> dict[MetaFormat, float]:
    card_popularity_by_meta: dict[MetaFormat, float] = {}
    card_colors = get_card_id_card_data_lookup().get(card_id).colors
    card_popularities = [cpd for cpd in get_card_popularity_data() if cpd.card_id == card_id]
    for meta_format in MetaFormat.to_list(until_meta_format=until_meta_format):
        card_popularities_in_meta = [cp for cp in card_popularities if cp.meta_format == meta_format and cp.color in card_colors]
        if len(card_popularities_in_meta) > 0:
            # take the maximum popularity if card is played in multi colored decks
            max_popularity = max([cp.popularity for cp in card_popularities_in_meta])
            card_popularity_by_meta[meta_format] = max_popularity
        else:
            card_popularity_by_meta[meta_format] = 0.0
    return card_popularity_by_meta

def get_meta_format_to_num_decklists() -> dict[MetaFormat, int]:
    decklists = get_all_tournament_decklist_data()
    # Use a Counter to count occurrences of each meta_format
    meta_format_counter = Counter(decklist.meta_format for decklist in decklists)
    return dict(meta_format_counter)

def get_card_types() -> list[str]:
    latest_card_rows = run_bq_query(
            f"""SELECT DISTINCT(types) FROM `{get_bq_table_id(Card)}` c, UNNEST(c.types) AS types """, ttl_hours=24.0)
    return [d["types"] for d in latest_card_rows]


def get_card_artists() -> list[str]:
    """Distinct illustrator names across ALL aa_versions.

    Queried directly against BQ (rather than via get_card_id_card_data_lookup, which only
    covers aa_version=0 to save memory) since some artists only illustrate alt-art prints.
    """
    rows = run_bq_query(
            f"""SELECT DISTINCT artist FROM `{get_bq_table_id(Card)}` WHERE artist IS NOT NULL ORDER BY artist""", ttl_hours=24.0)
    return [d["artist"] for d in rows]


@cached(cache=TTLCache(maxsize=4, ttl=60*60*24), condition=threading.Condition())
def get_card_id_card_data_lookup(aa_version: int = 0, ensure_latest_price_not_null=True, default_language: OPTcgLanguage = OPTcgLanguage.EN) -> dict[str, ExtendedCardData]:
    card_data = get_card_data()
    card_data = [cdata for cdata in card_data if cdata.aa_version == aa_version]
    if ensure_latest_price_not_null:
        for cdata in card_data:
            cdata.ensure_latest_price_not_none()
    return {card.id: card for card in card_data}

@cached(cache=TTLCache(maxsize=1, ttl=60*60*24), condition=threading.Condition())
def get_card_lookup_by_id_and_aa() -> dict[str, dict[int, ExtendedCardData]]:
    card_data = get_card_data()
    lookup = defaultdict(dict)
    for card in card_data:
        lookup[card.id][card.aa_version] = card
    return lookup

def get_tournament_match_data(tournament_id: str, leader_id: str | None = None) -> list[Match]:
    """Get all matches for a specific tournament, optionally filtered by leader_id
    
    Args:
        tournament_id: The tournament ID to get matches for
        leader_id: Optional leader ID to filter matches for a specific leader
        meta_formats: Optional meta formats to filter by
        
    Returns:
        List of Match objects sorted by round, phase, and timestamp
    """
    base_query = f"""
    SELECT * FROM `{get_bq_table_id(Match)}` 
    WHERE tournament_id = {bq_string_literal(tournament_id)}
    ORDER BY tournament_round ASC, tournament_phase ASC, match_timestamp ASC
    """
    
    match_data_rows = run_bq_query(base_query)
    matches = [Match(**d) for d in match_data_rows]
    if leader_id:
        matches = [m for m in matches if m.leader_id == leader_id]
    
    return matches


def get_meta_format_match_rows(meta_format: MetaFormat) -> list[dict]:
    """Returns the slim match rows (as needed for win rate and elo calculation) of a meta format."""
    # Matches update daily - cache for 6 hours (default)
    return run_bq_query(f"""
    SELECT id, leader_id, opponent_id, result, official, meta_format, match_timestamp, tournament_id
    FROM `{get_bq_table_id(Match)}`
    WHERE meta_format = '{meta_format}'
    """, ttl_hours=6.0)


# --------------- Price overview extraction helpers ---------------
def get_price_change_data(start_date: int, end_date: int, currency: CardCurrency, min_latest_price: float, max_latest_price: float,
                          page: int, page_size: int, order_dir: str = "DESC", include_alt_art: bool = False, change_metric: str = "absolute", query_text: str = None, sort_by: str = "change", rarity: str = None, artist: list[str] = None) -> list[dict]:
    """Return price changes over a window for cards, ordered by percentage change or price.

    Args:
        start_date: Start timestamp
        end_date: End timestamp
        currency: EUR or USD
        min_latest_price: minimum latest price filter
        max_latest_price: maximum latest price filter
        limit: number of rows
        order: 'pct_change DESC' or 'pct_change ASC'
        query_text: Search query for card name
        sort_by: 'change' (default) or 'price'
    """
    latest_tbl = get_bq_table_id(LatestCardPrice).replace(":", ".")
    history_tbl = get_bq_table_id(CardPrice).replace(":", ".")
    currency_col = 'latest_eur_price' if currency == CardCurrency.EURO else 'latest_usd_price'
    price_currency = CardCurrency.EURO if currency == CardCurrency.EURO else CardCurrency.US_DOLLAR
    aa_filter = "" if include_alt_art else "AND aa_version = 0"
    # max_latest_price is already normalized by pydantic: None means unbounded
    upper_bound = f"AND {currency_col} <= {max_latest_price}" if max_latest_price is not None else ""

    rarity_filter = ""
    if rarity:
        rarity_filter = f"AND l.rarity = {bq_string_literal(rarity)}"

    artist_filter = ""
    if artist:
        artist_filter = "AND l.artist IN (" + ", ".join(bq_string_literal(a) for a in artist) + ")"

    query_filter = ""
    if query_text:
        tokens = [t for t in re.split(r'[;\s]+', query_text) if t]
        if tokens:
            clauses = []
            for token in tokens:
                pattern = bq_string_literal(f"%{token}%")
                clauses.append(f"(LOWER(name) LIKE LOWER({pattern}) OR LOWER(id) LIKE LOWER({pattern}))")
            query_filter = "AND " + " AND ".join(clauses)

    # ORDER BY expression
    if sort_by == "price":
        order_expr = f"l.{currency_col}"
        where_extra = ""
    elif sort_by == "diff_eur_high":
        # Sort by EUR - USD (Top EUR > USD diff)
        if change_metric == "relative":
            order_expr = "SAFE_DIVIDE(IFNULL(l.latest_eur_price, 0) - IFNULL(l.latest_usd_price, 0), IFNULL(l.latest_usd_price, 0))"
        else:
            order_expr = "(IFNULL(l.latest_eur_price, 0) - IFNULL(l.latest_usd_price, 0))"
        where_extra = "AND latest_eur_price IS NOT NULL AND latest_usd_price IS NOT NULL"
    elif sort_by == "diff_usd_high":
        # Sort by USD - EUR (Top USD > EUR diff)
        if change_metric == "relative":
            order_expr = "SAFE_DIVIDE(IFNULL(l.latest_usd_price, 0) - IFNULL(l.latest_eur_price, 0), IFNULL(l.latest_eur_price, 0))"
        else:
            order_expr = "(IFNULL(l.latest_usd_price, 0) - IFNULL(l.latest_eur_price, 0))"
        where_extra = "AND latest_eur_price IS NOT NULL AND latest_usd_price IS NOT NULL"
    else:
        order_expr = "IFNULL(abs_change, 0)" if change_metric == "absolute" else "IFNULL(pct_change, 0)"
        where_extra = ""

    order_dir = order_dir if order_dir in ("ASC", "DESC") else "DESC"
    offset = max(0, (page - 1) * page_size)
    fetch_count = page_size + 1  # fetch one extra to detect has_more
    query = f"""
    WITH history_window AS (
      SELECT card_id, language, aa_version, price, create_timestamp
      FROM `{history_tbl}`
      WHERE create_timestamp BETWEEN TIMESTAMP_SECONDS({start_date}) AND TIMESTAMP_SECONDS({end_date})
        AND currency = '{price_currency}'
        AND language = 'en'
        {aa_filter}
    ),
    window_prices AS (
      SELECT card_id, language, aa_version,
             ARRAY_AGG(price ORDER BY create_timestamp ASC LIMIT 1)[OFFSET(0)] as start_price,
             ARRAY_AGG(price ORDER BY create_timestamp DESC LIMIT 1)[OFFSET(0)] as end_price
      FROM history_window
      GROUP BY card_id, language, aa_version
    ),
    latest AS (
      SELECT id AS card_id, language, aa_version, name, image_url, latest_eur_price, latest_usd_price
      FROM `{latest_tbl}` AS l
      WHERE {currency_col} IS NOT NULL
        AND {currency_col} >= {min_latest_price}
        {upper_bound}
        {aa_filter}
        {query_filter}
        {rarity_filter}
        {artist_filter}
        {where_extra}
    )
    SELECT l.card_id, l.language, l.aa_version, l.name, l.image_url, 
           COALESCE(w.end_price, l.{currency_col}) as latest_price,
           w.start_price as window_price,
           SAFE_DIVIDE(COALESCE(w.end_price, l.{currency_col}) - w.start_price, NULLIF(w.start_price, 0)) AS pct_change,
           (COALESCE(w.end_price, l.{currency_col}) - w.start_price) AS abs_change
    FROM latest l
    LEFT JOIN window_prices w
      ON l.card_id = w.card_id AND l.language = w.language AND l.aa_version = w.aa_version
    ORDER BY {order_expr} {order_dir}
    LIMIT {fetch_count}
    OFFSET {offset}
    """
    rows = run_bq_query(query, ttl_hours=24.0)
    return rows


def get_top_current_prices(
    currency: CardCurrency,
    page: int,
    page_size: int,
    min_latest_price: float,
    max_latest_price: float,
    direction: str = "DESC",
    language: str = 'en',
    include_alt_art: bool = False,
    query_text: str = None
) -> list[dict]:
    """Return cards by current latest price in the selected currency."""
    latest_tbl = get_bq_table_id(LatestCardPrice).replace(":", ".")
    currency_col = 'latest_eur_price' if currency == CardCurrency.EURO else 'latest_usd_price'
    aa_filter = "" if include_alt_art else "AND aa_version = 0"
    offset = max(0, (page - 1) * page_size)
    fetch_count = page_size + 1
    upper_bound = f"AND {currency_col} <= {max_latest_price}" if max_latest_price is not None else ""

    query_filter = ""
    if query_text:
        query_filter = f"AND LOWER(name) LIKE LOWER({bq_string_literal(f'%{query_text}%')})"

    query = f"""
    SELECT id AS card_id, language, aa_version, name, image_url, {currency_col} AS latest_price,
           NULL AS window_price, NULL AS pct_change, NULL AS abs_change
    FROM `{latest_tbl}`
    WHERE language = {bq_string_literal(language)} {aa_filter} AND {currency_col} IS NOT NULL
      AND {currency_col} >= {min_latest_price}
      {upper_bound}
      {query_filter}
    ORDER BY {currency_col} {direction}
    LIMIT {fetch_count}
    OFFSET {offset}
    """
    return run_bq_query(query, ttl_hours=24.0)


def get_leader_average_deck_prices(meta_format: MetaFormat, region: MetaFormatRegion, tournament_ids: Collection[str] | None = None) -> dict[str, float]:
    """Calculate average deck price in EUR for each leader in the given meta format and region.
    If tournament_ids is provided, only decklists of these tournaments are used."""
    decklists = get_tournament_decklist_data(meta_formats=[meta_format], meta_format_region=region)
    if tournament_ids is not None:
        decklists = [d for d in decklists if d.tournament_id in tournament_ids]
    leader_prices = defaultdict(list)
    for d in decklists:
        if hasattr(d, 'price_eur') and d.price_eur and d.price_eur > 0:
            leader_prices[d.leader_id].append(d.price_eur)

    return {lid: sum(prices)/len(prices) for lid, prices in leader_prices.items()}


def get_card_price_development_data(card_id: str, days: int = 90, include_alt_art: bool = False, aa_version: int | None = None) -> dict[str, list[dict]]:
    """
    Get historical price development data for a specific card in both EUR and USD.
    
    Args:
        card_id: The card ID to get price history for
        days: Number of days to look back (default: 90)
        include_alt_art: Whether to include alt art versions
        aa_version: Specific alt art version to filter by (optional)

    Returns:
        Dictionary with 'eur' and 'usd' keys containing lists of price data points
    """
    history_tbl = get_bq_table_id(CardPrice).replace(":", ".")

    if aa_version is not None:
        aa_filter = f"AND aa_version = {int(aa_version)}"
    else:
        aa_filter = "" if include_alt_art else "AND aa_version = 0"

    query = f"""
    WITH price_history AS (
      SELECT 
        card_id,
        language,
        aa_version,
        price,
        currency,
        create_timestamp,
        DATE(create_timestamp) as price_date
      FROM `{history_tbl}`
      WHERE card_id = {bq_string_literal(card_id)}
        AND create_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {int(days)} DAY)
        AND language = 'en'
        {aa_filter}
        AND currency IN ('eur', 'usd')
    ),
    -- Several crawls can land on the same day; keep the newest row per version so a
    -- same-day correction wins over the value it corrects
    latest_per_version AS (
      SELECT card_id, aa_version, currency, price_date, price
      FROM (
        SELECT
          card_id, aa_version, currency, price_date, price,
          ROW_NUMBER() OVER (
            PARTITION BY card_id, aa_version, currency, price_date
            ORDER BY create_timestamp DESC
          ) AS rn
        FROM price_history
      )
      WHERE rn = 1
    ),
    daily_prices AS (
      -- Averages across alt art versions only when include_alt_art is set;
      -- with a single version this is a pass-through
      SELECT
        card_id,
        currency,
        price_date,
        AVG(price) as avg_price
      FROM latest_per_version
      GROUP BY card_id, currency, price_date
    )
    SELECT
      currency,
      price_date,
      avg_price as price
    FROM daily_prices
    ORDER BY currency, price_date ASC
    """
    
    rows = run_bq_query(query, ttl_hours=1.0)  # Cache for 1 hour since price data changes frequently
    
    # Organize data by currency
    result = {'eur': [], 'usd': []}
    
    for row in rows:
        currency = row['currency']
        price_date = row['price_date'].isoformat() if hasattr(row['price_date'], 'isoformat') else str(row['price_date'])
        
        result[currency].append({
            'date': price_date,
            'price': float(row['price']) if row['price'] is not None else None
        })
    
    return result


_CARDNEXUS_MARKETPLACE_TO_CURRENCY = {"cardmarket": "eur", "tcgplayer": "usd"}
_CURRENCY_TO_CARDNEXUS_MARKETPLACE = {v: k for k, v in _CARDNEXUS_MARKETPLACE_TO_CURRENCY.items()}


def get_cardnexus_price_development_data(card_id: str, days: int = 90, include_alt_art: bool = False, aa_version: int | None = None) -> dict[str, list[dict]]:
    """CardNexus counterpart of get_card_price_development_data, in the same output shape.

    Cardmarket prices are returned under 'eur', TCGplayer prices under 'usd'. The price is the
    market value, falling back to the low price where CardNexus reports no market value.
    """
    result = {'eur': [], 'usd': []}
    if aa_version is not None:
        aa_filter = f"AND aa_version = {int(aa_version)}"
    else:
        aa_filter = "" if include_alt_art else "AND aa_version = 0"

    # Averages across alt art versions only when include_alt_art is set; with a single version this is a pass-through
    query = f"""
    SELECT marketplace, date AS price_date, AVG(COALESCE(market_value, low)) AS price
    FROM `{get_bq_table_id(CardNexusPriceView)}`
    WHERE card_id = {bq_string_literal(card_id)}
      AND date >= DATE_SUB(CURRENT_DATE(), INTERVAL {int(days)} DAY)
      AND language = 'en'
      {aa_filter}
      AND COALESCE(market_value, low) IS NOT NULL
    GROUP BY marketplace, price_date
    ORDER BY marketplace, price_date ASC
    """
    # CardNexus prices are only updated twice a week
    rows = run_bq_query(query, ttl_hours=24.0)

    for row in rows:
        currency = _CARDNEXUS_MARKETPLACE_TO_CURRENCY.get(row['marketplace'])
        if currency is None:
            continue
        result[currency].append({
            'date': row['price_date'].isoformat() if hasattr(row['price_date'], 'isoformat') else str(row['price_date']),
            'price': float(row['price']),
        })
    return result


def get_watchlist_price_changes(
    card_versions: list[tuple[str, int]], days: int = 30
) -> dict[tuple, dict]:
    """
    Batch-fetch first-to-last price change for each (card_id, aa_version) over the
    given number of days, in a single BigQuery query.

    Returns:
        {(card_id, aa_version): {'eur_change': float|None, 'eur_pct': float|None,
                                  'usd_change': float|None, 'usd_pct': float|None}}
    """
    if not card_versions:
        return {}

    history_tbl = get_bq_table_id(CardPrice).replace(":", ".")
    pair_filters = " OR ".join(
        f"(card_id = {bq_string_literal(cid)} AND aa_version = {int(aav)})"
        for cid, aav in card_versions
    )

    query = f"""
    WITH daily AS (
      -- Newest row per card/version/currency/day, so repeated crawls on one day
      -- resolve to the latest value instead of a blend
      SELECT card_id, aa_version, currency, price_date, price AS avg_price
      FROM (
        SELECT
          card_id,
          aa_version,
          currency,
          DATE(create_timestamp) AS price_date,
          price,
          ROW_NUMBER() OVER (
            PARTITION BY card_id, aa_version, currency, DATE(create_timestamp)
            ORDER BY create_timestamp DESC
          ) AS rn
        FROM `{history_tbl}`
        WHERE ({pair_filters})
          AND language = 'en'
          AND currency IN ('eur', 'usd')
          AND create_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {days} DAY)
      )
      WHERE rn = 1
    )
    SELECT
      card_id,
      aa_version,
      currency,
      ARRAY_AGG(avg_price ORDER BY price_date ASC  LIMIT 1)[OFFSET(0)] AS first_price,
      ARRAY_AGG(avg_price ORDER BY price_date DESC LIMIT 1)[OFFSET(0)] AS last_price
    FROM daily
    GROUP BY card_id, aa_version, currency
    """

    rows = run_bq_query(query, ttl_hours=1.0)

    result: dict[tuple, dict] = {}
    for row in rows:
        key = (row["card_id"], int(row["aa_version"]))
        currency = row["currency"]
        fp, lp = row["first_price"], row["last_price"]
        if fp and lp and fp != 0:
            change = float(lp) - float(fp)
            pct = change / float(fp) * 100
        else:
            change = pct = None
        entry = result.setdefault(key, {})
        entry[f"{currency}_change"] = change
        entry[f"{currency}_pct"] = pct

    return result


def get_watchlist_aggregate_price_data(card_versions: list[tuple[str, int, int]], days: int = 90) -> dict[str, list[dict]]:
    """
    Get aggregated daily portfolio value and per-card release dates for a set of
    (card_id, aa_version, quantity) tuples in a single query.

    Prices are weighted by quantity so the portfolio total reflects how many copies
    the user owns.  The date filter for totals is applied inside the query; release
    dates are derived from the full unfiltered history so they are always accurate.

    Each card version is forward-filled with its last known price: if a crawl is
    missing a card on a given day, the previous price is carried forward instead of
    dropping the card out of the sum (which would make the portfolio total collapse
    on days with incomplete price data).

    Returns:
        {
          'eur': [{'date': ..., 'price': ...}, ...],
          'usd': [...],
          'releases': [{'card_id': ..., 'aa_version': ..., 'date': ...}, ...],
        }
    """
    if not card_versions:
        return {'eur': [], 'usd': [], 'releases': []}

    history_tbl = get_bq_table_id(CardPrice).replace(":", ".")

    pair_filters = " OR ".join(
        f"(card_id = {bq_string_literal(card_id)} AND aa_version = {int(aa_version)})"
        for card_id, aa_version, *_ in card_versions
    )

    # Inline quantities as a VALUES CTE so we can weight the SUM
    qty_rows = " UNION ALL ".join(
        f"SELECT {bq_string_literal(card_id)} AS card_id, {int(aa_version)} AS aa_version, {max(1, int(qty))} AS quantity"
        for card_id, aa_version, *rest in card_versions
        for qty in [rest[0] if rest else 1]
    )

    query = f"""
    WITH quantities AS (
      {qty_rows}
    ),
    all_prices AS (
      -- One row per card/version/currency/day: the newest crawl of that day.
      -- The 1:1 shape is required by the grid join below, otherwise repeated
      -- crawls would multiply a card's contribution to the portfolio sum.
      SELECT card_id, aa_version, currency, price_date, price AS avg_price
      FROM (
        SELECT
          p.card_id,
          p.aa_version,
          p.currency,
          DATE(p.create_timestamp) AS price_date,
          p.price,
          ROW_NUMBER() OVER (
            PARTITION BY p.card_id, p.aa_version, p.currency, DATE(p.create_timestamp)
            ORDER BY p.create_timestamp DESC
          ) AS rn
        FROM `{history_tbl}` p
        WHERE ({pair_filters})
          AND language = 'en'
          AND currency IN ('eur', 'usd')
      )
      WHERE rn = 1
    ),
    -- Last known price per card/version/currency from before the window, anchored
    -- one day before the window start so it can be carried into the window
    anchor_prices AS (
      SELECT card_id, aa_version, currency, anchor_date AS price_date, avg_price
      FROM (
        SELECT
          card_id, aa_version, currency, avg_price,
          DATE_SUB(DATE_SUB(CURRENT_DATE(), INTERVAL {days} DAY), INTERVAL 1 DAY) AS anchor_date,
          ROW_NUMBER() OVER (
            PARTITION BY card_id, aa_version, currency ORDER BY price_date DESC
          ) AS rn
        FROM all_prices
        WHERE price_date < DATE_SUB(CURRENT_DATE(), INTERVAL {days} DAY)
      )
      WHERE rn = 1
    ),
    known_prices AS (
      SELECT card_id, aa_version, currency, price_date, avg_price
      FROM all_prices
      WHERE price_date >= DATE_SUB(CURRENT_DATE(), INTERVAL {days} DAY)
      UNION ALL
      SELECT card_id, aa_version, currency, price_date, avg_price FROM anchor_prices
    ),
    date_spine AS (
      SELECT DISTINCT price_date FROM known_prices
    ),
    -- Every card/version/currency gets a row per date so gaps can be filled
    grid AS (
      SELECT s.price_date, q.card_id, q.aa_version, q.quantity, cur AS currency
      FROM date_spine s
      CROSS JOIN quantities q
      CROSS JOIN UNNEST(['eur', 'usd']) AS cur
    ),
    filled AS (
      SELECT
        g.price_date,
        g.currency,
        g.quantity,
        LAST_VALUE(kp.avg_price IGNORE NULLS) OVER (
          PARTITION BY g.card_id, g.aa_version, g.currency
          ORDER BY g.price_date
          ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) AS price
      FROM grid g
      LEFT JOIN known_prices kp
        ON kp.card_id = g.card_id
       AND kp.aa_version = g.aa_version
       AND kp.currency = g.currency
       AND kp.price_date = g.price_date
    ),
    daily_totals AS (
      SELECT
        'price'    AS record_type,
        currency,
        price_date AS date,
        SUM(price * quantity) AS value,
        CAST(NULL AS STRING)  AS card_id,
        CAST(NULL AS INT64)   AS aa_version
      FROM filled
      WHERE price IS NOT NULL
        AND price_date >= DATE_SUB(CURRENT_DATE(), INTERVAL {days} DAY)
      GROUP BY currency, price_date
    ),
    first_dates AS (
      SELECT
        'release'  AS record_type,
        'eur'      AS currency,
        MIN(price_date) AS date,
        0.0        AS value,
        card_id,
        aa_version
      FROM all_prices
      WHERE currency = 'eur'
      GROUP BY card_id, aa_version
    )
    SELECT * FROM daily_totals
    UNION ALL
    SELECT * FROM first_dates
    ORDER BY date ASC
    """

    rows = run_bq_query(query, ttl_hours=1.0)

    result: dict = {'eur': [], 'usd': [], 'releases': []}
    for row in rows:
        record_type = row['record_type']
        date_val = row['date'].isoformat() if hasattr(row['date'], 'isoformat') else str(row['date'])
        if record_type == 'price':
            result[row['currency']].append({
                'date': date_val,
                'price': float(row['value']) if row['value'] is not None else None,
            })
        else:
            result['releases'].append({
                'card_id': row['card_id'],
                'aa_version': int(row['aa_version']),
                'date': date_val,
            })

    return result


def get_sealed_watchlist_aggregate_price_data(product_qty_pairs: list[tuple[str, str, int]], days: int = 90) -> dict[str, list[dict]]:
    """
    Returns daily aggregated price totals across all watched sealed products,
    weighted by quantity, for both EUR and USD.

    Each product is valued at its market price (CardNexus: Cardmarket for EUR, TCGplayer for USD) where one is
    known, otherwise at its FROM price, consistent with get_sealed_watchlist_totals. Both series are forward-filled
    with their last known price, so a day with an incomplete crawl does not drop products out of the total.

    Args:
        product_qty_pairs: list of (product_id, marketplace, quantity) tuples
        days: lookback window in days

    Returns:
        {'eur': [{'date': ..., 'price': float}, ...], 'usd': [...]}
    """
    from op_tcg.backend.models.sealed import SealedProductPrice
    if not product_qty_pairs:
        return {'eur': [], 'usd': []}

    price_tbl = get_bq_table_id(SealedProductPrice).replace(":", ".")
    cardnexus_tbl = get_bq_table_id(CardNexusSealedPriceView).replace(":", ".")

    product_ids = ", ".join(bq_string_literal(pid) for pid, _, _ in product_qty_pairs)
    # Look back beyond the window so a product whose last price predates it still
    # contributes a carried-forward value
    lookback_days = days + 365

    query = f"""
    WITH quantities AS (
        SELECT product_id, marketplace, quantity
        FROM UNNEST([
            STRUCT{f", STRUCT".join(f"({bq_string_literal(pid)} AS product_id, {bq_string_literal(mkt)} AS marketplace, {int(qty)} AS quantity)" for pid, mkt, qty in product_qty_pairs)}
        ])
    ),
    from_prices AS (
        -- Newest crawl per product/marketplace/currency/day; the 1:1 shape is
        -- required by the grid join below
        SELECT product_id, marketplace, currency, price_date, price AS avg_price
        FROM (
            SELECT
                spp.product_id,
                spp.marketplace,
                spp.currency,
                DATE(spp.create_timestamp) AS price_date,
                spp.price,
                ROW_NUMBER() OVER (
                    PARTITION BY spp.product_id, spp.marketplace, spp.currency, DATE(spp.create_timestamp)
                    ORDER BY spp.create_timestamp DESC
                ) AS rn
            FROM `{price_tbl}` spp
            WHERE spp.price_type = 'from'
              AND spp.product_id IN ({product_ids})
              AND spp.create_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {lookback_days} DAY)
        )
        WHERE rn = 1
    ),
    market_prices AS (
        -- Market value (low price as fallback) per product/currency/day, finishes and languages averaged
        SELECT
            sealed_product_id AS product_id,
            IF(marketplace = 'cardmarket', 'eur', 'usd') AS currency,
            date AS price_date,
            AVG(COALESCE(market_value, low)) AS avg_price
        FROM `{cardnexus_tbl}`
        WHERE sealed_product_id IN ({product_ids})
          AND marketplace IN ('cardmarket', 'tcgplayer')
          AND COALESCE(market_value, low) IS NOT NULL
          AND date >= DATE_SUB(CURRENT_DATE(), INTERVAL {lookback_days} DAY)
        GROUP BY product_id, currency, price_date
    ),
    all_prices AS (
        SELECT product_id, marketplace, currency, price_date, avg_price, 'from' AS source FROM from_prices
        UNION ALL
        -- Market prices are not per marketplace; attach them to every watched marketplace of the product
        SELECT mp.product_id, q.marketplace, mp.currency, mp.price_date, mp.avg_price, 'market' AS source
        FROM market_prices mp
        JOIN (SELECT DISTINCT product_id, marketplace FROM quantities) q ON q.product_id = mp.product_id
    ),
    -- Last known price per product/marketplace/currency/source from before the window,
    -- anchored one day before the window start
    anchor_prices AS (
        SELECT product_id, marketplace, currency, source, anchor_date AS price_date, avg_price
        FROM (
            SELECT
                product_id, marketplace, currency, source, avg_price,
                DATE_SUB(DATE_SUB(CURRENT_DATE(), INTERVAL {days} DAY), INTERVAL 1 DAY) AS anchor_date,
                ROW_NUMBER() OVER (
                    PARTITION BY product_id, marketplace, currency, source ORDER BY price_date DESC
                ) AS rn
            FROM all_prices
            WHERE price_date < DATE_SUB(CURRENT_DATE(), INTERVAL {days} DAY)
        )
        WHERE rn = 1
    ),
    known_prices AS (
        SELECT product_id, marketplace, currency, source, price_date, avg_price
        FROM all_prices
        WHERE price_date >= DATE_SUB(CURRENT_DATE(), INTERVAL {days} DAY)
        UNION ALL
        SELECT product_id, marketplace, currency, source, price_date, avg_price FROM anchor_prices
    ),
    date_spine AS (
        SELECT DISTINCT price_date FROM known_prices
    ),
    grid AS (
        SELECT s.price_date, q.product_id, q.marketplace, q.quantity, cur AS currency, src AS source
        FROM date_spine s
        CROSS JOIN quantities q
        CROSS JOIN UNNEST(['eur', 'usd']) AS cur
        CROSS JOIN UNNEST(['from', 'market']) AS src
    ),
    filled AS (
        SELECT
            g.price_date,
            g.product_id,
            g.marketplace,
            g.currency,
            g.source,
            g.quantity,
            LAST_VALUE(kp.avg_price IGNORE NULLS) OVER (
                PARTITION BY g.product_id, g.marketplace, g.currency, g.source
                ORDER BY g.price_date
                ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
            ) AS price
        FROM grid g
        LEFT JOIN known_prices kp
          ON kp.product_id = g.product_id
         AND kp.marketplace = g.marketplace
         AND kp.currency = g.currency
         AND kp.source = g.source
         AND kp.price_date = g.price_date
    ),
    product_values AS (
        -- Market price where known, otherwise the FROM price
        SELECT
            price_date,
            currency,
            ANY_VALUE(quantity) AS quantity,
            COALESCE(MAX(IF(source = 'market', price, NULL)), MAX(IF(source = 'from', price, NULL))) AS price
        FROM filled
        GROUP BY price_date, currency, product_id, marketplace
    )
    SELECT currency, price_date, SUM(price * quantity) AS total_price
    FROM product_values
    WHERE price IS NOT NULL
      AND price_date >= DATE_SUB(CURRENT_DATE(), INTERVAL {days} DAY)
    GROUP BY currency, price_date
    ORDER BY currency, price_date ASC
    """

    rows = run_bq_query(query, ttl_hours=1.0)
    result: dict[str, list[dict]] = {'eur': [], 'usd': []}
    for row in rows:
        cur = row['currency']
        date_val = row['price_date']
        date_str = date_val.isoformat() if hasattr(date_val, 'isoformat') else str(date_val)
        price = float(row['total_price']) if row['total_price'] is not None else None
        if cur in result:
            result[cur].append({'date': date_str, 'price': price})
    return result


def get_sealed_product_price_history(product_id: str, currency: CardCurrency, days: int = 90) -> dict[str, list[dict]]:
    """Returns FROM and TREND price history for a single sealed product."""
    from op_tcg.backend.models.sealed import SealedProductPrice
    price_tbl = get_bq_table_id(SealedProductPrice).replace(":", ".")

    query = f"""
    WITH latest_per_marketplace AS (
        -- Newest crawl per marketplace/price type/day
        SELECT marketplace, price_type, price_date, price
        FROM (
            SELECT
                marketplace,
                price_type,
                DATE(create_timestamp) AS price_date,
                price,
                ROW_NUMBER() OVER (
                    PARTITION BY marketplace, price_type, DATE(create_timestamp)
                    ORDER BY create_timestamp DESC
                ) AS rn
            FROM `{price_tbl}`
            WHERE product_id = {bq_string_literal(product_id)}
              AND currency = '{currency}'
              AND create_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {days} DAY)
        )
        WHERE rn = 1
    ),
    daily AS (
        -- Averages across marketplaces; a single marketplace is a pass-through
        SELECT price_type, price_date, AVG(price) AS avg_price
        FROM latest_per_marketplace
        GROUP BY price_type, price_date
    )
    SELECT price_type, price_date, avg_price AS price
    FROM daily
    ORDER BY price_type, price_date ASC
    """

    rows = run_bq_query(query, ttl_hours=None)
    result: dict[str, list[dict]] = {'from': [], 'trend': []}
    for row in rows:
        pt = row['price_type']
        date_val = row['price_date']
        date_str = date_val.isoformat() if hasattr(date_val, 'isoformat') else str(date_val)
        price = float(row['price']) if row['price'] is not None else None
        if pt in result:
            result[pt].append({'date': date_str, 'price': price})
    return result


def get_cardnexus_sealed_price_history(product_id: str, days: int = 90) -> dict[str, list[dict]]:
    """CardNexus price history of one of our sealed products for both marketplaces, ascending by date:
    Cardmarket under 'eur', TCGplayer under 'usd', each as [{'date', 'price'}, ...].

    The price is the market value, falling back to the low price where CardNexus reports no market value;
    several finishes and languages are averaged per day.
    """
    query = f"""
    SELECT marketplace, date AS price_date, AVG(COALESCE(market_value, low)) AS price
    FROM `{get_bq_table_id(CardNexusSealedPriceView)}`
    WHERE sealed_product_id = {bq_string_literal(product_id)}
      AND marketplace IN ('cardmarket', 'tcgplayer')
      AND date >= DATE_SUB(CURRENT_DATE(), INTERVAL {int(days)} DAY)
      AND COALESCE(market_value, low) IS NOT NULL
    GROUP BY marketplace, price_date
    ORDER BY marketplace, price_date ASC
    """
    # CardNexus prices are only updated twice a week
    rows = run_bq_query(query, ttl_hours=24.0)
    result: dict[str, list[dict]] = {'eur': [], 'usd': []}
    for row in rows:
        currency = _CARDNEXUS_MARKETPLACE_TO_CURRENCY.get(row['marketplace'])
        if currency:
            date_val = row['price_date']
            result[currency].append({
                'date': date_val.isoformat() if hasattr(date_val, 'isoformat') else str(date_val),
                'price': float(row['price']),
            })
    return result


def get_sealed_watchlist_totals(entries: list[dict]) -> tuple[float, float]:
    """(EUR, USD) value of sealed watchlist entries, weighted by quantity. Uses the market price where available,
    otherwise the FROM price; products without any price count as 0."""
    if not entries:
        return 0.0, 0.0
    totals = []
    for currency in (CardCurrency.EURO, CardCurrency.US_DOLLAR):
        prices = {(p['id'], p.get('marketplace', 'cardmarket')): get_sealed_current_price(p) or 0.0
                  for p in get_sealed_product_prices(currency) if p.get('id')}
        totals.append(sum(
            prices.get((e.get('product_id', ''), e.get('marketplace', 'cardmarket')), 0.0) * max(1, int(e.get('quantity', 1)))
            for e in entries
        ))
    return totals[0], totals[1]


def get_sealed_product_prices(currency: CardCurrency) -> list[dict]:
    """Latest FROM/TREND price per sealed product, plus the latest CardNexus market value as market_price.

    The CardNexus marketplace follows the currency (Cardmarket for EUR, TCGplayer for USD). market_price is the
    market value, falling back to the low price, averaged over finishes; None where the product is unmatched.
    cardmarket_id/tcgplayer_id are the CardNexus-listed marketplace ids for direct product links and
    cardnexus_product_id the matched CardNexus product (all None if unmatched).
    """
    from op_tcg.backend.models.sealed import SealedProduct, SealedProductPrice
    product_tbl = get_bq_table_id(SealedProduct).replace(":", ".")
    price_tbl = get_bq_table_id(SealedProductPrice).replace(":", ".")
    cardnexus_tbl = get_bq_table_id(CardNexusSealedPriceView).replace(":", ".")
    mapping_tbl = get_bq_table_id(CardNexusSealedProductMapping).replace(":", ".")
    cardnexus_marketplace = _CURRENCY_TO_CARDNEXUS_MARKETPLACE[str(currency)]

    query = f"""
    WITH ranked AS (
        SELECT
            product_id,
            marketplace,
            price_type,
            price,
            ROW_NUMBER() OVER(
                PARTITION BY product_id, marketplace, price_type
                ORDER BY create_timestamp DESC
            ) AS rn
        FROM `{price_tbl}`
        WHERE currency = '{currency}'
    ),
    latest_prices AS (
        SELECT
            product_id,
            marketplace,
            MAX(CASE WHEN price_type = 'from'  THEN price END) AS from_price,
            MAX(CASE WHEN price_type = 'trend' THEN price END) AS trend_price
        FROM ranked
        WHERE rn = 1
        GROUP BY product_id, marketplace
    ),
    cardnexus_latest AS (
        SELECT
            sealed_product_id,
            language,
            date AS market_price_date,
            AVG(COALESCE(market_value, low)) AS market_price
        FROM `{cardnexus_tbl}`
        WHERE sealed_product_id IS NOT NULL
          AND marketplace = '{cardnexus_marketplace}'
          AND COALESCE(market_value, low) IS NOT NULL
        GROUP BY sealed_product_id, language, date
        QUALIFY ROW_NUMBER() OVER (PARTITION BY sealed_product_id, language ORDER BY date DESC) = 1
    ),
    marketplace_ids AS (
        SELECT sealed_product_id, language, product_id AS cardnexus_product_id, cardmarket_id, tcgplayer_id
        FROM `{mapping_tbl}`
        WHERE matched
        -- Same tie-break as sealed.card_nexus_sealed_price_view
        QUALIFY ROW_NUMBER() OVER (PARTITION BY sealed_product_id, language ORDER BY product_id) = 1
    )
    SELECT
        p.id,
        p.name,
        p.product_type,
        p.language,
        p.url,
        p.image_url,
        p.gcs_image_url,
        p.release_date,
        p.marketplace,
        lp.from_price,
        lp.trend_price,
        cn.market_price,
        cn.market_price_date,
        ids.cardmarket_id,
        ids.tcgplayer_id,
        ids.cardnexus_product_id
    FROM `{product_tbl}` p
    LEFT JOIN latest_prices lp
        ON p.id = lp.product_id
        AND p.marketplace = lp.marketplace
    LEFT JOIN cardnexus_latest cn
        ON p.id = cn.sealed_product_id
        AND p.language = cn.language
    LEFT JOIN marketplace_ids ids
        ON p.id = ids.sealed_product_id
        AND p.language = ids.language
    ORDER BY p.product_type, COALESCE(p.release_date, DATE('2000-01-01')) DESC
    """
    return run_bq_query(query, ttl_hours=1.0)