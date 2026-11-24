# Format des données de boucle — v1

*[English](loop-format.md) · Français*

Ce document décrit comment Music Extender représente les points de boucle d'un morceau, dans les fichiers et dans l'API. Il répond au ticket #3.

## Modèle d'une boucle

| Champ | Type | Obligatoire | Description |
|---|---|---|---|
| `id` | texte | non | Identifiant stable dans le morceau. S'il est absent, le lecteur en génère un (`loop-1`, `loop-2`…). |
| `name` | texte | non | Nom affiché. |
| `start` | entier | **oui** | Début de la boucle, **en échantillons**. |
| `end` | entier | **oui** | Fin de la boucle, en échantillons, exclue. `start < end`. |
| `xfadeMs` | entier | non | Durée du fondu enchaîné au raccord, en millisecondes. `0` par défaut. |
| `source` | `"auto"` ou `"manual"` | non | Origine de la boucle. `"manual"` par défaut. Une détection automatique ne remplace jamais une boucle `manual`. |
| `score` | décimal | non | Score de confiance, pour les boucles `auto` seulement. |
| `default` | booléen | non | Boucle utilisée quand l'utilisateur n'en choisit pas. Au plus une par morceau. Si aucune n'est marquée, c'est la première. |

**Les positions sont exprimées dans la fréquence d'échantillonnage du fichier tel qu'il est décodé**, par exemple 48 000 Hz pour un Opus, quelle que soit la source.

## Document JSON

Le même document sert pour le tag `LOOPS` et pour le fichier compagnon :

```json
{
  "version": 1,
  "sampleRate": 44100,
  "loops": [
    { "id": "main", "name": "Main", "start": 22050, "end": 110250, "xfadeMs": 0, "source": "manual", "default": true },
    { "id": "short", "name": "Short", "start": 44100, "end": 88200, "xfadeMs": 40, "source": "auto", "score": 0.97 }
  ]
}
```

- `version` : version du format, `1`. Un document d'une version supérieure inconnue est ignoré.
- `sampleRate` (facultatif) : la fréquence dans laquelle les positions ont été calculées. **Si elle diffère de celle du fichier** (par exemple un fichier converti de 44,1 kHz en 48 kHz), les positions sont **mises à l'échelle** proportionnellement, et un avertissement est signalé.

## Où sont lues les boucles

Les boucles d'un fichier sont lues dans l'ordre suivant. **La première source trouvée l'emporte**, et les suivantes sont ignorées :

1. **Le fichier compagnon** `<nom du fichier sans extension>.loops.json`, à côté du fichier audio.
2. **Le tag `LOOPS`**, qui contient le document JSON. S'il est illisible, il est ignoré avec un avertissement.
3. **Les tags historiques**, compatibles avec foobar2000, RPG Maker et PyMusicLooper. Ils sont insensibles à la casse :
   - début : `LOOPSTART` ou `LOOP_START` ;
   - longueur : `LOOPLENGTH` ou `LOOP_LENGTH` ;
   - fin : `LOOPEND` ou `LOOP_END`, en position absolue ;
   - un entier est un nombre d'échantillons ; un nombre décimal avec un point (`1.5`) est une durée en secondes ;
   - si ni la longueur ni la fin ne sont présentes, la boucle va jusqu'à la fin du morceau.

### Emplacement des tags selon le format
| Format | Emplacement |
|---|---|
| FLAC, OGG Vorbis, Opus | Vorbis comments : `LOOPSTART=…` |
| MP3 | Frame ID3v2 `TXXX` avec la description `LOOPSTART` |
| M4A / MP4 | Atome iTunes personnalisé `----:com.apple.iTunes:LOOPSTART`. Ne pas utiliser les métadonnées QuickTime `mdta`, voir #2. |

## Validation

Une boucle est **rejetée**, avec un avertissement, si `start < 0`, si `end <= start`, ou si `end` dépasse la durée du fichier de plus de 0,1 s. Ce dernier cas signale souvent des tags restés sur un fichier converti, voir #3.

## Origine d'une boucle (dans le plugin)

Dans le plugin, chaque boucle porte aussi une **origine**, qui n'est pas stockée dans les fichiers :
- `file` : lue dans un fichier, compagnon ou tags. Remplacée à chaque réindexation du fichier.
- `database` : créée dans Jellyfin, via l'API ou l'éditeur. Jamais modifiée par l'indexation.
