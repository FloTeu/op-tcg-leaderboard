import logging
from typing import Any

from google.cloud import bigquery

import op_tcg
import json
from pathlib import Path

from op_tcg.backend.etl.extract import crawl_limitless_card
from op_tcg.backend.etl.load import bq_insert_rows, bq_upsert_rows
from op_tcg.backend.models.cards import LimitlessCardData, CardReleaseSet
from op_tcg.backend.models.decklists import Decklist
from op_tcg.backend.models.input import LimitlessLeaderMetaDoc
from op_tcg.backend.models.bq_classes import BQTableBaseModel
from op_tcg.backend.crawling.items import TournamentItem, CardPricesItem, ReleaseSetItem, CardsItem, OpTopDecksItem, SealedProductItem
from op_tcg.backend.models.matches import Match
from op_tcg.backend.models.tournaments import Tournament, TournamentStanding


class MatchesPipeline:
    def process_item(self, item: LimitlessLeaderMetaDoc, spider):
        target_dir = Path(op_tcg.__file__).parent.parent / "data" / "limitless"
        target_dir.mkdir(exist_ok=True, parents=True)
        with open(target_dir / f"{item.leader_id}_{item.meta_format}.json", "w") as fp:
            json.dump(item.model_dump(), fp)
        return item


class TournamentPipeline:

    def get_bq_table(self, bq_table_item: BQTableBaseModel, spider):
        if isinstance(bq_table_item, Match):
            return spider.match_table
        elif isinstance(bq_table_item, Tournament):
            return spider.tournament_table
        elif isinstance(bq_table_item, TournamentStanding):
            return spider.tournament_standing_table
        elif isinstance(bq_table_item, Decklist):
            return spider.decklist_table
        else:
            raise NotImplementedError

    def process_item(self, item: TournamentItem, spider):
        """
        Updates all tournament related data (if exists it will be deleted first)
        """
        if isinstance(item, TournamentItem):
            has_stats = hasattr(spider, "bq_add_data_stats")
            for bq_row_list in [item.matches, item.tournament_standings]:
                if bq_row_list:
                    bq_table = self.get_bq_table(bq_row_list[0], spider)
                    # delete all rows of tournament
                    spider.bq_client.query(f"DELETE FROM `{bq_table.full_table_id.split(':')[1]}` WHERE tournament_id = '{item.tournament.id}';").result()
                    # insert all new rows
                    rows_to_insert = [json.loads(bq_row.model_dump_json()) for bq_row in bq_row_list]
                    bq_insert_rows(rows_to_insert, table=bq_table, client=spider.bq_client)
                    if has_stats and bq_table.table_id in spider.bq_add_data_stats:
                        spider.bq_add_data_stats[bq_table.table_id] += len(rows_to_insert)

            bq_table = self.get_bq_table(item.tournament, spider)
            # delete existing tournament
            spider.bq_client.query(f"DELETE FROM `{bq_table.full_table_id.split(':')[1]}` WHERE id = '{item.tournament.id}';").result()
            # insert all new matches
            bq_insert_rows([json.loads(item.tournament.model_dump_json())], table=bq_table, client=spider.bq_client)
            if has_stats and bq_table.table_id in spider.bq_add_data_stats:
                spider.bq_add_data_stats[bq_table.table_id] += 1

            # upload decklists to BQ
            decklists_to_upload = []
            for decklist in item.decklists:
                # ignore duplicate
                if decklist.id not in spider.decklist_ids_crawled:
                    decklists_to_upload.append(decklist)
                    spider.decklist_ids_crawled.append(decklist.id)
            # insert all new rows
            if decklists_to_upload:
                rows_to_insert = [json.loads(bq_row.model_dump_json()) for bq_row in decklists_to_upload]
                bq_insert_rows(rows_to_insert, table=spider.decklist_table, client=spider.bq_client)
                if has_stats and spider.decklist_table.table_id in spider.bq_add_data_stats:
                    spider.bq_add_data_stats[spider.decklist_table.table_id] += len(decklists_to_upload)

        return item

