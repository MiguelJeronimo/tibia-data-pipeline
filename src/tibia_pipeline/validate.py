"""Reglas que deciden si un snapshot se puede publicar. Funciones puras: sin red ni Turso."""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from .catalog import MIRRORS
from .config import Settings
from .domain import DatasetStats, Position, WikiSnapshot

# Limites del mapa que usa la app (res/raw/bounds.json): xMin/yMin + width/height, z 0-15.
MAP_X = range(31744, 31744 + 2560)
MAP_Y = range(30976, 30976 + 2048)
MAP_Z = range(0, 16)


def in_map(p: Position) -> bool:
    return p.x in MAP_X and p.y in MAP_Y and p.z in MAP_Z


@dataclass(slots=True)
class ValidationResult:
    snapshot: WikiSnapshot
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def validate(snapshot: WikiSnapshot, previous: DatasetStats | None, settings: Settings) -> ValidationResult:
    """Limpia lo recuperable (coordenadas fuera del mapa, referencias rotas) y acumula errores bloqueantes."""
    errors: list[str] = []
    warnings: list[str] = []

    # Ids duplicados: rompen la PK en Turso, mejor fallar aqui con un mensaje legible.
    for label, ids in (("NPC", [n.id for n in snapshot.npcs]), ("imbuement", [i.id for i in snapshot.imbuements])):
        if len(ids) != len(set(ids)):
            errors.append(f"hay ids de {label} duplicados")

    # Coordenadas fuera del mapa: se descartan (la app no podria dibujarlas) y se avisa.
    npcs = []
    outside = []
    for n in snapshot.npcs:
        if n.position is not None and not in_map(n.position):
            outside.append(n.title)
            n = replace(n, position=None)
        npcs.append(n)
    if outside:
        warnings.append(f"{len(outside)} NPC con coordenadas fuera del mapa, se guardan sin posicion: {', '.join(outside[:10])}")

    rashid_outside = [r.day for r in snapshot.rashid if not in_map(r.position)]
    if rashid_outside:
        errors.append(f"posiciones de Rashid fuera del mapa en los dias {rashid_outside}")
    if len(snapshot.rashid) != 7:
        errors.append(f"se esperaban 7 posiciones de Rashid y hay {len(snapshot.rashid)}")

    npc_count = len(npcs)
    if npc_count < settings.min_npcs:
        errors.append(f"solo {npc_count} NPC (minimo {settings.min_npcs})")
    with_pos = sum(1 for n in npcs if n.position is not None)
    ratio = with_pos / npc_count if npc_count else 0.0
    if ratio < settings.min_coordinate_ratio:
        errors.append(f"solo {ratio:.0%} de los NPC tienen coordenadas (minimo {settings.min_coordinate_ratio:.0%})")

    if previous is not None:
        for label, new, old in (
            ("NPC", npc_count, previous.npc_count),
            ("imbuements", len(snapshot.imbuements), previous.imbuement_count),
        ):
            if old and new < old * (1 - settings.max_drop_ratio):
                errors.append(f"{label}: {new} frente a {old} del dataset activo (caida > {settings.max_drop_ratio:.0%})")

    if not snapshot.imbuements:
        errors.append("no hay imbuements")

    # Referencias rotas: se descartan las filas sueltas en lugar de tumbar toda la publicacion.
    item_ids = snapshot.ids("item")
    offers = tuple(o for o in snapshot.offers if o.item_id in item_ids and o.currency_item_id in item_ids)
    if dropped := len(snapshot.offers) - len(offers):
        warnings.append(f"{dropped} ofertas apuntan a items inexistentes y se descartan")
    materials = tuple(m for m in snapshot.materials if m.item_id in item_ids)
    if dropped := len(snapshot.materials) - len(materials):
        warnings.append(f"{dropped} materiales de imbuement apuntan a items inexistentes y se descartan")
    with_materials = {m.imbuement_id for m in materials}
    if without := [i.name for i in snapshot.imbuements if i.id not in with_materials]:
        warnings.append(f"{len(without)} imbuements sin materiales: {', '.join(without[:10])}")

    mirrors = dict(snapshot.mirrors)
    ids = {m.name: snapshot.ids(m.name) for m in MIRRORS if m.is_article}
    for m in MIRRORS:
        rows = mirrors.get(m.name, ())
        if m.is_article and len({r["id"] for r in rows}) != len(rows):
            errors.append(f"hay ids de {m.name} duplicados")
        if not m.refs:
            continue
        kept = tuple(
            r for r in rows
            if all(r[col] is None or r[col] in ids[target] for col, target in m.refs.items())
        )
        if dropped := len(rows) - len(kept):
            warnings.append(f"{m.name}: {dropped} filas apuntan a registros inexistentes y se descartan")
        mirrors[m.name] = kept

    # Caida brusca en cualquier tabla con volumen (>= 20 filas en el dataset activo): algo se rompio al parsear.
    if previous is not None:
        for table, old in previous.table_counts.items():
            if table in ("npc", "imbuement") or old < 20:
                continue  # npc e imbuement ya se revisan arriba
            new = len(mirrors.get(table, ())) if table in mirrors else None
            if new is not None and new < old * (1 - settings.max_drop_ratio):
                errors.append(f"{table}: {new} filas frente a {old} del dataset activo (caida > {settings.max_drop_ratio:.0%})")

    cleaned = replace(snapshot, npcs=tuple(npcs), offers=offers, materials=materials, mirrors=mirrors)
    return ValidationResult(cleaned, errors, warnings)
