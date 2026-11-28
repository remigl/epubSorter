"""Command line interface — exactly the same engine as the GUI (LibraryService)."""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
from typing import Any

from epub_librarian import APP_NAME, __version__
from epub_librarian.config.settings import AppConfig, load_config, save_config
from epub_librarian.core.errors import LibrarianError
from epub_librarian.core.logging_setup import setup_logging
from epub_librarian.core.models import ConfidenceLevel, ProposalAction
from epub_librarian.core.paths import default_config_path, logs_dir
from epub_librarian.core.services import LibraryService
from epub_librarian.database.db import Database
from epub_librarian.llm.factory import PROVIDERS, create_provider, privacy_status


def _progress_printer(enabled: bool):
    last = {"pct": -1}

    enabled = enabled and sys.stderr.isatty()

    def cb(done: int, total: int, message: str) -> None:
        if not enabled or total <= 0:
            return
        pct = int(done * 100 / total)
        if pct != last["pct"]:
            last["pct"] = pct
            msg = (message[:50] + "…") if len(message) > 51 else message
            sys.stderr.write(f"\r[{pct:3d}%] {msg:<52}")
            sys.stderr.flush()
            if done >= total:
                sys.stderr.write("\n")

    return cb


def _build_service(args: argparse.Namespace) -> LibraryService:
    cfg = load_config(args.config)
    if args.provider:
        cfg.llm.provider = args.provider
    if args.model:
        cfg.llm.model = args.model
    if args.no_llm:
        cfg.llm.provider = "none"
    if getattr(args, "copy", False):
        cfg.organization.mode = "copy"
    if getattr(args, "no_metadata", False):
        cfg.metadata.write_on_apply = False
    if getattr(args, "formats", None):
        cfg.library.formats = [f.strip().lower() for f in args.formats.split(",")]
        cfg.validate()
    db = Database(args.db) if args.db else None
    return LibraryService(cfg, db)


