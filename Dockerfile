# detectkit — generic image for `dtk serve` (the hosted platform, RFC 0001) and
# for scheduled `dtk run` jobs. Built from this repository's source at a release
# tag (.github/workflows/image.yml publishes it to GHCR as
# ghcr.io/alexeiveselov92/detectkit:<version>).
#
# It carries no project: mount one (or several) and point --project /
# DTK_SERVE_PROJECTS at them, or build your own image FROM this one and COPY your
# project in. profiles.yml secrets come from the environment (${VAR} interpolation).
#
#   docker run -e DTK_SERVE_MCP_TOKEN=... -e DTK_SERVE_PROJECTS=/projects/main \
#     -v $PWD:/projects/main:ro -p 8000:8000 ghcr.io/alexeiveselov92/detectkit:<version>
FROM python:3.12-slim

ARG EXTRAS="serve,clickhouse,postgres,mysql,duckdb"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DTK_SERVE_HOST=0.0.0.0 \
    DTK_SERVE_PORT=8000 \
    MALLOC_ARENA_MAX=2

WORKDIR /src
COPY pyproject.toml README.md MANIFEST.in LICENSE ./
COPY detectkit ./detectkit
RUN pip install ".[${EXTRAS}]" && rm -rf /src

RUN useradd --create-home --uid 10001 dtk
USER dtk
WORKDIR /home/dtk

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"DTK_SERVE_PORT\", \"8000\")}/health', timeout=4)"

ENTRYPOINT ["dtk"]
CMD ["serve"]
