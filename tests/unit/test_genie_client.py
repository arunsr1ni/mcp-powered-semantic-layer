"""
Unit tests for the defensive (no-live-Genie) path in src/gen_client.py.

These tests don't need a real Databricks cluster or a real Genie Space.
They exercise the behaviour when the gateway has no configured space:
the server must return a structured "not configured" response rather
than crashing the MCP handler.

Isolation note: src/gen_client.py caches its Databricks SDK connections
in module-level singletons (`_conn`, `_workspace_client`) for reuse
across calls. That means once ANY test in the same pytest session makes
a real connection (e.g. an integration test), later "no credentials"
assertions here would silently see the cached client instead of a
fresh one — a real bug this suite caught. The `_reset_gen_client`
fixture below resets those singletons so every test in this file gets
a genuinely clean slate regardless of execution order.

The integration path (live Genie) is covered by
tests/integration/test_genie_space.py — those tests skip unless
DATABRICKS_TOKEN + GENIE_SPACE_ID are both set.
"""

import pytest
from src import gen_client
from src.gen_client import ConceptAnswer


@pytest.fixture(autouse=True)
def _reset_gen_client(monkeypatch):
    """
    Clean environment AND reset cached connection singletons before
    every test, so credential-dependent behaviour is deterministic
    regardless of what ran earlier in the same pytest session.
    """
    monkeypatch.delenv("GENIE_SPACE_ID", raising=False)
    monkeypatch.delenv("DATABRICKS_HOST", raising=False)
    monkeypatch.delenv("DATABRICKS_TOKEN", raising=False)
    monkeypatch.delenv("DATABRICKS_HTTP_PATH", raising=False)
    monkeypatch.setattr(gen_client, "_conn", None)
    monkeypatch.setattr(gen_client, "_workspace_client", None)


def test_genie_unconfigured_returns_empty_concept_answer():
    result = gen_client.call_genie_space("any question")
    assert isinstance(result, ConceptAnswer)
    assert result.answer_rows == []
    assert result.answer_columns == []
    assert "not configured" in result.sql_generated.lower()


def test_genie_question_echoed_in_result():
    q = "What was total revenue last quarter?"
    result = gen_client.call_genie_space(q)
    assert result.question == q


def test_genie_explicit_space_id_without_credentials():
    """
    Passing a space_id explicitly but with NO Databricks credentials in
    the environment — call still returns a graceful placeholder rather
    than crashing on a missing DATABRICKS_HOST/TOKEN.
    """
    result = gen_client.call_genie_space(
        "any question", genie_space_id="fake-space-id-123"
    )
    assert isinstance(result, ConceptAnswer)
    assert result.answer_rows == []
    assert "fake-space-id-123" in result.sql_generated
    assert "remote mode" in result.sql_generated.lower()


def test_genie_explicit_space_id_with_credentials_but_invalid_space_raises(monkeypatch):
    """
    Once real credentials ARE present, an invalid/unknown space_id is a
    genuine misconfiguration, not a "not configured" situation — the
    Databricks SDK's error should propagate so the caller (tools.py) can
    surface a clear diagnostic instead of a silent empty answer. This is
    the behaviour that changed when call_genie_space moved from a stub
    to a real GenieAPI call.

    No real network call is made: _get_workspace_client is monkeypatched
    to return a fake client whose genie.start_conversation_and_wait
    raises, exactly as the real SDK does for an unknown space_id.
    """

    class _FakeGenieAPI:
        def start_conversation_and_wait(self, space_id, content):
            raise ValueError(f"Space with id {space_id} not found")

    class _FakeWorkspaceClient:
        genie = _FakeGenieAPI()

    monkeypatch.setattr(
        gen_client, "_get_workspace_client", lambda: _FakeWorkspaceClient()
    )

    with pytest.raises(ValueError, match="not found"):
        gen_client.call_genie_space("any question", genie_space_id="fake-space-id-123")


def test_concept_answer_defaults():
    """Construct by hand to validate the dataclass shape."""
    ans = ConceptAnswer(
        question="q",
        answer_rows=[],
        answer_columns=[],
        sql_generated="-- nothing",
    )
    assert ans.row_count == 0
    # row_count is computed in __post_init__ and should not be overridable
    # without re-creating the instance.
    ans2 = ConceptAnswer(
        question="q",
        answer_rows=[{"a": 1}, {"a": 2}],
        answer_columns=["a"],
        sql_generated="-- two rows",
    )
    assert ans2.row_count == 2
