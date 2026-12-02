"""Audit the effective prompt route used by the installed H3 Director planner."""
import hashlib


def effective_prompt_records(timeline):
    if timeline.get("installedEffectivePlan"):
        return [{**row, "scope": timeline["installedEffectivePlan"]["scope"]} for row in timeline["installedEffectivePlan"]["segments"]]
    shared = timeline.get("global") or {}
    mode = timeline.get("editMode") or "global"
    if mode == "segment" and shared.get("commonEnabled"):
        raise ValueError("Compiled segment prompts require commonEnabled=false")
    records = []
    for index, segment in enumerate(timeline.get("segments") or []):
        prompt = shared.get("prompt", "") if mode == "global" else segment.get("prompt") or shared.get("prompt", "")
        refs = shared.get("refs") or [] if mode == "global" else segment.get("refs") or []
        records.append({"segment_index": index, "segment_id": segment.get("id"),
                        "edit_mode": mode, "prompt": prompt,
                        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                        "reference_files": [item.get("imageFile") or item.get("fileName") for item in refs],
                        "scope": "planner_input_before_runtime_reinforcement"})
    if not records:
        raise ValueError("No compiled segments")
    return records


def submit_video_once(base, graph, timeline, request, save_manifest, *, reserve_manifest,
                      prompt_id=None, client_operation_id="", task_type="r2v"):
    """Atomically reserve one stable operation ID before any Comfy submission.

    A duplicate operation is returned as an existing receipt and is never
    submitted again, including after timeout, crash, or an UNKNOWN result.
    """
    import json
    import uuid
    import urllib.error
    from datetime import datetime, timezone
    operation_id = str(client_operation_id or "")
    try:
        operation_id = str(uuid.UUID(operation_id))
    except (ValueError, AttributeError):
        raise ValueError("client_operation_id must be a UUID")
    prompt_id = str(prompt_id or operation_id)
    if prompt_id != operation_id:
        raise ValueError("workbench_prompt_id must equal client_operation_id")
    receipt = {"prompt_id": prompt_id, "mode": "video", "task_type": str(task_type),
               "state": "submission_unknown", "client_operation_id": operation_id,
               "created_at": datetime.now(timezone.utc).isoformat(),
               "submitted_graph": graph, "effective_prompts": effective_prompt_records(timeline),
               "selected_assets": timeline.get("selectionManifest", []),
               "requested": timeline.get("requestedSettings", {})}
    reserved, existing = reserve_manifest(prompt_id, receipt)
    if not reserved:
        existing = existing or {"state": "unknown"}
        existing_state = str(existing.get("state", "unknown")).lower()
        reconciled = False
        if existing_state in {"unknown", "submission_unknown", "submitting", "running_unknown"}:
            observed = existing_state
            details = {"retry_submitted": False, "source": "comfy_read_only"}
            try:
                history = json.loads(request(base + "/history/" + prompt_id))
                if prompt_id in history:
                    item = history[prompt_id]
                    status = str(item.get("status", {}).get("status_str", "")).lower()
                    if item.get("status", {}).get("completed") or status in {"success", "completed"}:
                        observed = "completed"
                    elif status in {"error", "failed", "interrupted"}:
                        observed = "failed_confirmed"
                    else:
                        observed = "observed_history"
                else:
                    queue = json.loads(request(base + "/queue"))
                    for name, state in (("queue_running", "running"), ("queue_pending", "queued")):
                        rows = queue.get(name, []) if isinstance(queue, dict) else []
                        if any((len(row) > 1 and row[1] == prompt_id) if isinstance(row, (list, tuple))
                               else str(row.get("prompt_id", "")) == prompt_id for row in rows):
                            observed = state
                            break
                details["observed_state"] = observed
                details["evidence_found"] = observed != existing_state
                if observed != existing_state:
                    existing = {**existing, "state": observed,
                                "submission_reconciliation": details}
                    save_manifest(prompt_id, existing)
                    reconciled = True
            except Exception as exc:
                details["probe_error"] = type(exc).__name__
                details["observed_state"] = existing_state
            if not reconciled:
                # Keep UNKNOWN sticky when history and queue cannot prove a job.
                details["evidence_found"] = False
                existing = {**existing, "last_reconciliation": details}
                save_manifest(prompt_id, existing)
        return {"prompt_id": prompt_id, "submission_state": (existing or {}).get("state", "unknown"),
                "duplicate_operation": True, "existing_receipt": existing or {"state": "unknown"},
                "retry_submitted": False, "reconciled": reconciled}
    payload = json.dumps({"prompt": graph, "prompt_id": prompt_id,
                          "client_id": "codex-director-workbench",
                          "client_operation_id": operation_id,
                          "task_type": str(task_type)}).encode()
    try:
        result = json.loads(request(base + "/prompt", "POST", payload, "application/json"))
        if result.get("prompt_id") != prompt_id:
            details = {"reason": "prompt_id_mismatch", "retry_submitted": False}
            save_manifest(prompt_id, {**receipt, "state": "submission_unknown", "submission_reconciliation": details})
            return {"prompt_id": prompt_id, "submission_state": "submission_unknown",
                    "reconciliation": details, "node_errors": {}}
        save_manifest(prompt_id, {**receipt, "state": "queued", "comfy_prompt_id": prompt_id})
        return {**result, "submission_state": "queued"}
    except urllib.error.HTTPError as exc:
        # A client error is an explicit rejection. A server error may follow
        # acceptance, so preserve UNKNOWN and require reconciliation.
        state = "failed_confirmed" if 400 <= exc.code < 500 else "submission_unknown"
        details = {"reason": "http_error", "http_status": exc.code, "retry_submitted": False}
        save_manifest(prompt_id, {**receipt, "state": state, "submission_reconciliation": details})
        return {"prompt_id": prompt_id, "submission_state": state,
                "reconciliation": details, "node_errors": {}}
    except Exception as exc:
        # A server may have accepted the job before its response was lost.
        # Neither same UUID nor lack of a response proves idempotence.
        state = "submission_unknown"
        details = {"reason": type(exc).__name__, "retry_submitted": False}
        try:
            history = json.loads(request(base + "/history/" + prompt_id))
            if prompt_id in history:
                state = "completed" if history[prompt_id].get("status", {}).get("completed") else "observed_history"
            else:
                queue = json.loads(request(base + "/queue"))
                for name in ("queue_running", "queue_pending"):
                    if any(len(item)>1 and item[1]==prompt_id for item in queue.get(name, [])):
                        state = "running" if name=="queue_running" else "queued"
                        break
        except Exception as reconcile_error:
            details["probe_error"] = type(reconcile_error).__name__
        save_manifest(prompt_id, {**receipt, "state": state, "submission_reconciliation": details})
        return {"prompt_id": prompt_id, "submission_state": state, "reconciliation": details, "node_errors": {}}
