# ─────────────────────────────────────────────────────────────────────────
# MCP Semantic Layer — Makefile
# ─────────────────────────────────────────────────────────────────────────
# Primary profile is 'auto-healer' (see ~/.databrickscfg).
# All Databricks ops go through the real DAB — no manual SDK calls.
# ─────────────────────────────────────────────────────────────────────────

PROFILE  ?= auto-healer
CATALOG  ?= main
SCHEMA   ?= olist_ecommerce

.PHONY: setup load-bronze build-silver build-gold \
        deploy-metric-views deploy-uc-functions configure-genie \
        deploy-mcp test lint clean

# ── Environment ─────────────────────────────────────────────────────────
setup:
	python3 -m venv .venv
	. .venv/bin/activate && pip install --upgrade pip && pip install -e ".[dev]"
	@echo
	@echo "Next:"
	@echo "  1. cp .env.example .env   # fill in Databricks credentials"
	@echo "  2. make load-bronze"
	@echo "     (or 'make run-pipeline-full' to run the whole DAB in one shot)"

# ── DAB-deployed pipeline tasks (each runs a single notebook on Databricks) ──
# These invoke the existing olist_pipeline job and trigger a repair-run
# of a single task. For a full pipeline run, use run-pipeline-full.
deploy-bundle:
	databricks bundle deploy -p $(PROFILE)

load-bronze: deploy-bundle
	databricks bundle run olist_pipeline -p $(PROFILE) --repair-tasks=load_bronze

build-silver: deploy-bundle
	databricks bundle run olist_pipeline -p $(PROFILE) --repair-tasks=build_silver

build-gold: deploy-bundle
	databricks bundle run olist_pipeline -p $(PROFILE) --repair-tasks=build_gold

deploy-metric-views: deploy-bundle
	databricks bundle run olist_pipeline -p $(PROFILE) --repair-tasks=create_metric_views

deploy-uc-functions: deploy-bundle
	databricks bundle run olist_pipeline -p $(PROFILE) --repair-tasks=register_uc_functions

configure-genie: deploy-bundle
	databricks bundle run olist_pipeline -p $(PROFILE) --repair-tasks=configure_genie_space

run-pipeline-full: deploy-bundle
	databricks bundle run olist_pipeline -p $(PROFILE)

# ── MCP server (local, for dev iteration against live UC) ───────────────
deploy-mcp: deploy-bundle
	@echo "Databricks App deployed via DAB (see databricks.yml → apps.mcp_olist)."

run-mcp-local:
	. .venv/bin/activate && python -m src.server

# ── Quality ─────────────────────────────────────────────────────────────
test:
	. .venv/bin/activate && pytest -v

lint:
	. .venv/bin/activate && ruff check src/ tests/ notebooks/

# ── Cleanup ─────────────────────────────────────────────────────────────
clean:
	rm -rf .venv __pycache__ */__pycache__ *.egg-info .pytest_cache
	find . -name "*.pyc" -delete
