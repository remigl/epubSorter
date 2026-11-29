# EPUB Librarian

**Gestionnaire de bibliothèque EPUB et PDF 100 % local, réversible et assisté par un modèle de langage local.**

EPUB Librarian prend un dossier rempli d'EPUB et de PDF mal nommés (`978…epub`, `livre_final.epub`, `IMG_3847.epub`,
`Tolkien - LOTR.epub`…), les analyse, détecte les doublons, puis **propose** une bibliothèque propre :

```text
D:\Bibliotheque\
├── Imaginaire\
│   ├── J.R.R. Tolkien\
│   │   ├── La Communauté de l'Anneau.epub
│   │   └── Les Deux Tours.epub
│   └── Isaac Asimov\
│       └── Fondation.epub
├── Littérature\
│   └── Fiodor Dostoïevski\     ← aussi les livres signés « Fyodor Dostoevsky », « Dostojewski »…
│       └── Crime et Châtiment.pdf
├── Policier & Thriller\
├── Histoire & Société\
├── Doublons\        ← copies en double (jamais supprimées)
└── A Trier\         ← livres que le programme n'a pas su identifier avec assez de confiance
```

Rien n'est déplacé avant votre validation, rien n'est jamais supprimé ni écrasé, et chaque organisation
peut être annulée.

---

## Métadonnées corrigées dans les fichiers

Au moment d'appliquer, chaque livre rangé reçoit des métadonnées propres : titre, auteur(s) « Prénom Nom » (avec la
forme de tri « Nom, Prénom » pour les liseuses), série et numéro (si fiables), langue manquante, genre ajouté aux
sujets, ISBN manquant. Les livres « A Trier », les doublons et les fichiers déjà corrects ne sont pas touchés.
L'aperçu indique pour chaque livre ce qui sera corrigé.

- **EPUB** : seule la fiche de métadonnées (OPF) est remplacée ; l'archive est reconstruite dans un fichier
  temporaire, chaque chapitre, image et police est vérifié identique (CRC), puis le fichier est remplacé
  atomiquement. EPUB protégés par DRM : non modifiés.
- **PDF** : mise à jour *incrémentale* (Info + XMP ajoutés à la fin du fichier) : les octets d'origine ne sont
  jamais modifiés. PDF chiffrés ou signés numériquement : non modifiés.
- **Annulation** : « Annuler la dernière organisation » remet aussi les métadonnées d'origine — PDF identique à
  l'octet près ; EPUB avec sa fiche OPF d'origine et un contenu identique (seule la compression ZIP peut différer).
- Le cache est conservé : un fichier corrigé n'est pas réanalysé par le LLM.
- Désactivable : *Réglages → Sécurité* (`metadata.write_on_apply`) ou `organize --no-metadata`.

## Onglet « Ma bibliothèque » : consulter, corriger, ranger

Le deuxième onglet montre la bibliothèque organisée telle qu'elle est sur le disque :

- **Arborescence** à gauche (genres, puis auteurs, avec le nombre de livres), **liste** au centre (titre,
  auteur, genre, série, tome, format, emplacement), recherche, tri par colonne.
- **Colonne État** : « ✓ À sa place », ou « → Dossier » quand les règles actuelles rangeraient le livre ailleurs
  (après un changement de réglage, par exemple). « Réorganiser toute la bibliothèque… » calcule alors le
  rangement complet et l'affiche dans l'onglet Organisation pour validation, comme d'habitude.
- **Corriger** à droite : titre, auteur(s), type, genre, série, tome, langue, ISBN. Avec plusieurs livres
  sélectionnés, seuls les champs que vous modifiez changent (ex. donner la même série à 5 tomes).
- **Enregistrer** (Ctrl+S) : en arrière-plan, les métadonnées sont écrites dans le fichier (EPUB et PDF, avec
  les mêmes vérifications qu'à l'organisation) et le livre est déplacé là où vos changements le rangent. Suivent
  aussi les livres qui en dépendent : les autres tomes de la série, les autres livres d'un auteur renommé
  (case « Renommer cet auteur dans toute la bibliothèque »). Les dossiers vidés sont supprimés (jamais un
  livre). Vous pouvez continuer à corriger pendant ce temps : les corrections s'enchaînent.
