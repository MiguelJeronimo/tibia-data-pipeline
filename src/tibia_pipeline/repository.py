"""Acceso a Turso: esquema, carga versionada, activacion y limpieza.

El backend solo debe leer filas cuyo dataset_id sea el de `active_dataset`. Mientras una carga esta en
'staging' nadie la ve, y el cambio de version es una unica sentencia (atomica en SQLite/libSQL).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from .catalog import ITEM_V1_COLUMNS, MIRRORS, MIRRORS_BY_NAME
from .domain import CachedImage, DatasetStats, WikiSnapshot, wiki_url
from .turso import SqlExecutor, Statement

# Version 1 del esquema (dic 2026). No se edita: los cambios van en migraciones nuevas (ver MIGRATIONS).
SCHEMA: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS dataset (
        id              INTEGER PRIMARY KEY,
        status          TEXT NOT NULL CHECK (status IN ('staging', 'active', 'retired')),
        source          TEXT NOT NULL,
        source_generated_at TEXT NOT NULL,
        created_at      TEXT NOT NULL,
        activated_at    TEXT,
        npc_count       INTEGER NOT NULL DEFAULT 0,
        imbuement_count INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS active_dataset (
        k          INTEGER PRIMARY KEY CHECK (k = 1),
        dataset_id INTEGER NOT NULL REFERENCES dataset(id)
    )""",
    """CREATE TABLE IF NOT EXISTS npc (
        dataset_id     INTEGER NOT NULL,
        id             INTEGER NOT NULL,
        title          TEXT NOT NULL,
        name           TEXT NOT NULL,
        job            TEXT,
        race           TEXT,
        gender         TEXT,
        city           TEXT,
        location       TEXT,
        subarea        TEXT,
        x INTEGER, y INTEGER, z INTEGER,
        version        TEXT,
        status         TEXT NOT NULL,
        image_url      TEXT,
        wiki_url       TEXT NOT NULL,
        wiki_edited_at TEXT NOT NULL,
        PRIMARY KEY (dataset_id, id)
    )""",
    "CREATE INDEX IF NOT EXISTS npc_by_name ON npc (dataset_id, name COLLATE NOCASE)",
    """CREATE TABLE IF NOT EXISTS item (
        dataset_id INTEGER NOT NULL,
        id         INTEGER NOT NULL,
        title      TEXT NOT NULL,
        name       TEXT NOT NULL,
        image_url  TEXT,
        wiki_url   TEXT NOT NULL,
        PRIMARY KEY (dataset_id, id)
    )""",
    """CREATE TABLE IF NOT EXISTS npc_offer (
        dataset_id       INTEGER NOT NULL,
        npc_id           INTEGER NOT NULL,
        item_id          INTEGER NOT NULL,
        kind             TEXT NOT NULL CHECK (kind IN ('buy', 'sell')),
        price            INTEGER NOT NULL,
        currency_item_id INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS npc_offer_by_npc ON npc_offer (dataset_id, npc_id)",
    "CREATE INDEX IF NOT EXISTS npc_offer_by_item ON npc_offer (dataset_id, item_id)",
    """CREATE TABLE IF NOT EXISTS npc_destination (
        dataset_id INTEGER NOT NULL,
        npc_id     INTEGER NOT NULL,
        name       TEXT NOT NULL,
        price      INTEGER NOT NULL,
        notes      TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS npc_destination_by_npc ON npc_destination (dataset_id, npc_id)",
    """CREATE TABLE IF NOT EXISTS rashid_position (
        dataset_id INTEGER NOT NULL,
        day        INTEGER NOT NULL CHECK (day BETWEEN 0 AND 6),
        city       TEXT NOT NULL,
        location   TEXT NOT NULL,
        x INTEGER NOT NULL, y INTEGER NOT NULL, z INTEGER NOT NULL,
        PRIMARY KEY (dataset_id, day)
    )""",
    """CREATE TABLE IF NOT EXISTS imbuement (
        dataset_id     INTEGER NOT NULL,
        id             INTEGER NOT NULL,
        title          TEXT NOT NULL,
        name           TEXT NOT NULL,
        tier           TEXT NOT NULL,
        type           TEXT NOT NULL,
        category       TEXT NOT NULL,
        effect         TEXT,
        slots          TEXT,
        version        TEXT,
        image_url      TEXT,
        wiki_url       TEXT NOT NULL,
        wiki_edited_at TEXT NOT NULL,
        PRIMARY KEY (dataset_id, id)
    )""",
    """CREATE TABLE IF NOT EXISTS imbuement_material (
        dataset_id   INTEGER NOT NULL,
        imbuement_id INTEGER NOT NULL,
        item_id      INTEGER NOT NULL,
        amount       INTEGER NOT NULL,
        PRIMARY KEY (dataset_id, imbuement_id, item_id)
    )""",
    # Cache de URLs de imagen: no va versionada, solo evita volver a preguntar a la wiki cada semana.
    """CREATE TABLE IF NOT EXISTS image_cache (
        file_name         TEXT PRIMARY KEY,
        url               TEXT,
        article_edited_at TEXT NOT NULL,
        resolved_at       TEXT NOT NULL
    )""",
)

