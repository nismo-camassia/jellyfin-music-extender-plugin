# Music Extender scanner: finds the loop points and the beats of a music library, and writes them next to the tracks.
# See README.md. Build context: this folder.
FROM python:3.13-slim

# ffmpeg decodes every file, as Jellyfin does: the positions then refer to the same samples
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# PyMusicLooper without its dependencies: the command line, the player and the downloader are not used,
# which also avoids compiling pytaglib on arm64
COPY requirements.txt /app/
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu -r /app/requirements.txt \
    && pip install --no-cache-dir lazy-loader==0.6 \
    && pip install --no-cache-dir --no-deps pymusiclooper==3.7.0 \
    && rm -rf /usr/local/lib/python3.13/site-packages/torch/test /usr/local/lib/python3.13/site-packages/torch/include

# Weights of the beat tracker (MIT, like its code), in the image so that a scan needs no network
ADD --checksum=sha256:8c328b45f59d8dd3dff219253ff6a8d6482be57d0133a29140e2febbf8eb8331 --chmod=644 \
    https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt /opt/beat_this-final0.ckpt

COPY mx_scanner /app/mx_scanner
COPY tests /app/tests

# HOME: some libraries want a writable one, whatever the user the container runs as
ENV PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1 HOME=/tmp MX_NUMBA_CACHE=/opt/numba-cache

# Compile the numba functions once, here: it takes about 15 s per process otherwise
RUN python -m mx_scanner.detect --warm-up && chmod -R a+rX /opt/numba-cache

VOLUME /state
WORKDIR /app
ENTRYPOINT ["python", "-m", "mx_scanner"]
