import sqlite3

import pytest

from tibia_pipeline.extract import SchemaMismatch, extract
from tibia_pipeline.domain import Position
from conftest import build_wiki_db


def test_extracts_npcs_with_positions_jobs_and_races(wiki_db):
    s = extract(wiki_db)
    assert s.source == "tibiawiki-sql 9.0.0"
    assert [n.id for n in s.npcs] == [100, 101, 102]
    first = s.npcs[0]
    assert first.position == Position(32369, 32241, 7)
    assert first.jobs == ("Trader", "Banker")
    assert first.races == ("Human",)
    assert first.image_file == "Npc 0.gif"


def test_zero_coordinates_mean_no_position(tmp_path):
    s = extract(build_wiki_db(tmp_path / "w.db", bad_coords=True))
    assert s.npcs[0].position is None


def test_only_referenced_items_are_kept(wiki_db):
    s = extract(wiki_db)
    assert {i.id for i in s.items} == {1, 2, 3, 4}  # 5 no lo usa nadie


def test_offers_destinations_imbuements_and_rashid(wiki_db):
    s = extract(wiki_db)
    assert {(o.npc_id, o.kind, o.item_id, o.price) for o in s.offers} == {(100, "sell", 2, 50), (101, "buy", 3, 275)}
    assert s.destinations[0].name == "Carlin" and s.destinations[0].notes is None
    assert [i.name for i in s.imbuements] == ["Powerful Vampirism"]
    assert s.imbuements[0].image_file == "Powerful Vampirism.png"
    assert {(m.item_id, m.amount) for m in s.materials} == {(3, 25), (4, 15)}
    assert len(s.rashid) == 7 and s.rashid[0].city == "Svargrond"


def test_schema_change_fails_loudly(wiki_db):
    conn = sqlite3.connect(wiki_db)
    conn.execute("ALTER TABLE npc RENAME COLUMN x TO pos_x")
    conn.commit()
    conn.close()
    with pytest.raises(SchemaMismatch, match="npc"):
        extract(wiki_db)
