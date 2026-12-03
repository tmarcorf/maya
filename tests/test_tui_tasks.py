from __future__ import annotations

from maya_agent.tui.tasks import (
    HealthStatus,
    health_problem,
    parse_jobs,
    tasks_summary,
)


def test_parse_jobs_from_payload() -> None:
    payload = {
        "jobs": [
            {
                "id": "job-1",
                "name": "Resumo diário",
                "schedule_display": "todo dia às 8h",
                "enabled": True,
            },
            {
                "id": "job-2",
                "schedule": {"display": "a cada hora", "kind": "interval"},
                "paused": True,
            },
            {"name": "sem id"},
        ]
    }

    jobs = parse_jobs(payload)

    assert len(jobs) == 2
    assert jobs[0].name == "Resumo diário"
    assert jobs[0].schedule == "todo dia às 8h"
    assert jobs[0].enabled is True
    assert jobs[1].name == "job-2"
    assert jobs[1].schedule == "a cada hora"
    assert jobs[1].enabled is False


def test_parse_jobs_handles_invalid_payloads() -> None:
    assert parse_jobs(None) == []
    assert parse_jobs({"jobs": "nope"}) == []
    assert parse_jobs([{"id": ""}]) == []


def test_tasks_summary() -> None:
    assert tasks_summary(0, 0) == "nenhuma"
    assert tasks_summary(2, 0) == "2 background"
    assert tasks_summary(0, 3) == "3 cron"
    assert tasks_summary(1, 2) == "1 background · 2 cron"


def test_health_problem_messages() -> None:
    assert health_problem(None) is None
    assert health_problem(HealthStatus(hermes="ok", livekit="ok")) is None
    assert "Docker não encontrado" in (
        health_problem(HealthStatus(livekit="down", docker="missing")) or ""
    )
    assert "Docker Desktop" in (health_problem(HealthStatus(livekit="down", docker="down")) or "")
    assert "LiveKit offline" in (health_problem(HealthStatus(livekit="down", docker="ok")) or "")
    assert "Hermes offline" in (health_problem(HealthStatus(hermes="down", livekit="ok")) or "")
