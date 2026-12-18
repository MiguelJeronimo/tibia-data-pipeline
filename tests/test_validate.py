from dataclasses import replace

from tibia_pipeline.domain import DatasetStats, NpcOffer, Position
from tibia_pipeline.extract import extract
from tibia_pipeline.validate import validate
from conftest import make_settings


def test_valid_snapshot_passes(wiki_db):
    r = validate(extract(wiki_db), None, make_settings())
    assert r.ok, r.errors


def test_out_of_map_position_is_dropped_with_warning(wiki_db):
    s = extract(wiki_db)
    s = replace(s, npcs=(replace(s.npcs[0], position=Position(100, 100, 7)),) + s.npcs[1:])
    r = validate(s, None, make_settings())
    assert r.ok
    assert r.snapshot.npcs[0].position is None
    assert any("fuera del mapa" in w for w in r.warnings)


def test_big_drop_against_active_dataset_blocks_publish(wiki_db):
    r = validate(extract(wiki_db), DatasetStats(id=1, npc_count=100, imbuement_count=1), make_settings())
    assert not r.ok
    assert any("caida" in e for e in r.errors)


def test_too_few_coordinates_blocks_publish(wiki_db):
    s = extract(wiki_db)
    s = replace(s, npcs=tuple(replace(n, position=None) for n in s.npcs))
    r = validate(s, None, make_settings())
    assert any("coordenadas" in e for e in r.errors)


def test_broken_references_are_dropped(wiki_db):
    s = extract(wiki_db)
    s = replace(s, offers=s.offers + (NpcOffer(100, 999, "sell", 1, 1),))
    r = validate(s, None, make_settings())
    assert r.ok
    assert len(r.snapshot.offers) == 2
    assert any("ofertas" in w for w in r.warnings)


def test_duplicate_ids_block_publish(wiki_db):
    s = extract(wiki_db)
    s = replace(s, npcs=s.npcs + (s.npcs[0],))
    assert not validate(s, None, make_settings()).ok


def test_mirror_rows_with_broken_references_are_dropped(wiki_db):
    r = validate(extract(wiki_db), None, make_settings())
    assert r.ok
    assert {d["item_id"] for d in r.snapshot.mirrors["creature_drop"]} == {1, 3}
    assert any("creature_drop" in w for w in r.warnings)


def test_drop_in_any_big_table_blocks_publish(wiki_db):
    prev = DatasetStats(id=1, npc_count=3, imbuement_count=1, table_counts={"creature": 500, "world": 5})
    r = validate(extract(wiki_db), prev, make_settings())
    assert any(e.startswith("creature:") for e in r.errors)
    assert not any(e.startswith("world:") for e in r.errors)  # tablas chicas no cuentan
