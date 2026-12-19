"""Endpoint tests for /concierge/chat/ and /concierge/run-stock-audit/ (auth, rate limit, request IDs)."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from concierge_crew import crew


@pytest.mark.django_db
def test_chat_missing_key_returns_400_with_request_id(client, monkeypatch):
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "OLLAMA_API_BASE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CREWAI_MODEL", "gemini/gemini-2.5-flash")

    resp = client.post(
        "/concierge/chat/",
        data=json.dumps({"message": "Hello"}),
        content_type="application/json",
    )
    assert resp.status_code == 400
    body = resp.json()
    assert body["needs_api_key"] is True
    assert resp["X-Request-ID"] == body["request_id"]


@pytest.mark.django_db
def test_chat_success_returns_routed_intents_and_basket_lines(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-key")
    monkeypatch.setenv("CREWAI_MODEL", "gemini/gemini-2.5-flash")

    with patch.object(crew, "run_concierge", return_value="Shoes available!") as mock_run:
        resp = client.post(
            "/concierge/chat/",
            data=json.dumps({"message": "Any shoes for pincode 141001?"}),
            content_type="application/json",
            HTTP_X_REQUEST_ID="trace-abc",
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["reply"] == "Shoes available!"
    assert body["request_id"] == "trace-abc"
    assert body["intents"] == ["catalog"]
    assert resp["X-Request-ID"] == "trace-abc"
    mock_run.assert_called_once()


@pytest.mark.django_db
def test_chat_rate_limit_enforced(client, monkeypatch):
    monkeypatch.setenv("CONCIERGE_RATE_LIMIT_PER_MIN", "2")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    for _ in range(2):
        r = client.post("/concierge/chat/", data=json.dumps({"message": "Hi"}), content_type="application/json")
        assert r.status_code == 400

    blocked = client.post("/concierge/chat/", data=json.dumps({"message": "Hi"}), content_type="application/json")
    assert blocked.status_code == 429


@pytest.mark.django_db
def test_stock_audit_requires_staff_or_ops_token(client, staff_user, sample_products, monkeypatch):
    monkeypatch.setenv("OPS_AUDIT_TOKEN", "secret-ops-token")

    # Unauthenticated blocked
    assert client.get("/concierge/run-stock-audit/").status_code == 403
    assert client.post("/concierge/run-stock-audit/").status_code == 403

    # Valid X-Ops-Token allowed (GET is read-only preview, POST drafts POs)
    preview = client.get("/concierge/run-stock-audit/?threshold=10", HTTP_X_OPS_TOKEN="secret-ops-token")
    assert preview.status_code == 200
    assert preview.json()["mode"] == "read_only_preview"

    # Staff session allowed for POST
    client.force_login(staff_user)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    audit = client.post(
        "/concierge/run-stock-audit/",
        data=json.dumps({"threshold": 10}),
        content_type="application/json",
    )
    assert audit.status_code == 200
    assert audit.json()["mode"] == "direct_tool"
    assert audit.json()["drafted_count"] == 3
