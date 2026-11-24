# Architecture du code

*[English](architecture.md) · Français*

Ce document décrit l'état de la v1 : le format des données (#3), le stockage et l'API (#4), et l'indexation (#5). Le lecteur web (#7), la détection automatique (#6) et l'éditeur (#8) viendront ensuite.

## Vue d'ensemble

```
                      ┌─────────────────────────── Plugin (Jellyfin.Plugin.MusicExtender) ───────────────────────────┐
                      │                                                                                              │
 jellyfin-web ──HTTP──┼─► Api/LoopsController ──┐                                                                    │
 (plus tard #7)       │                          ├─► LoopIndexer ──► Formats/LoopFileReader ──► fichier audio (lecture)│
 Tableau de bord ─────┼─► Tasks/IndexLoopsTask ──┘        │               ├─ LoopDocument   (tag LOOPS, .loops.json)  │
 (tâches planifiées)  │                                   │               └─ LegacyLoopTags (LOOPSTART/LOOPLENGTH…)    │
                      │                                   ▼                                                          │
                      │                          Storage/ILoopStore ──► JsonLoopStore ──► /config/data/musicextender/  │
                      │                                                                         loops.json             │
                      └──────────────────────────────────────────────────────────────────────────────────────────────┘
```

**Le plugin lit les fichiers audio, mais ne les modifie jamais** (voir le principe de #6). Tout ce qui est créé dans Jellyfin va dans le stockage du plugin.

## Les dossiers

### `Loops/` : le modèle
Les données manipulées partout, sans aucune dépendance à Jellyfin.

| Fichier | Rôle |
|---|---|
| `LoopPoint.cs` | Une boucle : `Start`/`End` en échantillons, `XfadeMs`, `Source` (manual/auto), `Score`, `IsDefault`, `Origin`. |
| `TrackLoops.cs` | Tout ce qui est stocké pour un morceau : chemin, dates des fichiers, fréquence, **deux listes de boucles** (`FileLoops` lues dans le fichier, `DatabaseLoops` créées dans Jellyfin) et les avertissements. `GetEffectiveLoops()` fusionne les deux listes. |
| `LoopEnums.cs` | `LoopSource` (manual/auto), `LoopOrigin` (file/database), `LoopFileSource` (sidecar/tag JSON/tags historiques). |

**Pourquoi deux listes ?** La réindexation d'un fichier remplace `FileLoops`, mais ne touche **jamais** `DatabaseLoops`. Une boucle créée dans Jellyfin avec le même `Id` qu'une boucle du fichier la **remplace** à l'affichage : c'est ainsi qu'on « corrige » une boucle d'un fichier sans modifier ce fichier.

### `Formats/` : la lecture des fichiers
Elle applique la spécification [loop-format.md](loop-format.fra.md).

| Fichier | Rôle |
|---|---|
| `LoopFileReader.cs` | Point d'entrée. Lit le fichier avec **ATL** (fourni par Jellyfin), puis cherche les boucles dans l'ordre : fichier compagnon, puis tag `LOOPS`, puis tags historiques. Valide les boucles (pas de fin au-delà de la durée du fichier). |
| `LoopDocument.cs` | Lit le document JSON (tag `LOOPS` et `.loops.json`). Gère la version et **remet les positions à l'échelle** si le document a été écrit pour une autre fréquence. |
| `LegacyLoopTags.cs` | Lit `LOOPSTART`/`LOOP_START`, `LOOPLENGTH`/`LOOP_LENGTH`, `LOOPEND`/`LOOP_END`. Un entier est un nombre d'échantillons, un décimal est une durée en secondes. |
| `AudioInfo.cs` | La fréquence et la durée connues par Jellyfin (voir plus bas). |
| `LoopFileContent.cs` | Le résultat d'une lecture. |

ATL présente les tags personnalisés sous le même nom quel que soit le format (Vorbis comments, `TXXX` du MP3, atomes iTunes du M4A). Un seul code de lecture suffit donc pour tous les formats. Ça a été vérifié sur les fichiers de test.

**La fréquence d'échantillonnage et la durée viennent en priorité de Jellyfin** (`AudioInfo`, issu de l'analyse ffprobe faite au scan de la bibliothèque), et ATL ne sert qu'en secours. ATL renvoie en effet une fréquence de 0 pour certains vrais fichiers ALAC `.m4a` (constaté sur l'album *Persona 5 Scramble*), dont l'en-tête MP4 stocke la fréquence comme un simple entier au lieu d'une valeur en virgule fixe 16.16, alors que ffprobe décode les fichiers exactement comme la lecture.

### `Storage/` : le stockage
| Fichier | Rôle |
|---|---|
| `ILoopStore.cs` | L'interface du stockage. Le reste du code ne dépend que d'elle. |
| `JsonLoopStore.cs` | Implémentation v1 : tout en mémoire, enregistré dans **un fichier JSON** (`<données Jellyfin>/musicextender/loops.json`). L'écriture passe par un fichier temporaire, pour qu'un arrêt brutal ne laisse jamais un fichier à moitié écrit. Un fichier illisible est mis de côté (`.corrupt-…`) au lieu d'être écrasé. |

Le fichier JSON suffit pour des dizaines de milliers de morceaux et ne demande aucune dépendance. Si besoin, on pourra le remplacer par du SQLite (également fourni par Jellyfin) en écrivant une autre implémentation d'`ILoopStore`.

