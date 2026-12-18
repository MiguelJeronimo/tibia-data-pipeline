from dataclasses import replace

import pytest

from tibia_pipeline.generate import ExistingDatabase, build_command
from tibia_pipeline.pipeline import Pipeline, ValidationFailed, dataset_id_for
from tibia_pipeline.repository import ConcurrentRunError, DatasetRepository
from tibia_pipeline.turso import TursoError
from conftest import NOW, SqliteExecutor, build_wiki_db, make_settings


class Images:
    def fetch_urls(self, names):
        return {n: f"https://static.wikia.nocookie.net/{n}" for n in names}


def make(db_path, executor=None, **settings):
    executor = executor or SqliteExecutor()
    p = Pipeline(ExistingDatabase(db_path), DatasetRepository(executor), Images(), make_settings(**settings), clock=lambda: NOW)
    return p, executor


def q(executor, sql, *args):
    return executor.conn.execute(sql, args).fetchall()


def test_first_run_publishes_and_activates(wiki_db):
    p, ex = make(wiki_db)
    report = p.run()
    assert report.status == "active" and report.dataset_id == dataset_id_for(NOW) == 20261221120000
    assert q(ex, "SELECT dataset_id FROM active_dataset") == [(20261221120000,)]
    assert q(ex, "SELECT status, npc_count, imbuement_count FROM dataset") == [("active", 3, 1)]
    npc = q(ex, "SELECT name, job, x, y, z, image_url, wiki_url FROM npc WHERE id = 100")[0]
    assert npc == ("Npc 0", "Trader, Banker", 32369, 32241, 7,
                   "https://static.wikia.nocookie.net/Npc 0.gif", "https://tibia.fandom.com/wiki/Npc_0")
    # Lo que necesita la app para un imbuement: materiales con nombre, cantidad e icono
    mats = q(ex, """SELECT i.name, m.amount, i.image_url FROM imbuement_material m
                    JOIN item i ON i.dataset_id = m.dataset_id AND i.id = m.item_id
                    WHERE m.imbuement_id = 500 ORDER BY i.name""")
    assert mats == [("bloody pincers", 15, "https://static.wikia.nocookie.net/Bloody Pincers.gif"),
                    ("vampire teeth", 25, "https://static.wikia.nocookie.net/Vampire Teeth.gif")]
    assert q(ex, "SELECT COUNT(*) FROM rashid_position")[0][0] == 7
    assert report.counts["npc_offer"] == 2


def test_second_run_switches_pointer_keeps_previous_and_prunes(wiki_db):
    ex = SqliteExecutor()
    ids = []
    for minutes in range(3):
        p, _ = make(wiki_db, ex)
        p.clock = lambda m=minutes: NOW.replace(minute=m)
        ids.append(p.run().dataset_id)
    assert q(ex, "SELECT dataset_id FROM active_dataset") == [(ids[-1],)]
    # keep_datasets=2: activa + la anterior
    assert q(ex, "SELECT id, status FROM dataset ORDER BY id") == [(ids[1], "retired"), (ids[2], "active")]
    assert q(ex, "SELECT COUNT(DISTINCT dataset_id) FROM npc")[0][0] == 2


def test_images_are_reused_on_next_run(wiki_db):
    ex = SqliteExecutor()
    first = make(wiki_db, ex)[0].run()
    p, _ = make(wiki_db, ex)
    p.clock = lambda: NOW.replace(minute=5)
    second = p.run()
    # 3 NPC + 1 imbuement + 5 items + 1 criatura + 1 mount (quest y house no tienen imagen)
    assert first.images_resolved == 11
    assert second.images_resolved == 0 and second.images_reused == 11


def test_invalid_snapshot_never_touches_data_tables(tmp_path):
    db = build_wiki_db(tmp_path / "w.db", npc_count=1)
    p, ex = make(db, min_npcs=5)
    with pytest.raises(ValidationFailed):
        p.run()
    assert q(ex, "SELECT COUNT(*) FROM dataset")[0][0] == 0


