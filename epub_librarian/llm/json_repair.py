"""Extract a JSON object from a model answer, repairing the classic mistakes."""

from __future__ import annotations

import ast
import json
import re
from typing import Any

from epub_librarian.core.errors import LLMResponseError


def _balanced_object(text: str) -> str | None:
    start = text.find("{")
    while start != -1:
        depth = 0
        in_str = False
        esc = False
        quote = ""
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == quote:
                    in_str = False
                continue
            if ch in ('"', "'"):
                in_str, quote = True, ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start : i + 1]
        # unbalanced: maybe truncated answer -> try closing it
        candidate = text[start:]
        if candidate.count("{") > candidate.count("}"):
            return candidate + "}" * (candidate.count("{") - candidate.count("}"))
        start = text.find("{", start + 1)
    return None


def parse_llm_json(text: str) -> dict[str, Any]:
    if not text or not text.strip():
        raise LLMResponseError("Réponse vide du modèle")
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I | re.M)
    t = t.replace("“", '"').replace("”", '"').replace("„", '"')
    try:
        obj = json.loads(t)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    block = _balanced_object(t)
    if block is None:
        raise LLMResponseError("Aucun objet JSON trouvé dans la réponse")
    attempts = [
        block,
        re.sub(r",\s*([}\]])", r"\1", block),  # trailing commas
    ]
    attempts.append(
        re.sub(r"\bTrue\b", "true", re.sub(r"\bFalse\b", "false", re.sub(r"\bNone\b", "null", attempts[-1])))
    )
    for a in attempts:
        try:
            obj = json.loads(a)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    # Python-literal style answers: {'title': 'Dune', 'confidence': 0.9}
    try:
        py = re.sub(
            r"\btrue\b", "True", re.sub(r"\bfalse\b", "False", re.sub(r"\bnull\b", "None", attempts[1]))
        )
        obj = ast.literal_eval(py)
        if isinstance(obj, dict):
            return json.loads(json.dumps(obj, default=str))
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        pass
    raise LLMResponseError("JSON invalide et irréparable")
