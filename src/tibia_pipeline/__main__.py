"""Punto de entrada: python -m tibia_pipeline {run,idle}."""
from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import time
from dataclasses import asdict
from pathlib import Path

from . import __version__
from .config import ConfigError, Settings
from .extract import SchemaMismatch
from .generate import ExistingDatabase, TibiaWikiSqlGenerator
from .images import MediaWikiImageClient
from .pipeline import Pipeline, ValidationFailed
from .repository import ConcurrentRunError, DatasetRepository
from .turso import TursoClient

EXIT_OK, EXIT_FAILED, EXIT_INVALID, EXIT_CONFIG = 0, 1, 2, 3

log = logging.getLogger("tibia_pipeline")


def _run(args: argparse.Namespace) -> int:
    try:
        settings = Settings.from_env(require_turso=not args.dry_run)
    except ConfigError as e:
        log.error("Configuracion invalida: %s", e)
        return EXIT_CONFIG

    source = ExistingDatabase(Path(args.db)) if args.db else TibiaWikiSqlGenerator(settings.generate_timeout_minutes)
    db = TursoClient(settings.turso_url, settings.turso_token) if settings.turso_url else _NoDatabase()
    pipeline = Pipeline(
        source=source,
        repository=DatasetRepository(db),
        images=MediaWikiImageClient(user_agent=f"tibia-data-pipeline/{__version__}"),
        settings=settings,
    )
    started = time.monotonic()
    try:
        report = pipeline.run(dry_run=args.dry_run)
    except ValidationFailed as e:
        log.error("Validacion fallida, no se publica nada: %s", e)
        return EXIT_INVALID
    except (SchemaMismatch, ConcurrentRunError) as e:
        log.error("%s", e)
        return EXIT_FAILED
    except Exception:
        log.exception("El job fallo")
        return EXIT_FAILED
    summary = asdict(report) | {"duration_seconds": round(time.monotonic() - started, 1)}
    log.info("Resumen: %s", json.dumps(summary, ensure_ascii=False))
    return EXIT_OK


class _NoDatabase:
    def execute_many(self, statements):  # pragma: no cover - solo se usa en --dry-run
        raise RuntimeError("--dry-run no deberia tocar la base de datos")


def _er(args: argparse.Namespace) -> int:
    from .er import mermaid

    sys.stdout.write(mermaid(keys_only=args.keys_only))
    return EXIT_OK


def _idle(_: argparse.Namespace) -> int:
    """Mantiene vivo el contenedor para que Dokploy ejecute `run` con su Schedule (docker exec)."""
    stop = False

    def _handle(*_: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)
    log.info("En espera. El job se lanza con: python -m tibia_pipeline run")
    while not stop:
        time.sleep(1)
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stdout)
    parser = argparse.ArgumentParser(prog="tibia_pipeline")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="genera, valida y publica un dataset nuevo")
    run.add_argument("--db", help="usar un SQLite de tibiawiki-sql ya generado en lugar de generarlo")
    run.add_argument("--dry-run", action="store_true", help="genera y valida sin escribir en Turso")
    run.set_defaults(func=_run)
    er = sub.add_parser("er", help="imprime el diagrama entidad-relacion (Mermaid) del esquema")
    er.add_argument("--keys-only", action="store_true", help="solo columnas PK/FK")
    er.set_defaults(func=_er)
    idle = sub.add_parser("idle", help="no hace nada; mantiene el contenedor vivo para Dokploy")
    idle.set_defaults(func=_idle)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
