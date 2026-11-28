"""Step-by-step diagnosis of the local LLM server, to tell a GPU / runner crash apart from a
structured-output (JSON schema) problem, and recommend the right settings."""

from __future__ import annotations

import copy
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.config.settings import LLMSettings
from epub_librarian.core.errors import LLMError, PrivacyError
from epub_librarian.llm.base import LocalLLMProvider
from epub_librarian.llm.factory import create_provider
from epub_librarian.llm.json_repair import parse_llm_json
from epub_librarian.llm.prompts import system_prompt
from epub_librarian.llm.schema import build_schema, coerce, validate

Progress = Callable[[int, int, str], None]

_TEST_BOOK = (
    'Book file data:\n{\n "file_name": "Herbert - Dune 01.epub",\n "title": "Dune",\n'
    ' "authors": ["Frank Herbert"],\n "language": "fr"\n}\n\nReturn the JSON object now.'
)
_FILLER = (
    "Paul Atréides regardait le désert d'Arrakis. Les vers des sables, l'épice et les Fremen occupaient "
    "toutes ses pensées tandis que la maison Harkonnen préparait sa vengeance. "
)
_LOG_PATTERNS = re.compile(
    r"error|panic|fatal|exit status|out of memory|oom|failed|ggml_assert|assert|exception|"
    r"inference compute|library=|vram|offload|rocm|vulkan|cuda|amdgpu|gpu",
    re.I,
)


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    seconds: float = 0.0


@dataclass
class DiagnosticReport:
    checks: list[Check] = field(default_factory=list)
    advice: list[str] = field(default_factory=list)
    recommended_structured: str | None = None
    log_path: str | None = None
    log_excerpt: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.recommended_structured is not None

    def to_text(self) -> str:
        lines = [f"{'✓' if c.ok else '✗'} {c.name} ({c.seconds:.1f} s) — {c.detail}" for c in self.checks]
        if self.recommended_structured:
            label = {"schema": "schéma JSON strict", "json": "JSON simple", "off": "désactivée"}
            lines.append(f"\nSortie structurée recommandée : {label[self.recommended_structured]}")
        if self.advice:
            lines.append("\nConseils :")
            lines += [f"  • {a}" for a in self.advice]
        if self.log_excerpt:
            lines.append(f"\nExtrait du journal Ollama ({self.log_path}) :")
            lines += [f"  {line}" for line in self.log_excerpt]
        return "\n".join(lines)


def ollama_log_path() -> Path | None:
    candidates = []
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidates.append(Path(local) / "Ollama" / "server.log")
    candidates.append(Path.home() / ".ollama" / "logs" / "server.log")
    for c in candidates:
        if c.is_file():
            return c
    return None


def read_log_excerpt(path: Path | None, max_lines: int = 18) -> list[str]:
    if path is None:
        return []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            tail = fh.readlines()[-600:]
    except OSError:
        return []
    hits = [line.rstrip()[:300] for line in tail if _LOG_PATTERNS.search(line)]
    return hits[-max_lines:]


def _run(name: str, fn: Callable[[], str]) -> Check:
    t0 = time.monotonic()
    try:
        detail = fn()
        return Check(name, True, detail, time.monotonic() - t0)
    except (LLMError, PrivacyError, ValueError, OSError) as e:
        return Check(name, False, str(e)[:400], time.monotonic() - t0)


