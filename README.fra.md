# Jellyfin Music Extender

*[English](README.md) · Français*

Plugin Jellyfin qui stocke des points de boucle dans les morceaux audio et permet au lecteur web de les répéter (A-B repeat) pour atteindre une durée choisie : 5, 10, 15 min…

Contexte et architecture : voir le [ticket #1](https://github.com/nismo-camassia/jellyfin-music-extender-plugin/issues/1).

## Prérequis

- [SDK .NET 10](https://dotnet.microsoft.com/download/dotnet/10.0)
- Docker Desktop, pour le serveur de test local

Le plugin cible **Jellyfin 12.4**.

## Développer

```sh
# 1. Compiler le plugin dans artifacts/plugin
dotnet publish Jellyfin.Plugin.MusicExtender -c Debug -o artifacts/plugin

# 2. Lancer le serveur de test (http://localhost:8096)
#    MUSIC_DIR désigne le dossier de musique monté en lecture seule sur /music
MUSIC_DIR=/chemin/vers/musique docker compose up -d

# 3. Après chaque nouvelle compilation
docker compose restart
```

Au lieu de passer `MUSIC_DIR` à chaque lancement, tu peux le définir une fois pour toutes dans un fichier `.env` à la racine du repo (non versionné) :

```sh
MUSIC_DIR=C:/Users/moi/Music
```

Les données du serveur de test se trouvent dans `dev/`, qui n'est pas versionné. Pour repartir de zéro :

```sh
docker compose down
rm -rf dev
docker compose up -d   # l'assistant de configuration se relance
```

Le plugin compilé (`artifacts/`) et ta musique ne sont pas touchés.

### Bibliothèque de test avec des boucles

Le dossier `dev/loops`, qui contient les copies taguées produites par les outils de `tools/pymusiclooper`, est monté en lecture seule sur `/loops-test`. Pour que Jellyfin le voie, crée dans le tableau de bord une bibliothèque **Musique** qui pointe vers `/loops-test`. La tâche *Music Extender → Index loop points* lit ensuite les boucles. Elle se lance aussi au démarrage du serveur et toutes les 12 h.

Pour la remplir avec ta propre musique, détecte les boucles d'un dossier entier (`MUSIC_DIR`) avec PyMusicLooper. Chaque fichier est copié dans `dev/loops/library/` avec un fichier compagnon `.loops.json` qui contient les 3 meilleures boucles candidates, et un récapitulatif est écrit dans `dev/loops/library/detection.tsv`. Tes fichiers ne sont pas modifiés. Compte environ 20 s par piste :

```sh
docker compose --profile tools build pymusiclooper
docker compose run --rm -T --entrypoint python pymusiclooper /opt/tools/detect_library.py /music /work/library --jobs 3
```

Pour essayer le lecteur web, lance une piste de cette bibliothèque et utilise le bouton horloge à côté de *Répéter*.

## Tests

```sh
dotnet test
```

Les fichiers audio de test se trouvent dans `tests/Jellyfin.Plugin.MusicExtender.Tests/Fixtures`. La commande pour les regénérer est en tête de `tools/fixtures/make_fixtures.py`.

## Compilation automatique (CI)

À chaque push, le workflow [`.github/workflows/build.yaml`](.github/workflows/build.yaml) compile le plugin, lance les tests et publie un artefact `music-extender-<version>` qui contient la DLL. Le workflow tourne sur Gitea Actions comme sur GitHub Actions.

Les titres des pull requests doivent suivre les [Conventional Commits](https://www.conventionalcommits.org/) (`feat: …`, `fix(api): …`), ce que vérifie [`.github/workflows/pr-title.yaml`](.github/workflows/pr-title.yaml).

**Installer une compilation sur un autre serveur Jellyfin 12.4 :**
1. Télécharger l'artefact depuis l'onglet *Actions* du dépôt, à la page du run concerné.
2. Le décompresser dans `<données Jellyfin>/plugins/MusicExtender/`, par exemple `/config/plugins/MusicExtender/` avec Docker.
3. Redémarrer Jellyfin.

La version est `0.1.0.<numéro du run>`, visible dans *Tableau de bord → Extensions*.

## Documentation

- [Format des données de boucle](docs/loop-format.fra.md) : les tags, le fichier compagnon et l'ordre de lecture.
- [Architecture du code](docs/architecture.fra.md) : l'organisation du plugin, l'API et les tests.

## Licence

GPLv3, comme le template de plugin Jellyfin.
