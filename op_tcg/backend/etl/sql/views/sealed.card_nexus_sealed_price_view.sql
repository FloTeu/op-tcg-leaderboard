-- CardNexus sealed-product price history, shaped like our SealedProductPrice table.
-- sealed_product_id/language link to our own SealedProduct via CardNexusSealedProductMapping (NULL if unmatched);
-- if several CardNexus products match the same SealedProduct, only one of them is linked.
WITH mapping AS (
    SELECT product_id, sealed_product_id, language
    FROM `sealed.card_nexus_sealed_product_mapping`
    WHERE matched
    QUALIFY ROW_NUMBER() OVER (PARTITION BY sealed_product_id, language ORDER BY product_id) = 1
)
SELECT
    p.product_id,
    m.sealed_product_id,
    m.language,
    p.name,
    p.product_category,
    h.marketplace,
    h.finish,
    h.date,
    h.currency,
    h.low,
    h.mid,
    h.high,
    h.market_value,
    'cardnexus' AS source
FROM `cardnexus_raw.card_nexus_price` h
JOIN `cardnexus_raw.card_nexus_sealed_product` p
    ON h.product_id = p.product_id
LEFT JOIN mapping m
    ON h.product_id = m.product_id
