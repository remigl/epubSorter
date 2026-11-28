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


# ---------------------------------------------------------------- runner crashes / diagnosis
CRASH = "an error was encountered while running the model: read tcp 127.0.0.1:57892->127.0.0.1:57850: wsarecv: An existing connection was forcibly closed by the remote host."
GOOD_ANSWER = {
    "title": "Dune", "subtitle": None, "original_title": None, "authors": ["Frank Herbert"], "language": "fr",
    "type": "fiction", "genre": "scifi", "subgenres": ["Space Opera"], "topics": [], "series": "Dune",
    "series_number": 1, "suggested_folder": [], "suggested_filename": None,
    "field_confidence": {k: 0.95 for k in ["title", "authors", "type", "genre", "series", "series_number"]},
    "confidence": 0.95, "reason": "ok",
}  # fmt: skip


def _ollama_routes(handler, chat):
    handler.routes[("GET", "/api/tags")] = lambda _: (200, {"models": [{"name": "qwen2.5:7b"}]})
    handler.routes[("GET", "/api/version")] = lambda _: (200, {"version": "0.40.19"})
    handler.routes[("POST", "/api/chat")] = chat


def test_runner_crash_is_retried(server):
    handler, url = server
    state = {"n": 0}

    def chat(p):
        state["n"] += 1
        return (500, {"error": CRASH}) if state["n"] <= 2 else (200, {"message": {"content": "{}"}})

    _ollama_routes(handler, chat)
    p = OllamaProvider(model="qwen2.5:7b", base_url=url)
    p.retry_delays = (0.0, 0.0)
    assert p.analyze("x", schema={"type": "object"}) == "{}"
    assert state["n"] == 3 and p.structured == "schema"  # a crash does NOT disable the schema


def test_runner_crash_gives_up_after_retries(server):
    handler, url = server
    _ollama_routes(handler, lambda p: (500, {"error": CRASH}))
    p = OllamaProvider(model="qwen2.5:7b", base_url=url)
    p.retry_delays = (0.0, 0.0)
    with pytest.raises(LLMUnavailableError):
        p.analyze("x")


def test_grammar_error_downgrades_to_json(server):
    handler, url = server

    def chat(p):
        if isinstance(p.get("format"), dict):
            return 500, {"error": "failed to load grammar from schema"}
        return 200, {"message": {"content": "{}"}}

    _ollama_routes(handler, chat)
    p = OllamaProvider(model="qwen2.5:7b", base_url=url)
    assert p.analyze("x", schema={"type": "object"}) == "{}" and p.structured == "json"


def test_structured_off_sends_no_format(server):
    handler, url = server
    _ollama_routes(handler, lambda p: (200, {"message": {"content": "{}"}}))
    OllamaProvider(model="m", base_url=url, structured="off").analyze("x", schema={"type": "object"})
    assert "format" not in handler.requests[-1][1]


def _settings(url):
    return LLMSettings(provider="ollama", base_url=url, model="qwen2.5:7b")


def test_diagnose_all_good(server):
    from epub_librarian.llm.diagnose import diagnose

    handler, url = server

    def chat(p):
        content = json.dumps(GOOD_ANSWER) if p.get("format") else "bonjour"
        return 200, {"message": {"content": content}}

    _ollama_routes(handler, chat)
    report = diagnose(_settings(url))
    assert [c.ok for c in report.checks] == [True] * 6
    assert report.recommended_structured == "schema" and report.ok
    assert "0.40.19" in report.checks[0].detail


def test_diagnose_gpu_crash(server):
    from epub_librarian.llm.diagnose import diagnose

    handler, url = server
    _ollama_routes(handler, lambda p: (500, {"error": CRASH}))
    report = diagnose(_settings(url))
    assert not report.ok and report.checks[2].ok is False and len(report.checks) == 3
    assert any("GPU" in a for a in report.advice)
    assert "forcibly closed" in report.to_text()


def test_diagnose_schema_only_problem(server):
    from epub_librarian.llm.diagnose import diagnose

    handler, url = server

    def chat(p):
        if isinstance(p.get("format"), dict) and p["format"].get("required"):
            return 500, {"error": CRASH}  # the big schema crashes the runner
        return 200, {"message": {"content": json.dumps(GOOD_ANSWER) if p.get("format") else "bonjour"}}

    _ollama_routes(handler, chat)
    report = diagnose(_settings(url))
    assert report.recommended_structured == "json"
    assert any("JSON simple" in a for a in report.advice)


def test_diagnose_server_down():
    from epub_librarian.llm.diagnose import diagnose

    report = diagnose(LLMSettings(provider="ollama", base_url="http://127.0.0.1:9", model="m", timeout=2))
    assert not report.ok and len(report.checks) == 1


def test_log_excerpt(tmp_path):
    from epub_librarian.llm.diagnose import read_log_excerpt

    log = tmp_path / "server.log"
    log.write_text("time=1 level=INFO msg=hello\ntime=2 level=INFO msg=\"inference compute\" library=rocm name=gfx1032\n"
                   "time=3 level=ERROR msg=\"llama runner terminated\" error=\"exit status 0xc0000005\"\n")  # fmt: skip
    lines = read_log_excerpt(log)
    assert len(lines) == 2 and "exit status" in lines[1]


def test_context_is_constant_to_avoid_model_reloads(server):
    """Changing num_ctx between requests makes Ollama reload the model (Vulkan out-of-memory)."""
    handler, url = server
    _ollama_routes(handler, lambda p: (200, {"message": {"content": "{}"}}))
    p = OllamaProvider(model="qwen2.5:7b", base_url=url)
    p.analyze("court", schema={"type": "object"})
    p.analyze("long " * 3000, system="s" * 4000, schema={"type": "object"})
    ctxs = {payload["options"]["num_ctx"] for _, payload in handler.requests}
    assert ctxs == {4096}
    assert all(payload["keep_alive"] for _, payload in handler.requests)


def test_prompts_fit_in_context(epub_factory):
    from epub_librarian.classifier.engine import ClassificationEngine
    from epub_librarian.config.settings import AppConfig
    from epub_librarian.core.models import BookFile
    from epub_librarian.epub.reader import read_epub_metadata
    from epub_librarian.llm.mock import MockProvider
    from epub_librarian.llm.prompts import system_prompt

    seen = []
    prov = MockProvider(lambda pr: seen.append(pr) or {"type": "unknown", "confidence": 0.1})
    path = epub_factory("IMG_1.epub", title=None, authors=[], chapter_count=40, description="d" * 3000)
    book = BookFile(str(path), "h", 1, 1, read_epub_metadata(str(path)))
    cfg = AppConfig()
    cfg.analysis.sample_chars = 20000  # user asks for huge excerpts: they are clamped to the context
    ClassificationEngine(cfg, TAX, None, prov).classify(book)
    budget = prov.prompt_budget_chars(system_prompt(TAX))
    assert seen and all(len(s) <= budget for s in seen)
    assert any(s.startswith("Analysis level 2") for s in seen)
