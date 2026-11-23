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

Les données du serveur de test se trouvent dans `dev/`, qui n'est pas versionné. Pour repartir de zéro, supprime ce dossier.

## Licence

GPLv3, comme le template de plugin Jellyfin.