def diagnose(
    settings: LLMSettings,
    taxonomy: Taxonomy | None = None,
    progress: Progress | None = None,
    provider: LocalLLMProvider | None = None,
) -> DiagnosticReport:
    taxonomy = taxonomy or Taxonomy()
    report = DiagnosticReport()
    total = 6

    def step(i: int, check: Check) -> Check:
        report.checks.append(check)
        if progress:
            progress(i, total, f"{'✓' if check.ok else '✗'} {check.name} — {check.detail[:160]}")
        return check

    s = copy.deepcopy(settings)
    s.timeout = max(s.timeout, 120)
    provider = provider or create_provider(s)
    if provider is None:
        report.advice.append("Aucun fournisseur LLM configuré (provider: none).")
        return report
    if hasattr(provider, "crash_retries"):
        provider.crash_retries = 0  # we want to *see* crashes here, not hide them

    # 1. server
    def server() -> str:
        models = provider.list_models()
        version = getattr(provider, "version", None)
        v = f"version {version()}" if callable(version) else ""
        return f"{provider.endpoint()} {v} — {len(models)} modèle(s)".strip()

    if not step(1, _run("Serveur local joignable", server)).ok:
        report.advice += [
            "Vérifiez que le serveur tourne (icône Ollama dans la barre des tâches, ou `ollama serve`).",
            "Laissez l'adresse vide dans les réglages pour utiliser http://127.0.0.1:11434.",
        ]
        return _finish(report)

    # 2. model
    def model() -> str:
        models = provider.list_models()
        if not provider.model:
            if not models:
                raise ValueError("aucun modèle installé")
            provider.model = models[0]
            return f"aucun modèle choisi : {provider.model} sera utilisé"
        if models and provider.model not in models and f"{provider.model}:latest" not in models:
            raise ValueError(f"« {provider.model} » n'est pas installé (installés : {', '.join(models[:8])})")
        return provider.model

    if not step(2, _run("Modèle installé", model)).ok:
        report.advice.append(f"Installez le modèle : ollama pull {provider.model or 'qwen2.5:7b'}")
        return _finish(report)

    original = getattr(provider, "structured", "schema")
    out_tokens = provider.options.max_output_tokens

    def ask(mode: str, prompt: str, schema: dict | None, tokens: int, system: str | None = None) -> str:
        provider.structured = mode  # type: ignore[attr-defined]
        provider.options.max_output_tokens = tokens
        try:
            return provider.analyze(prompt, system=system, schema=schema)
        finally:
            provider.options.max_output_tokens = out_tokens

    # 3. plain generation (no JSON constraint at all)
    plain = step(
        3,
        _run(
            "Réponse simple (sans JSON)",
            lambda: repr(ask("off", "Réponds seulement : bonjour", None, 16)[:60]),
        ),
    )
    if not plain.ok:
        report.advice += [
            "Le modèle plante même sans contrainte JSON : le problème vient du moteur Ollama / GPU, pas de l'app.",
            f'Testez dans un terminal : ollama run {provider.model} "bonjour" — si ça plante aussi, c\'est confirmé.',
            "Mettez à jour le pilote graphique (AMD Adrenalin), fermez les jeux / applis 3D, puis relancez Ollama.",
            "Essayez un modèle plus petit (ex. qwen2.5:3b) : s'il fonctionne, la mémoire vidéo était en cause.",
            "Si votre carte n'est pas bien prise en charge par Ollama, LM Studio (moteur Vulkan) est une alternative "
            "déjà gérée par l'app (Fournisseur : LM Studio).",
        ]
        provider.structured = original  # type: ignore[attr-defined]
        return _finish(report)

    # 4. JSON mode
    json_ok = step(
        4,
        _run(
            "Mode JSON",
            lambda: str(
                parse_llm_json(ask("json", 'Réponds en JSON : {"ok": true}', {"type": "object"}, 40))
            ),
        ),
    ).ok

    # 5. strict schema, real classification prompt
    schema = build_schema(taxonomy)
    system = system_prompt(taxonomy)

    def strict() -> str:
        data = coerce(parse_llm_json(ask("schema", _TEST_BOOK, schema, out_tokens, system)), taxonomy)
        errors = validate(data, schema)
        if errors:
            raise ValueError("JSON non conforme : " + "; ".join(errors[:2]))
        return f"{data['title']} · {', '.join(data['authors'])} · {data['type']}/{data['genre']} · confiance {data['confidence']}"

    schema_check = step(5, _run("Schéma JSON strict (classification test)", strict))

    # 6. long prompt like analysis level 2
    best = "schema" if schema_check.ok else ("json" if json_ok else "off")
    long_prompt = _TEST_BOOK.replace(
        "Return the JSON", "Beginning of the book:\n" + _FILLER * 20 + "\n\nReturn the JSON"
    )

    def long() -> str:
        raw = ask(best, long_prompt, schema if best != "off" else None, out_tokens, system)
        parse_llm_json(raw)
        return f"prompt de ~{len(long_prompt) + len(system)} caractères traité"

    long_check = step(6, _run("Prompt long (niveau 2, extraits)", long))
    provider.structured = original  # type: ignore[attr-defined]

    report.recommended_structured = best
    if schema_check.ok:
        secs = schema_check.seconds
        report.advice.append(
            f"Tout fonctionne. Comptez environ {secs:.0f} s par livre au niveau 1 sur cette machine."
        )
    elif json_ok:
        report.advice.append(
            "Le schéma JSON strict fait échouer le modèle, mais le mode JSON simple fonctionne : "
            "choisissez « JSON simple » (Réglages → Modèle local → Sortie structurée)."
        )
    else:
        report.advice.append(
            "Seul le texte libre fonctionne : choisissez « Désactivée » ; les réponses seront réparées."
        )
    if not long_check.ok:
        report.advice.append(
            "Les longs prompts échouent (mémoire vidéo ?) : réduisez « Taille des extraits » (onglet Analyse) "
            "ou fixez le contexte à 4096 tokens."
        )
    return _finish(report)


_OOM = re.compile(
    r"out ?of ?(device )?memory|outofdevicememory|failed to allocate|cudaMalloc failed|oom", re.I
)


def _finish(report: DiagnosticReport) -> DiagnosticReport:
    path = ollama_log_path()
    if path is not None and any(not c.ok for c in report.checks):
        report.log_path = str(path)
        report.log_excerpt = read_log_excerpt(path)
        if any(_OOM.search(line) for line in report.log_excerpt):
            report.advice.insert(
                0,
                "Le journal Ollama indique un manque de mémoire vidéo (out of memory). Fermez les applications qui "
                "utilisent le GPU (jeux, navigateur avec accélération matérielle…), gardez le contexte sur "
                "« Automatique » (4096) ou essayez un modèle plus petit (qwen2.5:3b).",
            )
    return report
