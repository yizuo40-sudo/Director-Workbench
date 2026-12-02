from service_lifecycle import project_historical_job_states


def test_verified_historical_jobs_are_projected_without_mutating_original_rows():
    original = {"prompt_id": "old-id", "state": "queued", "error": ""}
    result = project_historical_job_states(
        [original],
        {"reconciliation": "comfy_read_only", "historical_unknown_job_ids": ["old-id"]},
    )

    assert result[0]["state"] == "historical_unknown"
    assert result[0]["recorded_state"] == "queued"
    assert result[0]["automatic_retry"] is False
    assert result[0]["automatic_resubmit"] is False
    assert result[0]["preserve_original_manifest"] is True
    assert original == {"prompt_id": "old-id", "state": "queued", "error": ""}


def test_unavailable_or_nonhistorical_job_states_are_left_unchanged():
    rows = [{"prompt_id": "old-id", "state": "queued"}, {"prompt_id": "live-id", "state": "running"}]
    unavailable = project_historical_job_states(
        rows, {"reconciliation": "unavailable", "historical_unknown_job_ids": ["old-id"]}
    )
    current = project_historical_job_states(
        rows, {"reconciliation": "comfy_read_only", "historical_unknown_job_ids": ["other-id"]}
    )

    assert unavailable == rows
    assert current == rows
