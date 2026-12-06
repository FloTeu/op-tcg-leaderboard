from datetime import datetime, date
from enum import StrEnum
from typing import Any

from pydantic import Field, BaseModel

from op_tcg.backend.models.base import EnumBase
from op_tcg.backend.models.bq_classes import BQTableBaseModel
from op_tcg.backend.models.bq_enums import BQDataset
from op_tcg.backend.models.common import DataSource
from op_tcg.backend.models.input import MetaFormat
from op_tcg.backend.utils.color_fns import average_hex_colors


class OPTcgColor(EnumBase, StrEnum):
    RED="Red"
    GREEN="Green"
    BLUE="Blue"
    PURPLE="Purple"
    BLACK="Black"
    YELLOW="Yellow"

    def to_hex_color(self) -> str:
        if self == self.RED:
            return "#c0392b"
        elif self == self.GREEN:
            return "#27ae60"
        elif self == self.BLUE:
            return "#2980b9"
        elif self == self.PURPLE:
            return "#8e44ad"
        elif self == self.BLACK:
            return "#0b1214"
        elif self == self.YELLOW:
            return "#f1c40f"


class OPTcgAttribute(EnumBase, StrEnum):
    SLASH="Slash"
    STRIKE="Strike"
    SPECIAL="Special"
    WISDOM="Wisdom"
    RANGED="Ranged"
    UNKNOWN="?"

class OPTcgTournamentStatus(EnumBase, StrEnum):
    BANNED="banned"
    LEGAL="legal"
    NOT_LEGAL="not legal"
    UNRELEASED="unreleased"


class OPTcgLanguage(StrEnum):
    EN="en"
    JP="jp"

class OPTcgCardCatagory(EnumBase, StrEnum):
    LEADER="Leader"
    CHARACTER="Character"
    EVENT="Event"
    STAGE="Stage"

class OPTcgCardRarity(EnumBase, StrEnum):
    COMMON="Common"
    UNCOMMON="Uncommon"
    RARE="Rare"
    SUPER_RARE="Super Rare"
    SECRET_RARE="Secret Rare"
    LEADER="Leader"
    PROMO="Promo"
    SPECIAL_CARD="Special Card"
    ALTERNATE_ART="Alternate Art"
    MANGA_ART="Manga Art"
    TREASURE_RARE="Treasure Rare"
    TEXTURED_FOIL="Textured Foil"
    PIRATE_FOIL="Pirate Foil"
    FULL_ART="Full Art"
    SERIAL_CARD="Serial Card"
    CARD_STYLE_PANDA="card.style.panda"


class OPTcgAbility(EnumBase, StrEnum):
    ON_PLAY = "On Play"
    RUSH = "Rush"
    RUSH_CHARACTER = "Rush: Character"
    WHEN_ATTACKING = "When Attacking"
    DOUBLE_ATTACK = "Double Attack"
    BANISH = "Banish"
    BLOCKER = "Blocker"
    UNBLOCKABLE = "Unblockable"
    ACTIVATE_MAIN = "Activate: Main"
    DON_MINUS = "DON!! −"
    TRIGGER = "Trigger"
    COUNTER = "Counter"


class OPTcgCardSetType(EnumBase, StrEnum):
    BOOSTER = "Booster Packs"
    STARTER_DECK = "Starter Decks"
    PROMO = "Promotional Products"


class OPTcgMarketplace(EnumBase, StrEnum):
    CARDMARKET = "cardmarket"
    TCGPLAYER = "tcgplayer"
    CARD_NEXUS = "cardnexus"


class CardCurrency(EnumBase, StrEnum):
    EURO="eur"
    US_DOLLAR="usd"

