"""The agent and the control plane must not share a Docker network, and the control secret must not reach the agent (D-029)."""

from __future__ import annotations

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

COMPOSE = yaml.safe_load((Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text(encoding="utf-8"))


def networks(service: str) -> set[str]:
    return set(COMPOSE["services"][service].get("networks") or ["default"])


def test_the_agent_and_the_control_plane_share_no_network() -> None:
    assert networks("agent") & networks("control") == set(), (
        "a compromised agent must have no route to the control plane"
    )


def test_the_database_is_on_both_so_each_can_still_reach_it() -> None:
    assert networks("db") >= networks("agent") | networks("control")


def test_the_control_token_is_given_to_the_control_service_only() -> None:
    for service in ("agent", "db"):
        env = COMPOSE["services"][service].get("environment") or {}
        assert not any("CONTROL_TOKEN" in key for key in env), f"{service} must not see the control token"
    assert "NS_CONTROL_TOKEN" in COMPOSE["services"]["control"]["environment"]


def test_the_control_port_is_published_on_localhost_only() -> None:
    ports = COMPOSE["services"]["control"]["ports"]
    assert ports and all(str(p).startswith("127.0.0.1:") for p in ports)
