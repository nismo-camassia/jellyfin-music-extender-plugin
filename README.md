# Jellyfin Music Extender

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

## Licence

GPLv3, comme le template de plugin Jellyfin.
