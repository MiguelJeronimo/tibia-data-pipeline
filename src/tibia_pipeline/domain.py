"""Modelo del dataset que se publica. Inmutable y sin dependencias de I/O."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import quote

WIKI_BASE_URL = "https://tibia.fandom.com/wiki/"


def wiki_url(title: str) -> str:
    return WIKI_BASE_URL + quote(title.replace(" ", "_"), safe="_()'!,:")


@dataclass(frozen=True, slots=True)
class Position:
    x: int
    y: int
    z: int


@dataclass(frozen=True, slots=True)
class Npc:
    id: int
    title: str
    name: str
    jobs: tuple[str, ...]
    races: tuple[str, ...]
    gender: str | None
    city: str | None
    location: str | None
    subarea: str | None
    position: Position | None
    version: str | None
    status: str  # active, event... (los deprecated ya los descarta tibiawiki-sql)
    wiki_edited_at: str

    @property
    def image_file(self) -> str:
        return f"{self.title}.gif"


OfferKind = Literal["buy", "sell"]


@dataclass(frozen=True, slots=True)
class NpcOffer:
    npc_id: int
    item_id: int
    kind: OfferKind  # "buy": el NPC compra el item al jugador; "sell": el NPC lo vende
    price: int
    currency_item_id: int


@dataclass(frozen=True, slots=True)
class NpcDestination:
    npc_id: int
    name: str
    price: int
    notes: str | None


@dataclass(frozen=True, slots=True)
class RashidPosition:
    day: int  # 0 = lunes ... 6 = domingo, como en tibiawiki-sql
    city: str
    location: str
    position: Position


@dataclass(frozen=True, slots=True)
class Imbuement:
    id: int
    title: str
    name: str
    tier: str
    type: str
    category: str
    effect: str | None
    slots: str | None
    version: str | None
    wiki_edited_at: str

    @property
    def image_file(self) -> str:
        return f"{self.title}.png"


@dataclass(frozen=True, slots=True)
class ImbuementMaterial:
    imbuement_id: int
    item_id: int
    amount: int


@dataclass(frozen=True, slots=True)
class WikiSnapshot:
    """Lo que se extrajo del SQLite de tibiawiki-sql, ya en nuestro modelo."""

    source: str
    generated_at: str
    npcs: tuple[Npc, ...]
    offers: tuple[NpcOffer, ...]
    destinations: tuple[NpcDestination, ...]
    rashid: tuple[RashidPosition, ...]
    imbuements: tuple[Imbuement, ...]
    materials: tuple[ImbuementMaterial, ...]
    # Tablas espejo (catalog.MIRRORS): nombre -> filas con las columnas destino (sin dataset_id).
    mirrors: Mapping[str, tuple[Mapping[str, Any], ...]] = field(default_factory=dict)

    def ids(self, table: str) -> set[int]:
        return {r["id"] for r in self.mirrors.get(table, ())}


@dataclass(frozen=True, slots=True)
class DatasetStats:
    id: int
    npc_count: int
    imbuement_count: int
    table_counts: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CachedImage:
    file_name: str
    url: str | None
    article_edited_at: str
    resolved_at: str


@dataclass(slots=True)
class Report:
    dataset_id: int | None = None
    status: str = "pending"
    counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    images_resolved: int = 0
    images_reused: int = 0
    pruned_datasets: list[int] = field(default_factory=list)
