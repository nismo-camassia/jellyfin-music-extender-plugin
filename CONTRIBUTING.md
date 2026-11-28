# Contributing

Thanks for your interest in Music Extender. The project is a prototype (`0.x`), so feedback from real libraries and players is the most useful contribution right now.

## Reporting a bug

Open an [issue](https://github.com/nismo-camassia/jellyfin-music-extender-plugin/issues) with:

- the plugin version (*Dashboard → Plugins*) and the Jellyfin version;
- the client: browser and its version, or Jellyfin Media Player;
- the audio format of the track (FLAC, MP3, Ogg…) and whether it plays directly or transcoded;
- where its loop points come from (tags or `.loops.json` file), and what you heard or saw.

## Proposing a change

1. For anything bigger than a small fix, open an issue first so we can agree on the approach.
2. Set up the development environment as described in the [README](README.md#development).
3. Run the tests before pushing:

   ```sh
   dotnet test
   ```

4. Open a pull request. Its title must follow [Conventional Commits](https://www.conventionalcommits.org/), which CI checks:

   ```
   feat: add a crossfade at the loop point
   fix(api): accept more than 240 ids in GET /MusicExtender/Loops
   docs: explain the sidecar file
   ```

   Common types: `feat`, `fix`, `docs`, `test`, `refactor`, `ci`, `chore`. Add `!` after the type for a breaking change, e.g. `feat!: …`.

Code, comments and documentation are written in English. Design notes live in [`docs/`](docs/) and are updated in the same pull request as the code they describe.

## License

By contributing, you agree that your contributions are licensed under the [GPLv3](LICENSE), like the rest of the project.