class BaseCard(BaseModel):
    """attributes which all card have in common"""
    id: str = Field(description="The op tcg id e.g. OP03-099", primary_key=True)
    language: OPTcgLanguage = Field(default=OPTcgLanguage.EN, description="Language of the text data in this instance", primary_key=True)
    aa_version: int = Field(description="Alt art version of design, 0 is the original design, 1 the first alt art etc.", primary_key=True)
    name: str = Field(description="The op tcg name e.g. Charlotte Katakuri")
    image_url: str = Field(description="Public accessible url to standard image of the card")
    colors: list[OPTcgColor] = Field(description="Colors of the card")
    ability: str = Field(description="Ability of the leader")
    tournament_status: OPTcgTournamentStatus | None = Field(description="Whether the card is banned for tournaments")
    types: list[str] = Field(description="List of fractions of the card, e.g. Straw Hat Crew")
    rarity: OPTcgCardRarity = Field(description="Rarity of the card, e.g. Common")
    artist: str | None = Field(description="Illustrator of this print of the card, e.g. BISAI")
    card_category: OPTcgCardCatagory = Field(description="Category of card e.g. 'character'")
    release_set_id: str = Field(description="Id of the release set e.g. 'OP07_24'")


    def to_hex_color(self) -> str:
        hex_colors: list[str] = []
        for color in self.colors:
            hex_colors.append(color.to_hex_color())
        return average_hex_colors(hex_colors)

    def get_color_short_name(self):
        return ("").join([c[0].upper() for c in self.colors])

class Card(BaseCard, BQTableBaseModel):
    _dataset_id: str = BQDataset.CARDS
    attributes: list[OPTcgAttribute] = Field(description="Attributes of the leader or character card, e.g. Slash")
    power: int | None = Field(description="Power of leader or character card")
    cost: int | None = Field(description="Costs to summon the non-leader card e.g. 4")
    counter: int | None = Field(description="Counter value of a character card e.g. +2000")
    life: int | None = Field(description="Life of leader card e.g. 4")


    @classmethod
    def from_default(cls):
        """This method can be used inn order to ensure functionality still works even do no data exists yet"""
        return cls(
            attributes = [],
            power=None,
            cost=None,
            counter=None,
            life=None,
            id="test_id",
            language=OPTcgLanguage.EN,
            aa_version=0,
            name="test_name",
            image_url="https://storage.googleapis.com/op-tcg-leaderboard-prod-public/card/default/rainbow_luffy.jpg",
            colors=[OPTcgColor.RED, OPTcgColor.GREEN, OPTcgColor.BLUE, OPTcgColor.PURPLE, OPTcgColor.BLACK, OPTcgColor.YELLOW],
            ability="",
            tournament_status=None,
            types=[],
            rarity=OPTcgCardRarity.COMMON,
            artist=None,
            card_category=OPTcgCardCatagory.CHARACTER,
            release_set_id=""
        )

class CardPrice(BQTableBaseModel):
    _dataset_id: str = BQDataset.CARDS
    card_id: str = Field(description="The op tcg card id e.g. OP03-099", primary_key=True)
    language: OPTcgLanguage = Field(default=OPTcgLanguage.EN, description="Language of the text data in this instance", primary_key=True)
    aa_version: int = Field(description="Alt art version of design, 0 is the original design, 1 the first alt art etc.", primary_key=True)
    price: float = Field(description="Price of the card at the related timestamp, e.g. 4.39")
    currency: CardCurrency = Field(description="Currency of the price, e.g. 'usd'")
    create_timestamp: datetime = Field(default_factory=datetime.now, description="Creation timestamp when the insert in BQ happened", primary_key=True)

class LatestCardPrice(Card):
    latest_eur_price: float | None = Field(description="Latest price of the card in euro")
    latest_usd_price: float | None = Field(description="Latest price of the card in us dollar")

    def ensure_latest_price_not_none(self):
        """If latest price is None, its replaced by 0.0"""
        if self.latest_eur_price is None:
            self.latest_eur_price = 0.0
        if self.latest_usd_price is None:
            self.latest_usd_price = 0.0


    @classmethod
    def from_default(cls):
        """This method can be used inn order to ensure functionality still works even do no data exists yet"""
        return cls(
            latest_eur_price = 0.0,
            latest_usd_price = 0.0,
            **Card.from_default().model_dump()
        )

class LimitlessCardData(BaseModel):
    cards: list[Card]
    card_prices: list[CardPrice]

    def remove_dupes(self) -> None:
        seen: set[tuple] = set()
        deduped: list[Card] = []
        for card in self.cards:
            key = (card.id, card.language, card.aa_version)
            if key not in seen:
                seen.add(key)
                deduped.append(card)
        self.cards = deduped


