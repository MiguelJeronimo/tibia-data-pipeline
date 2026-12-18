"""Genera el SQLite de TibiaWiki con tibiawiki-sql, solo con las categorias que publicamos."""
from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)

# Todas las categorias de tibiawiki-sql 9.0.0 (sin imagenes: solo guardamos URLs).
# items es obligatoria: ofertas, materiales, loot y recompensas se enlazan contra ella.
KEEP_CATEGORIES = (
    "achievements", "spells", "items", "creatures", "books", "keys", "npcs", "imbuements", "quests",
    "houses", "charms", "outfits", "worlds", "mounts", "updates",
)


class SnapshotSource(Protocol):
    def generate(self, work_dir: Path) -> Path:
        """Devuelve la ruta a un SQLite con el esquema de tibiawiki-sql."""


def skipped_categories() -> list[str]:
    from tibiawikisql.generation import CATEGORIES  # importado tarde: solo hace falta al generar

    unknown = set(KEEP_CATEGORIES) - set(CATEGORIES)
    if unknown:
        raise RuntimeError(f"tibiawiki-sql ya no tiene las categorias {sorted(unknown)}")
    return [c for c in CATEGORIES if c not in KEEP_CATEGORIES]


def build_command(db_path: Path) -> list[str]:
    cmd = [sys.executable, "-m", "tibiawikisql", "generate", "--skip-images", "--skip-deprecated", "--db-name", str(db_path)]
    for category in skipped_categories():
        cmd += ["--skip-category", category]
    return cmd


class TibiaWikiSqlGenerator:
    def __init__(self, timeout_minutes: int) -> None:
        self._timeout = timeout_minutes * 60

    def generate(self, work_dir: Path) -> Path:
        work_dir.mkdir(parents=True, exist_ok=True)
        db_path = work_dir / "tibiawiki.db"
        db_path.unlink(missing_ok=True)
        cmd = build_command(db_path)
        log.info("Generando con tibiawiki-sql: %s", " ".join(cmd[1:]))
        # cwd=work_dir: tibiawiki-sql escribe archivos auxiliares en el directorio actual.
        subprocess.run(cmd, cwd=work_dir, check=True, timeout=self._timeout)
        if not db_path.exists():
            raise RuntimeError("tibiawiki-sql termino sin generar la base de datos")
        return db_path


class ExistingDatabase:
    """Usa un SQLite ya generado (--db). Util para probar sin volver a leer toda la wiki."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def generate(self, work_dir: Path) -> Path:
        if not self._path.exists():
            raise FileNotFoundError(self._path)
        return self._path
