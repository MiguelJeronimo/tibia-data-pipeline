"""Resuelve la URL real de cada sprite (gif/png) en TibiaWiki. No se descarga ningun binario."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

import requests

from .domain import CachedImage

log = logging.getLogger(__name__)

API_URL = "https://tibia.fandom.com/api.php"
BATCH_SIZE = 50  # maximo de titulos por consulta para clientes sin permisos de bot
RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class ImageInfoClient(Protocol):
    def fetch_urls(self, file_names: Sequence[str]) -> dict[str, str | None]:
        """Devuelve file_name -> URL, o None si el archivo no existe en la wiki."""


class MediaWikiImageClient:
    def __init__(
        self,
        session: requests.Session | None = None,
        *,
        api_url: str = API_URL,
        user_agent: str = "tibia-data-pipeline/0.1 (+https://github.com)",
        max_retries: int = 4,
        pause_seconds: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._session = session or requests.Session()
        self._session.headers.setdefault("User-Agent", user_agent)
        self._api_url = api_url
        self._max_retries = max_retries
        self._pause = pause_seconds
        self._sleep = sleep

    def fetch_urls(self, file_names: Sequence[str]) -> dict[str, str | None]:
        result: dict[str, str | None] = {}
        for start in range(0, len(file_names), BATCH_SIZE):
            batch = file_names[start:start + BATCH_SIZE]
            result.update(self._fetch_batch(batch))
            if start + BATCH_SIZE < len(file_names):
                self._sleep(self._pause)
        return result

    def _fetch_batch(self, batch: Sequence[str]) -> dict[str, str | None]:
        params = {
            "action": "query",
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json",
            "formatversion": "2",
            "titles": "|".join(f"File:{n}" for n in batch),
        }
        data = self._get_json(params)
        query = data.get("query", {})
        # MediaWiki normaliza titulos (p. ej. '_' -> ' ', primera letra en mayuscula); hay que volver al pedido.
        renamed = {n["to"]: n["from"] for n in query.get("normalized", [])}
        out: dict[str, str | None] = dict.fromkeys(batch)
        for page in query.get("pages", []):
            asked = renamed.get(page["title"], page["title"]).removeprefix("File:")
            info = page.get("imageinfo") or []
            if asked in out:
                out[asked] = None if page.get("missing") or not info else info[0].get("url")
        return out

    def _get_json(self, params: Mapping[str, str]) -> dict:
        delay = 2.0
        for attempt in range(1, self._max_retries + 1):
            try:
                r = self._session.get(self._api_url, params=params, timeout=30)
                if r.status_code not in RETRYABLE_STATUS:
                    r.raise_for_status()
                    return r.json()
                reason = f"HTTP {r.status_code}"
            except requests.ConnectionError as e:
                reason = str(e)
            except requests.Timeout as e:
                reason = str(e)
            if attempt == self._max_retries:
                raise RuntimeError(f"TibiaWiki no respondio tras {attempt} intentos: {reason}")
            log.warning("TibiaWiki: %s, reintento %d en %.0fs", reason, attempt, delay)
            self._sleep(delay)
            delay *= 2
        raise AssertionError("unreachable")


@dataclass(frozen=True, slots=True)
class ImageRequest:
    file_name: str
    article_edited_at: str  # timestamp de la ultima edicion del articulo, viene de tibiawiki-sql


def plan_refresh(
    wanted: Iterable[ImageRequest],
    cache: Mapping[str, CachedImage],
    now: datetime,
    full_refresh_days: int,
) -> list[str]:
    """Archivos cuya URL hay que volver a pedir.

    Se piden los nuevos, los de articulos editados desde la ultima vez y los que llevan mas de
    `full_refresh_days` sin comprobarse (cubre una resubida del archivo sin editar el articulo).
    """
    stale_before = (now - timedelta(days=full_refresh_days)).isoformat()
    out = []
    for req in wanted:
        cached = cache.get(req.file_name)
        if (
            cached is None
            or req.article_edited_at > cached.article_edited_at
            or cached.resolved_at < stale_before
        ):
            out.append(req.file_name)
    return out


def resolve_images(
    wanted: Sequence[ImageRequest],
    cache: Mapping[str, CachedImage],
    client: ImageInfoClient,
    now: datetime,
    full_refresh_days: int,
) -> tuple[dict[str, str | None], list[CachedImage], int]:
    """Devuelve (file_name -> url, entradas de cache a guardar, cuantas se reutilizaron)."""
    unique = {w.file_name: w for w in wanted}
    to_fetch = plan_refresh(unique.values(), cache, now, full_refresh_days)
    fetched = client.fetch_urls(to_fetch) if to_fetch else {}
    stamp = now.isoformat()
    urls: dict[str, str | None] = {}
    updates: list[CachedImage] = []
    for name, req in unique.items():
        if name in fetched:
            urls[name] = fetched[name]
            updates.append(CachedImage(name, fetched[name], req.article_edited_at, stamp))
        else:
            urls[name] = cache[name].url
    return urls, updates, len(unique) - len(to_fetch)
