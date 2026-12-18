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
    assert first.images_resolved == 8  # 3 NPC + 4 items + 1 imbuement
    assert second.images_resolved == 0 and second.images_reused == 8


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


def test_generator_keeps_only_needed_categories(tmp_path):
    cmd = build_command(tmp_path / "x.db")
    skipped = {cmd[i + 1] for i, a in enumerate(cmd) if a == "--skip-category"}
    assert {"npcs", "items", "imbuements"}.isdisjoint(skipped)
    assert {"creatures", "spells", "achievements"} <= skipped
    assert "--skip-images" in cmd and "--skip-deprecated" in cmd
