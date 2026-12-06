import pytest

from op_tcg.backend.crawling.spiders.cardmarket_sealed import (
    detect_language,
    extract_product_id,
    parse_gallery_page,
    parse_price,
    _strip_price_suffix,
)
from op_tcg.backend.models.cards import OPTcgLanguage
from op_tcg.backend.models.sealed import SealedProductType, SealedPriceType


# --- _strip_price_suffix ---

@pytest.mark.parametrize("text,expected", [
    (
        "OP12-JP Legacy of the Master Booster Box Case (12x Booster Box) (Non-English) From 999,95 €",
        "OP12-JP Legacy of the Master Booster Box Case (12x Booster Box) (Non-English)",
    ),
    (
        "OP01 Romance Dawn Booster Box (English) Trend 92,50 €",
        "OP01 Romance Dawn Booster Box (English)",
    ),
    # Name without price suffix is unchanged
    (
        "OP01 Romance Dawn Booster Box (English)",
        "OP01 Romance Dawn Booster Box (English)",
    ),
    # "From" inside product name (not a price suffix) is preserved
    (
        "Signals from the Future Booster Box",
        "Signals from the Future Booster Box",
    ),
])
def test_strip_price_suffix(text, expected):
    assert _strip_price_suffix(text) == expected


# --- parse_price ---

@pytest.mark.parametrize("text,expected", [
    ("89,99 €", 89.99),
    ("1.299,99 €", 1299.99),
    ("1,299.99 €", 1299.99),
    ("92.50 €", 92.50),
    ("0,00 €", 0.0),
])
def test_parse_price(text, expected):
    assert parse_price(text) == pytest.approx(expected, rel=1e-3)


def test_parse_price_invalid():
    assert parse_price("N/A") is None
    assert parse_price("") is None


# --- detect_language ---

@pytest.mark.parametrize("name,expected", [
    ("OP01 Romance Dawn Booster Box (English)", OPTcgLanguage.EN),
    ("OP01 Romance Dawn Booster Box (Japanese)", OPTcgLanguage.JP),
    ("OP01 Romance Dawn Booster Box (EN)", OPTcgLanguage.EN),
    ("OP01 Romance Dawn Booster Box (JP)", OPTcgLanguage.JP),
    ("OP01 Romance Dawn Booster Box", OPTcgLanguage.EN),  # default
    ("OP05 Awakening of the New Era Booster Display JPN", OPTcgLanguage.JP),
    # JP embedded as country-code prefix after hyphen (no word boundary after P)
    ("OP10-JPRoyal Blood Booster Box (Non-English)", OPTcgLanguage.JP),
    ("OP10-JPRoyal Blood Booster Box", OPTcgLanguage.JP),
    # Non-English should NOT resolve to EN despite containing "English"
    ("Some Product (Non-English)", OPTcgLanguage.JP),
])
def test_detect_language(name, expected):
    assert detect_language(name) == expected


# --- extract_product_id ---

@pytest.mark.parametrize("url,expected", [
    (
        "https://www.cardmarket.com/en/OnePiece/Products/Booster-Boxes/OP01-Romance-Dawn-Booster-Box",
        "op01-romance-dawn-booster-box",
    ),
    (
        "/en/OnePiece/Products/Starter-Decks/ST01-Straw-Hat-Crew",
        "st01-straw-hat-crew",
    ),
    (
        "https://www.cardmarket.com/en/OnePiece/Products/Booster-Boxes/OP01-Romance-Dawn-Booster-Box/",
        "op01-romance-dawn-booster-box",
    ),
])
def test_extract_product_id(url, expected):
    assert extract_product_id(url) == expected


# --- parse_gallery_page ---

_IMG_EN = "https://static.cardmarket.com/img/op01-booster-en.jpg"
_IMG_JP = "https://static.cardmarket.com/img/op02-booster-jp.jpg"
_IMG_OP3 = "https://static.cardmarket.com/img/op03-booster.jpg"

_GALLERY_HTML_DT_DD = f"""
<html><body>
<div class="row">
  <div class="col-6">
    <img src="{_IMG_EN}" alt="OP01 EN" />
    <a href="/en/OnePiece/Products/Booster-Boxes/OP01-Romance-Dawn-Booster-Box"
       title="OP01 Romance Dawn Booster Box (English)">OP01 Romance Dawn Booster Box (English)</a>
    <dl>
      <dt>From</dt><dd>89,99 €</dd>
      <dt>Trend</dt><dd>92,50 €</dd>
    </dl>
  </div>
  <div class="col-6">
    <img src="{_IMG_JP}" alt="OP02 JP" />
    <a href="/en/OnePiece/Products/Booster-Boxes/OP02-Paramount-War-Booster-Box"
       title="OP02 Paramount War Booster Box (Japanese)">OP02 Paramount War Booster Box (Japanese)</a>
    <dl>
      <dt>From</dt><dd>150,00 €</dd>
      <dt>Trend</dt><dd>165,00 €</dd>
    </dl>
  </div>
</div>
</body></html>
"""