- Chaque enregistrement est un lot du journal : **annulable** depuis l'onglet Historique (fichiers remis à
  leur place, métadonnées d'origine restaurées).
- Rien n'est réanalysé par le LLM : l'onglet relit le cache, et vos corrections sont conservées.

## Peu de dossiers, des genres stables

Par défaut, les livres sont rangés dans une quinzaine de grands dossiers seulement :

| Dossier | Genres regroupés |
|---|---|
| Littérature | littérature générale, historique, aventure, romance (et romans non classés) |
| Imaginaire | fantasy, science-fiction, fantastique / horreur |
| Policier & Thriller | policier, thriller |
| Jeunesse | jeunesse |
| Histoire & Société | histoire, société / politique |
| Philosophie & Spiritualité | philosophie, religion |
| Sciences & Techniques | sciences, informatique |
| Économie & Business | économie, business |
| Psychologie & Développement personnel | psychologie, développement personnel, santé |
| Biographies & Récits | biographies, voyages |
| Arts & Loisirs | arts, cuisine, loisirs |
| Essais & Divers | essais non classés |
| BD & Manga · Poésie & Théâtre · Référence & Manuels | types sans genre |

Le modèle continue d'identifier le genre précis (« Fantasy », « Thriller »…) : il est affiché dans l'aperçu, écrit
dans les métadonnées du fichier et sert à la recherche, mais une hésitation entre deux genres voisins (Fantasy ou
Science-Fiction, Policier ou Thriller) ne change plus le dossier. Les analyses déjà faites restent valables : passer
d'un mode à l'autre ne relance pas le LLM.

Deux garde-fous rendent l'attribution plus robuste :

- les tomes d'une même série votent **par dossier** (voir ci-dessous) ;
- un livre isolé dont le genre contredit presque tous les autres livres de son auteur (au moins 3 autres livres,
  80 % dans le même dossier) rejoint ce dossier, sauf si son genre est quasi certain (≥ 97 %) ou que vous l'avez
  choisi. Une note l'indique dans l'aperçu. Désactivable : `organization.author_genre_consistency`.

Pour retrouver un dossier par genre (Fantasy, Science-Fiction, Policier, Thriller… ~30 dossiers) : *Réglages →
Organisation → Dossiers de genre → Détaillés* (`organization.genre_folders: detailed`). Un dossier regroupé peut être
renommé dans `taxonomy` avec la clé `shelf` (ex. `genres: {fiction: {fantasy: {shelf: "Fantasy"}}}`).

Dans la liste, valider ou corriger un livre ne réordonne plus rien : le tri choisi est conservé, le livre validé
reste à sa place et le suivant est sélectionné. Le tri se refait quand vous cliquez sur un en-tête de colonne.

## Séries : les tomes restent ensemble

Le modèle analyse chaque fichier séparément et peut hésiter entre deux genres pour les tomes d'une même œuvre. Les
livres d'une même série (ou de même titre et même auteur) vont tous dans le dossier choisi par le groupe : vote pondéré
par la confiance sur les dossiers (des tomes « Fantasy » et « Science-Fiction » sont déjà ensemble dans « Imaginaire »
et ne sont pas modifiés), votre choix l'emporte toujours. Les tomes sans métadonnées de série (« 01 - Watchmen.epub ») sont
reconnus grâce aux numéros des titres et des noms de fichiers (« Les possédés » + « Les possédés II »,
« 01 - Watchmen »…) : `Les possédés 01.pdf`, `Les possédés 02.pdf`, et la série est écrite dans les métadonnées.
En cas d'hésitation, les autres livres de l'auteur départagent. Deux tomes d'une même œuvre ne sont jamais
considérés comme des doublons, même s'ils partagent un ISBN ; « Richard II » / « Richard III » restent des titres.
Désactivable : `organization.keep_volumes_together`.

## Quitter, réinstaller, mettre à jour

