import pytest


@pytest.fixture(autouse=True)
def _no_live_model_list(monkeypatch):
    """Keep tests offline: evaluate_models would otherwise query the live /models list."""
    monkeypatch.setattr("paper_review.evaluate.fetch_supported_efforts", lambda *args: {})
