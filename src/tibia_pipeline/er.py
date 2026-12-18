"""Genera el diagrama entidad-relacion (Mermaid) del esquema de Turso.

Las tablas espejo salen de catalog.MIRRORS, asi el diagrama del README no se desactualiza:
tests/test_docs.py comprueba que el README contiene exactamente esta salida.
Uso: python -m tibia_pipeline er
"""
from __future__ import annotations

from .catalog import MIRRORS

# Tablas con modelo propio (repository.SCHEMA) y sus relaciones.
CORE = """    dataset ||--o| active_dataset : "es la activa"
    dataset ||--o{ npc : contiene
    dataset ||--o{ imbuement : contiene
    dataset ||--|{ rashid_position : contiene
    npc ||--o{ npc_offer : "compra/vende"
    item ||--o{ npc_offer : "item ofrecido"
    item ||--o{ npc_offer : "moneda (currency_item_id)"
    npc ||--o{ npc_destination : "viaja a"
    imbuement ||--|{ imbuement_material : requiere
    item ||--o{ imbuement_material : "es material"

    dataset {
        INTEGER id PK "AAAAMMDDhhmmss UTC"
        TEXT status "staging | active | retired"
        TEXT source "tibiawiki-sql 9.0.0"
        TEXT source_generated_at
        TEXT created_at
        TEXT activated_at
        INTEGER npc_count
        INTEGER imbuement_count
    }
    active_dataset {
        INTEGER k PK "siempre 1"
        INTEGER dataset_id FK
    }
    npc {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        TEXT title
        TEXT name
        TEXT job
        TEXT race
        TEXT gender
        TEXT city
        TEXT location
        TEXT subarea
        INTEGER x "NULL si no tiene"
        INTEGER y
        INTEGER z
        TEXT version
        TEXT status "active | event"
        TEXT image_url
        TEXT wiki_url
        TEXT wiki_edited_at
    }
    npc_offer {
        INTEGER dataset_id FK
        INTEGER npc_id FK
        INTEGER item_id FK
        TEXT kind "buy | sell"
        INTEGER price
        INTEGER currency_item_id FK
    }
    npc_destination {
        INTEGER dataset_id FK
        INTEGER npc_id FK
        TEXT name
        INTEGER price
        TEXT notes
    }
    rashid_position {
        INTEGER dataset_id PK,FK
        INTEGER day PK "0 lunes .. 6 domingo"
        TEXT city
        TEXT location
        INTEGER x
        INTEGER y
        INTEGER z
    }
    imbuement {
        INTEGER dataset_id PK,FK
        INTEGER id PK
        TEXT title
        TEXT name
        TEXT tier "Basic | Intricate | Powerful"
        TEXT type
        TEXT category
        TEXT effect
        TEXT slots
        TEXT version
        TEXT image_url
        TEXT wiki_url
        TEXT wiki_edited_at
    }
    imbuement_material {
        INTEGER dataset_id PK,FK
        INTEGER imbuement_id PK,FK
        INTEGER item_id PK,FK
        INTEGER amount
    }
    image_cache {
        TEXT file_name PK
        TEXT url
        TEXT article_edited_at
        TEXT resolved_at
    }
"""

NOTES = {"id": "article_id de TibiaWiki"}


def _entity(m) -> str:
    lines = [f"    {m.name} {{", "        INTEGER dataset_id PK,FK" if m.is_article else "        INTEGER dataset_id FK"]
    for col in m.target_column_defs():
        name, sql_type = col.split()[:2]
        keys = "PK" if name == "id" else ("FK" if name in m.refs else "")
        note = f' "{NOTES[name]}"' if name in NOTES else ""
        lines.append(f"        {sql_type} {name}{(' ' + keys) if keys else ''}{note}".rstrip())
    lines.append("    }")
    return "\n".join(lines)


def mermaid(*, keys_only: bool = False) -> str:
    """keys_only=True deja solo las columnas PK/FK: un mapa de relaciones legible en una imagen."""
    text = _full()
    if not keys_only:
        return text
    out, inside = [], False
    for line in text.splitlines():
        if line.endswith("{"):
            inside = True
        elif line.strip() == "}":
            inside = False
        elif inside and " PK" not in line and " FK" not in line:
            continue
        elif not inside and line.startswith("    dataset ||--") and "active_dataset" not in line:
            continue  # todas las tablas llevan dataset_id; esas flechas solo ensucian el mapa
        out.append(line)
    return "\n".join(out) + "\n"


def _full() -> str:
    rels = []
    for m in MIRRORS:
        if m.is_article:
            rels.append(f"    dataset ||--o{{ {m.name} : contiene")
        for col, target in m.refs.items():
            rels.append(f'    {target} ||--o{{ {m.name} : "{col}"')
    parts = ["erDiagram", CORE.rstrip("\n"), "", *rels, "", *(_entity(m) for m in MIRRORS)]
    return "\n".join(parts) + "\n"