Tout ce qui a été analysé, corrigé et coché est conservé dans le dossier de données de l'utilisateur
(`%APPDATA%\EPUBLibrarian` : `library.sqlite3`, `config.yaml`, `logs\`), pas dans le dossier du programme. Quitter,
réinstaller ou passer à une nouvelle version ne fait rien perdre ; une analyse interrompue reprend où elle s'était
arrêtée. Le cache est lié au contenu des fichiers (empreinte) : déplacer ou renommer un livre ne le fait pas
réanalyser ; changer de modèle LLM, oui.

## Un auteur = un dossier

Les livres d'un même auteur ne sont pas toujours signés de la même façon (« Fiodor Dostoïevski »,
« Fédor Dostoievski », « Fyodor Dostoevsky », « Dostojewski »…). Au moment de proposer le rangement, l'app regroupe
ces variantes (translittérations, accents, initiales, patronyme) et utilise **l'orthographe la plus fréquente dans
votre bibliothèque**. Les personnes différentes qui partagent un nom restent séparées grâce au prénom
(« Brontë, Charlotte » / « Brontë, Emily », « Dumas, Alexandre » / « Dumas, Alexandre, fils »).

- Pour imposer un nom : sélectionnez un livre, corrigez l'auteur, gardez « Utiliser ce nom pour tous les livres de
  cet auteur » coché. Le choix est mémorisé.
- Liste des regroupements : menu *Bibliothèque → Auteurs unifiés…*, ou `epub-librarian authors D:\Livres`
  (`--rename "Dostoevsky, Fyodor" "Dostoïevski, Fiodor"` pour renommer en ligne de commande).
- Désactivable : *Réglages → Organisation* (`organization.unify_authors`). Les EPUB ne sont jamais modifiés.

## PDF

Les PDF sont rangés dans la même arborescence que les EPUB, avec le même nommage (l'extension `.pdf` est conservée).
Un livre présent en EPUB et en PDF donne deux fichiers de même nom dans le dossier de l'auteur.

- Lecture en lecture seule via `pypdf` : titre, auteur, mots-clés, langue, signets (table des matières), nombre de
  pages, texte des premières pages (ISBN, langue) et de pages réparties dans le document pour les niveaux 2 et 3.
- Les métadonnées des PDF sont souvent fausses (« Microsoft Word - doc1.doc », auteur « Administrator ») : elles
  sont filtrées et pèsent moins que celles d'un EPUB ; le LLM s'appuie davantage sur le texte.
- **PDF scannés** (images sans texte) : classés d'après les métadonnées et le nom de fichier, sinon `A Trier`.
  La reconnaissance de caractères (OCR) n'est pas incluse.
- **PDF protégés par un mot de passe** : laissés en place (signalés en erreur). Ceux qui n'ont qu'un mot de passe
  « propriétaire » s'ouvrent normalement.
- **Même livre en EPUB et en PDF** : signalé « même livre, autre format » ; les deux sont conservés par défaut
  (onglet Doublons pour choisir).
- Formats analysés : *Réglages → Organisation → Formats analysés*, `library.formats` dans la configuration, ou
  `--formats epub,pdf` en ligne de commande.

## Sommaire

1. [Garanties](#garanties)
2. [Installation](#installation)
3. [Configurer le modèle local (Ollama, llama.cpp, LM Studio)](#configurer-le-modèle-local)
4. [Utilisation — interface graphique](#utilisation--interface-graphique)
5. [Utilisation — ligne de commande](#utilisation--ligne-de-commande)
6. [Comment les décisions sont prises](#comment-les-décisions-sont-prises)
7. [Configuration](#configuration)
8. [Architecture](#architecture)
9. [Créer l'exécutable Windows](#créer-lexécutable-windows)
10. [Tests](#tests)
11. [Feuille de route](#feuille-de-route)

---

## Garanties

| Priorité | Ce que fait le code |
|---|---|
| **Ne jamais perdre de livre** | Aucune suppression d'EPUB. Les déplacements utilisent des primitives atomiques « sans remplacement » (`rename` Windows / `link`+`unlink` POSIX) : une destination existante n'est **jamais** écrasée, même en cas de course. Entre deux disques : copie dans un fichier temporaire, `fsync`, vérification SHA-256, publication, puis seulement suppression de la source. Toute erreur laisse la source intacte. |
| **100 % local** | Le client HTTP n'accepte que `localhost` / `127.0.0.0/8` / `::1` (réseau local seulement si vous l'autorisez, Internet jamais). Les proxys système sont ignorés. Pas de télémétrie, pas d'API cloud. Badge **● LOCAL ONLY** dans l'interface. |
| **Réversible** | Chaque opération est journalisée *avant* d'être exécutée (SQLite + fichier `.epub-librarian/journal/*.jsonl` dans la bibliothèque, `fsync`). « Annuler la dernière organisation » remet chaque fichier à sa place. Après un plantage, les opérations interrompues sont réconciliées au démarrage. |
| **Simulation obligatoire** | Analyse → aperçu AVANT / APRÈS → validation → application. |
| **EPUB intacts** | Les EPUB sont lus en lecture seule ; les métadonnées internes ne sont jamais modifiées. Vos corrections sont stockées dans la base. |
| **LLM sous contrôle** | Le modèle ne touche jamais aux fichiers : il renvoie un JSON validé par schéma, qui n'est qu'*une* source parmi d'autres dans une décision déterministe. |

---

## Installation

### Version Windows (sans Python)

Téléchargez depuis les *Releases* GitHub (ou les artefacts de la CI) :

- `EPUBLibrarian-Setup-<version>.exe` : installateur (sans droits administrateur), ou
- `EPUBLibrarian-<version>-windows-portable.zip` : à décompresser, puis lancer `EPUBLibrarian.exe`.

Le dossier contient aussi `epub-librarian.exe`, la ligne de commande.

### Depuis les sources (Windows, Linux, macOS)

```bash
git clone https://github.com/remigl/epubSorter.git
cd epubSorter
python -m venv .venv
# Windows : .venv\Scripts\activate      Linux/macOS : source .venv/bin/activate
pip install -e ".[gui]"

python main.py                 # interface graphique
python main.py --help          # ligne de commande
```

Python ≥ 3.10. Dépendances : `lxml`, `PyYAML`, `jsonschema`, `pypdf` (+ `PySide6` pour l'interface).

Pour essayer sans toucher à vos livres :

```bash
python main.py demo C:\Temp\demo-livres     # crée ~25 EPUB et PDF synthétiques volontairement mal rangés
```

---

## Configurer le modèle local

EPUB Librarian fonctionne **sans** LLM (métadonnées + heuristiques : la plupart des livres finissent « à vérifier »),
mais un modèle local améliore nettement le classement des livres mal nommés.

### Ollama (recommandé)

1. Installez Ollama : <https://ollama.com/download>
2. Téléchargez un modèle « instruct » de 7–9 milliards de paramètres, par exemple :
   ```bash
   ollama pull qwen2.5:7b
   # ou : ollama pull llama3.1:8b
   ```
   Avec 8 Go de VRAM, un modèle 7–8B quantifié (Q4, par défaut dans Ollama) tient entièrement sur la carte.
3. Dans **Réglages → Modèle local** : fournisseur *Ollama*, cliquez sur *Rafraîchir la liste*, choisissez le modèle,
   puis *Tester la connexion*. Adresse par défaut : `http://127.0.0.1:11434`.

En ligne de commande : `epub-librarian llm diagnose --provider ollama --model qwen2.5:7b`.

### llama.cpp

```bash
llama-server -m models/qwen2.5-7b-instruct-q4_k_m.gguf --port 8080 -c 8192
```

Fournisseur *llama.cpp*, adresse `http://127.0.0.1:8080`. Les builds **Vulkan** de llama.cpp fonctionnent avec la
plupart des GPU, y compris AMD Radeon.

### LM Studio

Chargez un modèle, démarrez le serveur local (onglet *Developer*), fournisseur *LM Studio*, adresse
`http://127.0.0.1:1234`.

### Réglages utiles

| Réglage | Défaut | Effet |
|---|---|---|
| Température | 0.1 | Réponses stables et reproductibles |
| Contexte | automatique (4096) | **Fixe** pour toute la session : changer de taille ferait recharger le modèle sur le GPU. Les extraits sont raccourcis pour tenir dedans. |
| Requêtes simultanées | 1 | Augmentez si votre machine le permet |
| Délai max. | 180 s | Au-delà, le livre est classé sur ses métadonnées |

Si le serveur ne répond pas (3 échecs de suite), le LLM est désactivé pour la session et l'analyse continue avec les
métadonnées : rien ne bloque. Ces livres seront réanalysés avec le LLM au lancement suivant.

### Dépannage : « HTTP 500 … connection was forcibly closed »

Ce message vient d'Ollama : le processus qui exécute le modèle s'est arrêté (pilote GPU, mémoire vidéo, carte mal
prise en charge) ou le modèle n'a pas supporté la contrainte JSON. L'app relance automatiquement la requête deux fois,
puis passe aux métadonnées. Pour trouver la cause :

- **Réglages → Modèle local → Diagnostic complet…**, ou en ligne de commande `epub-librarian llm diagnose` ;
- le diagnostic teste : serveur, modèle, réponse simple sans JSON, mode JSON, schéma strict, prompt long ;
  il affiche les lignes utiles du journal Ollama (`%LOCALAPPDATA%\Ollama\server.log`) et recommande un réglage ;
- **plante même sans JSON** → problème GPU/moteur : `ollama run <modèle> "bonjour"`, pilote graphique à jour,
  modèle plus petit (`qwen2.5:3b`), ou LM Studio (moteur Vulkan) ;
- **plante seulement avec le schéma** → *Sortie structurée : JSON simple* (le diagnostic peut l'appliquer) ;
- **plante seulement sur les longs prompts** → réduire la taille des extraits ou fixer le contexte à 4096 ;
- **`ErrorOutOfDeviceMemory` / `out-of-memory` dans le journal** → mémoire vidéo saturée : laissez le contexte sur
  « Automatique », fermez les applications qui utilisent le GPU, ou prenez un modèle plus petit (`qwen2.5:3b`).

---

## Utilisation — interface graphique

1. **Dossier source** : bouton *Parcourir* ou glisser-déposer d'un dossier sur la fenêtre.
2. **Bibliothèque** : dossier de destination (par défaut `…\Bibliotheque` à côté de la source).
3. **Analyser (F5)** : lecture, empreintes, métadonnées, classification, doublons. Une 2ᵉ analyse ne refait que ce qui
   a changé (cache par empreinte SHA-256).
4. **Vérifier** : filtres *Haute / À vérifier / Inconnus / Doublons / Erreurs / Cochés*, recherche, panneau de
   validation avec couverture, champs détectés, confiance par champ, destination et nom proposés.
5. **Corriger** si besoin (titre, auteurs, série, tome, type, genre) puis *Valider* (V) ou *Enregistrer et valider*
   (Ctrl+S) : valider confirme ce qui est affiché, champ par champ. Même un livre « Inconnu » reçoit alors sa vraie
   destination au lieu de « A Trier ». La décision est mémorisée.
6. **Doublons** : pour chaque groupe — *Conserver tous*, *Choisir le meilleur ★* (les autres vont dans `Doublons\`),
   *Ignorer*.
7. **Appliquer N modifications** : confirmation, puis déplacement sécurisé avec barre de progression.
8. **Historique** : *Annuler la dernière organisation* ou un lot précis.

### Raccourcis clavier (liste)

| Touche | Action |
|---|---|
| `V` / `Entrée` | Valider et passer au suivant |
| `I` / `Suppr` | Ignorer et passer au suivant |
| `Espace` | Cocher / décocher la sélection |
| `E` (ou double-clic) | Modifier (focus sur le titre) |
| `J` / `K` | Suivant / précédent |
| `Ctrl+S` | Enregistrer la correction |
| `Ctrl+F` | Rechercher |
| `Ctrl+1…4` | Filtres : tout, à vérifier, inconnus, doublons |
| `F5` | Analyser |

Par défaut, seules les décisions de **haute confiance** sont pré-cochées. Les livres « à vérifier » attendent votre
validation ; les inconnus sont proposés dans `A Trier` mais non cochés.

---

## Utilisation — ligne de commande

La CLI utilise exactement le même moteur (`LibraryService`) que l'interface.

```bash
epub-librarian scan "D:\Livres"                                   # inventaire, empreintes, doublons exacts
epub-librarian analyze "D:\Livres" [--json] [--force]             # classification
epub-librarian preview "D:\Livres" -d "D:\Bibliotheque"           # AVANT / APRÈS, rien n'est modifié
epub-librarian preview "D:\Livres" -d "D:\Bibliotheque" --format csv -o apercu.csv
epub-librarian organize "D:\Livres" --destination "D:\Bibliotheque"            # haute confiance seulement
epub-librarian organize "D:\Livres" -d "D:\Bibliotheque" --include-review --include-low --move-duplicates
epub-librarian undo                                               # annule la dernière organisation
epub-librarian history
epub-librarian duplicates "D:\Livres"
epub-librarian config show | path | init | set confidence.automatic 0.92
epub-librarian llm models | diagnose [--apply]
```

Options globales : `--provider ollama|llamacpp|lmstudio|none`, `--model`, `--no-llm`, `--formats epub,pdf`, `--config`, `--db`,
`--copy` (copier au lieu de déplacer), `-v`, `-q`. Sans `--yes`, `organize` demande confirmation.

---

## Comment les décisions sont prises

```text
EPUB ─► extraction (zip/OPF/NCX/nav, lecture seule)
     ─► normalisation (auteurs « Nom, Prénom », titres, séries, ISBN, langue)
     ─► candidats déterministes : métadonnées, nom de fichier, sujets, ISBN
     ─► LLM local (si utile) ─ niveau 1 : métadonnées
                             ─ niveau 2 : + extraits (début, passages à 25/50/75 %, débuts de chapitres)
                             ─ niveau 3 : + notes prises sur l'ensemble du texte (si toujours incertain)
     ─► fusion déterministe + score de confiance par champ
     ─► taxonomie contrôlée ─► chemin et nom (déterministes)
     ─► aperçu ─► validation ─► déplacement sécurisé ─► journal
```

- **Le LLM n'est consulté que si nécessaire.** Hash identique → aucune réanalyse. Métadonnées concluantes → pas
  d'appel. Même livre dans un autre fichier (EPUB + PDF, autre copie : même ISBN, ou même titre + auteur + langue)
  → le résultat de la première analyse est repris. Les réponses du modèle sont mises en cache.
- **Réponse compacte** : le modèle ne renvoie que les champs utiles (≈ 1/3 de texte généré en moins), ce qui laisse
  aussi plus de place aux extraits du livre dans le contexte. Fin d'analyse : nombre de livres passés par le LLM et
  temps moyen par livre.
- **Sortie structurée stricte** : JSON Schema (avec *structured outputs* Ollama / `response_format` OpenAI-compatible),
  puis réparation automatique (blocs de code, virgules en trop, guillemets…), puis 2ᵉ requête avec la liste des
  erreurs, puis repli sur les métadonnées, puis `A Trier`.
- **Fusion** : chaque source propose une valeur avec une confiance ; les sources concordantes se renforcent
  (noisy-OR), les discordantes pénalisent (un nom de fichier poubelle pèse peu). La confiance accordée au LLM est
  plafonnée (`analysis.llm_trust`). La confiance finale est dominée par le champ le plus faible
  (titre, auteur, type, genre).
- **Seuils** : ≥ 0,90 haute confiance (pré-cochée) · 0,70–0,89 à vérifier · < 0,70 `A Trier`, jamais déplacé
  automatiquement. Numéro de tome utilisé seulement si sa confiance ≥ 0,80 ; série si ≥ 0,70.
- **Taxonomie contrôlée** : ~10 types, 10 genres de fiction, 15 sujets de non-fiction. Les sous-genres
  (*Cyberpunk, Space Opera, Dystopie, Uchronie…*) sont des alias rattachés à un genre parent : ils ne créent jamais de
  dossier. Arborescence par défaut : **Genre / Auteur / fichier** (le niveau Fiction / Non-Fiction et les dossiers de
  série sont optionnels). Poésie, Théâtre, BD, Manga… servent directement de « genre ».
- **Doublons** : exacts (SHA-256), même ISBN, même titre + même auteur, titres très proches, traductions (titre
  original fourni par le LLM, ou langue différente). Les tomes différents d'une série ne sont jamais des doublons.
  La « meilleure » copie est choisie selon EPUB 3, couverture, ISBN, description, taille, déjà rangée…
- **Noms Windows** : caractères `< > : " / \ | ? *` remplacés, noms réservés (`CON`, `NUL`, `COM1`…) préfixés,
  points/espaces finaux retirés (Windows ne les autorise pas en fin de nom),
  longueur du nom et du chemin limitées (240 caractères par défaut), collisions suffixées ` (2)`.

---

## Configuration

Fichier YAML modifiable depuis l'interface (*Réglages*) ou `epub-librarian config set`.
Emplacement : `%APPDATA%\EPUBLibrarian\config.yaml` (Windows), `~/.config/epub-librarian/config.yaml` (Linux),
avec la base `library.sqlite3` et les journaux `logs/`. Variable `EPUB_LIBRARIAN_HOME` pour un autre dossier.

```yaml
library:
  source_directory: ""
  destination_directory: ""
  formats: [epub, pdf]
organization:
  max_depth: 2                 # Genre / Auteur
  group_by_type: false         # true : ajoute Fiction / Non-Fiction au-dessus des genres
  group_by_genre: true
  group_by_author: true
  group_by_series: false       # dossier de série (augmenter max_depth)
  unify_authors: true          # un seul dossier par auteur, quelle que soit l'orthographe
  genre_folders: simple        # simple : ~15 grands dossiers · detailed : un dossier par genre (~30)
  author_genre_consistency: true  # un livre isolé suit le dossier de presque tous les livres de son auteur
  keep_volumes_together: true  # les tomes d'une série vont dans le même dossier
  min_books_per_genre: 1       # >1 : fusionne les petits dossiers dans « Littérature » / « Essais & Divers »
  mode: move                   # move | copy
  unsorted_folder: A Trier
  duplicates_folder: Doublons
naming:
  template: "{title}"            # nom du fichier = titre seul (ex. "{series_number} - {title}" possible)
  series_template: "{title}"
  series_folder_template: "{title}"
  author_format: first_last      # "Fiodor Dostoïevski" ; last_first = "Dostoïevski, Fiodor"
  number_padding: 2
  max_filename_length: 150
  max_path_length: 240
confidence:
  automatic: 0.90
  review: 0.70
  series: 0.70
  series_number: 0.80
analysis:
  level2_enabled: true
  level3_enabled: true
  sample_chars: 6000
  skip_llm_when_metadata_sufficient: true
  llm_trust: 0.95
llm:
  provider: ollama             # ollama | llamacpp | lmstudio | none
  base_url: ""                 # vide = http://127.0.0.1:<port par défaut>
  model: ""
  temperature: 0.1
  context: 0                   # 0 = automatique
  concurrency: 1
  structured_output: schema    # schema | json | off
  allow_lan: false
metadata:
  write_on_apply: true         # corrige les métadonnées des livres rangés (annulable)
  add_genre_subject: true
safety:
  never_delete: true           # imposé, non désactivable
  require_confirmation: true
  create_backup_log: true
taxonomy: {}                   # surcharges, ex. {genres: {fiction: {fantasy: {folder: "Fantastique"}}}}
```

---

## Architecture

```text
epubSorter/
├── epub_librarian/
│   ├── gui/          PySide6 : fenêtre, tableau, validation, doublons, historique, réglages, thèmes
│   ├── core/         services applicatifs (moteur commun GUI/CLI), modèles, scan, logs, chemins
│   ├── epub/         lecteur EPUB sûr, texte, échantillons, générateur d'EPUB synthétiques
│   ├── pdf/          lecteur PDF (pypdf), échantillons, générateur de PDF synthétiques
│   ├── formats.py    point d'entrée unique par format (EPUB / PDF)
│   ├── metadata/     auteurs, titres, séries, ISBN, langue, analyse des noms de fichiers
│   ├── classifier/   taxonomie, heuristiques, fusion de confiance, moteur multi-niveaux
│   ├── llm/          interface LocalLLMProvider, Ollama, llama.cpp, LM Studio, schéma, réparation, garde « local »
│   ├── organizer/    nommage, nettoyage Windows, planificateur (aperçu)
│   ├── duplicates/   doublons exacts / probables / traductions, choix de la meilleure copie
│   ├── filesystem/   déplacements atomiques sans écrasement, journal JSONL, empreintes
│   ├── database/     SQLite : files, books, authors, series, analysis, batches, operations, settings, embeddings
│   ├── config/       configuration YAML
│   ├── search/       recherche sémantique locale (V2, désactivée par défaut)
│   └── cli.py        ligne de commande
├── tests/            ~230 tests + fixtures EPUB synthétiques
├── build/            PyInstaller (spec, points d'entrée, scripts)
├── installer/        Inno Setup
├── resources/        icône
├── models/           (vos fichiers .gguf éventuels, non versionnés)
├── release/          sorties de build (non versionnées)
├── main.py
└── pyproject.toml
```

Couches strictement séparées : **UI** (gui, cli) → **services** (`core/services.py`) → **domaine** (metadata,
classifier, duplicates, organizer) → **infrastructure** (epub, llm, filesystem, database). Le domaine n'importe jamais
l'interface ; ajouter un fournisseur LLM = une classe qui implémente `LocalLLMProvider.analyze()`.

> Le paquet s'appelle `epub_librarian/` (plutôt qu'un paquet générique `app/`) pour pouvoir être installé avec `pip`
> sans conflit de nom ; les sous-modules suivent l'arborescence demandée.

---

## Créer l'exécutable Windows

Automatique : la CI GitHub Actions (`.github/workflows/ci.yml`) lance les tests sous Windows et Linux, construit
`EPUBLibrarian.exe`, le teste (CLI : démo → aperçu → organisation → annulation ; GUI : démarrage), puis publie
l'archive portable et l'installateur en artefacts — et dans une *Release* pour chaque tag `v*`.

Manuellement, sous Windows :

```powershell
powershell -ExecutionPolicy Bypass -File build\build_windows.ps1
```

ou :

```bash
pip install -e ".[build]"
python build/build.py
```

Résultat dans `release/` :

- `dist/EPUBLibrarian/EPUBLibrarian.exe` (fenêtre, sans terminal) et `epub-librarian.exe` (CLI) ;
- `EPUBLibrarian-<version>-windows-portable.zip` ;
- `EPUBLibrarian-Setup-<version>.exe` si [Inno Setup 6](https://jrsoftware.org/isinfo.php) est installé.

---

## Tests

```bash
pip install -e ".[dev,gui]"
pytest -q                       # tout (dont 2 000 EPUB synthétiques et l'interface en mode offscreen)
pytest -q -m "not slow"         # sans le test de volume
python tests/fixtures/make_fixtures.py   # régénère les EPUB de tests/fixtures/epub
```

Couverture : EPUB valides / corrompus / tronqués / sans métadonnées / sans titre / sans auteur / entités XML
(XXE) / zip bombs, caractères spéciaux et noms Windows interdits, chemins trop longs, séries, doublons, fichiers
identiques, déplacement interrompu (copie, `fsync`, `rename`, `unlink`), destination existante, course à la
création, JSON invalide du LLM, LLM indisponible, modèle très lent, fournisseurs HTTP réels contre de faux serveurs
locaux, garde de confidentialité, cache, reprise après plantage, annulation, CLI de bout en bout, interface
(parcours complet en offscreen), plusieurs milliers de fichiers.

---

## Feuille de route

- **V1 (cette version)** : scan, extraction, métadonnées, empreintes, doublons, LLM local multi-niveaux,
  classification, proposition de dossier, renommage, aperçu, validation, déplacement sûr, journal + annulation,
  SQLite, interface PySide6, CLI, exécutable Windows.
- **V2** : recherche sémantique (base posée : `epub-librarian search`, embeddings Ollama stockés en SQLite),
  règles personnalisées, statistiques, séries avancées (complétude, tomes manquants).
- **V3** : bibliothèque virtuelle, recommandations, enrichissement des métadonnées (écriture dans l'EPUB, sur
  demande explicite), autres fournisseurs LLM.

## Licence

MIT — voir [LICENSE](LICENSE).
