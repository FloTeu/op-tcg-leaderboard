import json
import logging
import os
import click
import asyncio

from functools import wraps
from pathlib import Path

from google.cloud import bigquery
from scrapy.crawler import CrawlerProcess
from tqdm import tqdm

from op_tcg.backend.crawling.items import ReleaseSetItem, SealedProductItem
from op_tcg.backend.crawling.spiders.limitless_matches import LimitlessMatchSpider
from op_tcg.backend.crawling.spiders.limitless_prices import LimitlessPricesSpider
from op_tcg.backend.crawling.spiders.limitless_tournaments import LimitlessTournamentSpider
from op_tcg.backend.crawling.spiders.op_top_decks_decklists import OPTopDeckDecklistSpider
from op_tcg.backend.etl.extract import get_leader_ids, crawl_limitless_card
from op_tcg.backend.etl.load import get_or_create_table, bq_insert_rows
from op_tcg.backend.models.cards import Card, CardPrice, LimitlessCardData, OPTcgLanguage
from op_tcg.backend.models.input import MetaFormat
from op_tcg.backend.models.sealed import SealedProduct, SealedProductPrice, SealedProductType
from op_tcg.backend.models.tournaments import TournamentStanding
from op_tcg.backend.utils.notify import notify_job_result


def async_cmd(func):
  @wraps(func)
  def wrapper(*args, **kwargs):
    return asyncio.run(func(*args, **kwargs))
  return wrapper

@click.group("crawl", help="Crawling functionality")
def crawling_group() -> None:
    """
    Define a click group for the crawling section
    """
    pass


@click.group("limitless", help="Limitless crawling functionality")
def limitless_group() -> None:
    """
    Define a click group for the crawling limitless section
    """
    pass

@click.group("op-top-deck", help="One Piecce Top Deck crawling functionality")
def op_top_deck_group() -> None:
    """
    Define a click group for the crawling limitless section
    """
    pass

@click.group("cardmarket", help="Cardmarket crawling functionality")
def cardmarket_group() -> None:
    pass


crawling_group.add_command(limitless_group)
crawling_group.add_command(op_top_deck_group)
crawling_group.add_command(cardmarket_group)

@limitless_group.command()
@click.option("--meta-formats", "-m", multiple=True)
@click.option("--leader_ids", "-l", multiple=True)
@click.option("--use_all_leader_ids", is_flag=True, show_default=True, default=False)
@click.option("--data-dir", type=click.Path(), default=None)
def matches(
    meta_formats: list[MetaFormat] | None = None,
    leader_ids: list[str] | None = None,
    use_all_leader_ids: bool = False,
    data_dir: Path | None = None
) -> None:
    """
    Starts a limitless crawler

    data_dir: directory with op_tcg.models.input.LimitlessLeaderMetaMatches files, if None OP01-001 is used
    """
    process = CrawlerProcess({
        'ITEM_PIPELINES': {'op_tcg.backend.crawling.pipelines.MatchesPipeline': 1},  # Hooking in our custom pipline
    })
    if meta_formats:
        # ensure enum format
        meta_formats = [MetaFormat(meta_format) for meta_format in meta_formats]
    if use_all_leader_ids:
        leader_ids = ['ST02-001', 'OP03-040', 'OP04-019', 'OP04-040', 'ST03-001', 'OP03-022', 'P-047', 'OP06-001', 'ST05-001',
                   'ST09-001', 'ST01-001', 'OP05-098', 'ST08-001', 'OP02-072', 'OP02-093', 'OP03-077', 'OP04-039',
                   'OP03-001', 'OP03-076', 'ST13-003', 'OP03-021', 'OP01-091', 'OP02-071', 'OP06-042', 'ST10-001',
                   'OP02-001', 'OP05-041', 'ST10-003', 'OP04-058', 'OP01-001', 'OP01-060', 'OP02-049', 'ST13-002',
                   'OP01-003', 'OP06-080', 'OP01-002', 'OP01-061', 'OP06-022', 'OP01-062', 'OP05-002', 'ST13-001',
                   'OP06-021', 'OP01-031', 'ST11-001', 'OP02-026', 'ST12-001', 'OP03-099', 'OP03-058', 'ST10-002',
                   'OP05-001', 'OP05-060', 'ST07-001', 'OP04-020', 'OP04-001', 'OP06-020', 'OP05-022', 'ST04-001',
                   'OP02-025', 'OP02-002', 'EB01-040', 'EB01-021', 'EB01-001']
    elif data_dir:
        # extract leader ids from already crawled files
        leader_ids = get_leader_ids(data_dir=data_dir)
    process.crawl(LimitlessMatchSpider, meta_formats=meta_formats, leader_ids=leader_ids)
    process.start() # the script will block here until the crawling is finished


