"""Orquestacion del job semanal. Cada dependencia se inyecta para poder probarla con fakes."""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from .catalog import MIRRORS
from .config import Settings
from .domain import Report, WikiSnapshot
from .extract import extract
from .generate import SnapshotSource
from .images import ImageInfoClient, ImageRequest, resolve_images
from .repository import DATA_TABLES, DatasetRepository
from .validate import validate

log = logging.getLogger(__name__)


class ValidationFailed(RuntimeError):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


class LoadMismatch(RuntimeError):
    pass


def dataset_id_for(now: datetime) -> int:
    """Id legible y creciente: AAAAMMDDhhmmss en UTC."""
    return int(now.astimezone(UTC).strftime("%Y%m%d%H%M%S"))


def image_requests(s: WikiSnapshot) -> list[ImageRequest]:
    return (
        [ImageRequest(n.image_file, n.wiki_edited_at) for n in s.npcs]
        + [ImageRequest(i.image_file, i.wiki_edited_at) for i in s.imbuements]
        + [
            ImageRequest(f"{r['title']}{m.image_ext}", r["wiki_edited_at"])
            for m in MIRRORS if m.is_article and m.image_ext
            for r in s.mirrors.get(m.name, ())
        ]
    )


def expected_counts(s: WikiSnapshot) -> dict[str, int]:
    counts = {
        "npc": len(s.npcs),
        "npc_offer": len(s.offers),
        "npc_destination": len(s.destinations),
        "rashid_position": len(s.rashid),
        "imbuement": len(s.imbuements),
        "imbuement_material": len(s.materials),
    } | {m.name: len(s.mirrors.get(m.name, ())) for m in MIRRORS}
    assert set(counts) == set(DATA_TABLES)
    return counts


@dataclass
class Pipeline:
    source: SnapshotSource
    repository: DatasetRepository
    images: ImageInfoClient
    settings: Settings
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    def run(self, *, dry_run: bool = False) -> Report:
        report = Report()
        repo = self.repository

        if not dry_run:
            if applied := repo.ensure_schema(self.clock()):
                log.info("Migraciones del esquema aplicadas: %s", applied)
        previous = None if dry_run else repo.active_stats()
        log.info("Dataset activo: %s", previous)

        # 1-2. Generar y transformar
        snapshot = extract(self.source.generate(self.settings.work_dir))
        log.info("Extraido de %s: %d NPC, %d imbuements", snapshot.source, len(snapshot.npcs), len(snapshot.imbuements))

        # 3. Validar antes de tocar Turso
        result = validate(snapshot, previous, self.settings)
        report.warnings.extend(result.warnings)
        for w in result.warnings:
            log.warning(w)
        if not result.ok:
            report.status = "invalid"
            raise ValidationFailed(result.errors)
        snapshot = result.snapshot
        report.counts = expected_counts(snapshot)

        if dry_run:
            report.status = "dry-run"
            return report

        # 4. URLs de imagenes (red lenta: antes de reservar el dataset)
        now = self.clock()
        urls, cache_updates, reused = resolve_images(
            image_requests(snapshot), repo.load_image_cache(), self.images, now, self.settings.image_full_refresh_days
        )
        report.images_resolved, report.images_reused = len(cache_updates), reused
        if missing := sum(1 for u in urls.values() if u is None):
            report.warnings.append(f"{missing} de {len(urls)} imagenes no existen en la wiki")

        # 5. Cargar en staging, verificar en Turso y activar
        dataset_id = dataset_id_for(now)
        report.dataset_id = dataset_id
        abandoned = repo.begin_staging(dataset_id, snapshot, now, self.settings.staging_lock_hours)
        if abandoned:
            log.warning("Se borraron cargas abandonadas: %s", abandoned)
        try:
            repo.insert_snapshot(dataset_id, snapshot, urls)
            loaded = repo.count_rows(dataset_id)
            if loaded != report.counts:
                raise LoadMismatch(f"filas en Turso {loaded} != esperadas {report.counts}")
            repo.save_counts(dataset_id, loaded)
            repo.activate(dataset_id, now)
        except BaseException:
            log.exception("Fallo la carga del dataset %s; se descarta y sigue activo el anterior", dataset_id)
            report.status = "failed"
            repo.discard(dataset_id)
            raise
        report.status = "active"
        log.info("Dataset %s activo", dataset_id)

        # 6. Mantenimiento (si falla, el dataset nuevo ya esta activo: solo se avisa)
        try:
            repo.save_image_cache(cache_updates)
            report.pruned_datasets = repo.prune(self.settings.keep_datasets)
        except Exception as e:  # noqa: BLE001
            report.warnings.append(f"mantenimiento incompleto: {e}")
            log.warning("Mantenimiento incompleto: %s", e)
        return report
