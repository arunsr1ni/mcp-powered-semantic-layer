# Minimal container for the Databricks App runtime. Python 3.11+ as
# the spec requires. The app exposes a Streamable HTTP /mcp endpoint
# served by uvicorn → src.server:mcp.sse_app.
#
# Note: this Dockerfile is OPTIONAL. Databricks Apps can run from a
# buildpack (no Dockerfile) if you deploy via `databricks bundle deploy`
# directly; this is provided for teams that prefer explicit container
# pinning.

FROM python:3.11-slim

WORKDIR /app

# Install runtime deps from the pinned requirements file — keep this
# separate from COPY of source so the layer caches correctly.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# App source + semantic YAML (synonym_resolver reads from here).
COPY src/ ./src/
COPY semantic/ ./semantic/
COPY app.yaml ./

EXPOSE 8080

# app.yaml's `command` block overrides this for Databricks Apps, but
# local `docker build && run` falls back to this entrypoint.
CMD ["uvicorn", "src.server:mcp.sse_app", \
     "--host", "0.0.0.0", "--port", "8080"]
