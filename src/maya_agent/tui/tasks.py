from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class CronJob:
    id: str
    name: str
    schedule: str
    enabled: bool
    next_run: str | None = None
    last_run: str | None = None


@dataclass(slots=True)
class HealthStatus:
    hermes: str = "unknown"
    livekit: str = "unknown"
    docker: str = "unknown"


@dataclass(slots=True)
class TasksSnapshot:
    background: list[dict[str, Any]] = field(default_factory=list)
    jobs: list[CronJob] = field(default_factory=list)


def _schedule_label(item: dict[str, Any]) -> str:
    for key in ("schedule_display", "schedule"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            display = value.get("display") or value.get("kind")
            if isinstance(display, str) and display.strip():
                return display.strip()
    return "sem agenda"


def _timestamp(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    return None


def parse_jobs(payload: Any) -> list[CronJob]:
    raw = payload.get("jobs") if isinstance(payload, dict) else payload
    if not isinstance(raw, list):
        return []
    jobs: list[CronJob] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        job_id = str(item.get("id") or "").strip()
        if not job_id:
            continue
        jobs.append(
            CronJob(
                id=job_id,
                name=str(item.get("name") or job_id),
                schedule=_schedule_label(item),
                enabled=item.get("enabled") is not False and not item.get("paused"),
                next_run=_timestamp(item.get("next_run")),
                last_run=_timestamp(item.get("last_run")),
            )
        )
    return jobs


def tasks_summary(background_count: int, jobs_count: int) -> str:
    parts = []
    if background_count > 0:
        parts.append(f"{background_count} background")
    if jobs_count > 0:
        parts.append(f"{jobs_count} cron")
    return " · ".join(parts) if parts else "nenhuma"


def health_problem(health: HealthStatus | None) -> str | None:
    if health is None:
        return None
    if health.livekit and health.livekit != "ok":
        if health.docker == "missing":
            return (
                "Docker não encontrado. Instale/abra o Docker Desktop e rode docker compose up -d."
            )
        if health.docker == "down":
            return "Docker Desktop não está rodando. Abra-o e rode docker compose up -d."
        return "LiveKit offline. Rode docker compose up -d."
    if health.hermes and health.hermes != "ok":
        return "Hermes offline. Rode hermes gateway restart."
    return None
