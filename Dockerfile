# Production runtime candidate: Alpine 3.25, verified in both architectures
# by nonpublishing experiment 49420495273. Revalidate before publication.
FROM python:3.12.16-alpine3.25@sha256:bc21b0346f531d55bcf3759f1f03df668fa0f0ba6bb1f5fa50f395f9dd680ea7 AS patched-base
RUN apk upgrade --no-cache

FROM patched-base AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY . .
RUN test -s README.md && python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
# Retain build evidence in logs, not in the production filesystem. Check
# actual vendored paths as well as the distribution and pip's SBOM.
RUN python -m pip install --upgrade pip==26.3.1 setuptools==84.2.1 wheel \
 && python -c 'import importlib.metadata as m, json, pathlib, pip; p=pathlib.Path(pip.__file__).parent/"_vendor"; b=p/"bom.cdx.json"; print("pip",m.version("pip"),"setuptools",m.version("setuptools"),"vendored setuptools paths",list(p.glob("setuptools*")),"vendored pkg_resources",list(p.glob("pkg_resources*")),"SBOM setuptools",[(c.get("name"),c.get("version")) for c in json.loads(b.read_text()).get("components",[]) if c.get("name")=="setuptools"] if b.exists() else "no SBOM")' \
 && python -m pip wheel --no-deps --no-build-isolation --wheel-dir /tmp/wheels . \
 && wheel=$(find /tmp/wheels -name 'ontoforge-*.whl' -type f) \
 && test -n "$wheel" \
 && python -m pip install --only-binary=:all: "$wheel[wizard,strict-compliance]" \
 && python -m pip check \
 && python -m pip uninstall -y setuptools pip \
 && rm -rf /app/ontoforge.egg-info /app/build

FROM patched-base AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    ONTOMESH_HOST=0.0.0.0 ONTOMESH_PORT=5051 ONTOMESH_DATA_DIR=/data
# Preserve the existing curl-based deployment contract.
# No compiler, test suite or package manager for Python in the final venv.
RUN apk add --no-cache curl \
 && python -m pip uninstall -y pip \
 && addgroup -S -g 10001 ontomesh \
 && adduser -S -D -H -u 10001 -G ontomesh -h /app ontomesh
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /app /app
RUN mkdir -p "${ONTOMESH_DATA_DIR}" \
 && chown -R ontomesh:ontomesh /app "${ONTOMESH_DATA_DIR}"
USER ontomesh
EXPOSE 5051
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS "http://localhost:${ONTOMESH_PORT}/live" || exit 1
ENTRYPOINT ["gunicorn", "--config", "/app/deploy/gunicorn.conf.py", "wizard.app:app"]
