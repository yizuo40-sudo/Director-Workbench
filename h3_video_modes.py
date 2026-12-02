"""Pure helpers for H3 video task compilation and execution binding."""

from __future__ import annotations

import hashlib
from typing import Any


I2V_MODEL = "minimax_h3_fl2va_pruned_int8_convrot.safetensors"
I2V_GROUP_CLASS = "MiniMaxH3DirectorGroupImageToVideo"
GAME_CG_MODE = "anime_3d_game_cg"


def director_node_task_type(task_key: str, display_label: object) -> str:
    """Return the canonical execution enum, never the UI's localized label."""
    if str(task_key).strip().lower() == "i2v":
        return "i2v"
    return str(display_label or "r2v — 参考主体生视频(Reference to Video)")


def resolve_task_mode(data: dict[str, Any], *, has_motion_video: bool) -> str:
    requested = str(data.get("requested_task_type", data.get("task_type", ""))).strip().lower()
    if requested in {"i2v", "r2v", "rv2v"}:
        if requested == "i2v" and has_motion_video:
            raise ValueError("I2V 首帧生成不能同时绑定动作视频；请使用 RV2V 或移除动作源。")
        if requested == "rv2v" and not has_motion_video:
            raise ValueError("RV2V 必须选择已批准的动作视频；未自动退回其他模式。")
        if requested == "r2v" and has_motion_video:
            raise ValueError("请求了 R2V 但同时选择了动作视频；请明确选择 RV2V。")
        return requested
    if requested:
        raise ValueError(f"当前工作台视频编译器不支持任务模式 {requested!r}；未自动退回 R2V。")
    return "rv2v" if has_motion_video else "r2v"


def is_game_cg_mode(value: object) -> bool:
    return str(value or "").strip().lower() in {
        GAME_CG_MODE, "game_cg", "anime_3d", "cinematic_game_trailer"
    }


def compile_style_lead(style: str, visual_mode: object) -> str:
    if is_game_cg_mode(visual_mode):
        return (
            "Anime 3D cinematic game trailer, detailed hard-surface mecha, "
            "physically based metallic materials, epic space battle, large-scale energy effects. "
            f"Lighting and composition follow the requested scene and camera direction. {style}"
        ).strip()
    if style:
        return (
            f"Live-action footage photographed on location. The target video uses {style}. "
            "Skin texture and movement remain photographic; color, contrast and illumination follow the specified shot style."
        )
    return (
        "Live-action footage photographed on location, with realistic skin texture and physically plausible movement. "
        "Lighting and exposure follow the specified scene, time of day, and selected project style."
    )


def compile_i2v_prompt(*, motion: str, scene: str, camera: str, style: str,
                       visual_mode: object, soundscape: str, music: str) -> str:
    """Compile I2V instructions from this request without imposing a fixed subject or action."""
    game_cg = is_game_cg_mode(visual_mode)
    subject_label = "mecha composition" if game_cg else "subject composition"
    preserve = (
        "Maintain every visible mecha's distinct silhouette, armor geometry, palette, materials, and count throughout the shot; "
        "keep the original formation spacing while allowing the requested action to shape its visible evolution."
        if game_cg else
        "Maintain the visible subject's identity, appearance, and count throughout the shot; "
        "keep the original relative spacing while allowing the requested action to shape its visible evolution."
    )
    style_lead = (
        "Anime 3D cinematic game trailer with detailed hard-surface mecha, physically based metallic materials, "
        "epic space battle, and large-scale energy effects."
        if game_cg else compile_style_lead(style, visual_mode)
    )
    detail = (
        f"{style_lead} Begin from the supplied I2V first frame's visible design and scene. "
        f"SUBJECT ACTION (visible object-space change): {motion.strip()}. "
        f"{preserve} Keep model geometry and texture detail intact while allowing the requested position and orientation changes. "
        "Show the requested subject motion through its own object-space displacement and orientation changes, "
        "visible as on-screen position and orientation changes; "
        "follow the separately specified camera action for camera position, orientation, lens, and composition."
    )
    if scene.strip():
        detail += f" Scene and environment: {scene.strip()}."
    if camera.strip():
        detail += f" CAMERA ACTION (separate from subject motion): {camera.strip()}."
    if style.strip():
        detail += f" Visual style: {style.strip()}."
    return (
        f"subject_definitions:\n<Subject 1> is the complete {subject_label} visible in the supplied I2V first-frame image; "
        "the frame is the sole visual identity and composition source.\n\n"
        "summary:\nGenerate one image-to-video shot that begins from the supplied first frame and follows the requested action.\n\n"
        f"retention_analysis:\n<Subject 1> (throughout the target video): fully_preserved - {preserve}\n\n"
        f"detailed_description:\n{detail}\n\n"
        f"overall_soundscape:\n{soundscape}\n\n"
        f"non_diegetic_music:\n{music}"
    )


def compile_negative_prompt(visual_mode: object) -> str:
    shared = (
        "identity drift, face morphing, different person, age change, hairstyle change, outfit change, "
        "duplicated person, blurry face, fake bloom, oversharpening, oversaturated colors, "
        "teal-orange grading, artificial colored lighting, impossible geometry, deformed hands, text, logo, watermark"
    )
    if is_game_cg_mode(visual_mode):
        return shared + ", photoreal human, organic skin"
    return shared + ", CGI, 3D render, game engine, plastic skin, waxy skin, airbrushed beauty filter"


