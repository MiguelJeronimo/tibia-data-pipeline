from datetime import timedelta

from tibia_pipeline.domain import CachedImage
from tibia_pipeline.images import ImageRequest, MediaWikiImageClient, plan_refresh, resolve_images
from conftest import NOW

OLD = "2026-12-01T10:00:00+00:00"


def test_plan_refresh_only_new_edited_or_stale():
    cache = {
        "Same.gif": CachedImage("Same.gif", "u", OLD, NOW.isoformat()),
        "Edited.gif": CachedImage("Edited.gif", "u", OLD, NOW.isoformat()),
        "Stale.gif": CachedImage("Stale.gif", "u", OLD, (NOW - timedelta(days=40)).isoformat()),
    }
    wanted = [
        ImageRequest("Same.gif", OLD),
        ImageRequest("Edited.gif", "2026-12-15T00:00:00+00:00"),
        ImageRequest("Stale.gif", OLD),
        ImageRequest("New.gif", OLD),
    ]
    assert plan_refresh(wanted, cache, NOW, 30) == ["Edited.gif", "Stale.gif", "New.gif"]


class FakeClient:
    def __init__(self, urls):
        self.urls, self.asked = urls, []

    def fetch_urls(self, names):
        self.asked.append(list(names))
        return {n: self.urls.get(n) for n in names}


def test_resolve_reuses_cache_and_records_updates():
    cache = {"A.gif": CachedImage("A.gif", "https://cdn/a", OLD, NOW.isoformat())}
    client = FakeClient({"B.gif": "https://cdn/b"})
    urls, updates, reused = resolve_images(
        [ImageRequest("A.gif", OLD), ImageRequest("B.gif", OLD), ImageRequest("C.gif", OLD)], cache, client, NOW, 30
    )
    assert urls == {"A.gif": "https://cdn/a", "B.gif": "https://cdn/b", "C.gif": None}
    assert client.asked == [["B.gif", "C.gif"]]
    assert {u.file_name for u in updates} == {"B.gif", "C.gif"} and reused == 1


class FakeResponse:
    def __init__(self, status, payload):
        self.status_code, self._payload = status, payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeSession:
    def __init__(self, responses):
        self.responses, self.calls, self.headers = list(responses), [], {}

    def get(self, url, params, timeout):
        self.calls.append(params)
        return self.responses.pop(0)


def test_mediawiki_client_maps_normalized_titles_missing_and_retries():
    ok = FakeResponse(200, {"query": {
        "normalized": [{"from": "File:Sword_Of_Fury.gif", "to": "File:Sword Of Fury.gif"}],
        "pages": [
            {"title": "File:Sword Of Fury.gif", "imageinfo": [{"url": "https://static.wikia.nocookie.net/s.gif"}]},
            {"title": "File:Nope.gif", "missing": True},
        ],
    }})
    session = FakeSession([FakeResponse(503, {}), ok])
    sleeps = []
    client = MediaWikiImageClient(session, sleep=sleeps.append)
    urls = client.fetch_urls(["Sword_Of_Fury.gif", "Nope.gif"])
    assert urls == {"Sword_Of_Fury.gif": "https://static.wikia.nocookie.net/s.gif", "Nope.gif": None}
    assert len(session.calls) == 2 and sleeps == [2.0]
    assert session.calls[0]["titles"] == "File:Sword_Of_Fury.gif|File:Nope.gif"


def test_mediawiki_client_batches_by_50():
    session = FakeSession([FakeResponse(200, {"query": {"pages": []}})] * 3)
    MediaWikiImageClient(session, sleep=lambda _: None).fetch_urls([f"{i}.gif" for i in range(120)])
    assert [len(c["titles"].split("|")) for c in session.calls] == [50, 50, 20]