class CardPipeline:

    def process_tournament_item(self, item: TournamentItem, spider):
        decklist_card_ids = []
        for tournament_standing in item.tournament_standings:
            if tournament_standing.decklist:
                decklist_card_ids.extend(list(tournament_standing.decklist.keys()))
        new_unique_card_ids = set(decklist_card_ids) - set(spider.already_crawled_card_ids)
        for card_id in new_unique_card_ids:
            # Crawl data from limitless
            try:
                card_data: LimitlessCardData = crawl_limitless_card(card_id)
            except Exception as e:
                logging.warning("Card data could not be extracted", str(e))
                continue
            # Upload to big query
            card_data.remove_dupes()
            bq_insert_rows([json.loads(bq_card.model_dump_json()) for bq_card in card_data.cards],
                           table=spider.card_table, client=spider.bq_client)
            bq_insert_rows([json.loads(bq_card_price.model_dump_json()) for bq_card_price in card_data.card_prices],
                           table=spider.card_price_table, client=spider.bq_client)
            # mark card id as crawled
            spider.already_crawled_card_ids.append(card_id)

    def process_cards_item(self, item: CardsItem, spider):
        for card in item.cards:
            if card.id not in spider.card_count:
                spider.card_count[card.id] = {}
            if card.aa_version not in spider.card_count[card.id]:
                spider.card_count[card.id][card.aa_version] = 1
            else:
                spider.card_count[card.id][card.aa_version] += 1

        bq_upsert_rows(item.cards,
                       table=spider.card_table, client=spider.bq_client)
        bq_upsert_rows(item.marketplace_urls,
                       table=spider.marketplace_url_table, client=spider.bq_client)


    def process_item(self, item: TournamentItem | CardsItem, spider):
        """
        Crawls all card data which is not yet available in big query and gcp
        """
        if isinstance(item, TournamentItem):
            self.process_tournament_item(item, spider)
        if isinstance(item, CardsItem):
            self.process_cards_item(item, spider)

        return item



class CardPricePipeline:

    def process_item(self, item: CardPricesItem, spider):
        """
        Loads card price data to BigQuery
        """
        if isinstance(item, CardPricesItem):
            for price in item.prices:
                if price.card_id not in spider.price_count:
                    spider.price_count[price.card_id] = {}
                spider.price_count[price.card_id][price.aa_version] = spider.price_count[price.card_id].get(price.aa_version, 0) + 1

            bq_insert_rows([json.loads(price.model_dump_json()) for price in item.prices],
                           table=spider.price_table, client=spider.bq_client)
        return item

class CardReleaseSetPipeline:

    def process_item(self, item: ReleaseSetItem, spider):
        """
        Loads card release_set data to BigQuery
        """

        if isinstance(item, ReleaseSetItem):
            bq_insert_rows([json.loads(item.release_set.model_dump_json())], table=spider.release_set_table, client=spider.bq_client)
        return item