@limitless_group.command()
@click.option("--meta-formats", "-m", multiple=True)
@click.option("--num-tournament-limit", default=50)
def tournaments(
    num_tournament_limit: int,
    meta_formats: list[MetaFormat] | None = None,
) -> None:
    """
    Starts a limitless crawler for tournament data
    """
    assert os.environ.get("LIMITLESS_API_TOKEN"), "LIMITLESS_API_TOKEN not set in environment"
    process = CrawlerProcess({
        'ITEM_PIPELINES': {'op_tcg.backend.crawling.pipelines.CardPipeline': 1,
                           'op_tcg.backend.crawling.pipelines.TournamentPipeline': 2},
    })
    if meta_formats:
        # ensure enum format
        meta_formats = [MetaFormat(meta_format) for meta_format in meta_formats]
    process.crawl(LimitlessTournamentSpider, meta_formats=meta_formats, api_token=os.environ.get("LIMITLESS_API_TOKEN"), num_tournament_limit=num_tournament_limit)
    process.start() # the script will block here until the crawling is finished


@limitless_group.command()
@async_cmd
async def crawl_cards(
) -> None:
    # TODO: this code is currently in development and only for experiment purposes
    from crawl4ai import AsyncWebCrawler, CacheMode
    from crawl4ai.async_configs import BrowserConfig, CrawlerRunConfig, LLMExtractionStrategy, LLMConfig
    from pydantic import BaseModel

    class LimitlessCardData(BaseModel):
        cards: list[Card]
        release_sets: list[ReleaseSetItem]
        prices: list[CardPrice]

    llm_strategy = LLMExtractionStrategy(
        llmConfig=LLMConfig(provider="openai/gpt-4o", api_token=os.getenv('OPENAI_API_KEY')),
        schema=LimitlessCardData.model_json_schema(),
        extraction_type="schema",
        instruction="Extract all card data, release set and price information from the page.",
        chunk_token_threshold=5000,
        input_format="markdown"
    )

    crawl_config = CrawlerRunConfig(extraction_strategy=llm_strategy, cache_mode=CacheMode.BYPASS)

    async with AsyncWebCrawler() as crawler:
        result = await crawler.arun(f"https://onepiece.limitlesstcg.com/cards/?q=lang%3A{OPTcgLanguage.EN}+display%3Afull+sort%3Aid&show=25&page=105", config=crawl_config)
        if result.success:
            data = json.loads(result.extracted_content)
            data_parsed = LimitlessCardData(**data[0])
            print("Extracted Data:", data)

@limitless_group.command()
def crawl_prices(
) -> None:
    """
    Starts a limitless crawler for card data incl. prices, cards and release set
    """
    process = CrawlerProcess({
        'ITEM_PIPELINES': {
                'op_tcg.backend.crawling.pipelines.CardReleaseSetPipeline': 1,
                'op_tcg.backend.crawling.pipelines.CardPricePipeline': 2,
                'op_tcg.backend.crawling.pipelines.CardPipeline': 3,
        }
    })

    try:
        crawler = process.create_crawler(LimitlessPricesSpider)
        process.crawl(crawler)
        process.start() # the script will block here until the crawling is finished
        spider = crawler.spider
        price_updates = sum(count for card in spider.price_count.values() for count in card.values())
        card_updates = sum(count for card in spider.card_count.values() for count in card.values())
    except Exception as e:
        notify_job_result("crawl-prices", success=False, summary="", error=str(e))
        raise
    notify_job_result(
        "crawl-prices",
        success=True,
        summary=f"{price_updates} price updates, {card_updates} card updates",
    )


