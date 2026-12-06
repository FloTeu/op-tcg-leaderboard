from unittest.mock import MagicMock, patch

from op_tcg.backend.crawling.sealed_renames import SealedRename, apply_sealed_renames, find_sealed_renames
from op_tcg.backend.db import rename_sealed_watchlist_product
from op_tcg.backend.models.cards import OPTcgLanguage, OPTcgMarketplace
from op_tcg.backend.models.sealed import SealedProduct, SealedProductType

CM_IMG = "https://product-images.s3.cardmarket.com/1624/873067/873067.jpg"
OTHER_IMG = "https://product-images.s3.cardmarket.com/1624/800000/800000.jpg"
OLD, NEW = "op17-booster-box", "the-worlds-strongest-warriors-booster-box"


def _product(product_id: str, image_url: str | None = CM_IMG) -> SealedProduct:
    return SealedProduct(
        id=product_id, marketplace=OPTcgMarketplace.CARDMARKET, name=product_id,
        product_type=SealedProductType.BOOSTER_BOX, language=OPTcgLanguage.EN,
        url=f"https://www.cardmarket.com/en/OnePiece/Products/Booster-Boxes/{product_id}", image_url=image_url,
    )


def _row(product_id: str, image_url: str | None = CM_IMG) -> dict:
    return {"id": product_id, "marketplace": "cardmarket", "image_url": image_url}


# ---------------------------------------------------------------------------
# find_sealed_renames
# ---------------------------------------------------------------------------

def test_detects_rename_by_shared_cardmarket_id():
    renames = find_sealed_renames([_product(NEW)], [_row(OLD), _row(NEW)])
    assert renames == [SealedRename("cardmarket", OLD, NEW)]


def test_no_rename_when_old_slug_still_crawled():
    assert find_sealed_renames([_product(NEW), _product(OLD)], [_row(OLD)]) == []


def test_no_rename_when_cardmarket_id_is_ambiguous():
    crawled = [_product(NEW), _product("another-product")]
    assert find_sealed_renames(crawled, [_row(OLD)]) == []


def test_no_rename_for_different_cardmarket_ids_or_non_cardmarket_urls():
    assert find_sealed_renames([_product(NEW)], [_row(OLD, OTHER_IMG)]) == []
    gcs = "https://storage.googleapis.com/bucket/sealed/images/873067.webp"
    assert find_sealed_renames([_product(NEW)], [_row(OLD, gcs)]) == []
    assert find_sealed_renames([_product(NEW)], [_row(OLD, None)]) == []


def test_multiple_language_rows_of_old_product_yield_one_rename():
    assert len(find_sealed_renames([_product(NEW)], [_row(OLD), _row(OLD)])) == 1


# ---------------------------------------------------------------------------
# apply_sealed_renames
# ---------------------------------------------------------------------------

def _table(name: str):
    return MagicMock(project="proj", dataset_id="sealed", table_id=name)


def test_apply_moves_watchlists_then_prices_then_deletes_old_row():
    bq = MagicMock()
    with patch("op_tcg.backend.db.rename_sealed_watchlist_product", return_value=2) as move_watchlists:
        applied = apply_sealed_renames([SealedRename("cardmarket", OLD, NEW)], bq,
                                       _table("sealed_product"), _table("sealed_product_price"), firestore_db=object())

    assert applied == 1
    move_watchlists.assert_called_once()
    sqls = [c.args[0] for c in bq.query.call_args_list]
    assert sqls[0].startswith("UPDATE `proj.sealed.sealed_product_price` SET product_id = @new_id")
    assert sqls[1].startswith("DELETE FROM `proj.sealed.sealed_product`")


def test_apply_keeps_old_row_when_watchlist_migration_fails():
    bq = MagicMock()
    with patch("op_tcg.backend.db.rename_sealed_watchlist_product", side_effect=RuntimeError("permission denied")):
        applied = apply_sealed_renames([SealedRename("cardmarket", OLD, NEW)], bq,
                                       _table("sealed_product"), _table("sealed_product_price"), firestore_db=object())
    assert applied == 0
    bq.query.assert_not_called()


def test_apply_keeps_old_row_when_price_update_fails():
    bq = MagicMock()
    bq.query.return_value.result.side_effect = RuntimeError("streaming buffer")
    with patch("op_tcg.backend.db.rename_sealed_watchlist_product", return_value=0):
        applied = apply_sealed_renames([SealedRename("cardmarket", OLD, NEW)], bq,
                                       _table("sealed_product"), _table("sealed_product_price"), firestore_db=object())
    assert applied == 0
    assert not any(c.args[0].startswith("DELETE") for c in bq.query.call_args_list)


def test_apply_skips_without_firestore():
    bq = MagicMock()
    assert apply_sealed_renames([SealedRename("cardmarket", OLD, NEW)], bq,
                                _table("sealed_product"), _table("sealed_product_price"), firestore_db=None) == 0
    bq.query.assert_not_called()


# ---------------------------------------------------------------------------
# rename_sealed_watchlist_product (Firestore)
# ---------------------------------------------------------------------------

def _firestore_with(old_data: dict, target_data: dict | None):
    db = MagicMock()
    old_doc = MagicMock()
    old_doc.to_dict.return_value = old_data
    db.collection_group.return_value.where.return_value.stream.return_value = [old_doc]
    target_snapshot = MagicMock(exists=target_data is not None)
    target_snapshot.to_dict.return_value = target_data
    target_ref = old_doc.reference.parent.document.return_value
    target_ref.get.return_value = target_snapshot
    return db, old_doc, target_ref


def test_watchlist_entry_is_moved_to_new_id():
    old = {"product_id": OLD, "marketplace": "cardmarket", "quantity": 3, "tags": ["box"], "purchase_price": 90.0}
    db, old_doc, target_ref = _firestore_with(old, target_data=None)

    assert rename_sealed_watchlist_product(db, OLD, NEW) == 1

    old_doc.reference.parent.document.assert_called_once_with(f"{NEW}__cardmarket")
    batch = db.batch.return_value
    batch.set.assert_called_once_with(target_ref, {**old, "product_id": NEW})
    batch.delete.assert_called_once_with(old_doc.reference)
    batch.commit.assert_called_once()


def test_watchlist_entry_is_merged_when_user_already_watches_new_id():
    old = {"product_id": OLD, "marketplace": "cardmarket", "quantity": 2, "tags": ["box", "sealed"], "purchase_price": 80.0}
    new = {"product_id": NEW, "marketplace": "cardmarket", "quantity": 1, "tags": ["box"], "purchase_price": None}
    db, old_doc, target_ref = _firestore_with(old, target_data=new)

    rename_sealed_watchlist_product(db, OLD, NEW)

    db.batch.return_value.update.assert_called_once_with(
        target_ref, {"quantity": 3, "tags": ["box", "sealed"], "purchase_price": 80.0},
    )
    db.batch.return_value.delete.assert_called_once_with(old_doc.reference)


def test_watchlist_without_entries_does_not_commit():
    db = MagicMock()
    db.collection_group.return_value.where.return_value.stream.return_value = []
    assert rename_sealed_watchlist_product(db, OLD, NEW) == 0
    db.batch.return_value.commit.assert_not_called()
