"""
Detect and resolve renamed Cardmarket sealed products.

Our SealedProduct.id is the Cardmarket URL slug. When Cardmarket reveals the real name of
a product (e.g. "OP17 Booster Box" → "OP17 The World's Strongest Warriors Booster Box"),
the slug changes but the numeric Cardmarket product id does not. That id is embedded in
the product image URL (`.../1624/873067/873067.jpg`), so we use it to recognise renames
and move the old product's data over to the new slug instead of keeping a stale duplicate.
"""
import logging
from dataclasses import dataclass
from typing import Iterable

from google.cloud import bigquery

from op_tcg.backend.etl.transform import extract_cardmarket_id_from_image_url
from op_tcg.backend.models.sealed import SealedProduct

logger = logging.getLogger(__name__)

_CARDMARKET_IMAGE_HOST = "cardmarket.com"


@dataclass(frozen=True)
class SealedRename:
    marketplace: str
    old_id: str
    new_id: str


def _cardmarket_id(image_url: str | None) -> str | None:
    # Only Cardmarket CDN urls carry the product id; GCS/other urls must never match.
    if not image_url or _CARDMARKET_IMAGE_HOST not in image_url:
        return None
    return extract_cardmarket_id_from_image_url(image_url)


def find_sealed_renames(crawled: Iterable[SealedProduct], existing_rows: Iterable[dict]) -> list[SealedRename]:
    """
    Pair existing products with crawled products that share a Cardmarket product id but
    have a different slug. *existing_rows* are {"id", "marketplace", "image_url"} records.

    An existing product only counts as renamed when its own slug was not crawled in this
    run, and the Cardmarket id maps to exactly one crawled slug (otherwise it's ambiguous).
    """
    crawled = list(crawled)
    crawled_keys = {(str(p.marketplace), p.id) for p in crawled}

    new_ids_by_cm_id: dict[tuple[str, str], set[str]] = {}
    for product in crawled:
        cm_id = _cardmarket_id(product.image_url)
        if cm_id:
            new_ids_by_cm_id.setdefault((str(product.marketplace), cm_id), set()).add(product.id)

    renames: dict[tuple[str, str], SealedRename] = {}
    for row in existing_rows:
        marketplace, old_id = str(row["marketplace"]), row["id"]
        cm_id = _cardmarket_id(row.get("image_url"))
        if not cm_id or (marketplace, old_id) in crawled_keys:
            continue
        new_ids = new_ids_by_cm_id.get((marketplace, cm_id), set())
        if len(new_ids) != 1:
            if len(new_ids) > 1:
                logger.warning("Cardmarket id %s maps to several crawled products %s — skipping rename of %s",
                               cm_id, sorted(new_ids), old_id)
            continue
        new_id = next(iter(new_ids))
        if new_id != old_id:
            renames[(marketplace, old_id)] = SealedRename(marketplace, old_id, new_id)
    return list(renames.values())


def load_existing_sealed_rows(bq_client: bigquery.Client, product_table: bigquery.Table) -> list[dict]:
    table_id = f"{product_table.project}.{product_table.dataset_id}.{product_table.table_id}"
    rows = bq_client.query_and_wait(f"SELECT DISTINCT id, marketplace, image_url FROM `{table_id}`")
    return [dict(row.items()) for row in rows]


def apply_sealed_renames(
    renames: list[SealedRename],
    bq_client: bigquery.Client,
    product_table: bigquery.Table,
    price_table: bigquery.Table,
    firestore_db,
) -> int:
    """
    Move each renamed product's data to its new id, in an order that is safe to retry:
    watchlists → price history → delete the old product row. A failure aborts only that
    rename; the old row stays, so the rename is detected and retried on the next run.

    Returns the number of renames fully applied.
    """
    from op_tcg.backend.db import rename_sealed_watchlist_product

    if not renames:
        return 0
    if firestore_db is None:
        logger.error("Firestore unavailable — skipping %d sealed product rename(s) to protect watchlists", len(renames))
        return 0

    product_tbl = f"{product_table.project}.{product_table.dataset_id}.{product_table.table_id}"
    price_tbl = f"{price_table.project}.{price_table.dataset_id}.{price_table.table_id}"
    applied = 0
    for rename in renames:
        params = bigquery.QueryJobConfig(query_parameters=[
            bigquery.ScalarQueryParameter("old_id", "STRING", rename.old_id),
            bigquery.ScalarQueryParameter("new_id", "STRING", rename.new_id),
            bigquery.ScalarQueryParameter("marketplace", "STRING", rename.marketplace),
        ])
        try:
            moved_watchlists = rename_sealed_watchlist_product(
                firestore_db, rename.old_id, rename.new_id, rename.marketplace,
            )
            price_job = bq_client.query(
                f"UPDATE `{price_tbl}` SET product_id = @new_id "
                f"WHERE product_id = @old_id AND marketplace = @marketplace",
                job_config=params,
            )
            price_job.result()
            bq_client.query(
                f"DELETE FROM `{product_tbl}` WHERE id = @old_id AND marketplace = @marketplace",
                job_config=params,
            ).result()
        except Exception as exc:
            logger.error("Failed to rename sealed product %s → %s (will retry next run): %s",
                         rename.old_id, rename.new_id, exc)
            continue
        applied += 1
        logger.info("Renamed sealed product %s → %s (%d watchlist entries, %s price rows)",
                    rename.old_id, rename.new_id, moved_watchlists, price_job.num_dml_affected_rows)
    return applied
