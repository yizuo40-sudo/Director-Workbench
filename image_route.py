"""Deterministic route checks for typed Qwen Image submissions."""
from __future__ import annotations

import re


SCENE_WORKFLOW_ID = "c3d954ef-364b-4b12-8dbf-70c3e887c8b4"
SCENE_ROUTE_VERSION = "scene-route-v1"
SCENE_PROMPT_NODE = "515"
SCENE_OUTPUT_NODE = "483"
SCENE_ENCODER_TYPE = "TextEncodeQwenImage21"

CHARACTER_ONLY_PROMPT_TOKENS = (
    re.compile(r"\bfor a character\b", re.I),
    re.compile(r"\bsame individual\b", re.I),
    re.compile(r"\bfrontal headshot\b", re.I),
    re.compile(r"\bprofile headshot\b", re.I),
    re.compile(r"\bfull body\b", re.I),
    re.compile(r"\brear view\b", re.I),
    re.compile(r"\bhairstyle\b", re.I),
    re.compile(r"\bcostume\b", re.I),
    re.compile(r"\bsmiling expression\b", re.I),
    re.compile(r"\bserious expression\b", re.I),
)


def _fail(message: str):
    raise ValueError(f"ROUTE_ASSERTION_FAILED: {message}")


def assert_scene_intent(*, asset_type, workflow, prompt, reference_asset_ids, scene_layout_mode="reference_sheet"):
    """Fail before service startup/upload when a scene request is misrouted."""
    if asset_type != "SCENE":
        _fail("SCENE route requires asset_type=SCENE")
    if not isinstance(workflow, dict) or workflow.get("id") != SCENE_WORKFLOW_ID:
        _fail("workflow identity does not match the published Scene workflow")
    route = workflow.get("director_route") or {}
    if route.get("asset_type") != "SCENE" or route.get("version") != SCENE_ROUTE_VERSION:
        _fail("Scene workflow route metadata is missing or stale")
    if str(route.get("prompt_input_node")) != SCENE_PROMPT_NODE:
        _fail("Scene prompt input node does not match the route contract")
    if str(route.get("text_output_node")) != SCENE_OUTPUT_NODE:
        _fail("Scene T2I output node does not match the route contract")
    if route.get("reference_policy") != "none":
        _fail("Scene reference policy is not explicitly defined")
    if scene_layout_mode not in route.get("supported_layout_modes", []):
        _fail("Scene layout mode is not supported by this workflow")
    if reference_asset_ids:
        _fail("this Scene route is text-only; references must be empty")
    if not isinstance(prompt, str) or not prompt.strip():
        _fail("Scene compiler returned an empty prompt")
    for token in CHARACTER_ONLY_PROMPT_TOKENS:
        if token.search(prompt):
            _fail(f"Scene prompt contains character-only instruction: {token.pattern}")
    if scene_layout_mode == "reference_sheet" and "MANDATORY SCENE REFERENCE SHEET" not in prompt:
        _fail("Scene reference-sheet prompt was not compiled with the Scene policy")
    if scene_layout_mode == "single_frame" and not re.search(r"\bsingle scene\b", prompt, re.I):
        _fail("single-frame Scene prompt lacks an explicit single-scene declaration")


def assert_scene_graph(*, workflow, prompt_graph, prompt, prompt_node_id, target_output_node,
                       scene_layout_mode="reference_sheet"):
    """Verify the final pruned Comfy graph carries the Scene prompt to Qwen."""
    assert_scene_intent(asset_type="SCENE", workflow=workflow, prompt=prompt, reference_asset_ids=[],
                        scene_layout_mode=scene_layout_mode)
    if str(prompt_node_id) != SCENE_PROMPT_NODE:
        _fail("Workbench selected an unexpected Scene prompt node")
    if str(target_output_node) != SCENE_OUTPUT_NODE:
        _fail("Workbench selected an unexpected Scene output branch")
    source = prompt_graph.get(SCENE_PROMPT_NODE)
    if not source or source.get("class_type") != "TextInput_":
        _fail("Scene prompt input is not present in the active graph")
    if (source.get("inputs") or {}).get("text") != prompt:
        _fail("active Scene prompt input differs from the compiled prompt")
    encoders = [node for node in prompt_graph.values() if node.get("class_type") == SCENE_ENCODER_TYPE]
    if len(encoders) != 1:
        _fail("active Scene T2I graph must have exactly one Qwen Image encoder")
    if (encoders[0].get("inputs") or {}).get("prompt") != [SCENE_PROMPT_NODE, 0]:
        _fail("Scene prompt input is not wired to the active Qwen Image encoder")
    output = prompt_graph.get(SCENE_OUTPUT_NODE)
    if not output or output.get("class_type") != "SaveImageAdvanced":
        _fail("Scene T2I output node is missing from the active graph")
    return {
        "asset_type": "SCENE",
        "workflow_id": workflow["id"],
        "workflow_version": route_version(workflow),
        "prompt_input_node": SCENE_PROMPT_NODE,
        "active_prompt_node": SCENE_PROMPT_NODE,
        "consumer_node": next(key for key, node in prompt_graph.items() if node is encoders[0]),
        "output_node": SCENE_OUTPUT_NODE,
        "reference_policy": "none",
    }


def route_version(workflow):
    route = workflow.get("director_route") or {}
    return route.get("version", "")
