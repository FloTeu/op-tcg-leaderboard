-- Latest CardNexus Cardmarket (EUR) / TCGplayer (USD) price per card print, plus the CardNexus-listed external ids
-- for building direct marketplace links. One row per matched (card_id, language, aa_version), even without prices.
-- Price is the market value, falling back to the low price where CardNexus reports no market value.
WITH mapping AS (
    SELECT product_id, finish, card_id, language, aa_version, tcgplayer_id, cardmarket_id
    FROM `cards.card_nexus_card_product_mapping`
    WHERE matched
    -- Guard against several CardNexus products matching the same print
    QUALIFY ROW_NUMBER() OVER (PARTITION BY card_id, language, aa_version ORDER BY product_id) = 1
),
latest_prices AS (
    SELECT product_id, finish, marketplace, date, COALESCE(market_value, low) AS price
    FROM `cardnexus_raw.card_nexus_price`
    WHERE marketplace IN ('cardmarket', 'tcgplayer')
        AND COALESCE(market_value, low) IS NOT NULL
    QUALIFY ROW_NUMBER() OVER (PARTITION BY product_id, finish, marketplace ORDER BY date DESC) = 1
)
SELECT
    m.card_id,
    m.language,
    m.aa_version,
    m.tcgplayer_id AS cardnexus_tcgplayer_id,
    m.cardmarket_id AS cardnexus_cardmarket_id,
    MAX(IF(p.marketplace = 'cardmarket', p.price, NULL)) AS cardnexus_cardmarket_eur,
    MAX(IF(p.marketplace = 'tcgplayer', p.price, NULL)) AS cardnexus_tcgplayer_usd,
    MAX(p.date) AS cardnexus_price_date
FROM mapping m
LEFT JOIN latest_prices p
    ON p.product_id = m.product_id
    AND p.finish = m.finish
GROUP BY m.card_id, m.language, m.aa_version, m.tcgplayer_id, m.cardmarket_id