def _confirm(question: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        print("Confirmation requise : relancez avec --yes pour un usage non interactif.", file=sys.stderr)
        return False
    return input(f"{question} [o/N] ").strip().lower() in ("o", "oui", "y", "yes")


# ---------------------------------------------------------------------- commands
def cmd_scan(args: argparse.Namespace) -> int:
    svc = _build_service(args)
    res = svc.scan(args.source, _progress_printer(not args.quiet))
    print(
        f"{len(res.books)} livres (EPUB/PDF) trouvés — {res.hashed} analysés, {res.reused} depuis le cache, {len(res.errors)} erreurs"
    )
    exact: dict[str, list[str]] = {}
    for b in res.books:
        exact.setdefault(b.sha256, []).append(b.path)
    groups = [v for v in exact.values() if len(v) > 1]
    if groups:
        print(f"{len(groups)} groupe(s) de doublons exacts :")
        for g in groups:
            print("  - " + " | ".join(g))
    for path, err in res.errors:
        print(f"ERREUR {path}: {err}")
    return 0


def _classification_row(svc: LibraryService, b, c) -> dict[str, Any]:
    level = ConfidenceLevel.from_score(
        c.confidence, svc.config.confidence.automatic, svc.config.confidence.review
    )
    return {
        "file": b.path, "title": c.title, "authors": c.authors, "type": c.book_type, "genre": c.genre,
        "subgenres": c.subgenres, "series": c.series, "series_number": c.series_number, "language": c.language,
        "isbn": c.isbn, "confidence": round(c.confidence, 3), "level": level.value,
        "confidences": {k: round(v, 3) for k, v in c.confidences.items()}, "analysis_level": c.analysis_level,
        "reason": c.reason, "warnings": c.warnings, "error": b.error,
    }  # fmt: skip


def cmd_analyze(args: argparse.Namespace) -> int:
    svc = _build_service(args)
    res = svc.analyze(args.source, _progress_printer(not args.quiet), force=args.force)
    rows = [
        _classification_row(svc, b, res.classifications[b.sha256])
        for b in res.books
        if b.sha256 in res.classifications
    ]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for r in rows:
            authors = ", ".join(r["authors"]) or "?"
            print(
                f"{r['level']:<6} {r['confidence']:>4.0%}  {authors} — {r['title'] or '?'}  [{r['type']}/{r['genre'] or '-'}]  {os.path.basename(r['file'])}"
            )
    counts = {lvl: sum(1 for r in rows if r["level"] == lvl) for lvl in ("high", "review", "low")}
    print(f"\n✓ {counts['high']} haute confiance   ⚠ {counts['review']} à vérifier   ? {counts['low']} inconnus   "
          f"⧉ {len(res.duplicates)} groupe(s) de doublons", file=sys.stderr)  # fmt: skip
    from epub_librarian.core.services import speed_summary

    if speed_summary(res.stats):
        print(speed_summary(res.stats), file=sys.stderr)
    if res.llm_disabled_reason:
        print(f"LLM indisponible : {res.llm_disabled_reason}", file=sys.stderr)
    return 0


def _plan(args: argparse.Namespace, svc: LibraryService):
    dest = args.destination or svc.config.library.destination_directory
    if not dest:
        raise LibrarianError(
            "Indiquez --destination (ou library.destination_directory dans la configuration)"
        )
    return svc.preview(args.source, dest, _progress_printer(not args.quiet))


def cmd_preview(args: argparse.Namespace) -> int:
    svc = _build_service(args)
    plan = _plan(args, svc)
    rows = []
    for p in plan.proposals:
        rows.append({
            "action": p.action.value, "level": p.level.value, "confidence": round(p.confidence, 3),
            "selected": p.selected, "source": p.source_path, "destination": p.destination_path,
            "duplicate_group": p.duplicate_group, "notes": " ; ".join(p.notes),
        })  # fmt: skip
    out = open(args.output, "w", encoding="utf-8", newline="") if args.output else sys.stdout
    try:
        if args.format == "json":
            json.dump({"stats": plan.stats(), "proposals": rows}, out, ensure_ascii=False, indent=2)
            out.write("\n")
        elif args.format == "csv":
            w = csv.DictWriter(out, fieldnames=list(rows[0].keys()) if rows else ["action"])
            w.writeheader()
            w.writerows(rows)
        else:
            for p in plan.proposals:
                mark = {"high": "✓", "review": "⚠", "low": "?"}[p.level.value]
                print(f"{mark} {p.confidence:4.0%} [{p.action.value}] AVANT : {p.source_path}", file=out)
                if p.destination_path and p.action != ProposalAction.SKIP:
                    print(f"              APRÈS : {p.destination_path}", file=out)
                for n in p.notes:
                    print(f"              · {n}", file=out)
    finally:
        if args.output:
            out.close()
    s = plan.stats()
    print(f"\n{s['total']} fichiers : ✓ {s['high']}  ⚠ {s['review']}  ? {s['low']}  erreurs {s['errors']}  "
          f"doublons {s['duplicates']} — {s['selected']} modification(s) présélectionnée(s). Aucun fichier n'a été modifié.",
          file=sys.stderr)  # fmt: skip
    return 0


def cmd_organize(args: argparse.Namespace) -> int:
    svc = _build_service(args)
    plan = _plan(args, svc)
    min_conf = args.min_confidence
    for p in plan.proposals:
        if not p.will_change:
            continue
        if p.level == ConfidenceLevel.REVIEW and args.include_review:
            p.selected = True
        if p.level == ConfidenceLevel.LOW and args.include_low and p.action == ProposalAction.UNSORTED:
            p.selected = True
        if p.action == ProposalAction.DUPLICATE and args.move_duplicates:
            p.selected = True
        if min_conf is not None and p.confidence < min_conf and p.action == ProposalAction.MOVE:
            p.selected = False
    todo = plan.selected_changes()
    if not todo:
        print(
            "Rien à faire (aucune modification sélectionnée). Voir `preview` et les options --include-review / --include-low."
        )
        return 0
    for p in todo[:25]:
        print(f"  {os.path.basename(p.source_path)}\n    -> {p.destination_path}")
    if len(todo) > 25:
        print(f"  … et {len(todo) - 25} autre(s)")
    verb = "Copier" if svc.config.organization.mode == "copy" else "Déplacer"
    if svc.config.safety.require_confirmation or not args.yes:
        if not _confirm(f"{verb} {len(todo)} fichier(s) vers {plan.destination} ?", args.yes):
            print("Annulé : aucun fichier modifié.")
            return 1
    res = svc.apply_plan(plan, todo, _progress_printer(not args.quiet))
    print(
        f"Lot {res.batch_id} : {res.done} réussi(s), {res.failed} échec(s), {res.metadata_written} fichier(s) aux "
        "métadonnées corrigées. Annulation possible : epub-librarian undo"
    )
    for path, err in res.errors:
        print(f"ÉCHEC {path}: {err}")
    return 0 if res.failed == 0 else 2


def cmd_undo(args: argparse.Namespace) -> int:
    svc = _build_service(args)
    batch = svc.db.get_batch(args.batch) if args.batch else svc.db.last_undoable_batch()
    if batch is None:
        print("Aucune organisation à annuler.")
        return 1
    if not _confirm(
        f"Annuler le lot {batch['id']} du {batch['created_at']} ({batch['description']}) ?", args.yes
    ):
        print("Annulé.")
        return 1
    res = svc.undo(batch["id"], _progress_printer(not args.quiet))
    print(f"{res.restored} fichier(s) restauré(s), {res.failed} échec(s).")
    for path, err in res.errors:
        print(f"ÉCHEC {path}: {err}")
    return 0 if res.failed == 0 else 2


def cmd_history(args: argparse.Namespace) -> int:
    svc = _build_service(args)
    for b in svc.history(args.limit):
        print(
            f"#{b['id']:<4} {b['created_at']}  {b['kind']:<8} {b['status']:<8} {b['done_count']}/{b['op_count']}  {b['description'] or ''}"
        )
    return 0


def cmd_duplicates(args: argparse.Namespace) -> int:
    svc = _build_service(args)
    res = svc.analyze(args.source, _progress_printer(not args.quiet))
    if not res.duplicates:
        print("Aucun doublon détecté.")
    for g in res.duplicates:
        label = {"exact": "Doublon exact", "format": "Même livre, autre format"}.get(
            g.kind, "Doublon probable"
        )
        print(f"\n{label} — confiance {g.confidence:.0%} — {g.reason}")
        for p in g.paths:
            print(f"  {'★' if p == g.best_path else ' '} {p}")
    print("\n★ = copie conseillée. Rien n'est jamais supprimé automatiquement.")
    return 0


def cmd_authors(args: argparse.Namespace) -> int:
    svc = _build_service(args)
    if args.rename:
        old, new = args.rename
        n = svc.rename_author(old, new)
        print(f"« {new} » sera utilisé pour {n} orthographe(s) de cet auteur.")
        if not args.source:
            return 0
    if not args.source:
        print("Indiquez un dossier source pour lister les auteurs (ou --rename ANCIEN NOUVEAU).")
        return 1
    res = svc.analyze(args.source, _progress_printer(not args.quiet))
    groups = svc.author_groups(res)
    shown = groups if args.all else [g for g in groups if g.merged or g.user_choice]
    for g in shown:
        total = sum(g.variants.values())
        print(
            f"{g.canonical}  ({total} livre{'s' if total > 1 else ''}){'  [choisi]' if g.user_choice else ''}"
        )
        if g.merged:
            for v, n in g.variants.most_common():
                print(f"   ← {v} ({n})")
    print(
        f"\n{len(groups)} auteur(s), dont {sum(1 for g in groups if g.merged)} écrit(s) de plusieurs façons."
    )
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    path = args.config or str(default_config_path())
    cfg = load_config(path)
    if args.action == "path":
        print(path)
    elif args.action == "show":
        import yaml

        print(yaml.safe_dump(cfg.to_dict(), allow_unicode=True, sort_keys=False))
    elif args.action == "init":
        if os.path.exists(path) and not args.force:
            print(f"La configuration existe déjà : {path} (utilisez --force pour la réinitialiser)")
            return 1
        print(f"Configuration écrite : {save_config(AppConfig(), path)}")
    elif args.action == "set":
        if not args.key or args.value is None:
            print("Usage : epub-librarian config set section.clé valeur")
            return 1
        data = cfg.to_dict()
        node = data
        keys = args.key.split(".")
        for k in keys[:-1]:
            if k not in node or not isinstance(node[k], dict):
                print(f"Clé inconnue : {args.key}")
                return 1
            node = node[k]
        if keys[-1] not in node:
            print(f"Clé inconnue : {args.key}")
            return 1
        import yaml

        node[keys[-1]] = yaml.safe_load(args.value)
        save_config(AppConfig.from_dict(data), path)
        print(f"{args.key} = {node[keys[-1]]!r}")
    return 0


def cmd_llm(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if args.provider:
        cfg.llm.provider = args.provider
    if args.model:
        cfg.llm.model = args.model
    provider = create_provider(cfg.llm)
    if provider is None:
        print("LLM désactivé (provider: none) : classement par métadonnées seulement.")
        return 0
    print(
        f"Fournisseur : {PROVIDERS[cfg.llm.provider][0]} — {provider.endpoint()} — confidentialité : {privacy_status(provider).upper()}"
    )
    if args.action in ("diagnose", "check"):
        from epub_librarian.classifier.taxonomy import Taxonomy
        from epub_librarian.llm.diagnose import diagnose

        print("Diagnostic en cours (le premier appel charge le modèle, cela peut prendre une minute)…\n")
        report = diagnose(
            cfg.llm, Taxonomy.from_config(cfg.taxonomy), lambda i, t, m: print(f"[{i}/{t}] {m}", flush=True)
        )
        print("\n" + report.to_text())
        rec = report.recommended_structured
        if rec and rec != cfg.llm.structured_output:
            if args.apply or _confirm(
                f"Enregistrer « llm.structured_output: {rec} » dans la configuration ?", False
            ):
                full = load_config(args.config)
                full.llm.structured_output = rec
                print(f"Configuration mise à jour : {save_config(full, args.config)}")
        return 0 if report.ok else 2
    try:
        models = provider.list_models()
    except Exception as e:
        print(f"Serveur injoignable : {e}")
        return 2
    print("Modèles disponibles :" if models else "Aucun modèle installé.")
    for m in models:
        print(f"  - {m}{'  (sélectionné)' if m == cfg.llm.model else ''}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    from epub_librarian.demo import make_demo_library

    paths = make_demo_library(args.directory)
    print(f"{len(paths)} livres de démonstration (EPUB et PDF) créés dans {args.directory}")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    from epub_librarian.search.semantic import SemanticIndex

    svc = _build_service(args)
    if not svc.config.search.enabled and not args.force:
        print("Recherche sémantique désactivée (search.enabled: false). Utilisez --force pour l'essayer.")
        return 1
    index = SemanticIndex(svc.db, svc.config)
    if args.source:
        res = svc.analyze(args.source, _progress_printer(not args.quiet))
        n = index.index(res.books, res.classifications, _progress_printer(not args.quiet))
        print(f"{n} livre(s) indexé(s)")
    for sha, score, title in index.search(args.query, args.limit):
        print(f"{score:.3f}  {title}  ({', '.join(svc.db.files_with_sha(sha))})")
    return 0


# ---------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="epub-librarian", description=f"{APP_NAME} {__version__} — bibliothèque EPUB / PDF 100 % locale"
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--config", help="fichier de configuration YAML")
    p.add_argument("--db", help="base SQLite (par défaut : dossier utilisateur)")
    p.add_argument("--provider", choices=[*PROVIDERS.keys(), "none"], help="fournisseur LLM local")
    p.add_argument("--model", help="modèle local à utiliser")
    p.add_argument("--no-llm", action="store_true", help="métadonnées et heuristiques uniquement")
    p.add_argument("--formats", help="formats analysés, ex. epub,pdf (défaut : configuration)")
    p.add_argument("-q", "--quiet", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("scan", help="inventaire, empreintes et métadonnées")
    s.add_argument("source")
    s.set_defaults(func=cmd_scan)

    s = sub.add_parser("analyze", help="classification (métadonnées + LLM local)")
    s.add_argument("source")
    s.add_argument("--force", action="store_true", help="ignorer le cache")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_analyze)

    s = sub.add_parser("preview", help="simulation : affiche AVANT / APRÈS sans rien modifier")
    s.add_argument("source")
    s.add_argument("--destination", "-d")
    s.add_argument("--format", choices=["table", "json", "csv"], default="table")
    s.add_argument("--output", "-o")
    s.set_defaults(func=cmd_preview)

    s = sub.add_parser("organize", help="applique le plan (confirmation demandée)")
    s.add_argument("source")
    s.add_argument("--destination", "-d")
    s.add_argument("--include-review", action="store_true", help="inclure les livres « à vérifier »")
    s.add_argument("--include-low", action="store_true", help="déplacer les inconnus dans « A Trier »")
    s.add_argument(
        "--move-duplicates", action="store_true", help="déplacer les copies en double dans « Doublons »"
    )
    s.add_argument("--min-confidence", type=float)
    s.add_argument("--copy", action="store_true", help="copier au lieu de déplacer")
    s.add_argument("--no-metadata", action="store_true", help="ne pas corriger les métadonnées des fichiers")
    s.add_argument("--yes", "-y", action="store_true", help="ne pas demander de confirmation")
    s.set_defaults(func=cmd_organize)

    s = sub.add_parser("undo", help="annule la dernière organisation")
    s.add_argument("--batch", type=int)
    s.add_argument("--yes", "-y", action="store_true")
    s.set_defaults(func=cmd_undo)

    s = sub.add_parser("history", help="journal des organisations")
    s.add_argument("--limit", type=int, default=30)
    s.set_defaults(func=cmd_history)

    s = sub.add_parser("duplicates", help="liste les doublons exacts et probables")
    s.add_argument("source")
    s.set_defaults(func=cmd_duplicates)

    s = sub.add_parser(
        "authors", help="auteurs unifiés (variantes d'orthographe) ; renommer un auteur partout"
    )
    s.add_argument("source", nargs="?")
    s.add_argument("--all", action="store_true", help="lister aussi les auteurs sans variante")
    s.add_argument("--rename", nargs=2, metavar=("ANCIEN", "NOUVEAU"))
    s.set_defaults(func=cmd_authors)

    s = sub.add_parser("config", help="configuration")
    s.add_argument("action", choices=["show", "path", "init", "set"])
    s.add_argument("key", nargs="?")
    s.add_argument("value", nargs="?")
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_config)

    s = sub.add_parser("llm", help="vérifie le serveur LLM local")
    s.add_argument("action", choices=["models", "check", "diagnose"], help="check = diagnose")
    s.add_argument("--apply", action="store_true", help="enregistrer la recommandation du diagnostic")
    s.set_defaults(func=cmd_llm)

    s = sub.add_parser("demo", help="crée une petite bibliothèque synthétique (EPUB et PDF) pour essayer")
    s.add_argument("directory")
    s.set_defaults(func=cmd_demo)

    s = sub.add_parser("search", help="recherche sémantique locale (expérimental, V2)")
    s.add_argument("query")
    s.add_argument("--source", help="indexer d'abord ce dossier")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_search)
    return p


def _utf8_output() -> None:
    """Redirected output (pipes, files, CI logs) is written in UTF-8 instead of the legacy code page."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty() and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main(argv: list[str] | None = None) -> int:
    _utf8_output()
    parser = build_parser()
    args = parser.parse_args(argv)
    level = logging.DEBUG if args.verbose else (logging.WARNING if args.quiet else logging.INFO)
    try:
        log_dir = logs_dir()
    except OSError:
        log_dir = None
    setup_logging(level, log_dir)
    try:
        return int(args.func(args) or 0)
    except LibrarianError as e:
        print(f"Erreur : {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrompu : les opérations terminées sont journalisées (undo possible).", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