CORE_TABLES = ("npc", "npc_offer", "npc_destination", "rashid_position", "imbuement", "imbuement_material")
DATA_TABLES = CORE_TABLES + tuple(m.name for m in MIRRORS)  # todas llevan dataset_id

MIGRATIONS_TABLE = """CREATE TABLE IF NOT EXISTS schema_migration (
    version    INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
)"""

MAX_PARAMS_PER_STATEMENT = 2000  # muy por debajo del limite de SQLite (32766) y del tamano de peticion
MAX_ROWS_PER_STATEMENT = 100
STATEMENTS_PER_REQUEST = 10


class ConcurrentRunError(RuntimeError):
    """Hay otra carga en curso."""


def _insert_statements(
    table: str, columns: Sequence[str], rows: Iterable[Sequence[Any]], *, verb: str = "INSERT"
) -> list[Statement]:
    rows = list(rows)
    out = []
    placeholder = "(" + ", ".join("?" for _ in columns) + ")"
    per_stmt = max(1, min(MAX_ROWS_PER_STATEMENT, MAX_PARAMS_PER_STATEMENT // len(columns)))
    for start in range(0, len(rows), per_stmt):
        chunk = rows[start:start + per_stmt]
        sql = f"{verb} INTO {table} ({', '.join(columns)}) VALUES " + ", ".join(placeholder for _ in chunk)
        out.append(Statement(sql, tuple(v for row in chunk for v in row)))
    return out


class DatasetRepository:
    def __init__(self, db: SqlExecutor) -> None:
        self._db = db

    def _run(self, statements: Sequence[Statement]) -> None:
        for start in range(0, len(statements), STATEMENTS_PER_REQUEST):
            self._db.execute_many(statements[start:start + STATEMENTS_PER_REQUEST])

    def _query(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        return self._db.execute_many([Statement(sql, tuple(args))])[0].dicts()

    # --- Esquema y migraciones -------------------------------------------------------------------
    # Cada migracion es idempotente (IF NOT EXISTS, o comprueba antes de ALTER), asi que una que fallo a
    # medias se puede repetir. Nunca se borran tablas ni columnas: los datos ya cargados siguen validos.

    def ensure_schema(self, now: datetime | None = None) -> list[int]:
        self._run([Statement(MIGRATIONS_TABLE)])
        done = {r["version"] for r in self._query("SELECT version FROM schema_migration")}
        applied = []
        for version, migrate in ((1, self._migration_1), (2, self._migration_2)):
            if version in done:
                continue
            migrate()
            self._run([Statement(
                "INSERT INTO schema_migration (version, applied_at) VALUES (?, ?)",
                (version, (now or datetime.now(UTC)).isoformat()),
            )])
            applied.append(version)
        return applied

    def _migration_1(self) -> None:
        """NPCs, ofertas, destinos, Rashid, imbuements, items referenciados y cache de imagenes."""
        self._run([Statement(s) for s in SCHEMA])

    def _migration_2(self) -> None:
        """Todas las categorias de TibiaWiki: item completo + tablas espejo + conteos por tabla."""
        item = MIRRORS_BY_NAME["item"]
        existing = {r["name"] for r in self._query("SELECT name FROM pragma_table_info('item')")}
        add = [
            Statement(f"ALTER TABLE item ADD COLUMN {d}")
            for d in item.target_column_defs()
            if d.split()[0] not in existing and d.split()[0] not in ITEM_V1_COLUMNS
        ]
        create = [Statement(sql) for m in MIRRORS if m.name != "item" for sql in m.ddl()]
        create.append(Statement(
            """CREATE TABLE IF NOT EXISTS dataset_table_count (
        dataset_id INTEGER NOT NULL,
        table_name TEXT NOT NULL,
        rows       INTEGER NOT NULL,
        PRIMARY KEY (dataset_id, table_name)
    )"""
        ))
        self._run(add + create)

    def active_stats(self) -> DatasetStats | None:
        rows = self._query(
            "SELECT d.id, d.npc_count, d.imbuement_count FROM active_dataset a JOIN dataset d ON d.id = a.dataset_id"
        )
        if not rows:
            return None
        counts = self._query("SELECT table_name, rows FROM dataset_table_count WHERE dataset_id = ?", rows[0]["id"])
        return DatasetStats(**rows[0], table_counts={r["table_name"]: r["rows"] for r in counts})

    def load_image_cache(self) -> dict[str, CachedImage]:
        rows = self._query("SELECT file_name, url, article_edited_at, resolved_at FROM image_cache")
        return {r["file_name"]: CachedImage(**r) for r in rows}

    def save_image_cache(self, entries: Sequence[CachedImage]) -> None:
        self._run(_insert_statements(
            "image_cache",
            ("file_name", "url", "article_edited_at", "resolved_at"),
            ((e.file_name, e.url, e.article_edited_at, e.resolved_at) for e in entries),
            verb="INSERT OR REPLACE",
        ))

    def begin_staging(self, dataset_id: int, snapshot: WikiSnapshot, now: datetime, lock_hours: int) -> list[int]:
        """Reserva el dataset. Falla si otra carga reciente sigue en curso; borra las abandonadas."""
        lock_since = (now - timedelta(hours=lock_hours)).isoformat()
        staging = self._query("SELECT id, created_at FROM dataset WHERE status = 'staging'")
        if busy := [r["id"] for r in staging if r["created_at"] >= lock_since]:
            raise ConcurrentRunError(f"hay una carga en curso: dataset {busy}")
        abandoned = [r["id"] for r in staging]
        for old in abandoned:
            self.discard(old)
        self._run([
            Statement(
                "INSERT INTO dataset (id, status, source, source_generated_at, created_at, npc_count, imbuement_count) "
                "VALUES (?, 'staging', ?, ?, ?, ?, ?)",
                (dataset_id, snapshot.source, snapshot.generated_at, now.isoformat(),
                 len(snapshot.npcs), len(snapshot.imbuements)),
            )
        ])
        return abandoned

    def insert_snapshot(self, dataset_id: int, s: WikiSnapshot, image_urls: Mapping[str, str | None]) -> None:
        d = dataset_id
        stmts: list[Statement] = []
        stmts += _insert_statements(
            "npc",
            ("dataset_id", "id", "title", "name", "job", "race", "gender", "city", "location", "subarea",
             "x", "y", "z", "version", "status", "image_url", "wiki_url", "wiki_edited_at"),
            (
                (d, n.id, n.title, n.name, ", ".join(n.jobs) or None, ", ".join(n.races) or None, n.gender, n.city,
                 n.location, n.subarea,
                 n.position.x if n.position else None, n.position.y if n.position else None,
                 n.position.z if n.position else None,
                 n.version, n.status, image_urls.get(n.image_file), wiki_url(n.title), n.wiki_edited_at)
                for n in s.npcs
            ),
        )
        stmts += _insert_statements(
            "npc_offer", ("dataset_id", "npc_id", "item_id", "kind", "price", "currency_item_id"),
            ((d, o.npc_id, o.item_id, o.kind, o.price, o.currency_item_id) for o in s.offers),
        )
        stmts += _insert_statements(
            "npc_destination", ("dataset_id", "npc_id", "name", "price", "notes"),
            ((d, x.npc_id, x.name, x.price, x.notes) for x in s.destinations),
        )
        stmts += _insert_statements(
            "rashid_position", ("dataset_id", "day", "city", "location", "x", "y", "z"),
            ((d, r.day, r.city, r.location, r.position.x, r.position.y, r.position.z) for r in s.rashid),
        )
        stmts += _insert_statements(
            "imbuement",
            ("dataset_id", "id", "title", "name", "tier", "type", "category", "effect", "slots", "version",
             "image_url", "wiki_url", "wiki_edited_at"),
            (
                (d, i.id, i.title, i.name, i.tier, i.type, i.category, i.effect, i.slots, i.version,
                 image_urls.get(i.image_file), wiki_url(i.title), i.wiki_edited_at)
                for i in s.imbuements
            ),
        )
        stmts += _insert_statements(
            "imbuement_material", ("dataset_id", "imbuement_id", "item_id", "amount"),
            ((d, m.imbuement_id, m.item_id, m.amount) for m in s.materials),
        )
        for table in MIRRORS:
            cols = table.target_columns
            base = tuple(c for c in cols if c not in ("wiki_url", "image_url"))
            stmts += _insert_statements(
                table.name, ("dataset_id", *cols),
                (
                    (d, *(r[c] for c in base),
                     *((wiki_url(r["title"]),) if table.is_article else ()),
                     *((image_urls.get(f"{r['title']}{table.image_ext}"),) if table.is_article and table.image_ext else ()))
                    for r in s.mirrors.get(table.name, ())
                ),
            )
        self._run(stmts)

    def save_counts(self, dataset_id: int, counts: Mapping[str, int]) -> None:
        self._run(_insert_statements(
            "dataset_table_count", ("dataset_id", "table_name", "rows"),
            ((dataset_id, t, n) for t, n in counts.items()),
            verb="INSERT OR REPLACE",
        ))

    def count_rows(self, dataset_id: int) -> dict[str, int]:
        sql = " UNION ALL ".join(f"SELECT '{t}' AS t, COUNT(*) AS n FROM {t} WHERE dataset_id = ?" for t in DATA_TABLES)
        rows = self._query(sql, *([dataset_id] * len(DATA_TABLES)))
        return {r["t"]: r["n"] for r in rows}

    def activate(self, dataset_id: int, now: datetime) -> None:
        # Esta sentencia ES el cambio de version: una sola, atomica. Lo demas es informativo.
        self._run([
            Statement(
                "INSERT INTO active_dataset (k, dataset_id) VALUES (1, ?) "
                "ON CONFLICT (k) DO UPDATE SET dataset_id = excluded.dataset_id",
                (dataset_id,),
            )
        ])
        self._run([
            Statement("UPDATE dataset SET status = 'retired' WHERE status = 'active' AND id <> ?", (dataset_id,)),
            Statement("UPDATE dataset SET status = 'active', activated_at = ? WHERE id = ?", (now.isoformat(), dataset_id)),
        ])

    def discard(self, dataset_id: int) -> None:
        stmts = [Statement(f"DELETE FROM {t} WHERE dataset_id = ?", (dataset_id,)) for t in (*DATA_TABLES, "dataset_table_count")]
        stmts.append(Statement("DELETE FROM dataset WHERE id = ? AND status = 'staging'", (dataset_id,)))
        self._run(stmts)

    def prune(self, keep: int) -> list[int]:
        """Deja la activa y las `keep - 1` retiradas mas recientes (para poder volver atras)."""
        rows = self._query("SELECT id FROM dataset WHERE status = 'retired' ORDER BY id DESC")
        doomed = [r["id"] for r in rows][max(keep - 1, 0):]
        for old in doomed:
            stmts = [Statement(f"DELETE FROM {t} WHERE dataset_id = ?", (old,)) for t in (*DATA_TABLES, "dataset_table_count")]
            stmts.append(Statement("DELETE FROM dataset WHERE id = ?", (old,)))
            self._run(stmts)
        return doomed
