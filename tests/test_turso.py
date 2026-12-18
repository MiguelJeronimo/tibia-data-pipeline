import pytest

from tibia_pipeline.config import ConfigError, normalize_turso_url
from tibia_pipeline.turso import Statement, TursoClient, TursoError, decode, encode


def test_encode_decode_roundtrip():
    for v in (None, 7, 1.5, "hola", b"\x00\x01"):
        assert decode(encode(v)) == v
    assert encode(True) == {"type": "integer", "value": "1"}
    assert encode(7) == {"type": "integer", "value": "7"}  # Hrana manda enteros como texto


def test_url_normalization():
    assert normalize_turso_url("libsql://db-org.turso.io/") == "https://db-org.turso.io"
    with pytest.raises(ConfigError):
        normalize_turso_url("ftp://x")


class Resp:
    def __init__(self, status, payload=None, text=""):
        self.status_code, self._p, self.text = status, payload, text

    def json(self):
        return self._p


class Session:
    def __init__(self, responses):
        self.responses, self.bodies, self.headers = list(responses), [], {}

    def post(self, url, json, timeout):
        self.url = url
        self.bodies.append(json)
        return self.responses.pop(0)


OK = {"results": [
    {"type": "ok", "response": {"type": "execute", "result": {
        "cols": [{"name": "id"}, {"name": "name"}],
        "rows": [[{"type": "integer", "value": "1"}, {"type": "text", "value": "Rashid"}]],
        "affected_row_count": 0}}},
    {"type": "ok", "response": {"type": "close"}},
]}


def test_execute_many_builds_pipeline_body_and_parses_rows():
    s = Session([Resp(200, OK)])
    rs = TursoClient("https://db.turso.io", "tok", s).execute_many([Statement("SELECT ?", (1,))])
    assert s.url == "https://db.turso.io/v2/pipeline"
    assert s.headers["Authorization"] == "Bearer tok"
    assert s.bodies[0]["requests"][-1] == {"type": "close"}
    assert rs[0].dicts() == [{"id": 1, "name": "Rashid"}]


def test_statement_error_raises_with_sql():
    err = {"results": [{"type": "error", "error": {"message": "no such table: npc"}}, {"type": "ok", "response": {"type": "close"}}]}
    with pytest.raises(TursoError, match="no such table"):
        TursoClient("https://db", "t", Session([Resp(200, err)])).execute_many([Statement("SELECT * FROM npc")])


def test_retries_on_5xx_but_not_on_auth_errors():
    sleeps = []
    s = Session([Resp(502), Resp(200, OK)])
    TursoClient("https://db", "t", s, sleep=sleeps.append).execute_many([Statement("SELECT 1")])
    assert sleeps == [2.0]
    with pytest.raises(TursoError, match="token"):
        TursoClient("https://db", "t", Session([Resp(401)])).execute_many([Statement("SELECT 1")])