class CardPopularity(BQTableBaseModel):
    _dataset_id: str = BQDataset.CARDS
    card_id: str = Field(description="The op tcg card id e.g. OP03-099", primary_key=True)
    meta_format: MetaFormat | str = Field(description="Meta in which tournament happened, e.g. OP06")
    color: OPTcgColor = Field(description="Color of the card")
    popularity: float = Field(description="Value between 0 and 1. Its 0 if the card was not played in any decklist and 1 if the card was played in 100% of decklists with an equal color type")

class CardReleaseSet(BQTableBaseModel):
    _dataset_id: str = BQDataset.CARDS
    id: str = Field(description="release_set id, can be either code or some other unique id", primary_key=True)
    language: OPTcgLanguage = Field(description="Language of the set", primary_key=True)
    name: str = Field(description="Name of the release set, e.g. '500 Years in the Future'")
    meta_format: MetaFormat | None = Field(description="Meta in which set was released. None if release date is not known, e.g. Prize Cards")
    release_date: date | None = Field(description="Date when the set as published in the language marked")
    card_count: int = Field(description="Number of card in set")
    code: str | None = Field(description="Identifier code of the set, e.g. 'OP07")
    type: OPTcgCardSetType | None = Field(description="Typ of release set, e.g. 'booster'")
    url: str = Field(description="Url with all card and price information")
    source: DataSource = Field(description="Source of url")


    @classmethod
    def from_default(cls):
        """This method can be used inn order to ensure functionality still works even do no data exists yet"""
        return cls(
            id="test_id",
            language=OPTcgLanguage.EN,
            name="test_name",
            meta_format=MetaFormat.latest_meta_format(),
            release_date=None,
            card_count=0,
            code="",
            type=None,
            url="",
            source=DataSource.LIMITLESS
        )


class CardMarketplaceUrl(BQTableBaseModel):
    _dataset_id: str = BQDataset.CARDS
    card_id: str = Field(description="The op tcg card id e.g. OP03-099", primary_key=True)
    language: OPTcgLanguage = Field(default=OPTcgLanguage.EN, description="Language of the text data in this instance", primary_key=True)
    aa_version: int = Field(description="Alt art version of design, 0 is the original design, 1 the first alt art etc.", primary_key=True)
    marketplace: OPTcgMarketplace = Field(description="Marketplace of the url", primary_key=True)
    url: str = Field(description="Url to the card on the marketplace")
    source: DataSource = Field(default=DataSource.LIMITLESS ,description="Source of url")


class CardNexusLatestPriceFields(BaseModel):
    """Latest CardNexus marketplace prices and external ids of a card print (see view cards.latest_card_nexus_price)."""
    cardnexus_cardmarket_eur: float | None = Field(default=None, description="Latest CardNexus-reported Cardmarket price in euro (market value, falling back to low)")
    cardnexus_tcgplayer_usd: float | None = Field(default=None, description="Latest CardNexus-reported TCGplayer price in us dollar (market value, falling back to low)")
    cardnexus_price_date: date | None = Field(default=None, description="Date of the latest CardNexus price")
    cardnexus_tcgplayer_id: str | None = Field(default=None, description="CardNexus-listed TCGplayer product id, for direct product links")
    cardnexus_cardmarket_id: str | None = Field(default=None, description="CardNexus-listed Cardmarket product id, for direct product links")


class ExtendedCardData(LatestCardPrice, CardReleaseSet, CardNexusLatestPriceFields):
    # release set fields are re-declared as optional here because the release set is joined in
    # via LEFT JOIN in get_card_data() and may not exist (e.g. orphaned release_set_id)
    release_set_name: str | None = Field(description="Name of the release set")
    card_count: int | None = Field(default=None, description="Number of card in set")
    url: str | None = Field(default=None, description="Url with all card and price information")
    source: DataSource | None = Field(default=None, description="Source of url")
    marketplace_url_cardmarket: str | None = Field(default=None, description="Url to cardmarket")
    marketplace_url_tcg_player: str | None = Field(default=None, description="Url to tcgplayer")

    def get_searchable_string(self):
        return ' '.join(str(value) for value in self.model_dump().values())


    @classmethod
    def from_default(cls, overwrite_dict: dict[str, Any] | None = None):
        """This method can be used inn order to ensure functionality still works even do no data exists yet"""
        init_data = CardReleaseSet.from_default().model_dump()
        init_data.update(LatestCardPrice.from_default().model_dump())
        if overwrite_dict:
            init_data.update(overwrite_dict)

        return cls(
            **init_data
        )