### `LoopIndexer.cs` : le service central
L'API et la tâche planifiée passent toutes les deux par lui.
- `GetOrIndex(itemId, path, audioInfo)` : renvoie les boucles d'un morceau. Il relit le fichier **seulement si** le fichier audio ou son fichier compagnon a changé (dates de modification). L'API fonctionne donc même avant le premier passage de la tâche. Les informations audio de Jellyfin ne sont demandées que lorsqu'un fichier est réellement relu.
- `IndexAllAsync(...)` : parcourt tous les morceaux des bibliothèques. Il est incrémental, et enregistre le stockage tous les 500 fichiers lus.
- **Il rattache les boucles par le chemin du fichier** : si l'identifiant Jellyfin d'un morceau change (bibliothèque reconstruite), les boucles sont retrouvées par le chemin et rattachées au nouvel identifiant (voir #4).
- **Il répare les entrées stockées sans fréquence d'échantillonnage** dès que Jellyfin peut la fournir.
- `UpsertDatabaseLoop` / `RemoveDatabaseLoop` : les écritures faites dans Jellyfin. Il ne peut y avoir qu'une seule boucle par défaut.

### `Api/` : l'API REST (#4)
| Méthode | Route | Droits | Rôle |
|---|---|---|---|
| GET | `/MusicExtender/Items/{itemId}/Loops` | utilisateur connecté ayant accès au morceau | Les boucles d'un morceau |
| GET | `/MusicExtender/Loops?ids=a,b,c` | idem | Les boucles de plusieurs morceaux (une file de lecture), 500 au maximum |
| PUT | `/MusicExtender/Items/{itemId}/Loops/{loopId}` | **admin** | Créer ou remplacer une boucle (dans Jellyfin seulement) |
| DELETE | `/MusicExtender/Items/{itemId}/Loops/{loopId}` | **admin** | Supprimer une boucle créée dans Jellyfin. Renvoie `409` pour une boucle du fichier. |

Chaque boucle est renvoyée **en échantillons, en secondes et en ticks Jellyfin** (unité de 100 ns des positions de lecture), avec la fréquence d'échantillonnage du fichier. Le lecteur web n'aura donc aucun calcul à faire.

L'accès est vérifié par `ILibraryManager.GetItemById<Audio>(id, userId)`, qui applique les droits de Jellyfin (bibliothèques autorisées, contrôle parental). Un morceau inaccessible renvoie `404`, comme un morceau inexistant.

Les écritures sont réservées aux admins pour l'instant. Qui peut modifier les boucles est une question ouverte de #8.

### `Tasks/IndexLoopsTask.cs` : la tâche planifiée (#5)
« Index loop points », dans la catégorie « Music Extender » du tableau de bord. Elle tourne au démarrage du serveur et toutes les 12 h, et appelle `LoopIndexer.IndexAllAsync`.

### `PluginServiceRegistrator.cs`
Il enregistre les services dans Jellyfin : `ILoopStore` (un seul pour tout le serveur, pointant vers le dossier de données de Jellyfin) et `LoopIndexer`. Le contrôleur et la tâche sont découverts automatiquement par Jellyfin.

## Les dépendances

| Bibliothèque | Utilisation | Livrée avec le plugin ? |
|---|---|---|
| Jellyfin.Controller / Jellyfin.Model 12.4.0 | API des plugins | Non, fournies par Jellyfin |
| ATL (`z440.atl.core`) 7.18.0 | Lecture des tags | **Non**, Jellyfin 12.4 embarque la même version |

**Le plugin ne livre que sa propre DLL** : aucune dépendance supplémentaire, et pas de Python (voir #6).

## Les tests (`tests/Jellyfin.Plugin.MusicExtender.Tests`)

```sh
dotnet test
```

- **Fichiers de test** (`Fixtures/`) : des sons synthétiques de 3 s, dans chaque format (FLAC, OGG, Opus, ALAC, AAC, MP3), avec toutes les variantes de tags. Ils sont générés par `tools/fixtures/make_fixtures.py` dans le conteneur d'outils (la commande est dans le script). Ce ne sont pas des morceaux du commerce, donc on peut les verser dans le dépôt.
- `LoopFileReaderTests` : la lecture de chaque format et de chaque variante, l'ordre de priorité, la remise à l'échelle, les boucles invalides, la priorité des informations audio de Jellyfin.
- `LoopModelTests` : l'analyse des valeurs, la fusion fichier / base, les conversions en secondes et en ticks.
- `StoreAndIndexerTests` : la persistance, le stockage corrompu, la relecture incrémentale, la détection d'un nouveau fichier compagnon, le rattachement par chemin, la conservation des boucles de la base, la réparation des entrées sans fréquence.

## Ce qui reste à faire pour la v1
- **#7, le lecteur web** : l'injection du script et le moteur de boucle côté client, qui utilisera `GET /MusicExtender/Loops?ids=…`.
- **#9, le test dans les navigateurs**, avant de figer le moteur de boucle.
- Les points de #4 pas encore traités : l'**export et l'import JSON** des boucles, et une empreinte plus robuste que le chemin (empreinte audio, ID MusicBrainz).
- Lancer l'indexation automatiquement après un scan de bibliothèque (#5).