@limitless_group.command()
def crawl_decklist_cards(
) -> None:
    """
    Crawls all card in existing decklists and pushes result to BQ.
    """

    bq_client = bigquery.Client(location="europe-west1")
    tournament_standing_table = get_or_create_table(TournamentStanding, client=bq_client)
    card_table = get_or_create_table(Card, client=bq_client)
    card_price_table = get_or_create_table(CardPrice, client=bq_client)

    already_crawled_card_ids: list[str] = []
    for card_row in bq_client.query(
            f"SELECT id FROM `{card_table.full_table_id.replace(':', '.')}`").result():
        already_crawled_card_ids.append(card_row["id"])

    decklist_card_ids = []
    for decklist_row in bq_client.query(f"SELECT decklist FROM `{tournament_standing_table.full_table_id.replace(':', '.')}` where decklist is not null").result():
        decklist_card_ids.extend(list(eval(decklist_row["decklist"]).keys()))

    new_unique_card_ids = set(decklist_card_ids) - set(already_crawled_card_ids)

    for card_id in tqdm(new_unique_card_ids):
        # Crawl data from limitless
        try:
            card_data: LimitlessCardData = crawl_limitless_card(card_id)
        except Exception as e:
            logging.warning("Card data could not be extracted", str(e))
            continue
        # Upload to big query
        bq_insert_rows([json.loads(bq_card.model_dump_json()) for bq_card in card_data.cards], table=card_table,
                       client=bq_client)
        bq_insert_rows([json.loads(bq_card_price.model_dump_json()) for bq_card_price in card_data.card_prices],
                       table=card_price_table, client=bq_client)

@op_top_deck_group.command()
@click.option("--meta-formats", "-m", multiple=True)
@click.option("--delete-existing", is_flag=True, default=False,
              help="Delete existing tournament_standing rows for the selected meta formats before crawling.")
def crawl_decklists(
    meta_formats: list[MetaFormat] | None = None,
    delete_existing: bool = False,
) -> None:
    """
    Starts a One Piece Top Deck crawler for tournament data
    """
    process = CrawlerProcess({
        'ITEM_PIPELINES': {
            'op_tcg.backend.crawling.pipelines.OpTopDeckDecklistPipeline': 1,
        }
    })

    if meta_formats:
        # ensure enum format
        meta_formats = [MetaFormat(meta_format) for meta_format in meta_formats]
    else:
        # default: take the latest west and asia meta
        latest_meta_format = MetaFormat.latest_meta_format()
        latest_meta_format_i = MetaFormat.to_list(only_after_release=False).index(latest_meta_format)
        meta_formats = MetaFormat.to_list(only_after_release=False)[latest_meta_format_i: latest_meta_format_i+2]

    process.crawl(OPTopDeckDecklistSpider, meta_formats=meta_formats, delete_existing=delete_existing)
    process.start() # the script will block here until the crawling is finished


@cardmarket_group.command("sealed-products")
@click.option(
    "--product-types",
    "-p",
    multiple=True,
    type=click.Choice([t.value for t in SealedProductType], case_sensitive=False),
    help="Product types to crawl. Repeatable. Defaults to all types.",
)
@click.option(
    "--upload-images",
    is_flag=True,
    default=False,
    help="Download product images via the browser session and upload to GCS. "
         "Only re-uploads when the source image URL has changed.",
)
@async_cmd
async def crawl_sealed_products(product_types: tuple[str, ...], upload_images: bool) -> None:
    """
    Crawl Cardmarket for One Piece sealed product prices and store them in BigQuery.

    Runs with Crawl4AI (Playwright) to bypass Cloudflare. Set SCRAPER_PROXY for
    residential proxy rotation. Usable locally and as a Cloud Run Job entrypoint:

        optcg crawl cardmarket sealed-products
        optcg crawl cardmarket sealed-products -p booster_box -p starter_deck
        optcg crawl cardmarket sealed-products --upload-images
    """
    from op_tcg.backend.crawling.pipelines import SealedProductPipeline
    from op_tcg.backend.db import get_db
    from op_tcg.backend.crawling.spiders.cardmarket_sealed import crawl_cardmarket_sealed

    selected_types: list[SealedProductType] = (
        [SealedProductType(t) for t in product_types]
        if product_types
        else list(SealedProductType)
    )

    try:
        bq_client = bigquery.Client(location="europe-west1")
        product_table = get_or_create_table(SealedProduct, client=bq_client)
        price_table = get_or_create_table(SealedProductPrice, client=bq_client)
        pipeline = SealedProductPipeline(bq_client, product_table, price_table, firestore_db=get_db())

        results = await crawl_cardmarket_sealed(product_types=selected_types, upload_images=upload_images)

        products = [product for product, _ in results]
        prices = [price for _, price_list in results for price in price_list]

        pipeline.process(SealedProductItem(products=products, prices=prices))
        logging.info("Done. Products: %d, prices: %d", len(products), len(prices))
    except Exception as e:
        notify_job_result("crawl-sealed-products", success=False, summary="", error=str(e))
        raise
    notify_job_result(
        "crawl-sealed-products",
        success=True,
        summary=f"{len(products)} products, {len(prices)} prices",
    )


if __name__ == "__main__":
    matches()