_GALLERY_HTML_SPAN = f"""
<html><body>
<div class="col-6 productCol">
  <img src="{_IMG_OP3}" alt="OP03" />
  <a href="/en/OnePiece/Products/Booster-Boxes/OP03-Pillars-Of-Strength-Booster-Box"
     title="OP03 Pillars of Strength Booster Box (English)">OP03 Pillars of Strength Booster Box</a>
  <div class="price-container">
    <span>From: </span><span class="color-primary">74,99 €</span>
    <span>Trend: </span><span class="color-primary">78,00 €</span>
  </div>
</div>
</body></html>
"""


def _prices_by_type(prices: list) -> dict:
    return {p.price_type: p for p in prices}


def test_parse_gallery_page_dt_dd():
    results = parse_gallery_page(_GALLERY_HTML_DT_DD, SealedProductType.BOOSTER_BOX)
    assert len(results) == 2

    product, prices = results[0]
    assert product.id == "op01-romance-dawn-booster-box"
    assert product.language == OPTcgLanguage.EN
    assert product.product_type == SealedProductType.BOOSTER_BOX
    assert product.image_url == _IMG_EN
    by_type = _prices_by_type(prices)
    assert by_type[SealedPriceType.TREND].price == pytest.approx(92.50)
    assert by_type[SealedPriceType.FROM].price == pytest.approx(89.99)

    product2, prices2 = results[1]
    assert product2.language == OPTcgLanguage.JP
    assert product2.image_url == _IMG_JP
    by_type2 = _prices_by_type(prices2)
    assert by_type2[SealedPriceType.TREND].price == pytest.approx(165.00)
    assert by_type2[SealedPriceType.FROM].price == pytest.approx(150.00)


def test_parse_gallery_page_span_prices():
    results = parse_gallery_page(_GALLERY_HTML_SPAN, SealedProductType.BOOSTER_BOX)
    assert len(results) == 1
    product, prices = results[0]
    assert product.id == "op03-pillars-of-strength-booster-box"
    assert product.image_url == _IMG_OP3
    by_type = _prices_by_type(prices)
    assert by_type[SealedPriceType.TREND].price == pytest.approx(78.00)
    assert by_type[SealedPriceType.FROM].price == pytest.approx(74.99)


def test_parse_gallery_page_skips_no_image():
    """Products without an image are skipped (navigation/category links)."""
    html = """
    <html><body>
      <div class="col-6">
        <a href="/en/OnePiece/Products/Booster-Boxes/OP01-Test" title="OP01 Test (English)">OP01 Test</a>
        <dl><dt>Trend</dt><dd>90,00 €</dd></dl>
      </div>
    </body></html>
    """
    results = parse_gallery_page(html, SealedProductType.BOOSTER_BOX)
    assert len(results) == 0


def test_parse_gallery_page_skips_category_links():
    html = """
    <html><body>
      <a href="/en/OnePiece/Products/Booster-Boxes">All Booster Boxes</a>
      <div class="col-6">
        <img src="https://static.cardmarket.com/img/op01.jpg" />
        <a href="/en/OnePiece/Products/Booster-Boxes/OP01-Test" title="OP01 Test (English)">OP01 Test</a>
      </div>
    </body></html>
    """
    results = parse_gallery_page(html, SealedProductType.BOOSTER_BOX)
    assert len(results) == 1
    assert results[0][0].id == "op01-test"


def test_parse_gallery_page_no_duplicates():
    img = "https://static.cardmarket.com/img/op01.jpg"
    html = f"""
    <html><body>
      <div class="col-6">
        <img src="{img}" />
        <a href="/en/OnePiece/Products/Booster-Boxes/OP01-Test" title="OP01 Test (English)">OP01 Test</a>
      </div>
      <div class="col-6">
        <img src="{img}" />
        <a href="/en/OnePiece/Products/Booster-Boxes/OP01-Test" title="OP01 Test (English)">OP01 Test again</a>
      </div>
    </body></html>
    """
    results = parse_gallery_page(html, SealedProductType.BOOSTER_BOX)
    assert len(results) == 1


def test_parse_gallery_page_only_from_price():
    """Products with only a From price (no Trend) still produce one price row."""
    html = f"""
    <html><body>
      <div class="col-6">
        <img src="https://static.cardmarket.com/img/op01.jpg" />
        <a href="/en/OnePiece/Products/Booster-Boxes/OP01-Test" title="OP01 Test (English)">OP01 Test</a>
        <dl><dt>From</dt><dd>55,00 €</dd></dl>
      </div>
    </body></html>
    """
    results = parse_gallery_page(html, SealedProductType.BOOSTER_BOX)
    assert len(results) == 1
    _, prices = results[0]
    by_type = _prices_by_type(prices)
    assert SealedPriceType.FROM in by_type
    assert SealedPriceType.TREND not in by_type
    assert by_type[SealedPriceType.FROM].price == pytest.approx(55.00)


# ---------------------------------------------------------------------------
# _safe_page_content
# ---------------------------------------------------------------------------

import asyncio
from unittest.mock import AsyncMock

