"""Shared scene graph preparation used by both real submission and dry-run."""

from __future__ import annotations

import hashlib
import json

from image_prompt_binding import bind_scene_prompt_path
from image_route import assert_scene_graph, assert_scene_intent


def _canonical_sha256(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def prepare_scene_execution_graph(*, workflow: dict, prompt_graph: dict, prompt: str,
                                  prompt_node_id: str, target_output_node: str,
                                  scene_layout_mode: str, prompt_mode: str,
                                  reference_asset_ids: list[str] | None,
                                  prune_execution_graph) -> dict:
    """Apply the production scene branch/prompt binding/assertion exactly once.

    This function is intentionally pure: it never accesses ComfyUI, files,
    model loaders, job manifests, or the GPU. The real submit path and the
    read-only preflight both call it.
    """
    references = [str(value) for value in (reference_asset_ids or [])]
    assert_scene_intent(asset_type="SCENE", workflow=workflow, prompt=prompt,
                        reference_asset_ids=references,
                        scene_layout_mode=scene_layout_mode)

    graph = prune_execution_graph(prompt_graph, (str(target_output_node),))
    effective_prompt_node = str(prompt_node_id)
    if effective_prompt_node not in graph and "nodes" in workflow:
        active_text_inputs = [
            str(node.get("id")) for node in workflow.get("nodes", [])
            if node.get("type") == "TextInput_"
            and str(node.get("id")) in graph
            and "text" in (graph[str(node.get("id"))].get("inputs") or {})
        ]
        if len(active_text_inputs) == 1:
            effective_prompt_node = active_text_inputs[0]
            graph[effective_prompt_node]["inputs"]["text"] = prompt

    graph, binding = bind_scene_prompt_path(
        graph, prompt, prompt_mode, prompt_node_id=str(prompt_node_id)
    )
    effective_prompt_node = str(binding["consumer_node"])
    route = assert_scene_graph(
        workflow=workflow,
        prompt_graph=graph,
        prompt=prompt,
        prompt_node_id=str(prompt_node_id),
        target_output_node=str(target_output_node),
        scene_layout_mode=scene_layout_mode,
    )
    return {
        "prompt_graph": graph,
        "prompt_binding": binding,
        "route_assertion": route,
        "effective_prompt_node": effective_prompt_node,
        "graph_sha256": _canonical_sha256(graph),
        "prompt_sha256": binding.get("prompt_sha256") or hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
    }

