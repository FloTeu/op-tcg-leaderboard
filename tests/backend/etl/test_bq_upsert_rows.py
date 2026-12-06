from unittest.mock import MagicMock

from op_tcg.backend.etl.load import bq_upsert_rows
from op_tcg.backend.models.cards import OPTcgLanguage, OPTcgMarketplace
from op_tcg.backend.models.sealed import SealedProduct, SealedProductType


def _capture_merge_sql(rows) -> str:
    client = MagicMock()
    client.create_table.side_effect = lambda table: table
    client.insert_rows_json.return_value = []
    client.query.return_value.num_dml_affected_rows = len(rows)

    target = MagicMock(project="proj", dataset_id="sealed", table_id="sealed_product")
    bq_upsert_rows(rows, client=client, table=target)
    return client.query.call_args.args[0]


def _product(**kwargs) -> SealedProduct:
    return SealedProduct(
        id="op17-booster-box",
        marketplace=OPTcgMarketplace.CARDMARKET,
        name="OP17 Booster Box",
        product_type=SealedProductType.BOOSTER_BOX,
        language=OPTcgLanguage.EN,
        url="https://www.cardmarket.com/en/OnePiece/Products/Booster-Boxes/op17-booster-box",
        **kwargs,
    )


def test_gcs_image_url_prefers_new_source_value_and_keeps_target_on_null():
    sql = _capture_merge_sql([_product(gcs_image_url="https://storage.googleapis.com/b/sealed/images/x.webp")])
    # New non-NULL value (re-upload after image change) must replace the stored one,
    # while a NULL source falls back to the existing target value.
    assert "target.`gcs_image_url` = COALESCE(source.`gcs_image_url`, target.`gcs_image_url`)" in sql


def test_image_url_never_downgrades_from_gcs():
    sql = _capture_merge_sql([_product(image_url="https://product-images.s3.cardmarket.com/1624/873067/873067.jpg")])
    assert (
        "target.`image_url` = IF(STARTS_WITH(target.`image_url`, 'https://storage.googleapis.com'), "
        "target.`image_url`, source.`image_url`)"
    ) in sql


def test_temp_table_is_deleted():
    client = MagicMock()
    client.create_table.side_effect = lambda table: table
    client.insert_rows_json.return_value = []
    target = MagicMock(project="proj", dataset_id="sealed", table_id="sealed_product")
    bq_upsert_rows([_product()], client=client, table=target)
    client.delete_table.assert_called_once()
