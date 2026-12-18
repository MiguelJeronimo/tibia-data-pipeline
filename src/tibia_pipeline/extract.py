"""Lee el SQLite que genera tibiawiki-sql y lo convierte a nuestro modelo."""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from .catalog import MIRRORS, RENAMES, MirrorTable
from .domain import (
    Imbuement,
    ImbuementMaterial,
    Npc,
    NpcDestination,
    NpcOffer,
    Position,
    RashidPosition,
    WikiSnapshot,
)

# Columnas que usamos de cada tabla. Si tibiawiki-sql las renombra, fallamos aqui con un mensaje claro
# en lugar de publicar un dataset vacio.
REQUIRED_COLUMNS: dict[str, set[str]] = {
    "npc": {"article_id", "title", "name", "gender", "city", "location", "subarea", "x", "y", "z", "version", "status", "timestamp"},
    "npc_job": {"npc_id", "name"},
    "npc_race": {"npc_id", "name"},
    "npc_offer_buy": {"npc_id", "item_id", "value", "currency_id"},
    "npc_offer_sell": {"npc_id", "item_id", "value", "currency_id"},
    "npc_destination": {"npc_id", "name", "price", "notes"},
    "rashid_position": {"day", "city", "location", "x", "y", "z"},
    "imbuement": {"article_id", "title", "name", "tier", "type", "category", "effect", "slots", "version", "status", "timestamp"},
    "imbuement_material": {"imbuement_id", "item_id", "amount"},
    "database_info": {"key", "value"},
}
for _m in MIRRORS:
    REQUIRED_COLUMNS.setdefault(_m.name, set()).update(_m.source_columns)


class SchemaMismatch(RuntimeError):
    """El SQLite no tiene las tablas o columnas que esperamos."""


def extract(db_path: Path) -> WikiSnapshot:
    with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        check_schema(conn)
        return _read(conn)


def check_schema(conn: sqlite3.Connection) -> None:
    problems: list[str] = []
    for table, needed in REQUIRED_COLUMNS.items():
        cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if not cols:
            problems.append(f"falta la tabla {table}")
        elif missing := needed - cols:
            problems.append(f"{table}: faltan {sorted(missing)}")
    if problems:
        raise SchemaMismatch("; ".join(problems))


def _position(x: int | None, y: int | None, z: int | None) -> Position | None:
    # tibiawiki-sql convierte posiciones ilegibles en 0, asi que 0 tambien es "sin coordenada".
    if not x or not y or z is None:
        return None
    return Position(int(x), int(y), int(z))


def _grouped(rows: Iterable[sqlite3.Row]) -> dict[int, tuple[str, ...]]:
    out: dict[int, list[str]] = defaultdict(list)
    for r in rows:
        out[r["npc_id"]].append(r["name"])
    return {k: tuple(v) for k, v in out.items()}


def _read(conn: sqlite3.Connection) -> WikiSnapshot:
    info = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM database_info")}
    jobs = _grouped(conn.execute("SELECT npc_id, name FROM npc_job ORDER BY rowid"))
    races = _grouped(conn.execute("SELECT npc_id, name FROM npc_race ORDER BY rowid"))

    npcs = tuple(
        Npc(
            id=r["article_id"],
            title=r["title"],
            name=r["name"] or r["title"],
            jobs=jobs.get(r["article_id"], ()),
            races=races.get(r["article_id"], ()),
            gender=r["gender"],
            city=r["city"],
            location=r["location"],
            subarea=r["subarea"],
            position=_position(r["x"], r["y"], r["z"]),
            version=r["version"],
            status=r["status"],
            wiki_edited_at=r["timestamp"],
        )
        for r in conn.execute("SELECT * FROM npc ORDER BY article_id")
    )
    npc_ids = {n.id for n in npcs}

    offers: list[NpcOffer] = []
    for table, kind in (("npc_offer_buy", "buy"), ("npc_offer_sell", "sell")):
        offers.extend(
            NpcOffer(r["npc_id"], r["item_id"], kind, r["value"], r["currency_id"])
            for r in conn.execute(f"SELECT npc_id, item_id, value, currency_id FROM {table} ORDER BY rowid")
            if r["npc_id"] in npc_ids
        )

    destinations = tuple(
        NpcDestination(r["npc_id"], r["name"], r["price"], r["notes"] or None)
        for r in conn.execute("SELECT npc_id, name, price, notes FROM npc_destination ORDER BY rowid")
        if r["npc_id"] in npc_ids
    )

    rashid = tuple(
        RashidPosition(r["day"], r["city"], r["location"], Position(r["x"], r["y"], r["z"]))
        for r in conn.execute("SELECT * FROM rashid_position ORDER BY day")
    )

    imbuements = tuple(
        Imbuement(
            id=r["article_id"],
            title=r["title"],
            name=r["name"] or r["title"],
            tier=r["tier"],
            type=r["type"],
            category=r["category"],
            effect=r["effect"],
            slots=r["slots"],
            version=r["version"],
            wiki_edited_at=r["timestamp"],
        )
        for r in conn.execute("SELECT * FROM imbuement ORDER BY article_id")
    )
    imbuement_ids = {i.id for i in imbuements}
    materials = tuple(
        ImbuementMaterial(r["imbuement_id"], r["item_id"], r["amount"])
        for r in conn.execute("SELECT imbuement_id, item_id, amount FROM imbuement_material ORDER BY rowid")
        if r["imbuement_id"] in imbuement_ids and r["item_id"] is not None
    )

    return WikiSnapshot(
        source=f"tibiawiki-sql {info.get('version', '?')}",
        generated_at=info.get("generate_time", ""),
        npcs=npcs,
        offers=tuple(offers),
        destinations=destinations,
        rashid=rashid,
        imbuements=imbuements,
        materials=materials,
        mirrors={m.name: _read_mirror(conn, m) for m in MIRRORS},
    )


def _read_mirror(conn: sqlite3.Connection, table: MirrorTable) -> tuple[dict, ...]:
    order = " ORDER BY article_id" if table.is_article else " ORDER BY rowid"
    rows = conn.execute(f"SELECT {', '.join(table.source_columns)} FROM {table.name}{order}")
    out = []
    for r in rows:
        row = {RENAMES.get(k, k): r[k] for k in r.keys()}
        if table.is_article and "name" in row and not row["name"]:
            row["name"] = row["title"]  # algunas paginas no rellenan 'name'
        out.append(row)
    return tuple(out)