from op_tcg.backend.crawling.spiders.cardmarket_sealed import _safe_page_content

_NAVIGATING_ERROR = RuntimeError(
    "Page.content: Unable to retrieve content because the page is navigating and changing the content."
)


def test_safe_page_content_retries_while_navigating():
    page = AsyncMock()
    page.content.side_effect = [_NAVIGATING_ERROR, _NAVIGATING_ERROR, "<html>ok</html>"]

    assert asyncio.run(_safe_page_content(page)) == "<html>ok</html>"
    assert page.content.await_count == 3
    assert page.wait_for_load_state.await_count == 2


def test_safe_page_content_raises_other_errors_immediately():
    page = AsyncMock()
    page.content.side_effect = RuntimeError("Target page, context or browser has been closed")

    with pytest.raises(RuntimeError, match="closed"):
        asyncio.run(_safe_page_content(page))
    assert page.content.await_count == 1


def test_safe_page_content_gives_up_after_max_attempts():
    page = AsyncMock()
    page.content.side_effect = _NAVIGATING_ERROR

    with pytest.raises(RuntimeError, match="navigating"):
        asyncio.run(_safe_page_content(page, max_attempts=3))
    assert page.content.await_count == 3


# ---------------------------------------------------------------------------
# _process_images — content-hash change detection
# ---------------------------------------------------------------------------

from unittest.mock import patch

from op_tcg.backend.crawling.spiders import cardmarket_sealed
from op_tcg.backend.models.cards import OPTcgMarketplace
from op_tcg.backend.models.sealed import SealedProduct, sealed_product_gcs_path

_SHARED_IMG_URL = "https://product-images.s3.cardmarket.com/1624/873067/873067.jpg"
_BUCKET = "bucket"


def _sealed_product(product_id: str) -> SealedProduct:
    return SealedProduct(
        id=product_id,
        marketplace=OPTcgMarketplace.CARDMARKET,
        name=product_id,
        product_type=SealedProductType.BOOSTER_BOX,
        language=OPTcgLanguage.EN,
        url=f"https://www.cardmarket.com/en/OnePiece/Products/Booster-Boxes/{product_id}",
        image_url=_SHARED_IMG_URL,
    )


def _gcs_url(product_id: str, image_bytes: bytes) -> str:
    return f"https://storage.googleapis.com/{_BUCKET}/{sealed_product_gcs_path(product_id, image_bytes)}"


def _run_process_images(products, existing, image_bytes_map):
    with patch.object(cardmarket_sealed, "_upload_image_to_gcs",
                      side_effect=lambda b, path, bucket, client: f"https://storage.googleapis.com/{bucket}/{path}") as upload:
        asyncio.run(cardmarket_sealed._process_images(
            [(p, []) for p in products], existing, image_bytes_map, gcs_client=None, bucket_name=_BUCKET,
        ))
    return upload


def test_gcs_path_depends_on_content_not_url():
    assert sealed_product_gcs_path("op17", b"mock") != sealed_product_gcs_path("op17", b"real")
    assert sealed_product_gcs_path("op17", b"real") == sealed_product_gcs_path("op17", b"real")


def test_process_images_reuploads_when_content_changes_under_same_url():
    product = _sealed_product("op17-booster-box")
    old_url = _gcs_url(product.id, b"mock image")
    existing = {f"{product.id}_{product.marketplace}_{product.language}": old_url}

    upload = _run_process_images([product], existing, {_SHARED_IMG_URL: b"real image"})

    upload.assert_called_once()
    assert product.gcs_image_url == _gcs_url(product.id, b"real image")
    assert product.gcs_image_url != old_url


def test_process_images_skips_upload_when_content_unchanged():
    product = _sealed_product("op17-booster-box")
    stored = _gcs_url(product.id, b"real image")
    existing = {f"{product.id}_{product.marketplace}_{product.language}": stored}

    upload = _run_process_images([product], existing, {_SHARED_IMG_URL: b"real image"})

    upload.assert_not_called()
    assert product.gcs_image_url == stored


def test_process_images_uploads_new_product_sharing_image_url_with_existing_one():
    """A renamed product (new slug) reusing the old image URL must still get its own image."""
    old = _sealed_product("op17-booster-box")
    new = _sealed_product("the-worlds-strongest-warriors-booster-box")
    existing = {f"{old.id}_{old.marketplace}_{old.language}": _gcs_url(old.id, b"mock image")}

    upload = _run_process_images([new], existing, {_SHARED_IMG_URL: b"real image"})

    upload.assert_called_once()
    assert new.gcs_image_url == _gcs_url(new.id, b"real image")


def test_process_images_leaves_gcs_url_unset_when_capture_missing():
    product = _sealed_product("op17-booster-box")
    existing = {f"{product.id}_{product.marketplace}_{product.language}": _gcs_url(product.id, b"old")}

    upload = _run_process_images([product], existing, {})

    upload.assert_not_called()
    # None → the MERGE's COALESCE(source, target) keeps the stored URL
    assert product.gcs_image_url is None
