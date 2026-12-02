"""Compatibility checks between a compiled H3 task and its loaded model files."""


def validate_h3_task_models(prompt_graph: dict, task_key: str) -> list[str]:
    """Reject known FL2VA/Ref2VA mismatches before they reach ComfyUI."""
    names = [
        str(node.get("inputs", {}).get("unet_name", ""))
        for node in prompt_graph.values()
        if node.get("class_type") == "UNETLoader"
    ]
    recognized = [(name, name.lower()) for name in names if name]
    expected = "ref2va" if task_key in {"r2v", "rv2v", "v2v"} else "fl2va" if task_key in {"t2v", "i2v", "fl2v"} else None
    if expected:
        wrong = [name for name, lowered in recognized if ("fl2va" if "fl2va" in lowered else "ref2va" if "ref2va" in lowered else None) not in (None, expected)]
        if wrong:
            expected_label = "Ref2VA" if expected == "ref2va" else "FL2VA"
            actual_label = "FL2VA" if expected == "ref2va" else "Ref2VA"
            raise ValueError(
                f"当前任务 {task_key.upper()} 需要 {expected_label}，但工作流载入的是 {actual_label} 模型：{', '.join(wrong)}。"
                f"请切换到兼容的 H3 工作流后再提交。"
            )
    return names