class SealedProductPipeline:
    """
    Writes sealed product data to BigQuery.
    Products are upserted (metadata may change); prices are always appended.
    Products renamed on Cardmarket (new slug, same Cardmarket id) are merged into
    the new id first, so no stale duplicate is left behind.
    """

    def __init__(self, bq_client, product_table, price_table, firestore_db=None):
        self.bq_client = bq_client
        self.product_table = product_table
        self.price_table = price_table
        self.firestore_db = firestore_db

    def _resolve_renames(self, products: list) -> None:
        from op_tcg.backend.crawling.sealed_renames import (
            find_sealed_renames, load_existing_sealed_rows, apply_sealed_renames,
        )
        try:
            existing_rows = load_existing_sealed_rows(self.bq_client, self.product_table)
        except Exception as exc:
            logging.warning("Could not load existing sealed products for rename detection: %s", exc)
            return
        renames = find_sealed_renames(products, existing_rows)
        if renames:
            logging.info("Detected %d renamed sealed product(s): %s",
                         len(renames), ", ".join(f"{r.old_id} → {r.new_id}" for r in renames))
            apply_sealed_renames(renames, self.bq_client, self.product_table, self.price_table, self.firestore_db)

    def process(self, item: SealedProductItem) -> None:
        if item.products:
            self._resolve_renames(item.products)
            bq_upsert_rows(item.products, table=self.product_table, client=self.bq_client)

        prices_with_value = [p for p in item.prices if p is not None and p.price > 0]
        if prices_with_value:
            rows_to_insert = [json.loads(p.model_dump_json()) for p in prices_with_value]
            bq_insert_rows(rows_to_insert, table=self.price_table, client=self.bq_client)

        logging.info(
            "SealedProductPipeline: upserted %d products, inserted %d prices",
            len(item.products),
            len(prices_with_value),
        )


class OpTopDeckDecklistPipeline:
    def process_item(self, item: OpTopDecksItem, spider):
        """
        Updates all tournament related data (if exists it will be deleted first)
        """
        def _upload_to_bq(data_to_upload: list[BQTableBaseModel],table: bigquery.Table):
            if data_to_upload:
                rows_to_insert = [json.loads(bq_row.model_dump_json()) for bq_row in data_to_upload]
                bq_insert_rows(rows_to_insert, table=table, client=spider.bq_client)

        if isinstance(item, OpTopDecksItem):
            # upload tournaments to BQ
            tournaments_to_upload = []
            for tournament in item.tournaments:
                # ignore duplicate
                if tournament.id not in spider.tournament_ids_crawled:
                    tournaments_to_upload.append(tournament)
                    spider.tournament_ids_crawled.append(tournament.id)
                    spider.bq_add_data_stats[spider.tournament_table.table_id] += 1
            # insert all new rows
            if tournaments_to_upload:
                _upload_to_bq(tournaments_to_upload, spider.tournament_table)

            # upload decklists to BQ
            decklists_to_upload = []
            for decklist in item.decklists:
                # ignore duplicate
                if decklist.id not in spider.decklist_ids_crawled:
                    decklists_to_upload.append(decklist)
                    spider.decklist_ids_crawled.append(decklist.id)
                    spider.bq_add_data_stats[spider.decklist_table.table_id] += 1
            # insert all new rows
            if decklists_to_upload:
                _upload_to_bq(decklists_to_upload, spider.decklist_table)

            # upload tournament_standings to BQ
            tournament_standings_to_upload = []
            for tournament_standing in item.tournament_standings:
                # ignore duplicate
                if spider.tournament_standing_to_id(tournament_standing) not in spider.tournament_standing_ids_crawled:
                    tournament_standings_to_upload.append(tournament_standing)
                    spider.tournament_standing_ids_crawled.append(spider.tournament_standing_to_id(tournament_standing))
                    spider.bq_add_data_stats[spider.tournament_standing_table.table_id] += 1
            # insert all new rows
            if tournament_standings_to_upload:
                _upload_to_bq(tournament_standings_to_upload, spider.tournament_standing_table)

            # upload op_top_deck_decklists to BQ
            op_top_deck_decklists_to_upload = []
            for decklist in item.op_top_deck_decklists:
                id = spider.op_top_deck_decklist_to_id(decklist)
                # ignore already crawled decklists
                if id not in spider.decklists_crawled:
                    op_top_deck_decklists_to_upload.append(decklist)
                    spider.decklists_crawled.append(id)
                    spider.bq_add_data_stats[spider.op_top_deck_table.table_id] += 1
            # insert all new rows
            if op_top_deck_decklists_to_upload:
                _upload_to_bq(op_top_deck_decklists_to_upload, spider.op_top_deck_table)

        return item