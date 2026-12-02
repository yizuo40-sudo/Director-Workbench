"""Small, testable lifecycle gate shared by Workbench HTTP handlers.

This module intentionally never stops a process or resubmits a job. Callers
must explicitly drain, reconcile, acknowledge preserved unknown jobs, then
request shutdown.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable


PROTOCOL_VERSION = "director-service-lifecycle-v1"
ADMIN_HEADER = "X-Director-Maintenance-Token"
TERMINAL_JOB_STATES = {"completed", "failed", "error", "cancelled", "interrupted"}
PENDING_JOB_STATES = {"preparing", "queued", "running", "submitting", "submission_unknown", "polling", "waiting_job"}


class LifecycleError(RuntimeError):
    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.status_code = status_code


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def loopback_peer(peer: object) -> bool:
    value = str(peer or "").strip().lower()
    return value in {"127.0.0.1", "::1", "::ffff:127.0.0.1"}


def authorize_admin(peer: object, supplied_token: str, configured_token: str) -> bool:
    """Require loopback plus an explicitly configured high-entropy token."""
    if not loopback_peer(peer) or len(configured_token or "") < 43:
        return False
    return hmac.compare_digest(str(supplied_token or ""), configured_token)


def classify_job_snapshot(manifests: Iterable[dict], queue_ids: set[str], history: dict[str, dict]) -> dict:
    """Classify persisted jobs against read-only queue/history observations.

    Missing evidence stays UNKNOWN. This function does not mutate manifests.
    """
    active: list[str] = []
    unknown: list[str] = []
    terminal: list[str] = []
    details: list[dict] = []
    for item in manifests:
        if not isinstance(item, dict):
            continue
        job_id = str(item.get("prompt_id") or "")
        persisted = str(item.get("state") or "unknown").lower()
        if not job_id or persisted not in PENDING_JOB_STATES:
            continue
        record = history.get(job_id)
        if job_id in queue_ids:
            state = "RUNNING" if (record or {}).get("queue_state") == "running" else "QUEUED"
            active.append(job_id)
        elif record:
            events = set(record.get("events") or [])
            status = str(record.get("status") or "").lower()
            if events & {"execution_error", "execution_interrupted"} or status == "error":
                state = "FAILED_CONFIRMED"
                terminal.append(job_id)
            elif record.get("completed") or status in {"success", "completed"}:
                state = "SUCCEEDED"
                terminal.append(job_id)
            else:
                state = "UNKNOWN"
                unknown.append(job_id)
        else:
            state = "UNKNOWN"
            unknown.append(job_id)
        details.append({"job_id": job_id, "manifest_state": persisted, "observed_state": state})
    return {
        "active_job_ids": active,
        "active_job_count": len(active),
        "unknown_job_ids": unknown,
        "unknown_job_count": len(unknown),
        "terminal_job_ids": terminal,
        "observed_jobs": details,
        "auto_resume": False,
        "auto_resubmit": False,
    }


def frozen_file_identity(service_name: str, files: Iterable[Path], *, source_revision: str | None = None) -> dict:
    """Build a startup-time identity snapshot; later disk edits cannot alter it."""
    rows = []
    for path in files:
        try:
            payload = path.read_bytes()
            digest = hashlib.sha256(payload).hexdigest().upper()
            rows.append({"path": str(path.resolve()), "sha256": digest})
        except OSError:
            rows.append({"path": str(path), "sha256": None})
    material = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode("utf-8")
    build_id = f"{service_name}-{hashlib.sha256(material).hexdigest()[:16]}"
    return {"service_name": service_name, "build_id": build_id, "source_revision": source_revision,
            "files": rows}


def identity_files_match(identity: dict) -> bool:
    """Check whether on-disk files still match the frozen startup identity."""
    for row in identity.get("files", []):
        expected = row.get("sha256")
        if not expected:
            return False
        try:
            actual = hashlib.sha256(Path(row["path"]).read_bytes()).hexdigest().upper()
        except (OSError, KeyError):
            return False
        if not hmac.compare_digest(actual, str(expected).upper()):
            return False
    return True


class ServiceLifecycle:
    def __init__(self, service_name: str, identity: dict, *, audit_path: Path | None = None):
        self.service_name = service_name
        self.identity = dict(identity)
        self.audit_path = audit_path
        self._lock = threading.RLock()
        self._state = "READY"
        self._active_requests = 0
        self._active_job_ids: set[str] = set()
        self._unknown_job_ids: set[str] = set()
        self._drain_reason = ""
        self._shutdown_requested = False

    def request_started(self) -> None:
        with self._lock:
            self._active_requests += 1

    def request_finished(self) -> None:
        with self._lock:
            self._active_requests = max(0, self._active_requests - 1)

    def is_draining(self) -> bool:
        with self._lock:
            return self._state in {"DRAINING", "SAFE_TO_STOP", "STOPPED"}

    def set_job_snapshot(self, active_ids: Iterable[str], unknown_ids: Iterable[str]) -> None:
        with self._lock:
            self._active_job_ids = {str(x) for x in active_ids if x}
            self._unknown_job_ids = {str(x) for x in unknown_ids if x}

    def begin_maintenance(self, operator: str, reason: str) -> dict:
        if not operator.strip() or not reason.strip():
            raise LifecycleError("operator and reason are required", 400)
        with self._lock:
            if self._state == "STOPPED":
                raise LifecycleError("service is already stopped")
            if self._state != "READY":
                raise LifecycleError("maintenance drain has already started")
            self._state = "DRAINING"
            self._drain_reason = reason.strip()
            result = self.snapshot()
        self._audit("MAINTENANCE_DRAINING", operator, reason, result)
        return result

    def mark_safe_to_stop(self, operator: str, reason: str, *, acknowledged_unknown_ids: Iterable[str],
                          current_admin_requests: int = 1) -> dict:
        if not operator.strip() or not reason.strip():
            raise LifecycleError("operator and reason are required", 400)
        acknowledged = {str(x) for x in acknowledged_unknown_ids if x}
        with self._lock:
            if self._state != "DRAINING":
                raise LifecycleError("maintenance mode must be active before SAFE_TO_STOP")
            other_requests = max(0, self._active_requests - current_admin_requests)
            if other_requests:
                raise LifecycleError(f"{other_requests} active HTTP request(s) remain")
            if self._active_job_ids:
                raise LifecycleError(f"active jobs remain: {sorted(self._active_job_ids)}")
            unexpected = acknowledged - self._unknown_job_ids
            if unexpected:
                raise LifecycleError(f"acknowledgement contains unobserved job IDs: {sorted(unexpected)}", 400)
            missing = self._unknown_job_ids - acknowledged
            if missing:
                raise LifecycleError(f"unknown jobs must be explicitly acknowledged and preserved: {sorted(missing)}")
            self._state = "SAFE_TO_STOP"
            result = self.snapshot()
        self._audit("SAFE_TO_STOP", operator, reason, {**result, "preserved_unknown_job_ids": sorted(acknowledged)})
        return result

    def request_shutdown(self, operator: str, reason: str) -> dict:
        with self._lock:
            if self._state != "SAFE_TO_STOP":
                raise LifecycleError("shutdown requires SAFE_TO_STOP")
            self._shutdown_requested = True
            result = self.snapshot()
        self._audit("SHUTDOWN_REQUESTED", operator, reason, result)
        return result

    def mark_stopped(self) -> None:
        with self._lock:
            self._state = "STOPPED"
            result = self.snapshot()
        result["safe_to_stop_before_exit"] = bool(self._shutdown_requested)
        self._audit("STOPPED", "service", "server loop exit", result)

    def record_audit(self, event: str, operator: str, reason: str, detail: dict) -> None:
        self._audit(event, operator, reason, detail)

    def snapshot(self) -> dict:
        with self._lock:
            state = self._state
            return {
                "health": "HEALTHY",
                "readiness": "READY" if state == "READY" else "NOT_READY",
                "lifecycle_state": state,
                "safe_to_stop": state == "SAFE_TO_STOP",
                "active_requests": self._active_requests,
                "active_job_ids": sorted(self._active_job_ids),
                "active_job_count": len(self._active_job_ids),
                "unknown_job_ids": sorted(self._unknown_job_ids),
                "unknown_job_count": len(self._unknown_job_ids),
                "auto_resume": False,
                "auto_resubmit": False,
                "drain_reason": self._drain_reason,
                "shutdown_requested": self._shutdown_requested,
            }

    def _audit(self, event: str, operator: str, reason: str, detail: dict) -> None:
        if self.audit_path is None:
            return
        row = {"event": event, "service": self.service_name, "time": utc_now(),
               "operator": operator, "reason": reason, "detail": detail}
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        with self.audit_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")



def reconcile_approved_historical_unknowns(snapshot: dict, manifests: list[dict], approvals: dict,
                                           queue_ids: set[str], history: dict[str, dict]) -> dict:
    """Reclassify only explicitly approved orphaned records; no manifest mutations.

    Call this function ONLY after every queue and history probe was successful.
    """
    if snapshot.get("reconciliation") != "comfy_read_only":
        return snapshot
    approved = {}
    if isinstance(approvals, dict) and approvals.get("schema_version") == 1:
        items = approvals.get("approved_jobs", [])
        if isinstance(items, list) and len({row.get("job_id") for row in items if isinstance(row, dict)}) == len(items):
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                job_id = entry.get("job_id")
                digest = entry.get("manifest_sha256")
                if (isinstance(job_id, str) and isinstance(digest, str)
                    and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest.lower())
                    and entry.get("classification") == "STALE_ORPHANED_UNKNOWN"
                    and entry.get("approved_by") and entry.get("approved_at")
                    and entry.get("automatic_retry") is False
                    and entry.get("automatic_resubmit") is False
                    and entry.get("preserve_original_manifest") is True):
                    approved[job_id] = digest.lower()
    found = {str(row.get("prompt_id") or ""): row for row in manifests if isinstance(row, dict)}
    historical=[]
    original_unknown=list(snapshot.get("unknown_job_ids") or [])
    for jid in original_unknown:
        row=found.get(jid, {})
        if jid in queue_ids or jid in history:
            continue
        if approved.get(jid) and row.get("_manifest_sha256", "").lower() == approved[jid]:
            historical.append(jid)
    snapshot["historical_unknown_job_ids"] = sorted(historical)
    snapshot["historical_unknown_job_count"] = len(historical)
    snapshot["unknown_job_ids"] = [jid for jid in original_unknown if jid not in historical]
    snapshot["unknown_job_count"] = len(snapshot["unknown_job_ids"])
    for row in snapshot.get("observed_jobs", []):
        if row.get("job_id") in historical:
            row["observed_state"] = "ACKNOWLEDGED_STALE_UNKNOWN"
    snapshot["auto_resume"] = False
    snapshot["auto_resubmit"] = False
    return snapshot


def project_historical_job_states(rows: list[dict], snapshot: dict) -> list[dict]:
    """Project verified historical orphans as non-actionable without editing manifests."""
    if not isinstance(snapshot, dict) or snapshot.get("reconciliation") != "comfy_read_only":
        return rows
    historical = {str(value) for value in snapshot.get("historical_unknown_job_ids", []) if value}
    if not historical:
        return rows
    projected = []
    for row in rows:
        if not isinstance(row, dict):
            projected.append(row)
            continue
        job_id = str(row.get("prompt_id") or "")
        if job_id not in historical:
            projected.append(row)
            continue
        item = dict(row)
        item["recorded_state"] = row.get("state", "unknown")
        item["state"] = "historical_unknown"
        item["historical_unknown"] = True
        item["automatic_retry"] = False
        item["automatic_resubmit"] = False
        item["preserve_original_manifest"] = True
        projected.append(item)
    return projected