def i2v_first_frame_manifest(selected_manifest: list[dict]) -> dict:
    rows = [row for row in selected_manifest if row.get("slot") == "i2v_first_frame"]
    if len(rows) != 1:
        raise ValueError("I2V 必须且只能绑定一张正式资产库首帧图片。")
    row = rows[0]
    if not row.get("asset_id") or not row.get("file") or not row.get("comfy_filename"):
        raise ValueError("I2V 首帧资产来源或 ComfyUI 文件名缺失。")
    digest = str(row.get("sha256", "")).lower()
    if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
        raise ValueError("I2V 首帧缺少有效 SHA-256。")
    return row


def inject_i2v_execution_nodes(prompt_graph: dict, timeline: dict) -> dict:
    """Bind one hash-recorded image to the installed Director I2V group input."""
    if timeline.get("requestedSettings", {}).get("task_type") != "i2v":
        raise ValueError("I2V 图编译器只接受 task_type=i2v；拒绝模式降级。")
    frame = i2v_first_frame_manifest(timeline.get("selectionManifest") or [])
    directors = [node for node in prompt_graph.values() if node.get("class_type") == "MiniMaxH3Director"]
    unets = [node for node in prompt_graph.values() if node.get("class_type") == "UNETLoader"]
    if len(directors) != 1:
        raise ValueError("I2V 执行图必须恰有一个 MiniMaxH3Director 节点。")
    if len(unets) != 1:
        raise ValueError("I2V 执行图必须恰有一个 UNETLoader，无法安全确定 FL2VA 路径。")
    directors[0].setdefault("inputs", {})["task_type"] = "i2v"
    directors[0]["inputs"]["i2v_groups"] = ["codex_i2v_first_frame_group", 0]
    directors[0]["inputs"].pop("r2v_groups", None)
    unets[0].setdefault("inputs", {})["unet_name"] = I2V_MODEL
    prompt_graph["codex_i2v_first_frame_image"] = {
        "class_type": "LoadImage",
        "inputs": {"image": frame["comfy_filename"]},
    }
    prompt_graph["codex_i2v_first_frame_group"] = {
        "class_type": I2V_GROUP_CLASS,
        "inputs": {
            "prompt": str((timeline.get("segments") or [{}])[0].get("prompt", "")),
            "duration_sec": float(timeline.get("requestedSettings", {}).get("planned_duration_seconds", 0)),
            "first_frame": ["codex_i2v_first_frame_image", 0],
        },
    }
    timeline["i2vFirstFrame"] = {
        "asset_id": frame["asset_id"],
        "sha256": frame["sha256"],
        "file": frame["file"],
        "comfy_filename": frame["comfy_filename"],
        "loader_node_id": "codex_i2v_first_frame_image",
        "group_node_id": "codex_i2v_first_frame_group",
        "director_input": "i2v_groups",
    }
    return prompt_graph


def verify_i2v_graph_binding(prompt_graph: dict, timeline: dict, selected_manifest: list[dict]) -> dict:
    frame = i2v_first_frame_manifest(selected_manifest)
    director_rows = [(key, node) for key, node in prompt_graph.items() if node.get("class_type") == "MiniMaxH3Director"]
    unet_rows = [node for node in prompt_graph.values() if node.get("class_type") == "UNETLoader"]
    if len(director_rows) != 1 or len(unet_rows) != 1:
        raise ValueError("I2V 执行图中的 Director/UNET 数量不符合单路生产契约。")
    director_id, director = director_rows[0]
    inputs = director.get("inputs") or {}
    if str(inputs.get("task_type", "")).lower() != "i2v":
        raise ValueError("请求模式为 I2V，但 Director 节点未配置 I2V；已取消提交。")
    if inputs.get("i2v_groups") != ["codex_i2v_first_frame_group", 0]:
        raise ValueError("Director.i2v_groups 未绑定本次首帧组；已取消提交。")
    group = prompt_graph.get("codex_i2v_first_frame_group") or {}
    group_inputs = group.get("inputs") or {}
    image = prompt_graph.get("codex_i2v_first_frame_image") or {}
    if group.get("class_type") != I2V_GROUP_CLASS or group_inputs.get("first_frame") != ["codex_i2v_first_frame_image", 0]:
        raise ValueError("I2V Group.first_frame 没有连接真实 LoadImage 节点；已取消提交。")
    if image.get("class_type") != "LoadImage" or (image.get("inputs") or {}).get("image") != frame.get("comfy_filename"):
        raise ValueError("I2V LoadImage 文件与首帧资产清单不一致；已取消提交。")
    if unet_rows[0].get("inputs", {}).get("unet_name") != I2V_MODEL:
        raise ValueError("I2V 请求没有加载 FL2VA 权重；已取消提交。")
    timeline_frame = timeline.get("i2vFirstFrame") or {}
    for key in ("asset_id", "sha256", "file", "comfy_filename"):
        if timeline_frame.get(key) != frame.get(key):
            raise ValueError(f"I2V 时间线首帧 {key} 与资产清单不一致；已取消提交。")
    return {
        "mode": "i2v",
        "director_node_id": str(director_id),
        "group_node_id": "codex_i2v_first_frame_group",
        "loader_node_id": "codex_i2v_first_frame_image",
        "model": I2V_MODEL,
        "reference": {key: frame.get(key) for key in ("asset_id", "sha256", "file", "comfy_filename")},
    }
