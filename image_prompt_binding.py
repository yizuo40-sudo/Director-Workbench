"""Bind exact image editing instructions to the active Qwen encoder."""
from copy import deepcopy
import hashlib

VERSION="2026.10.01.1"

def bind_scene_prompt_path(graph, text, mode="literal", *, prompt_node_id="515"):
    """Keep the typed Scene policy input connected to the active Qwen encoder."""
    if mode not in {"enhance", "literal"}:
        raise ValueError("Unsupported image prompt mode")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Image prompt must be nonempty text")
    prompt_node_id = str(prompt_node_id)
    node = graph.get(prompt_node_id)
    if not node or node.get("class_type") != "TextInput_":
        raise ValueError("ROUTE_ASSERTION_FAILED: Scene policy input is not active")
    if (node.get("inputs") or {}).get("text") != text:
        raise ValueError("ROUTE_ASSERTION_FAILED: Scene compiler prompt was not bound to its policy input")
    encoders = [(key, value) for key, value in graph.items()
                if value.get("class_type") == "TextEncodeQwenImage21"]
    if len(encoders) != 1:
        raise ValueError("ROUTE_ASSERTION_FAILED: Scene graph must contain exactly one active Qwen encoder")
    encoder_id, encoder = encoders[0]
    if (encoder.get("inputs") or {}).get("prompt") != [prompt_node_id, 0]:
        raise ValueError("ROUTE_ASSERTION_FAILED: Scene policy input is disconnected from the active Qwen encoder")
    return graph, {
        "mode": mode,
        "version": "scene-route-v1",
        "policy_node": prompt_node_id,
        "consumer_node": encoder_id,
        "consumer_input": "prompt",
        "prompt_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "exact_instructions": True,
        "policy_path_preserved": True,
    }

def bind_image_prompt(graph, text, mode="enhance"):
    if mode not in {"enhance","literal"}:
        raise ValueError("Unsupported image prompt mode")
    if mode=="enhance":return graph,{"mode":mode,"version":VERSION}
    if not isinstance(text,str) or not text.strip():
        raise ValueError("Image prompt must be nonempty text")
    encoders=[key for key,node in graph.items() if node.get("class_type")=="TextEncodeQwenImage21"]
    if len(encoders)!=1:
        raise ValueError("Literal image editing requires exactly one active verified Qwen image encoder; no enhancer fallback")
    bound=deepcopy(graph);key=encoders[0];inputs=bound[key].get("inputs")
    if not isinstance(inputs,dict) or "prompt" not in inputs:
        raise ValueError("Active Qwen image encoder has no prompt input")
    previous=inputs["prompt"];inputs["prompt"]=text
    return bound,{"mode":mode,"version":VERSION,"consumer_node":key,"consumer_input":"prompt",
        "prompt_sha256":hashlib.sha256(text.encode()).hexdigest(),"prior_prompt_link":previous,
        "exact_instructions":True}
