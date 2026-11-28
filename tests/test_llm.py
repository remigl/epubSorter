"""LLM layer: JSON repair, schema, privacy guard and real HTTP providers against fake local servers."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.config.settings import LLMSettings
from epub_librarian.core.errors import LLMResponseError, LLMUnavailableError, PrivacyError
from epub_librarian.llm.base import LLMOptions
from epub_librarian.llm.factory import create_provider, privacy_status
from epub_librarian.llm.guard import classify_host, ensure_local_url
from epub_librarian.llm.json_repair import parse_llm_json
from epub_librarian.llm.ollama import OllamaProvider
from epub_librarian.llm.openai_compat import LlamaCppProvider, LMStudioProvider
from epub_librarian.llm.schema import build_schema, coerce, validate

TAX = Taxonomy()
SCHEMA = build_schema(TAX)


# ---------------------------------------------------------------- JSON repair
@pytest.mark.parametrize(
    "raw",
    [
        '{"title": "Dune"}',
        '```json\n{"title": "Dune"}\n```',
        'Voici la réponse : {"title": "Dune",} merci',
        "{'title': 'Dune', 'series': None}",
        '{"title": "Dune", "ok": True}',
        '{"title": "Dune", "authors": ["Frank Herbert"]',  # truncated
        "“title”: x" and "{“title”: “Dune”}",
    ],
)
def test_parse_llm_json_repairs(raw):
    assert parse_llm_json(raw)["title"] == "Dune"


@pytest.mark.parametrize("raw", ["", "pas de json ici", "[1, 2, 3]", "{{{{"])
def test_parse_llm_json_invalid(raw):
    with pytest.raises(LLMResponseError):
        parse_llm_json(raw)


# ---------------------------------------------------------------- schema / coercion
def test_coerce_small_model_deviations():
    data = coerce(
        {
            "title": "Dune", "author": "Frank Herbert", "type": "Fiction", "genre": "Space Opera",
            "series": "Dune", "series_number": "Tome 1", "confidence": "96%", "language": "English",
            "field_confidence": {"title": 99}, "extra": "ignored",
        },
        TAX,
    )  # fmt: skip
    assert data["authors"] == ["Frank Herbert"]
    assert data["type"] == "fiction" and data["genre"] == "scifi"
    assert "Space Opera" in data["subgenres"]
    assert data["series_number"] == 1.0
    assert data["confidence"] == 0.96 and data["field_confidence"]["title"] == 0.99
    assert data["field_confidence"]["genre"] == 0.96
    assert data["language"] == "en"
    assert "extra" not in data
    assert validate(data, SCHEMA) == []


def test_coerce_genre_as_type_and_unknowns():
    data = coerce({"type": "Science-Fiction", "confidence": 0.8}, TAX)
    assert data["type"] == "fiction" and data["genre"] == "scifi"
    data = coerce({"type": "n/a", "genre": "zzz"}, TAX)
    assert data["type"] == "unknown" and data["genre"] is None
    assert validate(data, SCHEMA) == []


def test_schema_rejects_out_of_taxonomy_genre():
    data = coerce({"type": "fiction", "genre": "fantasy", "confidence": 0.9}, TAX)
    data["genre"] = "made-up"
    assert validate(data, SCHEMA)


# ---------------------------------------------------------------- privacy guard
@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:11434", "http://localhost:8080", "http://[::1]:1234", "http://127.1.2.3"]
)
def test_loopback_allowed(url):
    ensure_local_url(url)
    assert classify_host(url) == "loopback"


@pytest.mark.parametrize(
    "url", ["https://api.openai.com", "http://example.com", "http://8.8.8.8", "ftp://127.0.0.1"]
)
def test_remote_refused(url):
    with pytest.raises(PrivacyError):
        ensure_local_url(url, allow_lan=True)


def test_lan_needs_opt_in():
    with pytest.raises(PrivacyError):
        ensure_local_url("http://192.168.1.20:11434")
    ensure_local_url("http://192.168.1.20:11434", allow_lan=True)


def test_provider_refuses_remote_url():
    p = OllamaProvider(base_url="https://ollama.example.com")
    with pytest.raises(PrivacyError):
        p.analyze("x")


def test_factory():
    assert create_provider(LLMSettings(provider="none")) is None
    p = create_provider(LLMSettings(provider="lmstudio"))
    assert isinstance(p, LMStudioProvider) and p.endpoint() == "http://127.0.0.1:1234"
    assert privacy_status(p) == "local" and privacy_status(None) == "local"
    with pytest.raises(ValueError):
        create_provider(LLMSettings(provider="cloud-gpt"))


# ---------------------------------------------------------------- fake local servers
class _Handler(BaseHTTPRequestHandler):
    routes: dict = {}
    requests: list = []

    def log_message(self, *a):  # silence
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        fn = self.routes.get(("GET", self.path))
        self._send(*(fn(None) if fn else (404, {"error": "nope"})))

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        type(self).requests.append((self.path, payload))
        fn = self.routes.get(("POST", self.path))
        self._send(*(fn(payload) if fn else (404, {"error": "nope"})))


@pytest.fixture
def server():
    handler = type("H", (_Handler,), {"routes": {}, "requests": []})
    httpd = HTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield handler, f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def test_ollama_provider(server):
    handler, url = server
    handler.routes[("GET", "/api/tags")] = lambda _: (
        200,
        {"models": [{"name": "qwen2.5:7b"}, {"name": "llama3.1:8b"}]},
    )
    handler.routes[("POST", "/api/chat")] = lambda p: (200, {"message": {"content": '{"title": "Dune"}'}})
    p = OllamaProvider(base_url=url, options=LLMOptions(temperature=0.1))
    assert p.list_models() == ["llama3.1:8b", "qwen2.5:7b"]
    out = p.analyze("hello", system="sys", schema={"type": "object"})
    assert json.loads(out)["title"] == "Dune"
    path, payload = handler.requests[-1]
    assert payload["model"] == "llama3.1:8b"  # auto-selected first model
    assert payload["format"] == {"type": "object"}
    assert payload["options"]["temperature"] == 0.1 and payload["options"]["num_ctx"] >= 2048
    assert payload["messages"][0] == {"role": "system", "content": "sys"}


def test_ollama_falls_back_to_json_format(server):
    handler, url = server

    def chat(p):
        if isinstance(p.get("format"), dict):
            return 400, {"error": "invalid format"}
        return 200, {"message": {"content": "{}"}}

    handler.routes[("POST", "/api/chat")] = chat
    p = OllamaProvider(model="m", base_url=url)
    assert p.analyze("x", schema={"type": "object"}) == "{}"
    assert handler.requests[-1][1]["format"] == "json"


@pytest.mark.parametrize("cls", [LlamaCppProvider, LMStudioProvider])
def test_openai_compatible_provider(server, cls):
    handler, url = server
    calls = []

    def chat(p):
        calls.append(p.get("response_format", {}).get("type"))
        if p.get("response_format", {}).get("type") == "json_schema":
            return 400, {"error": "unsupported"}
        return 200, {"choices": [{"message": {"content": '{"title": "Dune"}'}}]}

    handler.routes[("POST", "/v1/chat/completions")] = chat
    handler.routes[("GET", "/v1/models")] = lambda _: (200, {"data": [{"id": "local.gguf"}]})
    p = cls(base_url=url + "/v1")
    assert p.list_models() == ["local.gguf"]
    assert json.loads(p.analyze("x", schema={"type": "object"}))["title"] == "Dune"
    assert calls == ["json_schema", "json_object"]


def test_unreachable_server_raises_unavailable():
    p = OllamaProvider(model="m", base_url="http://127.0.0.1:9", options=LLMOptions(timeout=2))
    with pytest.raises(LLMUnavailableError):
        p.analyze("x")
    assert not p.is_available()


def test_bad_payload_raises(server):
    handler, url = server
    handler.routes[("POST", "/api/chat")] = lambda p: (200, {"unexpected": True})
    with pytest.raises(LLMResponseError):
        OllamaProvider(model="m", base_url=url).analyze("x")
