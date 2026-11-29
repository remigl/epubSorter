"""Controlled taxonomy: a small, stable set of folders. The LLM must choose inside it.

Sub-genres ("Cyberpunk", "Space Opera", "Dystopie"...) are *aliases* mapped to a parent genre,
so they never create a folder of their own. The taxonomy can be overridden in the config
(``taxonomy:`` key) without touching the code.
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from epub_librarian.core.text import fold

DEFAULT_TAXONOMY: dict[str, Any] = {
    "types": {
        "fiction": {
            "folder": "Fiction",
            "aliases": [
                "roman",
                "romans",
                "novel",
                "fiction",
                "nouvelles",
                "short stories",
                "récit",
                "conte",
                "contes",
                "fiction & littérature",
                "literature",
                "littérature",
            ],
        },
        "nonfiction": {
            "folder": "Non-Fiction",
            "aliases": [
                "non-fiction",
                "nonfiction",
                "non fiction",
                "documentaire",
                "essai",
                "essais",
                "essay",
                "documentary",
            ],
        },
        "reference": {
            "folder": "Référence",
            "aliases": [
                "référence",
                "reference",
                "dictionnaire",
                "dictionary",
                "encyclopédie",
                "encyclopedia",
                "guide",
                "atlas",
            ],
        },
        "textbook": {
            "folder": "Manuels",
            "aliases": [
                "manuel",
                "manual",
                "textbook",
                "cours",
                "course",
                "scolaire",
                "education",
                "éducation",
                "study guide",
            ],
        },
        "comics": {
            "folder": "Bande dessinée",
            "aliases": [
                "bd",
                "bande dessinée",
                "bandes dessinées",
                "comics",
                "comic",
                "graphic novel",
                "roman graphique",
            ],
        },
        "manga": {"folder": "Manga", "aliases": ["manga", "mangas", "manhwa", "manhua", "webtoon"]},
        "poetry": {"folder": "Poésie", "aliases": ["poésie", "poesie", "poetry", "poèmes", "poems", "poème"]},
        "theatre": {
            "folder": "Théâtre",
            "aliases": [
                "théâtre",
                "theatre",
                "theater",
                "drama",
                "pièce",
                "play",
                "plays",
                "tragédie",
                "comédie",
            ],
        },
        "other": {
            "folder": "Autres",
            "aliases": ["autre", "other", "livre audio", "audiobook", "magazine", "revue", "périodique"],
        },
        "unknown": {"folder": None, "aliases": ["inconnu", "unknown"]},
    },
    "genres": {
        "fiction": {
            "fantasy": {
                "folder": "Fantasy",
                "aliases": [
                    "fantasy",
                    "fantasy épique",
                    "high fantasy",
                    "heroic fantasy",
                    "dark fantasy",
                    "urban fantasy",
                    "fantasy urbaine",
                    "sword and sorcery",
                    "fantastique",
                    "merveilleux",
                    "magie",
                    "low fantasy",
                    "epic fantasy",
                ],
            },
            "scifi": {
                "folder": "Science-Fiction",
                "aliases": [
                    "science-fiction",
                    "science fiction",
                    "sf",
                    "sci-fi",
                    "scifi",
                    "anticipation",
                    "dystopie",
                    "dystopia",
                    "uchronie",
                    "alternate history",
                    "cyberpunk",
                    "steampunk",
                    "space opera",
                    "post-apocalyptique",
                    "post-apocalyptic",
                    "hard science fiction",
                    "hard sf",
                    "solarpunk",
                    "biopunk",
                    "time travel",
                    "voyage dans le temps",
                    "military science fiction",
                ],
            },
            "crime": {
                "folder": "Policier",
                "aliases": [
                    "policier",
                    "polar",
                    "roman policier",
                    "crime",
                    "crime fiction",
                    "mystery",
                    "mystère",
                    "détective",
                    "detective",
                    "whodunit",
                    "enquête",
                    "roman noir",
                    "noir",
                    "cozy mystery",
                ],
            },
            "thriller": {
                "folder": "Thriller",
                "aliases": [
                    "thriller",
                    "suspense",
                    "espionnage",
                    "spy",
                    "thriller psychologique",
                    "psychological thriller",
                    "techno-thriller",
                    "legal thriller",
                    "action",
                ],
            },
            "romance": {
                "folder": "Romance",
                "aliases": [
                    "romance",
                    "sentimental",
                    "roman d'amour",
                    "love story",
                    "romantique",
                    "new romance",
                    "romantasy",
                    "chick lit",
                    "romance historique",
                ],
            },
            "historical": {
                "folder": "Historique",
                "aliases": [
                    "historique",
                    "roman historique",
                    "historical",
                    "historical fiction",
                    "saga historique",
                ],
            },
            "horror": {
                "folder": "Horreur",
                "aliases": [
                    "horreur",
                    "horror",
                    "épouvante",
                    "gothique",
                    "gothic",
                    "terreur",
                    "lovecraftien",
                    "surnaturel",
                    "supernatural",
                ],
            },
            "adventure": {
                "folder": "Aventure",
                "aliases": [
                    "aventure",
                    "adventure",
                    "aventures",
                    "action-aventure",
                    "roman d'aventures",
                    "western",
                    "pirates",
                    "maritime",
                ],
            },
            "youth": {
                "folder": "Jeunesse",
                "aliases": [
                    "jeunesse",
                    "youth",
                    "children",
                    "enfants",
                    "young adult",
                    "ya",
                    "jeune adulte",
                    "middle grade",
                    "children's",
                    "conte pour enfants",
                    "album jeunesse",
                ],
            },
            "literary": {
                "folder": "Littérature générale",
                "aliases": [
                    "littérature générale",
                    "literary fiction",
                    "littérature",
                    "literature",
                    "general fiction",
                    "classique",
                    "classiques",
                    "classic",
                    "classics",
                    "roman contemporain",
                    "contemporary",
                    "humour",
                    "humor",
                    "satire",
                    "drame",
                    "autofiction",
                    "roman psychologique",
                    "littérature étrangère",
                    "littérature française",
                ],
            },
        },
        "nonfiction": {
            "history": {
                "folder": "Histoire",
                "aliases": [
                    "histoire",
                    "history",
                    "historiography",
                    "archéologie",
                    "archaeology",
                    "military history",
                    "histoire militaire",
                    "géopolitique",
                    "geopolitics",
                ],
            },
            "philosophy": {
                "folder": "Philosophie",
                "aliases": [
                    "philosophie",
                    "philosophy",
                    "éthique",
                    "ethics",
                    "métaphysique",
                    "logique",
                    "stoïcisme",
                    "stoicism",
                ],
            },
            "science": {
                "folder": "Sciences",
                "aliases": [
                    "sciences",
                    "science",
                    "physique",
                    "physics",
                    "biologie",
                    "biology",
                    "chimie",
                    "chemistry",
                    "astronomie",
                    "astronomy",
                    "mathématiques",
                    "mathematics",
                    "maths",
                    "écologie",
                    "ecology",
                    "nature",
                    "médecine",
                    "medicine",
                    "neurosciences",
                    "neuroscience",
                    "vulgarisation scientifique",
                    "popular science",
                ],
            },
            "computing": {
                "folder": "Informatique",
                "aliases": [
                    "informatique",
                    "computing",
                    "computer science",
                    "programming",
                    "programmation",
                    "software",
                    "logiciel",
                    "intelligence artificielle",
                    "artificial intelligence",
                    "ai",
                    "machine learning",
                    "data science",
                    "développement web",
                    "web development",
                    "cybersécurité",
                    "security",
                    "réseaux",
                    "networking",
                    "cloud",
                    "devops",
                    "technologie",
                    "technology",
                ],
            },
            "economics": {
                "folder": "Économie & Business",
                "aliases": [
                    "économie",
                    "economics",
                    "economy",
                    "business",
                    "finance",
                    "management",
                    "entreprise",
                    "marketing",
                    "entrepreneuriat",
                    "entrepreneurship",
                    "investissement",
                    "investing",
                ],
            },
            "society": {
                "folder": "Société & Politique",
                "aliases": [
                    "société",
                    "society",
                    "politique",
                    "politics",
                    "sociologie",
                    "sociology",
                    "droit",
                    "law",
                    "journalisme",
                    "journalism",
                    "féminisme",
                    "feminism",
                    "anthropologie",
                    "anthropology",
                    "éducation",
                    "actualité",
                    "current affairs",
                ],
            },
            "psychology": {
                "folder": "Psychologie",
                "aliases": [
                    "psychologie",
                    "psychology",
                    "psychanalyse",
                    "psychoanalysis",
                    "santé mentale",
                    "mental health",
                ],
            },
            "selfhelp": {
                "folder": "Développement personnel",
                "aliases": [
                    "développement personnel",
                    "self-help",
                    "self help",
                    "personal development",
                    "productivité",
                    "productivity",
                    "bien-être",
                    "wellness",
                    "motivation",
                    "spiritualité",
                    "spirituality",
                    "méditation",
                ],
            },
            "biography": {
                "folder": "Biographies",
                "aliases": [
                    "biographie",
                    "biographies",
                    "biography",
                    "autobiographie",
                    "autobiography",
                    "mémoires",
                    "memoir",
                    "memoirs",
                    "témoignage",
                    "journal intime",
                ],
            },
            "arts": {
                "folder": "Arts & Culture",
                "aliases": [
                    "arts",
                    "art",
                    "musique",
                    "music",
                    "cinéma",
                    "cinema",
                    "film",
                    "photographie",
                    "photography",
                    "architecture",
                    "design",
                    "peinture",
                    "painting",
                    "littérature (essai)",
                    "critique littéraire",
                    "literary criticism",
                    "linguistique",
                    "linguistics",
                    "langues",
                    "languages",
                ],
            },
            "religion": {
                "folder": "Religion",
                "aliases": [
                    "religion",
                    "religions",
                    "théologie",
                    "theology",
                    "spiritualité religieuse",
                    "bible",
                    "christianisme",
                    "islam",
                    "bouddhisme",
                    "buddhism",
                    "judaïsme",
                    "mythologie",
                    "mythology",
                ],
            },
            "health": {
                "folder": "Santé & Sport",
                "aliases": [
                    "santé",
                    "health",
                    "sport",
                    "sports",
                    "fitness",
                    "nutrition",
                    "diététique",
                    "running",
                    "course à pied",
                    "cyclisme",
                    "cycling",
                    "yoga",
                ],
            },
            "cooking": {
                "folder": "Cuisine",
                "aliases": [
                    "cuisine",
                    "cooking",
                    "cookbook",
                    "recettes",
                    "recipes",
                    "gastronomie",
                    "gastronomy",
                    "pâtisserie",
                    "baking",
                    "vin",
                    "wine",
                ],
            },
            "travel": {
                "folder": "Voyages",
                "aliases": [
                    "voyage",
                    "voyages",
                    "travel",
                    "récit de voyage",
                    "travel writing",
                    "guide de voyage",
                    "travel guide",
                    "exploration",
                    "géographie",
                    "geography",
                ],
            },
            "hobbies": {
                "folder": "Loisirs & Pratique",
                "aliases": [
                    "loisirs",
                    "hobbies",
                    "bricolage",
                    "diy",
                    "jardinage",
                    "gardening",
                    "jeux",
                    "games",
                    "crafts",
                    "loisirs créatifs",
                    "parenting",
                    "parentalité",
                    "animaux",
                    "pets",
                ],
            },
        },
    },
    # Folder used for a type when its genre is unknown, or when a genre is too small
    # (organization.min_books_per_genre).
    "misc_genre_folder": {"fiction": "Autres romans", "nonfiction": "Divers"},
}


# "simple" folders (default): ~15 folders. The LLM still chooses among the fine genres above
# (better accuracy), but neighbours it often confuses share a folder (Fantasy / SF / Fantastique,
# Policier / Thriller, Histoire / Société...): the shelf does not depend on a coin flip.
SIMPLE_FOLDERS: dict[str, Any] = {
    "types": {
        "comics": "BD & Manga", "manga": "BD & Manga", "poetry": "Poésie & Théâtre", "theatre": "Poésie & Théâtre",
        "reference": "Référence & Manuels", "textbook": "Référence & Manuels",
    },
    "genres": {
        "fiction": {
            "literary": "Littérature", "historical": "Littérature", "adventure": "Littérature", "romance": "Littérature",
            "fantasy": "Imaginaire", "scifi": "Imaginaire", "horror": "Imaginaire",
            "crime": "Policier & Thriller", "thriller": "Policier & Thriller",
            "youth": "Jeunesse",
        },
        "nonfiction": {
            "history": "Histoire & Société", "society": "Histoire & Société",
            "philosophy": "Philosophie & Spiritualité", "religion": "Philosophie & Spiritualité",
            "science": "Sciences & Techniques", "computing": "Sciences & Techniques",
            "economics": "Économie & Business",
            "psychology": "Psychologie & Développement personnel", "selfhelp": "Psychologie & Développement personnel",
            "health": "Psychologie & Développement personnel",
            "biography": "Biographies & Récits", "travel": "Biographies & Récits",
            "arts": "Arts & Loisirs", "cooking": "Arts & Loisirs", "hobbies": "Arts & Loisirs",
        },
    },
    "misc": {"fiction": "Littérature", "nonfiction": "Essais & Divers"},
}  # fmt: skip

# Fingerprint of the default taxonomy before the folder modes existed: kept so that the analyses
# already cached stay valid (only folder names changed, not the genres the LLM chooses from).
_LEGACY_FINGERPRINT = "b12d2296e79f"


def _core(data: dict[str, Any]) -> str:
    """What the classification depends on: ids, labels (shown to the LLM) and aliases; not the
    grouped folders of the simple mode, which only change the placement."""

    def entry(v: dict[str, Any]) -> list[Any]:
        return [v.get("folder"), v.get("aliases", [])]

    core = {
        "types": {t: entry(v) for t, v in data["types"].items()},
        "genres": {t: {g: entry(v) for g, v in gs.items()} for t, gs in data["genres"].items()},
    }
    return json.dumps(core, sort_keys=True, ensure_ascii=False)


@dataclass
class Taxonomy:
    data: dict[str, Any] = field(default_factory=lambda: copy.deepcopy(DEFAULT_TAXONOMY))
    mode: str = "simple"  # "simple" (~15 folders) | "detailed" (one folder per genre, ~30)

    def __post_init__(self) -> None:
        self._type_alias: dict[str, str] = {}
        self._genre_alias: dict[str, tuple[str, str]] = {}  # alias -> (type, genre)
        for tid, t in self.data["types"].items():
            for a in [tid, t.get("folder") or "", *t.get("aliases", [])]:
                if a:
                    self._type_alias.setdefault(fold(a), tid)
        for tid, genres in self.data["genres"].items():
            for gid, g in genres.items():
                for a in [gid, g.get("folder") or "", *g.get("aliases", [])]:
                    if a:
                        self._genre_alias.setdefault(fold(a), (tid, gid))

    @classmethod
    def from_config(cls, overrides: dict[str, Any] | None, mode: str = "simple") -> "Taxonomy":
        data = copy.deepcopy(DEFAULT_TAXONOMY)
        if overrides:
            _deep_merge(data, overrides)
        return cls(data, mode if mode in ("simple", "detailed") else "simple")

    # ------------------------------------------------------------------ lookup
    @property
    def type_ids(self) -> list[str]:
        return list(self.data["types"].keys())

    def genre_ids(self, type_id: str | None = None) -> list[str]:
        if type_id:
            return list(self.data["genres"].get(type_id, {}).keys())
        return [g for genres in self.data["genres"].values() for g in genres]

    def has_genres(self, type_id: str) -> bool:
        return bool(self.data["genres"].get(type_id))

    # Labels: the fine genre ("Fantasy"), used in the interface and written in the metadata.
    def type_label(self, type_id: str) -> str | None:
        t = self.data["types"].get(type_id)
        return t.get("folder") if t else None

    def genre_label(self, type_id: str, genre_id: str | None) -> str | None:
        if not genre_id:
            return None
        g = self.data["genres"].get(type_id, {}).get(genre_id)
        return g.get("folder") if g else None

    # Folders: depend on the mode ("Imaginaire" for Fantasy, SF and Fantastique in simple mode).
    def type_folder(self, type_id: str) -> str | None:
        label = self.type_label(type_id)
        if label and self.mode == "simple":
            own = self.data["types"][type_id].get("shelf")  # user override of the grouped folder
            return own or SIMPLE_FOLDERS["types"].get(type_id, label)
        return label

    def genre_folder(self, type_id: str, genre_id: str | None) -> str | None:
        label = self.genre_label(type_id, genre_id)
        if label and self.mode == "simple":
            own = self.data["genres"][type_id][genre_id].get("shelf")  # user override
            return own or SIMPLE_FOLDERS["genres"].get(type_id, {}).get(genre_id, label)
        return label

    def misc_folder(self, type_id: str) -> str | None:
        if self.mode == "simple" and type_id in SIMPLE_FOLDERS["misc"]:
            return SIMPLE_FOLDERS["misc"][type_id]
        return self.data.get("misc_genre_folder", {}).get(type_id)

    def shelf(self, type_id: str, genre_id: str | None) -> str | None:
        """The first-level folder a book goes to (genre folder, or type folder for BD, Poésie...)."""
        if self.has_genres(type_id):
            return self.genre_folder(type_id, genre_id) or self.misc_folder(type_id)
        return self.type_folder(type_id)

    def folder_names(self) -> list[str]:
        names: list[str] = []
        for tid in self.type_ids:
            if self.has_genres(tid):
                cand = [self.genre_folder(tid, g) for g in self.genre_ids(tid)] + [self.misc_folder(tid)]
            else:
                cand = [self.type_folder(tid)]
            for n in cand:
                if n and n not in names:
                    names.append(n)
        return names

    def genre_type(self, genre_id: str) -> str | None:
        for tid, genres in self.data["genres"].items():
            if genre_id in genres:
                return tid
        return None

    def resolve_type(self, label: str | None) -> str | None:
        if not label:
            return None
        return self._type_alias.get(fold(label))

    def resolve_genre(self, label: str | None, type_hint: str | None = None) -> tuple[str, str] | None:
        """Map any label ("Space Opera", "polar", "FICTION / Fantasy / Epic") to (type, genre)."""
        if not label:
            return None
        f = fold(label)
        if f in self._genre_alias:
            return self._genre_alias[f]
        # BISAC-like "FICTION / Science Fiction / General" or "Romans > Policier"
        for sep in ("/", ">", "|", ",", ";", " - ", ":"):
            if sep in label:
                parts = [p for p in label.split(sep) if p.strip()]
                for p in reversed(parts):
                    hit = self._genre_alias.get(fold(p))
                    if hit:
                        return hit
        # substring match on long aliases ("roman policier historique" -> crime)
        best: tuple[int, tuple[str, str]] | None = None
        for alias, hit in self._genre_alias.items():
            if len(alias) >= 5 and f"{alias} " in f"{f} " and (best is None or len(alias) > best[0]):
                best = (len(alias), hit)
        return best[1] if best else None

    def labels_for_prompt(self) -> str:
        lines = []
        for tid, t in self.data["types"].items():
            lines.append(f'- type "{tid}" ({t.get("folder") or "inconnu"})')
            for gid, g in self.data["genres"].get(tid, {}).items():
                examples = ", ".join(g.get("aliases", [])[1:4])
                lines.append(f'    - genre "{gid}" = {g["folder"]} (ex. {examples})')
        return "\n".join(lines)

    def fingerprint(self) -> str:
        core = _core(self.data)
        if core == _DEFAULT_CORE:
            return _LEGACY_FINGERPRINT
        return hashlib.sha1(core.encode()).hexdigest()[:12]


_DEFAULT_CORE = _core(DEFAULT_TAXONOMY)


def _deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> None:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