def test_failed_load_is_discarded_and_previous_stays_active(wiki_db):
    ex = SqliteExecutor()
    good = make(wiki_db, ex)[0].run().dataset_id
    ex.fail_on = "INSERT INTO imbuement_material"
    p, _ = make(wiki_db, ex)
    p.clock = lambda: NOW.replace(minute=9)
    with pytest.raises(TursoError):
        p.run()
    ex.fail_on = None
    assert q(ex, "SELECT dataset_id FROM active_dataset") == [(good,)]
    assert q(ex, "SELECT id FROM dataset") == [(good,)]
    assert q(ex, "SELECT COUNT(DISTINCT dataset_id) FROM npc")[0][0] == 1


def test_concurrent_run_is_refused(wiki_db):
    ex = SqliteExecutor()
    repo = DatasetRepository(ex)
    repo.ensure_schema()
    from tibia_pipeline.extract import extract
    repo.begin_staging(1, extract(wiki_db), NOW, lock_hours=3)
    with pytest.raises(ConcurrentRunError):
        make(wiki_db, ex)[0].run()


def test_dry_run_writes_nothing(wiki_db):
    p, ex = make(wiki_db)
    assert p.run(dry_run=True).status == "dry-run"
    assert ex.requests == 0


def test_generator_includes_every_category_without_images(tmp_path):
    from tibiawikisql.generation import CATEGORIES
    from tibia_pipeline.generate import KEEP_CATEGORIES
    cmd = build_command(tmp_path / "x.db")
    assert "--skip-category" not in cmd
    assert set(KEEP_CATEGORIES) == set(CATEGORIES)
    assert "--skip-images" in cmd and "--skip-deprecated" in cmd


def test_all_categories_are_published_with_urls(wiki_db):
    p, ex = make(wiki_db)
    report = p.run()
    assert q(ex, "SELECT name, hitpoints, image_url, wiki_url FROM creature") == [
        ("Vampire", 475, "https://static.wikia.nocookie.net/Vampire.gif", "https://tibia.fandom.com/wiki/Vampire")]
    # Donde cae un item: loot con probabilidad
    assert q(ex, """SELECT c.name, d.chance FROM creature_drop d
                    JOIN creature c ON c.dataset_id = d.dataset_id AND c.id = d.creature_id
                    WHERE d.item_id = 3""") == [("Vampire", 7.5)]
    assert q(ex, "SELECT name, x, y, z FROM house") == [("Ab'Dendriel Clanhall", 32666, 31651, 7)]
    assert q(ex, "SELECT COUNT(*) FROM item")[0][0] == 5
    assert report.counts["creature_drop"] == 2
    counts = dict(q(ex, "SELECT table_name, rows FROM dataset_table_count WHERE dataset_id = ?", report.dataset_id))
    assert counts["item"] == 5 and counts["world"] == 0


def test_existing_v1_database_is_migrated_without_losing_data(wiki_db):
    """Simula una base creada por la version anterior con un dataset ya activo."""
    from tibia_pipeline.repository import SCHEMA
    ex = SqliteExecutor()
    for sql in SCHEMA:
        ex.conn.execute(sql)
    ex.conn.execute("INSERT INTO dataset VALUES (1, 'active', 'tibiawiki-sql 9.0.0', 'x', 'x', 'x', 3, 1)")
    ex.conn.execute("INSERT INTO active_dataset VALUES (1, 1)")
    ex.conn.execute("INSERT INTO item (dataset_id, id, title, name, image_url, wiki_url) VALUES (1, 2, 'Rope', 'rope', NULL, 'w')")

    report = make(wiki_db, ex)[0].run()

    assert q(ex, "SELECT version FROM schema_migration ORDER BY version") == [(1,), (2,)]
    assert q(ex, "SELECT dataset_id FROM active_dataset") == [(report.dataset_id,)]
    # El dataset viejo se conserva como 'retired' (KEEP_DATASETS=2) y su item sigue ahi, con columnas nuevas en NULL
    assert q(ex, "SELECT id, status FROM dataset ORDER BY id") == [(1, "retired"), (report.dataset_id, "active")]
    assert q(ex, "SELECT title, weight FROM item WHERE dataset_id = 1") == [("Rope", None)]
    # Volver a correr no repite migraciones
    p, _ = make(wiki_db, ex)
    p.clock = lambda: NOW.replace(minute=30)
    p.run()
    assert q(ex, "SELECT COUNT(*) FROM schema_migration")[0][0] == 2
