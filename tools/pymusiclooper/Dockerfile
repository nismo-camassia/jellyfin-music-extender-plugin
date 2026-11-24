# PyMusicLooper CLI: finds seamless loop points in audio files.
# https://github.com/arkrow/PyMusicLooper
FROM python:3.13-slim

# ffmpeg is needed for M4A/ALAC/AAC input
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# pytaglib has no prebuilt wheel for linux/arm64 (Apple Silicon): build it with g++ and the TagLib headers,
# then remove the compiler to keep the image small (the TagLib runtime, libtag2, stays).
RUN apt-get update \
    && apt-get install -y --no-install-recommends g++ libtag-dev \
    && pip install --no-cache-dir pymusiclooper==3.7.0 \
    && apt-get purge -y g++ libtag-dev && apt-get autoremove -y \
    && apt-get install -y --no-install-recommends libtag2 \
    && rm -rf /var/lib/apt/lists/*

# Helper scripts (see each file's docstring)
COPY pymusiclooper/refine.py pymusiclooper/format_offsets.py pymusiclooper/detect_library.py /opt/tools/
COPY fixtures/make_fixtures.py /opt/tools/

WORKDIR /work
ENTRYPOINT ["pymusiclooper"]
CMD ["--help"]
