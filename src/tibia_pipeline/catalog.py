"""Tablas de tibiawiki-sql que se copian casi tal cual a Turso ("espejo").

NPCs, ofertas, destinos, Rashid e imbuements tienen su propio modelo (domain.py) porque llevan
transformaciones (coordenadas, jobs, tipos de oferta). Todo lo demas se copia con esta descripcion:
mismas columnas que tibiawiki-sql 9.0.0 sin los blobs de imagen, mas `dataset_id`, y en las tablas
de articulos `article_id -> id`, `timestamp -> wiki_edited_at`, `wiki_url` e `image_url`.

Las columnas estan escritas a mano a proposito: si una version nueva de tibiawiki-sql las cambia,
extract.check_schema falla antes de publicar en lugar de cambiar el esquema de Turso en silencio.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

RENAMES = MappingProxyType({"article_id": "id", "timestamp": "wiki_edited_at"})


@dataclass(frozen=True, slots=True)
class MirrorTable:
    name: str
    columns: tuple[str, ...]  # "nombre TIPO", en el orden de tibiawiki-sql
    image_ext: str | None = None  # extension del sprite en la wiki, si la categoria tiene imagen
    refs: Mapping[str, str] = field(default_factory=dict)  # columna -> tabla de articulos a la que apunta

    @property
    def source_columns(self) -> tuple[str, ...]:
        return tuple(c.split()[0] for c in self.columns)

    @property
    def is_article(self) -> bool:
        return "article_id" in self.source_columns

    @property
    def target_columns(self) -> tuple[str, ...]:
        cols = tuple(RENAMES.get(c, c) for c in self.source_columns)
        if self.is_article:
            cols += ("wiki_url",)
            if self.image_ext:
                cols += ("image_url",)
        return cols

    def target_column_defs(self) -> tuple[str, ...]:
        defs = []
        for c in self.columns:
            name, sql_type = c.split()
            name = RENAMES.get(name, name)
            not_null = " NOT NULL" if name in ("id", "title") else ""
            defs.append(f"{name} {sql_type}{not_null}")
        if self.is_article:
            defs.append("wiki_url TEXT NOT NULL")
            if self.image_ext:
                defs.append("image_url TEXT")
        return tuple(defs)

    def ddl(self) -> list[str]:
        cols = ",\n        ".join(("dataset_id INTEGER NOT NULL", *self.target_column_defs()))
        pk = ",\n        PRIMARY KEY (dataset_id, id)" if self.is_article else ""
        stmts = [f"CREATE TABLE IF NOT EXISTS {self.name} (\n        {cols}{pk}\n    )"]
        for ref in self.refs:
            stmts.append(f"CREATE INDEX IF NOT EXISTS {self.name}_by_{ref} ON {self.name} (dataset_id, {ref})")
        return stmts


MIRRORS: tuple[MirrorTable, ...] = (
    # --- Items (todos, no solo los que aparecen en ofertas) ---
    MirrorTable("item", (
        "article_id INTEGER", "title TEXT", "name TEXT", "actual_name TEXT", "plural TEXT", "article TEXT",
        "is_marketable INTEGER", "is_stackable INTEGER", "is_pickupable INTEGER", "is_immobile INTEGER",
        "value_sell INTEGER", "value_buy INTEGER", "weight REAL", "item_class TEXT", "item_type TEXT",
        "type_secondary TEXT", "flavor_text TEXT", "light_color INTEGER", "light_radius INTEGER", "version TEXT",
        "client_id INTEGER", "status TEXT", "timestamp TEXT"), image_ext=".gif"),
    MirrorTable("item_attribute", ("item_id INTEGER", "name TEXT", "value TEXT"), refs={"item_id": "item"}),
    MirrorTable("item_sound", ("item_id INTEGER", "content TEXT"), refs={"item_id": "item"}),
    MirrorTable("item_store_offer", ("item_id INTEGER", "price INTEGER", "amount INTEGER", "currency TEXT"),
                refs={"item_id": "item"}),
    MirrorTable("item_proficiency_perk", (
        "item_id INTEGER", "proficiency_level INTEGER", "skill_image TEXT", "icon TEXT", "effect TEXT"),
        refs={"item_id": "item"}),
    MirrorTable("item_key", (
        "article_id INTEGER", "title TEXT", "number INTEGER", "item_id INTEGER", "name TEXT", "material TEXT",
        "location TEXT", "origin TEXT", "notes TEXT", "version TEXT", "status TEXT", "timestamp TEXT"),
        refs={"item_id": "item"}),
    # --- Criaturas ---
    MirrorTable("creature", (
        "article_id INTEGER", "title TEXT", "name TEXT", "plural TEXT", "library_race TEXT", "article TEXT",
        "hitpoints INTEGER", "experience INTEGER", "armor INTEGER", "mitigation REAL", "speed INTEGER",
        "creature_class TEXT", "type_primary TEXT", "type_secondary TEXT", "bestiary_class TEXT",
        "bestiary_level TEXT", "bestiary_occurrence TEXT", "bosstiary_class TEXT", "runs_at INTEGER",
        "summon_cost INTEGER", "convince_cost INTEGER", "illusionable INTEGER", "pushable INTEGER",
        "push_objects INTEGER", "paralysable INTEGER", "sees_invisible INTEGER", "spawn_type TEXT",
        "is_boss INTEGER", "cooldown REAL", "modifier_physical INTEGER", "modifier_earth INTEGER",
        "modifier_fire INTEGER", "modifier_ice INTEGER", "modifier_energy INTEGER", "modifier_death INTEGER",
        "modifier_holy INTEGER", "modifier_drown INTEGER", "modifier_lifedrain INTEGER",
        "modifier_healing INTEGER", "walks_through TEXT", "walks_around TEXT", "location TEXT", "version TEXT",
        "status TEXT", "timestamp TEXT"), image_ext=".gif"),
    MirrorTable("creature_ability", ("creature_id INTEGER", "name TEXT", "effect TEXT", "element TEXT"),
                refs={"creature_id": "creature"}),
    MirrorTable("creature_max_damage", (
        "creature_id INTEGER", "physical INTEGER", "earth INTEGER", "fire INTEGER", "ice INTEGER",
        "energy INTEGER", "death INTEGER", "holy INTEGER", "drown INTEGER", "lifedrain INTEGER",
        "manadrain INTEGER", "summons INTEGER", "total INTEGER"), refs={"creature_id": "creature"}),
    MirrorTable("creature_sound", ("creature_id INTEGER", "content TEXT"), refs={"creature_id": "creature"}),
    MirrorTable("creature_drop", ("creature_id INTEGER", "item_id INTEGER", "chance REAL", "min INTEGER", "max INTEGER"),
                refs={"creature_id": "creature", "item_id": "item"}),
    # --- Hechizos ---
    MirrorTable("spell", (
        "article_id INTEGER", "title TEXT", "name TEXT", "words TEXT", "effect TEXT", "spell_type TEXT",
        "group_spell TEXT", "group_secondary TEXT", "group_rune TEXT", "element TEXT", "base_power INTEGER",
        "level INTEGER", "mana INTEGER", "soul INTEGER", "is_premium INTEGER", "is_promotion INTEGER",
        "is_wheel_spell INTEGER", "is_passive INTEGER", "cooldown INTEGER", "cooldown2 INTEGER",
        "cooldown3 INTEGER", "cooldown_group INTEGER", "cooldown_group_secondary INTEGER", "knight INTEGER",
        "sorcerer INTEGER", "druid INTEGER", "paladin INTEGER", "monk INTEGER", "version TEXT", "status TEXT",
        "timestamp TEXT"), image_ext=".gif"),
    # --- Misiones ---
    MirrorTable("quest", (
        "article_id INTEGER", "title TEXT", "name TEXT", "location TEXT", "is_rookgaard_quest INTEGER",
        "type TEXT", "quest_log INTEGER", "legend TEXT", "level_required INTEGER", "level_recommended INTEGER",
        "active_time TEXT", "estimated_time TEXT", "is_premium INTEGER", "version TEXT", "status TEXT",
        "timestamp TEXT")),
    MirrorTable("quest_danger", ("quest_id INTEGER", "creature_id INTEGER"),
                refs={"quest_id": "quest", "creature_id": "creature"}),
    MirrorTable("quest_reward", ("quest_id INTEGER", "item_id INTEGER"), refs={"quest_id": "quest", "item_id": "item"}),
    # --- Casas ---
    MirrorTable("house", (
        "article_id INTEGER", "house_id INTEGER", "title TEXT", "name TEXT", "city TEXT", "street TEXT",
        "location TEXT", "beds INTEGER", "rent INTEGER", "size INTEGER", "rooms INTEGER", "floors INTEGER",
        "x INTEGER", "y INTEGER", "z INTEGER", "is_guildhall INTEGER", "version TEXT", "status TEXT",
        "timestamp TEXT")),
    # --- Outfits y mounts ---
    MirrorTable("outfit", (
        "article_id INTEGER", "title TEXT", "name TEXT", "outfit_type TEXT", "is_premium INTEGER",
        "is_bought INTEGER", "is_tournament INTEGER", "full_price INTEGER", "achievement TEXT", "version TEXT",
        "status TEXT", "timestamp TEXT")),
    MirrorTable("outfit_quest", ("outfit_id INTEGER", "quest_id INTEGER", "unlock_type TEXT"),
                refs={"outfit_id": "outfit", "quest_id": "quest"}),
    MirrorTable("mount", (
        "article_id INTEGER", "title TEXT", "name TEXT", "speed INTEGER", "taming_method TEXT",
        "is_buyable INTEGER", "price INTEGER", "achievement TEXT", "light_color INTEGER", "light_radius INTEGER",
        "version TEXT", "status TEXT", "timestamp TEXT"), image_ext=".gif"),
    # --- Otros ---
    MirrorTable("achievement", (
        "article_id INTEGER", "title TEXT", "name TEXT", "grade INTEGER", "points INTEGER", "description TEXT",
        "spoiler TEXT", "is_secret INTEGER", "is_premium INTEGER", "achievement_id INTEGER", "version TEXT",
        "status TEXT", "timestamp TEXT")),
    MirrorTable("charm", (
        "article_id INTEGER", "title TEXT", "name TEXT", "type TEXT", "effect TEXT", "cost_level_1 INTEGER",
        "cost_level_2 INTEGER", "cost_level_3 INTEGER", "version TEXT", "status TEXT", "timestamp TEXT"),
        image_ext=".png"),
    MirrorTable("book", (
        "article_id INTEGER", "title TEXT", "name TEXT", "book_type TEXT", "item_id INTEGER", "location TEXT",
        "blurb TEXT", "author TEXT", "prev_book TEXT", "next_book TEXT", "text TEXT", "version TEXT",
        "status TEXT", "timestamp TEXT"), refs={"item_id": "item"}),
    MirrorTable("world", (
        "article_id INTEGER", "title TEXT", "name TEXT", "location TEXT", "pvp_type TEXT", "is_preview INTEGER",
        "is_experimental INTEGER", "online_since TEXT", "offline_since TEXT", "merged_into TEXT",
        "battleye INTEGER", "battleye_type TEXT", "protected_since TEXT", "world_board INTEGER",
        "trade_board INTEGER", "timestamp TEXT")),
    MirrorTable("game_update", (
        "article_id INTEGER", "title TEXT", "name TEXT", "release_date TEXT", "news_id INTEGER",
        "type_primary TEXT", "type_secondary TEXT", "previous TEXT", "next TEXT", "version TEXT", "summary TEXT",
        "changes TEXT", "timestamp TEXT")),
)

MIRRORS_BY_NAME = MappingProxyType({m.name: m for m in MIRRORS})

# Columnas de `item` que existian en la version 1 del esquema (las demas las agrega la migracion 2).
ITEM_V1_COLUMNS = ("dataset_id", "id", "title", "name", "image_url", "wiki_url")
