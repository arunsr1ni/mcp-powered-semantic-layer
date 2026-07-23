"""
Load all semantic-layer YAML configurations.

Reads from:
  semantic/models/*.yml       → model definitions (tables + columns)
  semantic/metrics/*.yml      → metric definitions (business calculations)
  semantic/synonyms.yml       → NL→table/column/value mappings
  semantic/governance.yml     → RLS, certification, access control

Returns a single normalised dict consumed by the rest of the engine.
"""

from pathlib import Path
from typing import Any

import yaml


_SEMANTIC_DIR = Path(__file__).resolve().parent.parent / "semantic"


# Known value→column mappings for automatic inference
def _infer_column(value: Any, models: dict) -> str:
    """Infer which column a synonym value belongs to."""
    v = str(value).upper()
    # Brazilian state codes (2-letter uppercase)
    if len(v) == 2 and v.isalpha():
        return "customer_state"
    # Statuses
    if v.lower() in ("delivered", "shipped", "processing", "canceled", "invoiced"):
        return "order_status"
    # Sentiment
    if v.lower() in ("positive", "neutral", "negative"):
        return "review_sentiment"
    # Default: treat as product category (Portuguese names)
    if "_" in str(value) or v.lower() in ("esporte", "cama", "moveis", "informatica"):
        return "product_category_name"
    return "unknown"


def _load_yaml(path: Path) -> dict:
    """Load a single YAML file; return {} on missing/empty."""
    if not path.exists():
        return {}
    with open(path) as f:
        data = yaml.safe_load(f)
    return data or {}


def _load_all_yamls(subdir: str) -> dict[str, Any]:
    """Load every *.yml in semantic/<subdir>/, keyed by filename stem."""
    merged: dict[str, Any] = {}
    folder = _SEMANTIC_DIR / subdir
    if not folder.exists():
        return merged
    for path in sorted(folder.glob("*.yml")):
        data = _load_yaml(path)
        # Merge top-level dicts (e.g. each metric file has a "metrics:" key)
        for key, val in data.items():
            if isinstance(val, dict):
                merged.setdefault(key, {}).update(val)
            else:
                merged[key] = val
    return merged


def _load_model_files() -> list[dict]:
    """
    Load each model YAML file independently (no merging).
    Each file has 'model:' + 'columns:' at the top level.
    Returns a list of raw dicts, one per file.
    """
    folder = _SEMANTIC_DIR / "models"
    results = []
    if not folder.exists():
        return results
    for path in sorted(folder.glob("*.yml")):
        data = _load_yaml(path)
        if data:
            results.append(data)
    return results


def load_semantic_layer(semantic_dir: str | Path | None = None) -> dict:
    """
    Load and normalise the full semantic-layer configuration.

    Parameters
    ----------
    semantic_dir : path override (default: project_root/semantic/)

    Returns
    -------
    dict with keys:
        models        — {model_id: {uc_table, description, columns: {...}}}
        metrics       — {metric_id: {type, expression, source_table, synonyms, ...}}
        table_synonyms — {"pattern|pattern": "target_table_name"}
        value_synonyms — {"pattern|pattern": "actual_value"}
        concept_queries — {"pattern": {query, description}}
        governance    — raw governance dict
        all_columns   — flat list of {table, column, description, synonyms, is_measure, is_dimension}
    """
    global _SEMANTIC_DIR
    if semantic_dir:
        _SEMANTIC_DIR = Path(semantic_dir)

    model_files = _load_model_files()
    metrics_raw = _load_all_yamls("metrics")
    synonyms_raw = _load_yaml(_SEMANTIC_DIR / "synonyms.yml")
    governance_raw = _load_yaml(_SEMANTIC_DIR / "governance.yml")

    # ── Models ────────────────────────────────────────────
    # Each file is loaded independently (not merged on top-level keys).
    models: dict[str, Any] = {}
    for file_data in model_files:
        if not isinstance(file_data, dict):
            continue
        model_meta = file_data.get("model", {})
        model_id = model_meta.get("name", "unknown")
        models[model_id] = {
            "uc_table": model_meta.get("uc_table", model_id),
            "description": model_meta.get("description", ""),
            "layer": model_meta.get("layer", "gold"),
            "columns": file_data.get("columns", {}),
        }

    # ── Metrics ───────────────────────────────────────────
    metrics: dict[str, Any] = {}
    for key, val in metrics_raw.items():
        if isinstance(val, dict):
            metrics.update(val)

    # ── Synonyms ──────────────────────────────────────────
    table_synonyms: dict[str, str] = synonyms_raw.get("tables", {})
    # Value synonyms now carry column context: {"pattern": {"value": ..., "column": ...}}
    raw_values = synonyms_raw.get("values", {})
    value_synonyms: dict[str, dict] = {}
    for pattern, target in raw_values.items():
        if isinstance(target, dict):
            value_synonyms[pattern] = target
        else:
            # Legacy flat format — try to infer column from value shape
            value_synonyms[pattern] = {"value": target, "column": _infer_column(target, models)}
    concept_queries: dict[str, dict] = synonyms_raw.get("concepts", {})

    # ── Flat column index (for search & UC metadata) ──────
    all_columns: list[dict] = []
    for model_id, model_def in models.items():
        table_name = model_def["uc_table"]
        for col_name, col_def in model_def.get("columns", {}).items():
            if not isinstance(col_def, dict):
                continue
            all_columns.append({
                "model": model_id,
                "table": table_name,
                "column": col_name,
                "description": col_def.get("description", ""),
                "synonyms": col_def.get("synonyms", []),
                "is_measure": col_def.get("measure", False),
                "is_dimension": col_def.get("dimensions", False),
                "type": col_def.get("type", "string"),
            })

    return {
        "models": models,
        "metrics": metrics,
        "table_synonyms": table_synonyms,
        "value_synonyms": value_synonyms,
        "concept_queries": concept_queries,
        "governance": governance_raw,
        "all_columns": all_columns,
        "raw_synonyms": synonyms_raw,
    }
