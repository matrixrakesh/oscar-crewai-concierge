"""Unit tests for CrewAI routing, context passing, verbose flag, and fallbacks (no LLM credits)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from concierge_crew import crew


def test_verbose_defaults_false(monkeypatch):
    monkeypatch.delenv("CREWAI_VERBOSE", raising=False)
    assert crew.get_verbose() is False
    monkeypatch.setenv("CREWAI_VERBOSE", "true")
    assert crew.get_verbose() is True


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Do you have running shoes in US 10 for pincode 141001?", ["catalog"]),
        ("Where is my order #100004? Track AWB SR104829104IN", ["support"]),
        ("Shipping is pricey, any discount code?", ["retention"]),
        ("Add shoes to cart and check order #100002", ["catalog", "support"]),
        ("I am furious! Refund ₹5,000 for my damaged order #100005", ["support", "retention"]),
        ("hello there", ["catalog"]),
    ],
)
def test_classify_intent(message, expected):
    assert crew.classify_intent(message) == expected


def test_has_llm_credentials_precedence(monkeypatch):
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "OLLAMA_API_BASE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CREWAI_MODEL", "gemini/gemini-2.5-flash")
    assert crew.has_llm_credentials() is False

    monkeypatch.setenv("GOOGLE_API_KEY", "dummy-google")
    assert crew.has_llm_credentials() is True

    monkeypatch.delenv("GOOGLE_API_KEY")
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gemini")
    assert crew.has_llm_credentials() is True

    monkeypatch.setenv("CREWAI_MODEL", "ollama/llama3.2")
    assert crew.has_llm_credentials() is False
    monkeypatch.setenv("OLLAMA_API_BASE", "http://localhost:11434")
    assert crew.has_llm_credentials() is True


def test_run_concierge_uses_mocked_crew_and_passes_context():
    mock_crew = MagicMock()
    mock_crew.kickoff.return_value = "Mocked concierge response"
    ctx = {"request_id": "req-123", "user_id": 7, "basket_id": 42, "channel": "storefront_widget"}

    with patch.object(crew, "build_crew", return_value=mock_crew) as mock_build:
        reply = crew.run_concierge("Find shoes", context=ctx)

    assert reply == "Mocked concierge response"
    mock_build.assert_called_once_with("Find shoes", context=ctx)
    mock_crew.kickoff.assert_called_once()


@pytest.mark.django_db
def test_run_stock_audit_falls_back_to_direct_tool(monkeypatch, sample_products):
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "OLLAMA_API_BASE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CREWAI_MODEL", "gemini/gemini-2.5-flash")

    result = crew.run_stock_audit(threshold=10)
    assert result["mode"] == "direct_tool"
    assert result["drafted_count"] >= 2
    assert result["skipped_existing_open_pos"] == 0

    second = crew.run_stock_audit(threshold=10)
    assert second["mode"] == "direct_tool"
    assert second["drafted_count"] == 0
    assert second["skipped_existing_open_pos"] >= 2
