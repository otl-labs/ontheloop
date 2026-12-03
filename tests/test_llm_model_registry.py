"""Tests for scripts.llm.model_registry."""

from __future__ import annotations

import pytest
import yaml

from scripts.llm.model_registry import resolve_provider


class TestResolveProvider:
    def test_defaults_to_gemini(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("LLM_PROVIDER", raising=False)
        assert resolve_provider() == "gemini"

    def test_reads_env_var_gemini(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LLM_PROVIDER", "gemini")
        assert resolve_provider() == "gemini"

    def test_retired_bedrock_falls_back_to_gemini(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # bedrock left _VALID_PROVIDERS per CD.28; unknown values fall back
        monkeypatch.setenv("LLM_PROVIDER", "bedrock")
        assert resolve_provider() == "gemini"

    def test_invalid_provider_falls_back_to_gemini(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LLM_PROVIDER", "openai")
        assert resolve_provider() == "gemini"

    def test_empty_string_falls_back_to_gemini(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LLM_PROVIDER", "")
        assert resolve_provider() == "gemini"


def test_contract_carries_no_retired_model_routing_block() -> None:
    with open("docs/contracts/inference-provider.yaml", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    assert "model_routing" not in doc


class TestRealInferenceProviderYaml:
    def test_contract_header_fields(self) -> None:
        with open("docs/contracts/inference-provider.yaml", encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        assert doc["contract_version"] == 1
        assert doc["status"] == "ratified"
        assert "config/agent/copilot/model_routing.yaml" in doc["projects_to"]
