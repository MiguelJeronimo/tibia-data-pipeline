from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tibiawikisql import schema as twschema

from tibia_pipeline.config import Settings
from tibia_pipeline.turso import ResultSet, Statement, TursoError

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


class SqliteExecutor:
    """Ejecuta el SQL del repositorio contra SQLite real: libSQL es compatible, asi probamos el SQL de verdad."""

    def __init__(self) -> None:
        self.conn = sqlite3.connect(":memory:", isolation_level=None)
        self.requests = 0
        self.fail_on: str | None = None

    def execute_many(self, statements: Sequence[Statement]) -> list[ResultSet]:
        self.requests += 1
        out = []
        for s in statements:
            if self.fail_on and self.fail_on in s.sql:
                raise TursoError(f"fallo simulado en {self.fail_on}")
            cur = self.conn.execute(s.sql, s.args)
            cols = tuple(d[0] for d in cur.description or ())
            out.append(ResultSet(cols, tuple(cur.fetchall()), cur.rowcount))
        return out


def make_settings(**kw) -> Settings:
    base = dict(turso_url="https://x.turso.io", turso_token="t", min_npcs=2, min_coordinate_ratio=0.5)
    return Settings(**(base | kw))


def build_wiki_db(path: Path, *, npc_count: int = 3, bad_coords: bool = False) -> Path:
    """SQLite con el esquema REAL de tibiawiki-sql 9.0.0 y unas pocas filas."""
    conn = sqlite3.connect(path)
    twschema.create_tables(conn)
    ts = "2026-12-01T10:00:00+00:00"
    conn.executemany(
        "INSERT INTO item (article_id, title, name, timestamp) VALUES (?, ?, ?, ?)",
        [(1, "Gold Coin", "gold coin", ts), (2, "Rope", "rope", ts), (3, "Vampire Teeth", "vampire teeth", ts),
         (4, "Bloody Pincers", "bloody pincers", ts), (5, "Unused Item", "unused", ts)],
    )
    for i in range(npc_count):
        npc_id = 100 + i
        x, y, z = (32369 + i, 32241, 7)
        if bad_coords and i == 0:
            x, y, z = (0, 0, 7)
        conn.execute(
            "INSERT INTO npc (article_id, title, name, gender, city, location, subarea, x, y, z, version, status, timestamp)"
            " VALUES (?, ?, ?, 'Male', 'Thais', 'Thais depot', NULL, ?, ?, ?, '7.0', 'active', ?)",
            (npc_id, f"Npc {i}", f"Npc {i}", x, y, z, ts),
        )
        conn.execute("INSERT INTO npc_job (npc_id, name) VALUES (?, 'Trader')", (npc_id,))
        conn.execute("INSERT INTO npc_job (npc_id, name) VALUES (?, 'Banker')", (npc_id,))
        conn.execute("INSERT INTO npc_race (npc_id, name) VALUES (?, 'Human')", (npc_id,))
    conn.execute("INSERT INTO npc_offer_sell (npc_id, item_id, value, currency_id) VALUES (100, 2, 50, 1)")
    conn.execute("INSERT INTO npc_offer_buy (npc_id, item_id, value, currency_id) VALUES (101, 3, 275, 1)")
    conn.execute("INSERT INTO npc_destination (npc_id, name, price, notes) VALUES (100, 'Carlin', 110, '')")
    conn.execute(
        "INSERT INTO imbuement (article_id, title, name, tier, type, category, effect, slots, version, status, timestamp)"
        " VALUES (500, 'Powerful Vampirism', 'Powerful Vampirism', 'Powerful', 'Vampirism', 'Life Leech',"
        " 'Life Leech 25%', 'weapons', '11.0', 'active', ?)",
        (ts,),
    )
    conn.executemany(
        "INSERT INTO imbuement_material (imbuement_id, item_id, amount) VALUES (?, ?, ?)",
        [(500, 3, 25), (500, 4, 15)],
    )
    conn.execute(
        "INSERT INTO creature (article_id, title, name, hitpoints, experience, modifier_fire, status, timestamp)"
        " VALUES (700, 'Vampire', 'Vampire', 475, 305, 110, 'active', ?)", (ts,))
    conn.executemany(
        "INSERT INTO creature_drop (creature_id, item_id, chance, min, max) VALUES (?, ?, ?, ?, ?)",
        [(700, 3, 7.5, 1, 1), (700, 1, 99.0, 1, 60), (700, 999, 1.0, 1, 1)],  # 999 no existe
    )
    conn.execute("INSERT INTO creature_ability (creature_id, name, effect, element) VALUES (700, 'Melee', '0-150', 'physical')")
    conn.execute(
        "INSERT INTO quest (article_id, title, name, level_required, status, timestamp)"
        " VALUES (800, 'Vampire Shield Quest', 'Vampire Shield Quest', 60, 'active', ?)", (ts,))
    conn.execute("INSERT INTO quest_danger (quest_id, creature_id) VALUES (800, 700)")
    conn.execute("INSERT INTO quest_reward (quest_id, item_id) VALUES (800, 2)")
    conn.execute(
        "INSERT INTO house (article_id, house_id, title, name, city, rent, size, x, y, z, status, timestamp)"
        " VALUES (900, 2801, 'Ab''Dendriel Clanhall', 'Ab''Dendriel Clanhall', 'Ab''Dendriel', 50000, 300,"
        " 32666, 31651, 7, 'active', ?)", (ts,))
    conn.execute(
        "INSERT INTO mount (article_id, title, name, speed, status, timestamp) VALUES (950, 'Widow Queen', 'Widow Queen', 10, 'active', ?)",
        (ts,))
    from tibiawikisql.models.npc import rashid_positions
    for p in rashid_positions:
        conn.execute(
            "INSERT INTO rashid_position (day, city, location, x, y, z) VALUES (?, ?, ?, ?, ?, ?)",
            (p.day, p.city, p.location, p.x, p.y, p.z),
        )
    conn.executemany("INSERT INTO database_info (key, value) VALUES (?, ?)",
                     [("version", "9.0.0"), ("generate_time", "2026-12-21T11:00:00+00:00")])
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def wiki_db(tmp_path: Path) -> Path:
    return build_wiki_db(tmp_path / "tibiawiki.db")
