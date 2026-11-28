# PyMusicLooper CLI: finds seamless loop points in audio files.
# https://github.com/arkrow/PyMusicLooper
FROM python:3.13-slim

# ffmpeg is needed for M4A/ALAC/AAC input
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir pymusiclooper==3.7.0

# Helper scripts (see each file's docstring)
COPY pymusiclooper/refine.py pymusiclooper/format_offsets.py /opt/tools/
COPY fixtures/make_fixtures.py /opt/tools/

WORKDIR /work
ENTRYPOINT ["pymusiclooper"]
CMD ["--help"]
