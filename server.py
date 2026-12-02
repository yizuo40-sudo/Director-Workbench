from __future__ import annotations

import json
import sys
import os
import re
import shutil
import secrets
import base64
import hashlib
import importlib.util
import mimetypes
import math
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
import threading
import subprocess
import time
import webbrowser
import getpass
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from image_prompt_binding import bind_image_prompt, bind_scene_prompt_path
from image_route import assert_scene_graph, assert_scene_intent
from sequence_planner import nearest_h3_frame_count, plan_h3_shot_frames
from workflow_adapter import validate_h3_task_models
from h3_video_modes import (
    GAME_CG_MODE, I2V_MODEL, compile_i2v_prompt, compile_negative_prompt, compile_style_lead,
    director_node_task_type, inject_i2v_execution_nodes, is_game_cg_mode, resolve_task_mode,
    verify_i2v_graph_binding,
)
from character_compiler import bind_character_package_identity, compile_character_references, select_core_character_references
from h3_prompt_compiler import validate_h3_prompt, prompt_diagnostics, render_dialogue
from h3_submission_contract import effective_prompt_records, submit_video_once
from h3_effective_preflight import installed_preflight
from image_route import SCENE_WORKFLOW_ID, SCENE_ROUTE_VERSION
from scene_route_execution import prepare_scene_execution_graph
from service_lifecycle import (
    LifecycleError, ServiceLifecycle, authorize_admin, classify_job_snapshot,
    frozen_file_identity, identity_files_match, utc_now, reconcile_approved_historical_unknowns,
    project_historical_job_states,
)


def scene_environment_reference_lines(subject_no: int, picture: str) -> tuple[str, str]:
    """Describe scene references without inventing openings absent from the image."""
    subject = (
        f"<Subject {subject_no}> is the scene environment shown in {picture}; preserve its "
        "room geometry, furniture, and spatial layout exactly as shown, including the "
        "presence or absence and placement of windows and other openings. Treat the image "
        "lighting as a reference only; follow the requested time of day and lighting in the shot prompt."
    )
    retention = (
        f"<Subject {subject_no}> (throughout the scene): partially_preserved - retain the "
        "room geometry, furniture, and spatial arrangement exactly as shown, including "
        "whether windows or other openings are present or absent and their placement; "
        "adapt illumination to the explicit shot lighting while keeping it physically plausible."
    )
    return subject, retention

os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

ROOT = Path(__file__).resolve().parent
from resource_coordinator import gpu_lock, ResourceBusy, ensure_comfy_idle, validate_or_claim_standalone_media
EDIT_ENGINE_PATH = ROOT / "director-edit-mcp" / "server.py"
EDIT_ENGINE_SPEC = importlib.util.spec_from_file_location("director_edit_engine", EDIT_ENGINE_PATH)
if not EDIT_ENGINE_SPEC or not EDIT_ENGINE_SPEC.loader:
    raise RuntimeError(f"找不到剪辑侧车：{EDIT_ENGINE_PATH}")
EDIT_ENGINE = importlib.util.module_from_spec(EDIT_ENGINE_SPEC)
EDIT_ENGINE_SPEC.loader.exec_module(EDIT_ENGINE)
EXPORTS = ROOT / "exports"
EXPORTS.mkdir(exist_ok=True)
ASSETS = ROOT / "assets"
ASSETS.mkdir(exist_ok=True)
JOBS = ROOT / "work" / "jobs"
JOBS.mkdir(parents=True, exist_ok=True)
CHARACTERS = ROOT / "work" / "characters.json"
MODEL_FINGERPRINTS = ROOT / "work" / "model_fingerprints.json"
JOBS_LOCK = threading.Lock()
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".json": "application/json; charset=utf-8", ".md": "text/markdown; charset=utf-8"}
MAX_REQUEST = 80 * 1024 * 1024
COMFY_PORTABLE = Path(os.environ.get("DIRECTOR_COMFY_HOME", str(ROOT / "runtime" / "ComfyUI_windows_portable"))).expanduser().resolve()
COMFY_RUNTIME = Path(os.environ.get("DIRECTOR_COMFY_RUNTIME", str(ROOT / "data" / "comfy"))).expanduser().resolve()
COMFY_MODEL_DIR = Path(os.environ.get("DIRECTOR_COMFY_MODEL_DIR", str(ROOT / "models"))).expanduser().resolve()
COMFY_EXTRA_MODEL_PATHS = Path(os.environ.get("DIRECTOR_COMFY_EXTRA_MODEL_PATHS", str(ROOT / "config" / "extra-model-paths.yaml"))).expanduser().resolve()
COMFY_START_LOCK = threading.Lock()
COMFY_PROCESS = None
SCENE_WORKFLOW_FILE = ROOT / "templates" / "library" / "01-qwen-image-2.1-scene-bible.json"
SHOT_WORKFLOW_FILE = ROOT / "templates" / "library" / "01-qwen-image-2.1-shot.json"
I2V_WORKFLOW_FILE = ROOT / "templates" / "library" / "03-minimax-h3-director-i2v.json"
WORKFLOW_CATALOG_FILE = ROOT / "templates" / "library" / "catalog.json"
DIRECTOR_IMAGE_STANDARD_FILE = ROOT / "image_standard.py"
_DIRECTOR_IMAGE_STANDARD = None
SOURCE_REVISION = os.environ.get("DIRECTOR_WORKBENCH_SOURCE_REVISION")
STARTED_AT = utc_now()
BUILD_IDENTITY = frozen_file_identity(
    "director-workbench",
    [Path(__file__), ROOT / "image_route.py", ROOT / "image_prompt_binding.py",
     ROOT / "scene_route_execution.py", ROOT / "sequence_planner.py", ROOT / "workflow_adapter.py",
     ROOT / "character_compiler.py", ROOT / "h3_prompt_compiler.py", ROOT / "h3_submission_contract.py",
     EDIT_ENGINE_PATH, ROOT / "image_standard.py", ROOT / "resource_coordinator.py", ROOT / "service_lifecycle.py", ROOT / "h3_video_modes.py",
     ROOT / "h3_effective_preflight.py", ROOT / "h3_installed_parser.py", DIRECTOR_IMAGE_STANDARD_FILE,
     SCENE_WORKFLOW_FILE, SHOT_WORKFLOW_FILE, I2V_WORKFLOW_FILE, WORKFLOW_CATALOG_FILE],
    source_revision=SOURCE_REVISION,
)
BUILD_IDENTITY.update({
    "pid": os.getpid(), "startup_time": STARTED_AT,
    "protocol_version": "director-workbench-lifecycle-v1",
    "scene_route_assertion_version": SCENE_ROUTE_VERSION,
    "workflow_hash": next((row["sha256"] for row in BUILD_IDENTITY["files"] if row["path"].endswith("01-qwen-image-2.1-scene-bible.json")), None),
    "shot_workflow_hash": next((row["sha256"] for row in BUILD_IDENTITY["files"] if row["path"].endswith("01-qwen-image-2.1-shot.json")), None),
    "i2v_workflow_hash": next((row["sha256"] for row in BUILD_IDENTITY["files"] if row["path"].endswith("03-minimax-h3-director-i2v.json")), None),
    "catalog_hash": next((row["sha256"] for row in BUILD_IDENTITY["files"] if row["path"].endswith("catalog.json")), None),
    "supported_capabilities": ["maintenance_drain", "graceful_shutdown", "readiness", "scene_route_preflight", "shot_route_preflight", "h3_i2v_fl2va", "h3_game_cg_style", "provenance"],
})
LIFECYCLE = ServiceLifecycle(
    "director-workbench", BUILD_IDENTITY,
    audit_path=ROOT / "logs" / "service-lifecycle.jsonl",
)
MAINTENANCE_TOKEN = os.environ.get("DIRECTOR_WORKBENCH_ADMIN_TOKEN", "")
HTTP_SERVER = None


def three_d_source_roots() -> list[Path]:
    configured = os.environ.get("DIRECTOR_3D_SOURCE_ROOTS", "").strip()
    values = [part for part in configured.split(os.pathsep) if part.strip()]
    if not values:
        values = [str(ROOT / "data" / "3d-outputs")]
    return [Path(value).expanduser().resolve() for value in values]
def safe_name(value: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", value.strip())[:50].strip("_")
    return name or "character_project"


def make_pack(data: dict) -> bytes:
    refs = data.get("refs") or []
    shots = data.get("shots") or []
    if len(refs) != 3 or any(not r.get("data") for r in refs):
        raise ValueError("请先放入三张角色参考图（正脸、全身、侧脸）。")
    if not shots:
        raise ValueError("请至少保留一个测试镜头。")

    import base64
    import io

    def media_ref(slot: int, filename: str) -> dict:
        return {"index": slot, "imageFile": f"shared_params/{filename}", "fileName": filename, "type": "input", "subfolder": "shared_params", "imageB64": ""}

    common_refs = []
    files: dict[str, bytes] = {}
    for index, ref in enumerate(refs):
        raw = ref.get("data", "")
        if "," not in raw:
            raise ValueError(f"第 {index + 1} 张参考图数据格式错误。")
        header, encoded = raw.split(",", 1)
        try:
            blob = base64.b64decode(encoded, validate=True)
        except Exception as exc:
            raise ValueError(f"第 {index + 1} 张参考图无法解码。") from exc
        if len(blob) > 20 * 1024 * 1024:
            raise ValueError(f"第 {index + 1} 张参考图超过 20 MB。")
        mime = header.split(";", 1)[0].split(":", 1)[-1].lower()
        ext = {"image/jpeg": ".jpg", "image/jpg": ".jpg", "image/webp": ".webp", "image/png": ".png"}.get(mime)
        if not ext:
            raise ValueError("参考图只支持 JPG、PNG 或 WebP。")
        filename = f"Picture{index + 1}{ext}"
        files[f"shared_params/{filename}"] = blob
        common_refs.append(media_ref(index, filename))

    global_prompt = (
        "At 0.00 seconds, reference <Picture 1>, <Picture 2>, and <Picture 3>. "
        "All three images show the same protagonist. Picture 1 is the authority for exact facial identity; "
        "Picture 2 defines body proportions and the complete outfit; Picture 3 defines the 30–45 degree profile "
        "and hairstyle silhouette. Preserve the same face, apparent age, skin tone, hairstyle, body proportions, "
        "outfit, colors, materials, and accessories in every frame. Do not redesign, age, duplicate, or morph the person. "
        "Use a medium or medium close-up for dialogue. Each shot has one main action and at most two camera moves. "
        "Maintain coherent screen direction, lighting, environment geometry, and prop placement. No text or logos."
    )
    fps = 24
    segments = []
    cursor = 0
    for i, shot in enumerate(shots):
        duration = max(3, min(8, int(shot.get("duration", 5))))
        frames = duration * fps + 4
        prompt = (shot.get("prompt") or "").strip()
        if not prompt:
            raise ValueError(f"第 {i + 1} 个镜头还没有分镜描述。")
        segments.append({
            "id": f"s{i}", "start": cursor, "length": frames, "frameCount": frames,
            "durationSec": duration, "prompt": prompt,
            "taskType": "", "refs": [], "referenceVideo": {}, "genImage": {"imageFile": ""},
            "negativePrompt": "identity drift, face morphing, different person, age change, hairstyle change, outfit change, duplicated person, blurry face, text, logo, watermark",
        })
        cursor += frames

    timeline = {
        "version": 4, "editMode": "global", "timelineMode": "gen_blank", "totalFrames": cursor,
        "frameRate": fps, "width": 864, "height": 480, "refMaxSize": 864,
        "output": {"mode": "fixed", "longEdge": 864, "width": 864, "height": 480, "maxExportFrames": 0, "exportMode": "all", "continuityEnabled": False, "continuityOverlapFrames": 9},
        "videoClips": [], "video": {"fileName": "", "videoFile": "", "subfolder": "", "type": "input", "frames": [], "frameMap": []},
        "global": {"taskType": "r2v — 参考主体生视频(Reference to Video)", "prompt": global_prompt, "commonEnabled": True, "commonCollapsed": False, "refs": common_refs, "refAudios": [], "refVideos": [], "referenceVideo": {}, "continuousReference": False, "genImage": {"imageFile": ""}},
        "segments": segments, "gen": {"defaultFrameCount": 124}, "runSelectEnabled": False, "runSelection": [],
    }
    pack_meta = {"format": "minimax-h3-director-pack", "formatVersion": 1, "taskType": "r2v", "widgets": {"steps": 25, "sampler": "res_multistep", "scheduler": "simple", "cfg": 1, "shift_video": 12, "shift_audio": 3, "seed": int(data.get("seed", 1054111452321702)), "task_type": "r2v"}, "output": timeline["output"]}
    shared = {"commonEnabled": True, "commonCollapsed": False, "prompt": global_prompt, "refs": common_refs, "refAudios": [], "refVideos": []}
    with zipfile.ZipFile((buf := io.BytesIO()), "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pack.json", json.dumps(pack_meta, ensure_ascii=False, indent=2))
        zf.writestr("shared_params/shared_params.json", json.dumps(shared, ensure_ascii=False, indent=2))
        for path, blob in files.items():
            zf.writestr(path, blob)
        for i, segment in enumerate(segments, 1):
            zf.writestr(f"asset_groups/{i:02d}/group.json", json.dumps(segment, ensure_ascii=False, indent=2))
        zf.writestr("timeline.json", json.dumps(timeline, ensure_ascii=False, indent=2))
    return buf.getvalue()


def comfy_base(value: str) -> str:
    parsed = urllib.parse.urlparse((value or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("请填写有效的 ComfyUI 地址，例如 http://127.0.0.1:8188")
    return value.strip().rstrip("/")


def comfy_request(url: str, method: str = "GET", body: bytes | None = None, content_type: str | None = None):
    headers = {}
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20 if method == "GET" else 60) as response:
        return response.read()


def comfy_is_ready(base: str, timeout: float = 2) -> bool:
    try:
        with urllib.request.urlopen(f"{base}/system_stats", timeout=timeout) as response:
            return response.status == 200
    except Exception:
        return False


def start_local_comfy(base: str, wait_seconds: int = 150) -> None:
    """Start the installed portable H3 ComfyUI only when the user submits a job."""
    global COMFY_PROCESS
    parsed = urllib.parse.urlparse(base)
    if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise RuntimeError("ComfyUI 未连接；自动启动只适用于本机 127.0.0.1:8188。")
    with COMFY_START_LOCK:
        if comfy_is_ready(base):
            return
        python = COMFY_PORTABLE / "python_embeded" / "python.exe"
        main = COMFY_PORTABLE / "ComfyUI" / "main.py"
        if not python.is_file() or not main.is_file():
            raise RuntimeError(f"找不到本机 ComfyUI 程序：{COMFY_PORTABLE}")
        for folder in ("input", "output", "temp", "user"):
            (COMFY_RUNTIME / folder).mkdir(parents=True, exist_ok=True)
        log_path = EXPORTS / "comfyui_autostart.log"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # H3 Windows compatibility verified by a real 124-frame R2V video on 2026-10-23.
        # The H3 UNET pread patch is opt-in and restricted to listed diffusion weights;
        # ordinary image files still use their original safetensors backend.
        comfy_env = os.environ.copy()
        comfy_env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", COMFY_H3_UNET_PREAD="1")
        with log_path.open("ab") as log:
            log.write(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}] Starting local ComfyUI\n".encode())
            COMFY_PROCESS = subprocess.Popen(
                [str(python), str(main), "--windows-standalone-build", "--listen", "127.0.0.1", "--port", "8188",
                 "--input-directory", str(COMFY_RUNTIME / "input"), "--output-directory", str(COMFY_RUNTIME / "output"),
                 "--temp-directory", str(COMFY_RUNTIME / "temp"), "--user-directory", str(COMFY_RUNTIME / "user"),
                 "--extra-model-paths-config", str(COMFY_EXTRA_MODEL_PATHS),
                 "--disable-async-offload", "--disable-dynamic-vram", "--disable-pinned-memory"],
                cwd=str(COMFY_PORTABLE), env=comfy_env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=flags,
            )
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            if comfy_is_ready(base):
                return
            if COMFY_PROCESS.poll() is not None:
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
                raise RuntimeError(f"ComfyUI 启动后立即退出。启动日志：{log_path}\n{tail}")
            time.sleep(2)
        raise RuntimeError(f"ComfyUI 正在启动但尚未就绪。可稍等片刻后再点生成；启动日志：{log_path}")


def workflow_nodes(workflow: dict) -> tuple[list, list]:
    return workflow.get("nodes", []), workflow.get("links", [])


def workflow_inspect(workflow: dict) -> dict:
    if "nodes" not in workflow:
        graph = workflow.get("prompt", workflow)
        prompts, images, videos = [], [], []
        for node_id, node in graph.items():
            if not isinstance(node, dict):
                continue
            typ = str(node.get("class_type", ""))
            inputs = node.get("inputs", {})
            has_prompt_input = any(str(key).lower() in ("text", "prompt", "positive", "prompt_text") for key in inputs)
            if has_prompt_input or "TextEncode" in typ or "CLIPTextEncode" in typ:
                prompts.append({"id": str(node_id), "type": typ or "Prompt", "label": typ or "Prompt"})
            if "LoadImage" in typ:
                images.append({"id": str(node_id), "type": typ, "label": typ})
            if "LoadVideo" in typ or "VideoLoader" in typ:
                videos.append({"id": str(node_id), "type": typ, "label": typ})
        return {"format": "api", "prompts": prompts, "images": images, "videos": videos}
    prompts, images, videos = [], [], []
    workflow_nodes = workflow.get("nodes", [])
    nodes_by_id = {str(node.get("id")): node for node in workflow_nodes}
    links_by_id = {str(link[0]): link for link in workflow.get("links", []) if isinstance(link, list) and len(link) >= 6}
    reference_slots = {}
    for node in workflow_nodes:
        if node.get("type") != "SetNode":
            continue
        values = node.get("widgets_values") or []
        name = str(values[0] if values else node.get("properties", {}).get("previousName", ""))
        inputs = node.get("inputs") or []
        link = links_by_id.get(str(inputs[0].get("link"))) if inputs else None
        if link and str(link[1]) in nodes_by_id and "LoadImage" in str(nodes_by_id[str(link[1])].get("type", "")):
            reference_slots[str(link[1])] = name
    for node in workflow_nodes:
        typ = str(node.get("type", ""))
        if typ in ("TextInput_", "String", "Text Multiline", "PrimitiveStringMultiline") or "Prompt" in typ or "TextEncode" in typ:
            node_id = str(node.get("id"))
            if typ == "TextInput_":
                label = f"提示词输入框（节点 {node_id}）"
            elif "TextGenerate" in typ:
                label = f"提示词自动扩写节点（{node_id}）"
            elif "TextEncode" in typ:
                label = f"提示词编码节点（{node_id}）"
            else:
                label = node.get("title") or node.get("properties", {}).get("Node name for S&R") or typ
            prompts.append({"id": node_id, "type": typ, "label": label})
        if "LoadImage" in typ or typ == "Image Loader":
            node_id = str(node.get("id"))
            slot = reference_slots.get(node_id)
            match = re.search(r"(\d+)", slot or "")
            label = f"参考图片输入 {match.group(1)}（节点 {node_id}）" if match else f"图片输入位置（节点 {node_id}）"
            images.append({"id": node_id, "type": typ, "label": label})
        if "LoadVideo" in typ or "VideoLoader" in typ:
            videos.append({"id": str(node.get("id")), "type": typ, "label": node.get("title") or f"{typ} · {node.get('id')}"})
    return {"format": "ui", "prompts": prompts, "images": images, "videos": videos}


def ui_to_api(workflow: dict, prompt_value: str = "", prompt_node_id: str = "", source_name: str = "", source_node_id: str = "", source_names: dict[str, str] | None = None) -> dict:
    nodes, links = workflow_nodes(workflow)
    raw_links = {str(link[0]): link for link in links if isinstance(link, list) and len(link) >= 6}
    nodes_by_id = {str(node.get("id")): node for node in nodes}
    source_names = source_names or {}
    setters: dict[str, list[dict]] = {}
    getters = []
    for node in nodes:
        if node.get("type") == "SetNode":
            name = str((node.get("widgets_values") or [""])[0] or node.get("properties", {}).get("previousName") or "")
            if name:
                setters.setdefault(name, []).append(node)
        elif node.get("type") == "GetNode":
            name = str((node.get("widgets_values") or [""])[0] or "")
            getters.append((node, name))

    # Only pass selected identity pictures into Qwen's reference encoder.
    # Its graph exposes nine picture slots and may contain stale example
    # images in the unused slots; these would otherwise blend extra people
    # into the generated character board.
    active_reference_names = set()
    reference_source_ids = set()
    for name, matches in setters.items():
        if not re.fullmatch(r"(?:图|Picture)\s*\d+", name, flags=re.IGNORECASE):
            continue
        for setter in matches:
            inputs = setter.get("inputs") or []
            link = raw_links.get(str(inputs[0].get("link"))) if inputs else None
            if not link:
                continue
            source_id = str(link[1])
            reference_source_ids.add(source_id)
            if source_id in source_names:
                active_reference_names.add(name)
    inactive_reference_names = set()
    if source_names:
        inactive_reference_names = {
            name for name in setters
            if re.fullmatch(r"(?:图|Picture)\s*\d+", name, flags=re.IGNORECASE)
            and name not in active_reference_names
        }

    # KJNodes Set/Get nodes are front-end-only routing helpers. ComfyUI's
    # frontend rewrites them to direct links before queueing; do the same for
    # this API-backed workbench, without changing the saved/original workflow.
    resolved: dict[tuple[str, int], list] = {}
    resolving: set[tuple[str, int]] = set()

    def node_output_source(node_id: str, slot: int) -> list:
        key = (node_id, slot)
        if key in resolved:
            return resolved[key]
        if key in resolving:
            raise ValueError("工作流的 Set/Get 连线形成了循环，请在 ComfyUI 中检查该工作流。")
        node = nodes_by_id.get(node_id)
        if not node:
            return [node_id, slot]
        typ = node.get("type")
        if typ == "SetNode":
            inputs = node.get("inputs") or []
            link_id = inputs[0].get("link") if inputs else None
            if link_id is None or str(link_id) not in raw_links:
                raise ValueError(f"Set 节点“{node.get('title') or node_id}”没有连接输入。")
            link = raw_links[str(link_id)]
            resolving.add(key)
            result = node_output_source(str(link[1]), int(link[2]))
            resolving.discard(key)
            resolved[key] = result
            return result
        if typ == "GetNode":
            name = str((node.get("widgets_values") or [""])[0] or "")
            matches = setters.get(name, [])
            if len(matches) != 1:
                raise ValueError(f"Get 节点“{node.get('title') or node_id}”找不到唯一同名 Set（{name or '未命名'}）。")
            resolving.add(key)
            result = node_output_source(str(matches[0].get("id")), 0)
            resolving.discard(key)
            resolved[key] = result
            return result
        # The Qwen template's optional LoRA node is saved in ComfyUI bypass
        # mode. Preserve that choice while resolving its model broadcast.
        if typ == "LoraLoaderModelOnly" and node.get("mode") == 4:
            output = (node.get("outputs") or [{}])[slot]
            output_type = output.get("type")
            source_input = next((item for item in node.get("inputs", []) if item.get("type") == output_type and item.get("link") is not None), None)
            if source_input:
                link = raw_links.get(str(source_input["link"]))
                if link:
                    resolving.add(key)
                    result = node_output_source(str(link[1]), int(link[2]))
                    resolving.discard(key)
                    resolved[key] = result
                    return result
        return [node_id, slot]

    link_map = {}
    for link_id, link in raw_links.items():
        origin_id, origin_slot = str(link[1]), int(link[2])
        origin_node = nodes_by_id.get(origin_id)
        if origin_node and (origin_node.get("type") in ("SetNode", "GetNode") or (origin_node.get("type") == "LoraLoaderModelOnly" and origin_node.get("mode") == 4)):
            helper_name = str((origin_node.get("widgets_values") or [""])[0] or "")
            if helper_name in inactive_reference_names:
                continue
        if origin_node and (origin_node.get("type") in ("SetNode", "GetNode") or (origin_node.get("type") == "LoraLoaderModelOnly" and origin_node.get("mode") == 4)):
            link_map[link_id] = node_output_source(origin_id, origin_slot)
        else:
            link_map[link_id] = [origin_id, origin_slot]
    result = {}
    prompt_applied = False
    source_applied = False
    for node in nodes:
        node_id = str(node.get("id"))
        if node.get("mode") == 2:
            continue
        typ = node.get("type")
        if typ in ("SetNode", "GetNode"):
            continue
        if str(typ or "").startswith("Anything Everywhere"):
            continue
        if typ == "LoraLoaderModelOnly" and node.get("mode") == 4:
            continue
        if typ == "LoadImage" and node_id in reference_source_ids and node_id not in source_names:
            continue
        # Workflow note cards carry instructions for people, not executable
        # ComfyUI operations. Keep them in the imported workflow, omit them
        # from the execution payload.
        if typ == "MarkdownNote" or (not (node.get("inputs") or node.get("outputs")) and not (node.get("title") and node.get("widgets_values"))):
            if not any(str(link[1]) == node_id or str(link[3]) == node_id for link in links if isinstance(link, list) and len(link) >= 6):
                continue
        api_inputs = {}
        named = node.get("widgets_values_named") or {}
        raw_values = node.get("widgets_values") or []
        sequential = 0
        for inp in node.get("inputs", []):
            # IMAGEUPLOAD is a browser-only file picker, not a ComfyUI node input.
            if inp.get("type") == "IMAGEUPLOAD":
                continue
            name = inp.get("name")
            widget = inp.get("widget")
            value = None
            if widget:
                widget_name = widget.get("name") or name
                value = named.get(widget_name, named.get(name))
                if value is None and sequential < len(raw_values):
                    value = raw_values[sequential]
                sequential += 1
            if inp.get("link") is not None and str(inp.get("link")) in link_map:
                api_inputs[name] = link_map[str(inp["link"])]
                continue
            if not widget:
                continue
            widget_name = widget.get("name") or name
            if node_id == prompt_node_id and not prompt_applied and ("text" in str(widget_name).lower() or "prompt" in str(widget_name).lower() or widget_name == name):
                value = prompt_value
                prompt_applied = True
            if node_id in source_names and (widget_name in ("image", "video", "upload") or name in ("image", "video", "upload")):
                value = source_names[node_id]
            elif node_id == source_node_id and not source_applied and (widget_name in ("image", "video", "upload") or name in ("image", "video", "upload")):
                value = source_name
                source_applied = True
            if value is not None:
                api_inputs[name] = value
        cls = node.get("properties", {}).get("Node name for S&R") or typ
        result[node_id] = {"class_type": cls, "inputs": api_inputs}

    # Anything Everywhere is a front-end routing helper. Recreate its
    # type-based links for API submissions, using the same explicit outputs
    # that the saved graph broadcasts to unconnected compatible sockets.
    broadcasts = []
    for helper in nodes:
        if not str(helper.get("type", "")).startswith("Anything Everywhere"):
            continue
        for input_item in helper.get("inputs") or []:
            link_id = input_item.get("link")
            if link_id is None or str(link_id) not in link_map:
                continue
            source_id, source_slot = link_map[str(link_id)]
            source_node = nodes_by_id.get(str(source_id))
            source_output = (source_node.get("outputs") or [])[int(source_slot)] if source_node and int(source_slot) < len(source_node.get("outputs") or []) else {}
            source_type = source_output.get("type")
            if source_type:
                broadcasts.append((str(source_id), int(source_slot), source_type))
    for target in nodes:
        target_id = str(target.get("id"))
        if target_id not in result or str(target.get("type", "")).startswith("Anything Everywhere"):
            continue
        if target.get("type") == "LoraLoaderModelOnly" and target.get("mode") == 4:
            continue
        for target_input in target.get("inputs") or []:
            if target_input.get("link") is not None:
                continue
            target_type = target_input.get("type")
            matches = [(source_id, source_slot) for source_id, source_slot, source_type in broadcasts if source_type == target_type]
            if len(matches) == 1:
                result[target_id]["inputs"][str(target_input.get("name"))] = list(matches[0])
            elif len(matches) > 1:
                raise ValueError(f"工作流有多个“Anything Everywhere”广播匹配到节点 {target_id} 的 {target_input.get('name')}，请整理输入连线。")
    return result


def apply_image_resolution(workflow: dict, prompt_graph: dict, tier: str) -> dict:
    """Apply a user-selected long-edge resolution to common Qwen image graphs."""
    edge_by_tier = {"720p": 1280, "1080p": 1920}
    tier = str(tier or "720p").lower()
    if tier not in edge_by_tier:
        raise ValueError("图片分辨率请选择 720P 或 1080P。")
    edge = edge_by_tier[tier]
    nodes, _links = workflow_nodes(workflow)
    selector_ids: set[str] = set()
    dimensions: dict[str, tuple[int, int, float]] = {}
    for node in nodes:
        node_id = str(node.get("id", ""))
        node_type = str(node.get("type", ""))
        widgets = node.get("widgets_values") or []
        if node_type == "ResolutionSelector":
            selector_ids.add(node_id)
            aspect = str(widgets[0]) if widgets else "1:1"
            match = re.search(r"(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)", aspect)
            width_ratio, height_ratio = (float(match.group(1)), float(match.group(2))) if match else (1.0, 1.0)
            ratio = min(width_ratio, height_ratio) / max(width_ratio, height_ratio)
            # ResolutionSelector uses Mi-pixels (1024*1024) and preserves the
            # orientation of its ratio. Keep the requested long edge exact.
            megapixels = round((edge * edge * ratio) / (1024 * 1024), 6)
            while len(widgets) < 3:
                widgets.append(None)
            widgets[1] = megapixels
            node["widgets_values"] = widgets
            if node_id in prompt_graph:
                prompt_graph[node_id].setdefault("inputs", {})["megapixels"] = megapixels
            try:
                multiple = max(1, int(widgets[2]))
            except (TypeError, ValueError, IndexError):
                multiple = 8
            scale = math.sqrt((megapixels * 1024 * 1024) / (width_ratio * height_ratio))
            width = round(width_ratio * scale / multiple) * multiple
            height = round(height_ratio * scale / multiple) * multiple
            dimensions[node_id] = (width, height, megapixels)
        elif node_type == "TextEncodeQwenImage21":
            while len(widgets) < 3:
                widgets.append(None)
            widgets[2] = edge
            node["widgets_values"] = widgets
            if node_id in prompt_graph:
                prompt_graph[node_id].setdefault("inputs", {})["resolution"] = edge

    for node in nodes:
        node_id = str(node.get("id", ""))
        node_type = str(node.get("type", ""))
        if node_type not in ("EmptyLatentImage", "EmptySD3LatentImage"):
            continue
        inputs = node.get("inputs") or []
        widgets = node.get("widgets_values") or []
        names = {str(item.get("name")): item for item in inputs if isinstance(item, dict)}
        width_input, height_input = names.get("width"), names.get("height")
        # When a ResolutionSelector is wired in, its megapixel output drives
        # both dimensions. Otherwise scale the existing latent dimensions.
        if (width_input and width_input.get("link") is not None) or (height_input and height_input.get("link") is not None):
            continue
        try:
            old_w, old_h = int(widgets[0]), int(widgets[1])
        except (TypeError, ValueError, IndexError):
            old_w = old_h = 1024
        ratio = min(old_w, old_h) / max(old_w, old_h) if max(old_w, old_h) else 1.0
        width, height = (round(edge * ratio / 32) * 32, round(edge / 32) * 32) if old_w <= old_h else (round(edge / 32) * 32, round(edge * ratio / 32) * 32)
        while len(widgets) < 3:
            widgets.append(None)
        widgets[0], widgets[1] = width, height
        node["widgets_values"] = widgets
        if node_id in prompt_graph:
            prompt_graph[node_id].setdefault("inputs", {}).update({"width": width, "height": height})
    return {"tier": tier, "long_edge": edge, "resolution_selectors": len(selector_ids), "dimensions": dimensions}


def prune_execution_graph(prompt_graph: dict, root_ids: tuple[str, ...] = (), preferred_outputs: tuple[str, ...] = ("SaveImageAdvanced", "SaveImage", "SaveAnimatedWEBP", "VHS_VideoCombine")) -> dict:
    """Keep only nodes that contribute to actual output nodes.

    Some imported graphs include disconnected examples (for example an
    optional video-upscaling demo beside the Qwen character-board workflow).
    Those branches should not make an otherwise valid generation depend on
    unrelated input files or model weights.
    """
    by_type: dict[str, list[str]] = {}
    for node_id, node in prompt_graph.items():
        by_type.setdefault(str(node.get("class_type", "")), []).append(str(node_id))
    roots = [node_id for node_id in root_ids if node_id in prompt_graph]
    # Prefer the richer primary image outputs when a workflow also carries a
    # separate demo SaveImage branch. If absent, retain every recognized sink.
    if not roots:
        for output_type in preferred_outputs:
            if by_type.get(output_type):
                roots = by_type[output_type]
                if output_type == "SaveImageAdvanced":
                    break
    if not roots:
        return prompt_graph
    reachable: set[str] = set()
    stack = list(roots)
    while stack:
        node_id = stack.pop()
        if node_id in reachable or node_id not in prompt_graph:
            continue
        reachable.add(node_id)
        for value in prompt_graph[node_id].get("inputs", {}).values():
            if isinstance(value, list) and len(value) >= 2 and str(value[0]) in prompt_graph:
                stack.append(str(value[0]))
    return {node_id: node for node_id, node in prompt_graph.items() if node_id in reachable}


def normalize_workflow_model_names(prompt_graph: dict) -> None:
    """Resolve upstream's recent Qwen encoder filename rename at submit time."""
    aliases = {
        "qwen3.5_qwen_image_2.1_pe_t2i.int8_convrot.safetensors": "qwen3.5_9b_qwen_image_2.1_pe_t2i.int8_convrot.safetensors",
        "qwen3.5_qwen_image_2.1_pe_i2i.int8_convrot.safetensors": "qwen3.5_9b_qwen_image_2.1_pe_i2i.int8_convrot.safetensors",
    }
    for node in prompt_graph.values():
        inputs = node.get("inputs", {})
        for field in ("clip_name", "unet_name", "vae_name", "model", "lora_name"):
            value = inputs.get(field)
            if isinstance(value, str) and value in aliases:
                inputs[field] = aliases[value]
            elif field == "unet_name" and isinstance(value, str) and ("\\" in value or "/" in value):
                # ComfyUI's loader combo stores a model name, not a nested
                # folder path; preserve the exact checkpoint and normalize
                # only the directory prefix in this execution copy.
                inputs[field] = re.split(r"[\\/]", value)[-1]


def upload_media_to_comfy(base: str, blob: bytes, filename: str) -> dict:
    boundary = "CodexBoundary" + uuid.uuid4().hex
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{Path(filename).name}\"\r\nContent-Type: {mime}\r\n\r\n".encode()
        + blob + b"\r\n"
        + f"--{boundary}\r\nContent-Disposition: form-data; name=\"type\"\r\n\r\ninput\r\n--{boundary}--\r\n".encode()
    )
    return json.loads(comfy_request(f"{base}/upload/image", "POST", body, f"multipart/form-data; boundary={boundary}"))


def workflow_fingerprint(workflow: dict) -> str:
    payload = json.dumps(workflow, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def read_model_fingerprints() -> dict[str, dict]:
    try:
        rows = json.loads(MODEL_FINGERPRINTS.read_text(encoding="utf-8")).get("models", [])
    except (OSError, json.JSONDecodeError, AttributeError):
        return {}
    roots = [COMFY_MODEL_DIR, COMFY_PORTABLE / "ComfyUI" / "models", COMFY_RUNTIME / "ComfyUI" / "models", COMFY_RUNTIME / "models"]
    verified = {}
    for row in rows:
        if not isinstance(row, dict) or not row.get("name") or not row.get("sha256"):
            continue
        relative = Path(str(row.get("relative_path", "")))
        if relative.is_absolute() or ".." in relative.parts:
            continue
        for models_root in roots:
            path = models_root / relative
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_size == row.get("size_bytes") and stat.st_mtime_ns == row.get("modified_ns"):
                verified[row["name"]] = {"sha256": row["sha256"], "size_bytes": stat.st_size, "fingerprint_status": "verified_sha256"}
            break
    return verified


def save_job_manifest(prompt_id: str, manifest: dict) -> None:
    if not re.fullmatch(r"[A-Za-z0-9-]{8,100}", str(prompt_id)):
        return
    target = JOBS / f"{prompt_id}.json"
    with JOBS_LOCK:
        temporary = target.with_name(target.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                json.dump(manifest, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                temporary.unlink()


def reserve_job_manifest(prompt_id: str, manifest: dict) -> tuple[bool, dict | None]:
    """Atomically reserve an operation ID before starting services or submitting.

    Existing IDs are never overwritten or resubmitted, including UNKNOWN jobs.
    """
    if not re.fullmatch(r"[A-Za-z0-9-]{8,100}", str(prompt_id)):
        return False, None
    target = JOBS / f"{prompt_id}.json"
    with JOBS_LOCK:
        try:
            existing = json.loads(target.read_text(encoding="utf-8"))
            return False, existing if isinstance(existing, dict) else {"state": "unknown"}
        except FileNotFoundError:
            pass
        except json.JSONDecodeError:
            return False, {"state": "unknown", "manifest_error": "invalid_json"}
        temporary = target.with_name(target.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                json.dump(manifest, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            return True, None
        finally:
            if temporary.exists():
                temporary.unlink()


def read_job_manifest(prompt_id: str) -> dict | None:
    if not re.fullmatch(r"[A-Za-z0-9-]{8,100}", str(prompt_id)):
        return None
    target = JOBS / f"{prompt_id}.json"
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def update_job_manifest(prompt_id: str, **changes) -> dict | None:
    manifest = read_job_manifest(prompt_id)
    if manifest is None:
        return None
    manifest.update(changes)
    save_job_manifest(prompt_id, manifest)
    return manifest


def canonical_sha256(value: object) -> str:
    """Fingerprint the exact JSON object sent to ComfyUI, independent of key order."""
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def verify_video_submission_bindings(prompt_graph: dict, timeline: dict, selected_manifest: list[dict]) -> dict:
    """Refuse to queue when the selected library files do not match H3's live inputs."""
    task_key = str(timeline.get("requestedSettings", {}).get("task_type", "r2v")).lower()
    if task_key == "i2v":
        i2v_binding = verify_i2v_graph_binding(prompt_graph, timeline, selected_manifest)
        director = next(node for node in prompt_graph.values() if node.get("class_type") == "MiniMaxH3Director")
        live_timeline = director.get("inputs", {}).get("timeline_data", "")
        try:
            parsed_live_timeline = json.loads(live_timeline) if isinstance(live_timeline, str) else live_timeline
        except json.JSONDecodeError:
            raise ValueError("H3 Director 的实际时间线不是有效 JSON，已取消提交。") from None
        if canonical_sha256(parsed_live_timeline) != canonical_sha256(timeline):
            raise ValueError("H3 Director 实际接收的时间线与 I2V 首帧绑定不同，已取消提交。")
        return {
            "status": "verified",
            "task_type": "i2v",
            "first_frame_binding": i2v_binding["reference"],
            "first_frame_graph": {key: i2v_binding[key] for key in ("loader_node_id", "group_node_id", "director_node_id", "model")},
            "timeline_sha256": canonical_sha256(timeline),
            "submitted_graph_sha256": canonical_sha256(prompt_graph),
        }

    image_assets = [item for item in selected_manifest if item.get("slot") != "motion_video"]
    expected_images = [str(item.get("comfy_filename", "")) for item in image_assets]
    live_refs = ((timeline.get("segments") or [{}])[0].get("refs") or []) if timeline.get("editMode") == "segment" else ((timeline.get("global") or {}).get("refs") or [])
    actual_images = [str(item.get("imageFile", "")) for item in live_refs]
    if len(expected_images) != len(actual_images) or expected_images != actual_images:
        raise ValueError("正式资产库所选图片与 H3 时间线参考图不一致，已取消提交，避免静默替换素材。")

    motion = next((item for item in selected_manifest if item.get("slot") == "motion_video"), None)
    if motion:
        expected_video = str(motion.get("comfy_filename", ""))
        video = timeline.get("video") or {}
        clips = timeline.get("videoClips") or []
        live_video_names = {str(video.get(key, "")) for key in ("fileName", "videoFile")}
        if expected_video not in live_video_names or not clips:
            raise ValueError("所选动作视频没有绑定到 H3 RV2V 时间线，已取消提交，避免误用上一次动作。")
        clip_names = {str(clips[0].get(key, "")) for key in ("fileName", "videoFile")}
        if expected_video not in clip_names:
            raise ValueError("H3 RV2V 动作片段与正式资产库所选视频不一致，已取消提交。")

    director_nodes = [node for node in prompt_graph.values() if node.get("class_type") == "MiniMaxH3Director"]
    if not director_nodes:
        raise ValueError("提交图中没有 MiniMaxH3Director 节点，已取消提交。")
    expected_task = "rv2v" if motion else "r2v"
    live_task = str(director_nodes[0].get("inputs", {}).get("task_type", "")).lower()
    if not live_task.startswith(expected_task):
        raise ValueError(f"本次所选模式为 {expected_task.upper()}，但提交图配置为 {live_task or '空任务类型'}，已取消提交。")
    if str(timeline.get("timelineMode", "")) != ("video" if motion else "gen_blank"):
        raise ValueError("时间线模式与所选任务类型不一致，已取消提交。")
    live_timeline = director_nodes[0].get("inputs", {}).get("timeline_data", "")
    try:
        parsed_live_timeline = json.loads(live_timeline) if isinstance(live_timeline, str) else live_timeline
    except json.JSONDecodeError:
        raise ValueError("H3 Director 的实际时间线不是有效 JSON，已取消提交。") from None
    if canonical_sha256(parsed_live_timeline) != canonical_sha256(timeline):
        raise ValueError("H3 Director 实际接收的时间线与工作台构建的时间线不同，已取消提交。")

    return {
        "status": "verified",
        "image_bindings": [
            {"slot": item.get("slot", ""), "asset_id": item.get("asset_id", ""), "name": item.get("name", ""), "file": item.get("file", ""), "sha256": item.get("sha256", ""), "comfy_filename": item.get("comfy_filename", "")}
            for item in image_assets
        ],
        "motion_binding": ({"asset_id": motion.get("asset_id", ""), "name": motion.get("name", ""), "file": motion.get("file", ""), "sha256": motion.get("sha256", ""), "comfy_filename": motion.get("comfy_filename", "")} if motion else None),
        "director_node_ids": [str(node_id) for node_id, node in prompt_graph.items() if node.get("class_type") == "MiniMaxH3Director"],
        "timeline_sha256": canonical_sha256(timeline),
        "submitted_graph_sha256": canonical_sha256(prompt_graph),
    }


def comfy_runtime_timing(record: dict, submitted_at: str = "") -> dict:
    """Extract real ComfyUI event times when its history includes timestamps."""
    status = record.get("status") or {}
    events = status.get("messages") or []
    timestamps = {}
    for item in events:
        if not isinstance(item, (list, tuple)) or len(item) < 2 or not isinstance(item[1], dict):
            continue
        event, payload = str(item[0]), item[1]
        timestamp = payload.get("timestamp")
        if isinstance(timestamp, (int, float)):
            timestamps[event] = float(timestamp)
    start_ms = timestamps.get("execution_start")
    end_ms = timestamps.get("execution_success") or timestamps.get("execution_error")
    result = {"source": "comfy_history_events", "execution_start_ms": start_ms, "execution_end_ms": end_ms}
    if start_ms is not None and end_ms is not None and end_ms >= start_ms:
        result["execution_seconds"] = round((end_ms - start_ms) / 1000, 2)
    if submitted_at and start_ms is not None:
        try:
            queued_ms = datetime.fromisoformat(submitted_at).timestamp() * 1000
            if start_ms >= queued_ms:
                result["submit_to_execution_seconds"] = round((start_ms - queued_ms) / 1000, 2)
        except (TypeError, ValueError, OverflowError):
            pass
    return result


def attach_job_manifest(prompt_id: str, output_assets: list[dict], state: str = "completed", error: str = "") -> None:
    manifest = update_job_manifest(prompt_id, state=state, completed_at=datetime.now().isoformat(timespec="seconds"), error=error)
    if manifest is None:
        return
    common = {
        "prompt_id": prompt_id,
        "workflow_title": manifest.get("workflow_title", "本地 ComfyUI 工作流"),
        "workflow_sha256": manifest.get("workflow_sha256", ""),
        "submission": manifest.get("submission", {}),
        "runtime": manifest.get("runtime", {}),
        "mode": manifest.get("mode", ""),
        "task_type": manifest.get("task_type", ""),
        "requested": manifest.get("requested", {}),
        "effective": manifest.get("effective", {}),
        "selected_assets": manifest.get("selected_assets", []),
        "identity_contract": manifest.get("identity_contract", {}),
        "quality_gate": manifest.get("quality_gate", {}),
        "prompt": manifest.get("prompt", ""),
        "state": state,
    }
    outputs = []
    for asset in output_assets:
        meta_path = ASSETS / f"{asset.get('id', '')}.json"
        try:
            metadata = json.loads(meta_path.read_text(encoding="utf-8"))
            summary = {**common, "output": {"asset_id": asset.get("id"), "file": asset.get("file"), "kind": asset.get("kind"), "name": metadata.get("name")}}
            metadata["run_summary"] = summary
            meta_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
            outputs.append(summary["output"])
        except (OSError, json.JSONDecodeError):
            continue
    update_job_manifest(prompt_id, outputs=outputs)


def generated_asset_name(prompt_id: str, index: int) -> str:
    manifest = read_job_manifest(prompt_id) or {}
    task_tag = str(prompt_id).split("-", 1)[0][:6]
    if manifest.get("mode") == "video" and manifest.get("task_type") == "i2v":
        duration = (manifest.get("requested") or {}).get("duration_seconds", "?")
        tier = (manifest.get("requested") or {}).get("resolution_tier", "?")
        effective = manifest.get("effective") or {}
        dims = f"{effective.get('width', '?')}x{effective.get('height', '?')}"
        task_tag = str(prompt_id)[:8]
        return f"H3 FL2VA I2V · {duration}秒 · {tier} · {dims} · 任务{task_tag}"
    if manifest.get("mode") == "video" and manifest.get("task_type") in {"r2v", "rv2v"}:
        requested = manifest.get("requested", {})
        effective = manifest.get("effective", {})
        tier = str(requested.get("resolution_tier", "480p")).upper()
        duration = requested.get("duration_seconds", "")
        dims = f"{effective.get('width', '')}×{effective.get('height', '')}"
        return f"H3 Ref2VA · {duration}秒 · {tier} · {dims} · 任务{task_tag}"
    if manifest.get("task_type") == "qwen_image":
        return f"Qwen Image 2.1 衍生候选 · 任务{task_tag}"
    return f"工作流生成候选 · 任务{task_tag}"


def build_video_timeline(data: dict, base: str, *, upload_refs: bool = True) -> dict:
    role_order = ["character", "face", "fullbody", "profile", "sidebody", "composition", "scene", "style", "environment", "prop", "other"]
    selected = list(data.get("assets") or [])
    motion_id = str(data.get("motion_video_id", "")).strip()
    task_key = resolve_task_mode(data, has_motion_video=bool(motion_id))
    is_i2v = task_key == "i2v"
    if is_i2v:
        if len(selected) != 1 or str(selected[0].get("slot", "")) not in {"character", "i2v_first_frame", "first_frame"}:
            raise ValueError("I2V 必须只选择一张已登记图片作为首帧，并将其放在角色/首帧参考位。")
        selected[0] = {**selected[0], "slot": "i2v_first_frame"}
        if data.get("shots"):
            raise ValueError("当前 I2V 路线只接受单段首帧动画；分镜/多段连续 I2V 尚未启用。")
    if not all(isinstance(entry, dict) for entry in selected):
        raise ValueError("参考资产列表格式不正确，请刷新工作台后重新选择。")
    selected.sort(key=lambda entry: role_order.index(entry.get("slot", "other")) if entry.get("slot", "other") in role_order else len(role_order))
    slots = [str(entry.get("slot", "other")) for entry in selected]
    identity_refs = "character" in slots
    non_character_slots = [slot for slot in slots if slot != "character"]
    if len(set(non_character_slots)) != len(non_character_slots):
        raise ValueError("同一个参考位置不能选择两次，请每个位置保留一张图片。")
    if not identity_refs and not is_i2v:
        for required in ("face", "fullbody", "profile"):
            if required not in slots:
                labels = {"face": "正脸", "fullbody": "正面全身", "profile": "侧脸"}
                raise ValueError(f"请先选择同一角色的{labels[required]}定稿图，或直接应用一个角色包。")
    slot_categories = {"character": None, "i2v_first_frame": None, "first_frame": None, "face": "face", "fullbody": "fullbody", "profile": "profile", "sidebody": "sidebody", "composition": "composition", "scene": "scene", "environment": "scene", "style": "style", "prop": "prop"}
    unknown_slots = [slot for slot in slots if slot not in slot_categories and slot != "other"]
    if unknown_slots:
        raise ValueError("有不认识的参考位置：" + ", ".join(unknown_slots))
    asset_ids = [str(entry.get("id", "")) for entry in selected]
    if len(set(asset_ids)) != len(asset_ids):
        raise ValueError("同一张图片不能重复占用多个参考位置。")
    if len(selected) > 9:
        raise ValueError("H3 最多使用 9 张公共参考图。")
    excluded_character_references = []
    if identity_refs and not is_i2v:
        package_metadata = {}
        for entry in selected:
            if entry.get("slot") != "character":
                continue
            asset_id = str(entry.get("id", ""))
            if not re.fullmatch(r"[A-Fa-f0-9]{8,32}", asset_id):
                raise ValueError("角色包中有无效的图片编号，请重新选择角色包。")
            meta_path = ASSETS / f"{asset_id}.json"
            if not meta_path.is_file():
                raise ValueError("角色包中的参考图已不存在，请刷新后重新选择。")
            package_metadata[asset_id] = json.loads(meta_path.read_text(encoding="utf-8"))
        selected, excluded_character_references = select_core_character_references(selected, package_metadata)
        if not any(entry.get("slot") == "character" for entry in selected):
            raise ValueError("角色包没有可用于人物身份的图片；场景、风格和道具素材请放在对应参考位置。")
        selected.sort(key=lambda entry: role_order.index(entry.get("slot", "other")) if entry.get("slot", "other") in role_order else len(role_order))
    refs = []
    selected_manifest = []
    for i, entry in enumerate(selected):
        asset_id = str(entry.get("id", ""))
        meta_path = ASSETS / f"{asset_id}.json"
        if not meta_path.is_file():
            raise ValueError("选择的资产已不存在，请刷新资产库。")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        authorized_candidates = {str(x) for x in data.get("allow_candidate_reference_ids", []) if str(x)}
        if meta.get("role") != "approved" and asset_id not in authorized_candidates:
            raise ValueError("视频生成台只能选用已经定稿的资产；候选参考需由本次请求逐项明确授权。")
        if meta.get("kind") != "image":
            raise ValueError("当前 H3 角色参考槽只接受图片；视频素材请使用 H3 的视频编辑工作流。")
        slot = str(entry.get("slot", "other"))
        expected_category = slot_categories.get(slot)
        category = str(meta.get("category", "other"))
        category_aliases = {"scene": {"scene", "environment", "other"}, "environment": {"scene", "environment", "other"}, "style": {"style", "look", "other"}}
        allowed_categories = category_aliases.get(slot, {expected_category}) if expected_category else set()
        if expected_category and category not in allowed_categories:
            raise ValueError(f"“{meta.get('name', asset_id)}”的资产用途是{category or '未分类'}，不能放在“{slot}”参考位置。请检查缩略图和用途分类。")
        file_name = str(meta.get("file", ""))
        if not file_name or Path(file_name).name != file_name:
            raise ValueError("资产文件名无效，请重新导入该图片。")
        file_path = ASSETS / file_name
        blob = file_path.read_bytes()
        uploaded = upload_media_to_comfy(base, blob, file_name) if upload_refs else {"name": file_name, "type": "input", "subfolder": ""}
        filename = uploaded.get("name", meta["file"])
        refs.append({"index": i, "imageFile": filename, "fileName": filename, "type": uploaded.get("type", "input"), "subfolder": uploaded.get("subfolder", ""), "imageB64": ""})
        selected_manifest.append({
            "slot": "i2v_first_frame" if is_i2v else slot, "asset_id": asset_id, "name": meta.get("name", asset_id),
            "category": meta.get("category", ""), "file": file_name,
            "sha256": hashlib.sha256(blob).hexdigest(), "comfy_filename": filename,
            "parent": meta.get("parent", ""),
            "subject_id": entry.get("subject_id") or entry.get("character_id") or "",
            "subject_name": entry.get("subject_name") or entry.get("character_name") or "",
            "speaker_id": entry.get("speaker_id") or "",
            "asset_role": meta.get("role", "unknown"),
            "candidate_use_authorized": meta.get("role") == "candidate" and asset_id in authorized_candidates,
        })
    motion_video = None
    motion_id = str(data.get("motion_video_id", "")).strip()
    motion_target = str(data.get("motion_target", "blue_lead")).strip()
    if motion_target not in ("blue_lead", "single_lead"):
        raise ValueError("请选择只替换蓝色主角，或只替换单人主角。")
    character_package_id = str(data.get("character_package_id", "")).strip()
    if character_package_id:
        selected = bind_character_package_identity(selected, character_package_id)
        for item in selected_manifest:
            if item.get("slot") == "character" and not (item.get("subject_id") or item.get("character_id")):
                item["subject_id"] = character_package_id
    if motion_id:
        motion_meta_path = ASSETS / f"{motion_id}.json"
        if not motion_meta_path.is_file():
            raise ValueError("选择的白模动作视频已不存在，请刷新资产库后重新选择。")
        motion_meta = json.loads(motion_meta_path.read_text(encoding="utf-8"))
        if motion_meta.get("role") != "approved" or motion_meta.get("kind") != "video":
            raise ValueError("动作源必须是正式资产库里已经确认的视频。")
        motion_file = str(motion_meta.get("file", ""))
        if not motion_file or Path(motion_file).name != motion_file:
            raise ValueError("动作视频文件名无效，请重新导入该视频。")
        motion_blob = (ASSETS / motion_file).read_bytes()
        motion_upload = upload_media_to_comfy(base, motion_blob, motion_file) if upload_refs else {"name": motion_file, "type": "input", "subfolder": ""}
        motion_filename = motion_upload.get("name", motion_file)
        motion_video = {
            "fileName": motion_filename, "videoFile": motion_filename,
            "subfolder": motion_upload.get("subfolder", ""),
            "type": motion_upload.get("type", "input"), "frames": [], "frameMap": [],
        }
        selected_manifest.append({"slot": "motion_video", "asset_id": motion_id, "name": motion_meta.get("name", motion_id), "file": motion_file, "sha256": hashlib.sha256(motion_blob).hexdigest(), "comfy_filename": motion_filename})
    prompt = str(data.get("prompt", "")).strip()
    scene = str(data.get("scene", "")).strip()
    camera = str(data.get("camera", "")).strip()
    style = str(data.get("style", "")).strip()
    soundscape = str(data.get("soundscape", "")).strip() or "Natural ambience and physical sounds appropriate to the described scene."
    music = str(data.get("music", "N/A")).strip() or "N/A"
    seed_policy = str(data.get("seed_policy", "randomize")).strip().lower()
    if seed_policy not in {"randomize", "fixed"}:
        raise ValueError("随机种子请选择每次随机或固定复现。")
    try:
        seed = secrets.randbits(53) if seed_policy == "randomize" else int(data.get("seed", 42))
    except (TypeError, ValueError):
        raise ValueError("固定种子必须是 0 到 9007199254740991 之间的整数。") from None
    if not 0 <= seed <= 9007199254740991:
        raise ValueError("固定种子必须是 0 到 9007199254740991 之间的整数。")
    try:
        continuity_frames = int(data.get("continuity_frames", 22))
    except (TypeError, ValueError):
        raise ValueError("连续交接帧数请选择 5、22、39 或 56。") from None
    if continuity_frames not in (5, 22, 39, 56):
        raise ValueError("连续交接帧数请选择 5、22、39 或 56。")
    continuity_mode = str(data.get("continuity_mode", "continue")).strip().lower()
    if continuity_mode not in ("guide", "continue"):
        raise ValueError("段间交接方式请选择“引导锁定”或“引导 + 重绘”。")
    if not prompt:
        raise ValueError("请输入这段视频的主要动作或提示词。")
    if motion_video and data.get("shots"):
        raise ValueError("白模动作替换暂不与手工分镜混用，以免分镜动作覆盖动作源。请先清空分镜，按动作源生成单段；需要剪辑时再切分源视频。")
    try:
        duration = int(data.get("duration", 5))
    except (TypeError, ValueError):
        raise ValueError("请选择 5、8、10、15、20、25、30、45 或 60 秒。") from None
    if duration not in (5, 8, 10, 15, 20, 25, 30, 45, 60):
        raise ValueError("请选择 5、8、10、15、20、25、30、45 或 60 秒。")
    if is_i2v and duration > 15:
        raise ValueError("当前正式 I2V 工作台路径限制为单段 5–15 秒；未拆分为重复首帧任务。")
    size_by_tier = {"0.4": 480, "0.6": 576, "0.8": 672}
    tier = str(data.get("resolution", "0.4")).lower().removesuffix("mp")
    if tier not in size_by_tier:
        raise ValueError("请选择 0.4、0.6 或 0.8 MP 画布。")
    short_edge = size_by_tier[tier]
    aspect = str(data.get("aspect", "16:9"))
    if aspect not in ("16:9", "9:16", "1:1"):
        raise ValueError("请选择横屏 16:9、竖屏 9:16 或正方形 1:1。")
    if aspect == "9:16":
        width, height = {"0.4": (480, 832), "0.6": (576, 1024), "0.8": (672, 1184)}[tier]
    elif aspect == "1:1":
        width = height = {"0.4": 640, "0.6": 768, "0.8": 896}[tier]
    else:
        width, height = {"0.4": (832, 480), "0.6": (1024, 576), "0.8": (1184, 672)}[tier]
    fps = 24
    duration_chunks = []
    remaining_seconds = duration
    while remaining_seconds > 15:
        duration_chunks.append(15)
        remaining_seconds -= 15
    if remaining_seconds:
        duration_chunks.append(remaining_seconds)

    duration_frame_counts = [nearest_h3_frame_count(part, fps) for part in duration_chunks]
    frames = sum(duration_frame_counts)
    motion_source_duration = 0.0
    if motion_video:
        try:
            motion_source_duration = float(data.get("motion_source_duration", 0))
        except (TypeError, ValueError):
            motion_source_duration = 0.0
        planned_source_seconds = frames / fps
        if motion_source_duration <= 0:
            raise ValueError("无法读取动作源时长。请重新选择动作视频，等预览载入时长后再提交长视频。")
        if planned_source_seconds > motion_source_duration + (1 / fps):
            raise ValueError(f"动作源只有 {motion_source_duration:.2f} 秒，当前分段需要约 {planned_source_seconds:.2f} 秒；请缩短成片时长或换更长的动作源。")
    compiled_character = {"subjects": [], "reference_assets": []} if is_i2v else compile_character_references(selected, selected_manifest)
    compiled_subjects = compiled_character.get("subjects", [])
    all_dialogue = list(data.get("dialogue_lines") or [])
    for shot in data.get("shots") or []:
        all_dialogue.extend(shot.get("dialogue_lines") or [])
    speakers_in_order = []
    for line in all_dialogue:
        if not isinstance(line, dict):
            continue
        speaker_id = str(line.get("speaker_id", "")).strip()
        if speaker_id and speaker_id not in {item["speaker_id"] for item in speakers_in_order}:
            speakers_in_order.append({"speaker_id": speaker_id, "speaker_en": str(line.get("speaker_en", "")).strip()})
    if len(speakers_in_order) == len(compiled_subjects):
        for group, speaker in zip(compiled_subjects, speakers_in_order):
            if not group.get("speaker_id"):
                group["speaker_id"] = speaker["speaker_id"]
            if not group.get("subject_name"):
                group["subject_name"] = speaker["speaker_en"]
    subject_lines = []
    retention_lines = []
    subject_ids: dict[str, int] = {}
    for subject_index, group in enumerate(compiled_subjects, start=1):
        subject_ids[group["subject_id"]] = subject_index
        label = group.get("subject_name") or ("the protagonist" if subject_index == 1 and len(compiled_subjects) == 1 else f"character {subject_index}")
        tags = " and ".join(group.get("picture_tags", []))
        roles = " ".join(line.replace("supporting identity evidence only; it must not override the face authority", "supporting identity evidence; this character's face reference determines facial identity") for line in group.get("role_lines", []))
        subject_lines.append(f"<Subject {subject_index}> is {label}, a distinct character identity depicted in {tags}. These references define this character alone. Each selected image in this group contributes its explicitly assigned visual role. {roles}")
        retention_lines.append(f"<Subject {subject_index}> (throughout the target video): fully_preserved - retain this character's own identity, face, apparent age, hairstyle, body proportions, outfit, colors, and accessories from this character's selected reference images. Keep each character's reference attributes attached to that character.")
    if not subject_lines:
        character_pictures = [f"<Picture {index + 1}>" for index, entry in enumerate(selected) if entry.get("slot") in {"character", "face", "fullbody", "profile", "sidebody"}]
        subject_lines.append(f"<Subject 1> is the protagonist depicted in {' and '.join(character_pictures)}. Keep the selected views consistent as one identity.")
        retention_lines.append("<Subject 1> (throughout the target video): fully_preserved - retain the same identity, face, apparent age, hairstyle, body proportions, outfit, colors, and accessories from the selected character references.")
    speaker_map = {str(group.get("speaker_id")): subject_ids[group["subject_id"]] for group in compiled_subjects if group.get("speaker_id") and group.get("subject_id") in subject_ids}
    for line in all_dialogue:
        if isinstance(line, dict):
            speaker_id = str(line.get("speaker_id", "")).strip()
            if speaker_id in speaker_map:
                subject_lines.append(f"Dialogue speaker {speaker_id} ({str(line.get('speaker_en', '')).strip()}) is <Subject {speaker_map[speaker_id]}>; this mapping is identity-specific.")
    subject_no = len(compiled_subjects) + 1 if compiled_subjects else 2
    scene_subject = style_subject = structure_subject = None
    for index, entry in enumerate(selected):
        slot = entry.get("slot", "other")
        if slot in ("character", "face", "fullbody", "profile", "sidebody"):
            continue
        picture = f"<Picture {index+1}>"
        if slot in ("scene", "environment"):
            scene_subject = subject_no
            scene_line, retention_line = scene_environment_reference_lines(subject_no, picture)
            subject_lines.append(scene_line)
            retention_lines.append(retention_line)
        elif slot == "style":
            style_subject = subject_no
            subject_lines.append(f"<Subject {subject_no}> is a visual style reference shown in {picture}; follow its palette, texture, and overall aesthetic; subject identity and composition follow their assigned references.")
            retention_lines.append(f"<Subject {subject_no}> (throughout the target video): partially_preserved - maintain the palette and texture of this reference; lighting follows the shot time of day.")
        elif slot == "composition":
            structure_subject = subject_no
            subject_lines.append(f"<Subject {subject_no}> is a monochrome line-art structure reference shown in {picture}; use it only for framing, silhouette, pose, and screen-space placement. It has no authority over identity, face, clothing, color, lighting, environment, or motion timing.")
            retention_lines.append(f"<Subject {subject_no}> (for framing and pose only): follow the line-art composition and silhouette while preserving the selected character identity, wardrobe, scene, color, and lighting references independently.")
        else:
            subject_lines.append(f"<Subject {subject_no}> is the visual reference shown in {picture}; use it only to guide relevant scene details.")
            retention_lines.append(f"<Subject {subject_no}> (where it appears): fully_preserved - retain relevant visual features from the reference.")
        subject_no += 1
    identity_assets = compiled_character["reference_assets"]
    identity_contract_body = {
        "character_package_id": character_package_id or None,
        "reference_assets": identity_assets or ([{"asset_id": item.get("asset_id"), "name": item.get("name"), "file": item.get("file"), "sha256": item.get("sha256"), "slot": item.get("slot")} for item in selected_manifest if item.get("slot") == "i2v_first_frame"] if is_i2v else []),
        "subject_definition": subject_lines[0] if subject_lines else "",
        "retention_rule": retention_lines[0] if retention_lines else "",
    }
    identity_contract = {
        **identity_contract_body,
        "version": "h3-identity-v2-" + hashlib.sha256(
            json.dumps(identity_contract_body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:12],
        "reference_asset_ids": [item["asset_id"] for item in identity_assets],
        "excluded_reference_assets": excluded_character_references,
    }
    shot_parts = [p for p in [style, camera] if p]
    visual_mode = str(data.get("visual_mode", "live_action")).strip().lower()
    detail_lead = compile_style_lead(style, visual_mode)
    motion = prompt
    # Keep screen text verbatim; dialogue requires explicit speaker/language metadata.
    import re as _re
    motion = prompt  # Quotes identify visible text; speech is explicit, never inferred.
    camera_text = f"{camera}. " if camera else ""
    scene_text = f" The scene and environment are {scene}." if scene else ""
    style_line = f"Visual style: {style}. " if style else ""
    style_reference_text = f" Follow <Subject {style_subject}> for palette and texture; illumination follows the specified shot time of day." if style_subject else ""
    scene_reference_text = f" Use <Subject {scene_subject}> as the environment reference." if scene_subject else ""
    structure_appearance = "anime 3D game-CG appearance follows the identity and style references" if is_game_cg_mode(visual_mode) else "photographic appearance follows the identity and style references"
    structure_reference_text = f" Use <Subject {structure_subject}> only to guide the opening frame's composition, pose silhouette, and placement; {structure_appearance}." if structure_subject else ""
    details = f"{detail_lead}\n[Shot 1] {camera_text}Visible action in this shot: {motion}.{scene_text}{scene_reference_text}{style_reference_text}{structure_reference_text} Keep lighting, spatial direction, and prop placement coherent throughout the shot."
    details += " " + render_dialogue(data.get("dialogue_lines", []))
    h3_prompt = (
        "subject_definitions:\n" + "\n".join(subject_lines) +
        "\n\nsummary:\n[reference generation] Generate a short video using the selected, distinct character references for " + " and ".join(f"<Subject {i}>" for i in range(1, len(compiled_subjects) + 1)) + (f" in {scene}." if scene else ".") +
        "\n\nretention_analysis:\n" + "\n".join(retention_lines) +
        "\n\ndetailed_description:\n" + style_line + details +
        "\n\noverall_soundscape:\n" + soundscape +
        "\n\nnon_diegetic_music:\n" + music
    )
    if is_i2v:
        h3_prompt = compile_i2v_prompt(
            motion=motion, scene=scene, camera=camera, style=style,
            visual_mode=visual_mode, soundscape=soundscape, music=music,
        )
    task_type = "i2v — 图生视频(Image to Video)" if is_i2v else "r2v — 参考主体生视频(Reference to Video)"
    timeline_mode = "gen_blank"
    video_clips = []
    timeline_video = {"fileName": "", "videoFile": "", "subfolder": "", "type": "input", "frames": [], "frameMap": []}
    if motion_video:
        task_type = "rv2v — 参考素材改视频(Reference Video Edit)"
        timeline_mode = "video"
        video_clips = [dict(motion_video)]
        timeline_video = dict(motion_video)
        picture_tags = ", ".join(f"<Picture {i + 1}>" for i, entry in enumerate(selected) if entry.get("slot") == "character")
        ref_scene = f" Use <Picture {selected_manifest.index(next(item for item in selected_manifest if item['slot'] in ('scene', 'environment'))) + 1}> for the target setting." if any(item["slot"] in ("scene", "environment") for item in selected_manifest if item["slot"] != "motion_video") else ""
        ref_style = f" Follow <Picture {selected_manifest.index(next(item for item in selected_manifest if item['slot'] == 'style')) + 1}> for the target visual style and natural lighting." if any(item["slot"] == "style" for item in selected_manifest) else ""
        ref_structure = f" Use <Picture {selected_manifest.index(next(item for item in selected_manifest if item['slot'] == 'composition')) + 1}> only for the opening-frame composition, silhouette, and screen-space placement; it is a monochrome line-art guide, not an identity, wardrobe, color, lighting, or motion source." if any(item["slot"] == "composition" for item in selected_manifest) else ""
        if motion_target == "blue_lead":
            target_definition = "The ONLY person to replace is the single blue-marked lead mannequin in <Video 1>. Replace that blue mannequin with <Subject 1> and preserve its exact position, silhouette, limb pose, movement path, and timing. Every white mannequin and every other background person must remain white and unchanged in identity, count, location, clothing, motion, and pose. Every background figure retains its source appearance and placement."
            target_retention = "<Video 1>: fully_preserved - source is authoritative for every frame's action, timing, camera, framing, screen direction, crowd layout, and all white figures. The blue lead is the only appearance replacement target."
        else:
            target_definition = "Replace only the single clearly identifiable lead mannequin in <Video 1> with <Subject 1>. Preserve every other person or mannequin exactly as in the source. If the lead cannot be distinguished in a frame, keep that frame's original appearance rather than guessing."
            target_retention = "<Video 1>: fully_preserved - source is authoritative for every frame's action, timing, camera, framing, screen direction, and background. Only the single lead mannequin is a replacement target."
        h3_prompt = (
            "subject_definitions:\n" + "\n".join(subject_lines) + "\n<Video 1> is the exact source action video.\n\n" +
            "summary:\n[video editing + reference generation] The target video is an edited version of <Video 1>. " + target_definition + " Preserve source choreography and timing exactly.\n\n" +
            "retention_analysis:\n" + "\n".join(retention_lines) + "\n" + target_retention + "\n\n" +
            "detailed_description:\nLive-action photorealistic footage. Use the selected character images as the authoritative identity reference for the one lead only. " +
            "Follow <Video 1> frame by frame for the action, body poses, movement path, rhythm, camera timing, framing, and screen direction. " + target_definition + " " +
            "Each figure retains its distinct movement from the source. Keep all non-target figures and the source background unchanged unless a confirmed scene image is selected." + ref_scene + ref_style + ref_structure +
            " Additional request: " + motion + scene_text + "\n\n" +
            "overall_soundscape:\n" + soundscape + "\n\nnon_diegetic_music:\n" + music
        )
    negative = compile_negative_prompt(visual_mode)
    storyboard = data.get("shots") or []
    if storyboard:
        if not isinstance(storyboard, list) or not 1 <= len(storyboard) <= 15:
            raise ValueError("多镜头剧本需要 2–15 段，每段单独写动作与镜头运动。")
        segments = []
        cursor = 0
        total_seconds = 0
        for index, shot in enumerate(storyboard):
            if not isinstance(shot, dict):
                raise ValueError(f"第 {index + 1} 段格式不正确。")
            shot_prompt = str(shot.get("prompt", "")).strip()
            if not shot_prompt:
                raise ValueError(f"第 {index + 1} 段还没有镜头描述。")
            try:
                shot_seconds = int(shot.get("duration", 5))
            except (TypeError, ValueError):
                raise ValueError(f"第 {index + 1} 段时长无效。") from None
            if shot_seconds not in (3, 4, 5, 6, 7, 8):
                raise ValueError("每段时长需在 3–8 秒之间。")
            start_state = str(shot.get("start_state", "")).strip()
            shot_action = str(shot.get("action", shot_prompt)).strip()
            completion_evidence = str(shot.get("completion_evidence", "")).strip()
            end_state = str(shot.get("end_state", "")).strip()
            forbidden_shortcuts = str(shot.get("forbidden_shortcuts", "")).strip()[:1000]
            if any((start_state, completion_evidence, end_state)) and not all((start_state, shot_action, completion_evidence, end_state)):
                raise ValueError(f"第 {index + 1} 段请补齐段首状态、主要动作、完成证据和段尾状态。")
            shot_frames = nearest_h3_frame_count(shot_seconds, fps)
            shot_motion = shot_action
            state_text = ""
            if start_state:
                state_text = f"Start state: {start_state}. Main visible action: {shot_motion}. Visible completion evidence: {completion_evidence}. End state: {end_state}."
            shot_style = "Anime 3D cinematic game trailer with detailed hard-surface mecha and physically based materials." if is_game_cg_mode(visual_mode) else "Live-action footage photographed on location; realistic skin texture and natural motion blur."
            shot_detail = (
                f"{shot_style} Lighting and exposure follow the specified scene, time of day, and selected project style. {style_line}[Shot 1] {camera_text}"
                + (state_text if state_text else f"Visible action: {shot_motion}.")
                + f"{scene_text}{scene_reference_text}{style_reference_text} "
                + (str(shot.get("positive_constraints", "")).strip() + " " if shot.get("positive_constraints") else "")
                + ("Use only the framing and camera movement stated in this shot. Keep each mecha's silhouette, armor geometry, palette, materials, screen direction, environment layout, and prop placement consistent." if is_game_cg_mode(visual_mode) else "Use only the framing and camera movement stated in this shot. Keep the same face, hairstyle, outfit, skin detail, exposure, screen direction, environment layout, and prop placement. Skin texture and exposure remain photographic and consistent.")
            )
            shot_detail += " " + render_dialogue(shot.get("dialogue_lines", []))
            shot_template = (
                "subject_definitions:\n" + "\n".join(subject_lines) +
                "\n\nsummary:\n[reference generation] Generate this shot with the selected character references and keep the selected scene environment.\n\nretention_analysis:\n" +
                "\n".join(retention_lines) +
                "\n\ndetailed_description:\n" + shot_detail +
                "\n\noverall_soundscape:\n" + soundscape +
                "\n\nnon_diegetic_music:\n" + music
            )
            segments.append({
                "id": f"s{index}", "start": cursor, "length": shot_frames,
                "frameCount": shot_frames, "durationSec": shot_seconds,
                "prompt": shot_template, "taskType": "", "refs": [],
                "referenceVideo": {}, "genImage": {"imageFile": ""},
                "negativePrompt": negative, "continuityFromPrev": index > 0,
                "directorState": {
                    "start_state": str(shot.get("start_state", "")).strip(),
                    "action": str(shot.get("action", shot_prompt)).strip(),
                    "completion_evidence": str(shot.get("completion_evidence", "")).strip(),
                    "end_state": str(shot.get("end_state", "")).strip(),
                    "forbidden_shortcuts": forbidden_shortcuts,
                    "requested_duration_sec": shot_seconds,
                    "handoff": "director_continuity" if index > 0 else "sequence_start",
                    "handoff_mode": f"h3_director_{continuity_mode}_{continuity_frames}_frames" if index > 0 else "sequence_start",
                    "handoff_context_frames": continuity_frames if index > 0 else 0,
                },
            })
            cursor += shot_frames
            total_seconds += shot_seconds
        if total_seconds > 60:
            raise ValueError("分镜总时长不能超过 60 秒；请拆分故事或缩短镜头时长。")
        planned_frames = plan_h3_shot_frames([segment["durationSec"] for segment in segments], fps)
        cursor = 0
        for segment, frame_count in zip(segments, planned_frames):
            segment["start"] = cursor
            segment["length"] = frame_count
            segment["frameCount"] = frame_count
            segment["durationSec"] = round(frame_count / fps, 3)
            cursor += frame_count
        frames = cursor
        duration = total_seconds
    else:
        segments = []
        cursor = 0
        for index, (part_seconds, part_frames) in enumerate(zip(duration_chunks, duration_frame_counts)):
            segment_prompt = h3_prompt
            if index:
                segment_prompt = segment_prompt.replace(
                    "\n\noverall_soundscape:",
                    "\nContinue directly from the previous generated segment. Preserve the same protagonist, "
                    "clothing, scene geometry, lighting direction, camera axis, and prop state. Advance the action naturally from the previous segment's final frames.\n\noverall_soundscape:", 1
                )
            segments.append({
                "id": f"s{index}", "start": cursor, "length": part_frames,
                "frameCount": part_frames, "durationSec": part_seconds,
                "prompt": segment_prompt, "taskType": "", "refs": [],
                "referenceVideo": {}, "genImage": {"imageFile": ""},
                "negativePrompt": negative,
                "continuityFromPrev": index > 0,
                "directorState": {
                    "start_state": "initial_prompt_state" if index == 0 else "continue_from_previous_segment_tail",
                    "action": prompt,
                    "completion_evidence": "not_separately_specified; use rendered segment",
                    "end_state": "rendered_segment_tail",
                    "handoff": "sequence_start" if index == 0 else "director_continuity",
                    "handoff_mode": f"h3_director_{continuity_mode}_{continuity_frames}_frames" if index > 0 else "sequence_start",
                    "handoff_context_frames": continuity_frames if index > 0 else 0,
                    "source_asset_id": motion_id or None,
                    "source_timeline_start_frame": cursor if motion_video else None,
                    "source_timeline_end_frame": cursor + part_frames if motion_video else None,
                },
            })
            cursor += part_frames
        frames = cursor
    for segment in segments:
        # Each segment is already a complete compiled prompt. Segment mode with
        # shared prompt concatenation disabled prevents duplication or shadowing.
        segment["taskType"] = task_type
        segment["refs"] = json.loads(json.dumps(refs))
        segment["refAudios"] = []
        segment["refVideos"] = []
        prompt_reference_count = 0 if is_i2v else len(refs)
        validate_h3_prompt(segment["prompt"], prompt_reference_count)
        segment["promptDiagnostics"] = prompt_diagnostics(segment["prompt"], prompt_reference_count)
        if is_i2v:
            segment["promptDiagnostics"]["mode"] = "i2v"
        if not str(data.get("soundscape", "")).strip():
            segment["promptDiagnostics"]["warnings"].append("环境音使用泛化默认值；请填写与实际镜头相符的具体声音后再生成。")
    i2v_frame = next(({"asset_id": item.get("asset_id"), "sha256": item.get("sha256"), "file": item.get("file"), "comfy_filename": item.get("comfy_filename")} for item in selected_manifest if item.get("slot") == "i2v_first_frame"), None)
    return {
        "version": 4, "editMode": "segment", "timelineMode": timeline_mode, "totalFrames": frames,
        "frameRate": fps, "width": width, "height": height, "refMaxSize": max(width, height),
        "output": {"mode": "fixed", "longEdge": max(width, height), "width": width, "height": height, "maxExportFrames": 0, "exportMode": "all", "continuityEnabled": len(segments) > 1, "continuityOverlapFrames": continuity_frames, "continuityKeepTail": True, "continuityMode": continuity_mode if (bool(storyboard) or len(segments) > 1) else "guide", "audioMode": "generate"},
        "videoClips": video_clips, "video": timeline_video,
        "global": {"taskType": task_type, "prompt": "", "commonEnabled": False, "commonCollapsed": False, "refs": [], "refAudios": [], "refVideos": [], "referenceVideo": {}, "continuousReference": False, "genImage": {"imageFile": ""}},
        "segments": segments,
        "i2vFirstFrame": i2v_frame,
        "gen": {"defaultFrameCount": frames}, "runSelectEnabled": False, "runSelection": [],
        "selectionManifest": selected_manifest,
        "requestedSettings": {"duration_seconds": duration, "planned_duration_seconds": round(frames / fps, 3), "motion_source_duration_seconds": round(motion_source_duration, 3) if motion_video else None, "aspect": aspect, "resolution_tier": tier, "seed_policy": seed_policy, "seed": seed, "continuity_overlap_frames": continuity_frames, "segment_count": len(segments), "segment_states": [{"id": segment["id"], "start_frame": segment["start"], "frame_count": segment["frameCount"], "planned_seconds": segment["durationSec"], **segment.get("directorState", {})} for segment in segments], "continuity_enabled": len(segments) > 1, "continuity_mode": continuity_mode if (bool(storyboard) or len(segments) > 1) else "guide", "handoff_mode": f"h3_director_{continuity_mode}_{continuity_frames}_frames" if len(segments) > 1 else "single_segment", "task_type": task_key, "visual_mode": visual_mode, "motion_target": motion_target if motion_video else None},
        "identityContract": identity_contract,
    }


def upload_compiled_references(timeline: dict, base: str) -> dict:
    """Upload the exact preflight-bound files, without compiling the prompt again."""
    result = json.loads(json.dumps(timeline))
    for asset in result["selectionManifest"]:
        blob = (ASSETS / asset["file"]).read_bytes()
        if hashlib.sha256(blob).hexdigest() != asset["sha256"]:
            raise ValueError("预检后参考素材发生变化，请重新预览；未提交生成。")
        meta = json.loads((ASSETS / f"{asset['asset_id']}.json").read_text(encoding="utf-8"))
        role_matches = (
            meta.get("role") == "approved" and asset.get("asset_role") == "approved"
        ) or (
            meta.get("role") == "candidate"
            and asset.get("asset_role") == "candidate"
            and asset.get("candidate_use_authorized") is True
        )
        if not role_matches or meta.get("file") != asset["file"]:
            raise ValueError("预检后的素材状态或本次候选使用授权已变化；未提交生成。")
        uploaded = upload_media_to_comfy(base, blob, asset["file"])
        old = asset["comfy_filename"]
        new = uploaded.get("name", old)
        asset["comfy_filename"] = new
        if asset["slot"] == "motion_video":
            for block in result["videoClips"] + [result["video"]]:
                block.update(fileName=new, videoFile=new, type=uploaded.get("type", "input"), subfolder=uploaded.get("subfolder", ""))
        else:
            for block in [result["global"]] + result["segments"]:
                for ref in block["refs"]:
                    if ref["fileName"] == old:
                        ref.update(fileName=new, imageFile=new, type=uploaded.get("type", "input"), subfolder=uploaded.get("subfolder", ""))
            if asset["slot"] == "i2v_first_frame":
                result["i2vFirstFrame"]["comfy_filename"] = new
    return result


def prepare_i2v_execution_graph(workflow: dict, timeline: dict) -> tuple[dict, dict]:
    """Compile and bind a no-fallback I2V graph from the selected official workflow."""
    if timeline.get("requestedSettings", {}).get("task_type") != "i2v":
        raise ValueError("I2V graph preparation received a non-I2V request.")
    graph = ui_to_api(workflow)
    inject_i2v_execution_nodes(graph, timeline)
    directors = [node for node in graph.values() if node.get("class_type") == "MiniMaxH3Director"]
    if len(directors) != 1:
        raise ValueError("所选正式 I2V 工作流必须恰有一个 MiniMaxH3Director 节点。")
    inputs = directors[0].setdefault("inputs", {})
    inputs.update({
        "task_type": "i2v",
        "global_prompt": timeline["global"].get("prompt", ""),
        "frame_rate": float(timeline["frameRate"]),
        "width": int(timeline["width"]),
        "height": int(timeline["height"]),
        "ref_max_size": int(timeline["refMaxSize"]),
        "total_frames": int(timeline["totalFrames"]),
        "timeline_data": json.dumps(timeline, ensure_ascii=False),
        "cfg": 1.0,
        "steps": 25,
        "sampler": "res_multistep",
        "scheduler": "simple",
        "shift_video": 12.0,
        "shift_audio": 3.0,
        "clear_vram_between_segments": True,
    })
    model_names = validate_h3_task_models(graph, "i2v")
    binding = verify_video_submission_bindings(graph, timeline, timeline.get("selectionManifest", []))
    return graph, {"binding": binding, "model_names": model_names}


def store_asset(blob: bytes, filename: str, kind: str, name: str = "", role: str = "candidate", parent: str = "") -> dict:
    ext = Path(filename).suffix.lower()
    if ext not in {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".webm", ".mov", ".mkv", ".gif", ".glb", ".gltf", ".obj", ".ply", ".stl"}:
        ext = ".mp4" if kind == "video" else ".png"
    asset_id = uuid.uuid4().hex[:12]
    media_name = f"{asset_id}{ext}"
    (ASSETS / media_name).write_bytes(blob)
    item = {"id": asset_id, "file": media_name, "name": name or Path(filename).stem or "未命名资产", "kind": kind, "role": role, "parent": parent, "created": datetime.now().isoformat(timespec="seconds"), "bytes": len(blob)}
    (ASSETS / f"{asset_id}.json").write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
    return item


def load_assets() -> list[dict]:
    result = []
    for path in ASSETS.glob("*.json"):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            if item.get("role") == "trash":
                continue
            if (ASSETS / item["file"]).is_file():
                item["url"] = f"/assets/{item['file']}"
                result.append(item)
        except Exception:
            continue
    return sorted(result, key=lambda item: item.get("created", ""), reverse=True)


def load_trash_assets() -> list[dict]:
    result = []
    for path in ASSETS.glob("*.json"):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            if item.get("role") == "trash" and (ASSETS / item["file"]).is_file():
                item["url"] = f"/assets/{item['file']}"
                result.append(item)
        except Exception:
            continue
    return sorted(result, key=lambda item: item.get("trashed_at", ""), reverse=True)


def load_character_packages() -> list[dict]:
    try:
        rows = json.loads(CHARACTERS.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []
    return rows if isinstance(rows, list) else []


def fetch_comfy_outputs(base: str, prompt_id: str) -> tuple[str, list[dict], str]:
    manifest = read_job_manifest(prompt_id) or {}
    if not manifest:
        return "unknown", [], "No registered Workbench job for this operation ID."
    if manifest.get("state") in {"failed", "error", "cancelled"}:
        return "error", [], str(manifest.get("error") or "Job terminated")
    if manifest.get("state") == "completed":
        existing = [a for a in load_assets() if a.get("parent") == prompt_id]
        if existing:
            return "done", existing, ""
        return "error", [], "Completed job assets are unavailable; inspect the asset ledger before retrying."
    try:
        raw = comfy_request(f"{base}/history/{urllib.parse.quote(prompt_id)}")
        history = json.loads(raw)
    except Exception as exc:
        manifest = read_job_manifest(prompt_id) or {}
        if manifest and COMFY_PROCESS is not None and COMFY_PROCESS.poll() is not None:
            error = "ComfyUI engine exited (exit code %s); preserving the Workbench's recorded job state. No automatic retry." % COMFY_PROCESS.returncode
            return str(manifest.get("state") or "unknown"), [], error
        # A failed history probe is not evidence that a durable queued job is
        # running. Preserve the recorded state and make the missing live
        # observation explicit; never mutate or replay the historical job.
        return str(manifest.get("state") or "unknown"), [], str(exc)
    record = history.get(prompt_id)
    if not record:
        return str(manifest.get("state") or "unknown"), [], "No live Comfy history record; preserved the Workbench's recorded job state."
    status = record.get("status", {})
    manifest = read_job_manifest(prompt_id) or {}
    runtime = comfy_runtime_timing(record, str(manifest.get("submitted_at", "")))
    if runtime.get("execution_start_ms") is not None or runtime.get("execution_end_ms") is not None:
        update_job_manifest(prompt_id, runtime=runtime, state=("completed" if status.get("completed") is True else "running"), last_observed_at=datetime.now().isoformat(timespec="seconds"))
    history_events = status.get("messages") or []
    explicit_errors = [
        item for item in history_events
        if isinstance(item, (list, tuple)) and item and str(item[0]) in {"execution_error", "execution_interrupted", "execution_failed"}
    ]
    if status.get("status_str") == "error" or explicit_errors:
        error = json.dumps(explicit_errors or history_events, ensure_ascii=False)
        update_job_manifest(prompt_id, state="failed", completed_at=datetime.now().isoformat(timespec="seconds"), error=error)
        return "error", [], error
    if not record.get("outputs"):
        if status.get("completed") is True or runtime.get("execution_end_ms") is not None:
            error = "ComfyUI 已报告任务完成，但历史记录里没有可取回的输出素材。"
            update_job_manifest(prompt_id, state="failed", completed_at=datetime.now().isoformat(timespec="seconds"), error=error)
            return "error", [], error
        return "running", [], ""
    existing = [a for a in load_assets() if a.get("parent") == prompt_id]
    if existing:
        attach_job_manifest(prompt_id, existing)
        existing = [a for a in load_assets() if a.get("parent") == prompt_id]
        return "done", existing, ""
    saved = []
    for node_output in record["outputs"].values():
        for key in ("images", "videos", "gifs"):
            for media in node_output.get(key, []) or []:
                filename = media.get("filename") or "output.png"
                query = urllib.parse.urlencode({"filename": filename, "subfolder": media.get("subfolder", ""), "type": media.get("type", "output")})
                try:
                    blob = comfy_request(f"{base}/view?{query}")
                    kind = "video" if key in ("videos", "gifs") or Path(filename).suffix.lower() in (".mp4", ".webm", ".mov", ".mkv") else "image"
                    saved.append(store_asset(blob, filename, kind, generated_asset_name(prompt_id, len(saved) + 1), "candidate", prompt_id))
                except Exception:
                    continue
    if saved:
        attach_job_manifest(prompt_id, saved)
        saved = [a for a in load_assets() if a.get("parent") == prompt_id]
    return ("done" if saved else "error"), saved, "ComfyUI 已结束任务，但没有取到可预览的图片或视频。" if not saved else ""


def list_job_manifests(limit: int = 20) -> dict:
    """Return compact persisted job records so a Director chat can resume work."""
    limit = max(1, min(int(limit), 100))
    rows = []
    files = sorted(JOBS.glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True)
    for item_path in files:
        try:
            manifest = json.loads(item_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(manifest, dict):
            continue
        rows.append({
            "prompt_id": manifest.get("prompt_id") or item_path.stem,
            "client_operation_id": manifest.get("client_operation_id", ""),
            "mode": manifest.get("mode", ""),
            "task_type": manifest.get("task_type", ""),
            "state": manifest.get("state", "unknown"),
            "workflow_title": manifest.get("workflow_title", ""),
            "created_at": manifest.get("created_at", ""),
            "submitted_at": manifest.get("submitted_at", ""),
            "completed_at": manifest.get("completed_at", ""),
            "error": manifest.get("error", ""),
            "requested": manifest.get("requested", {}),
            "selected_assets": [
                {key: asset.get(key) for key in ("slot", "asset_id", "name", "sha256") if asset.get(key) is not None}
                for asset in manifest.get("selected_assets", []) if isinstance(asset, dict)
            ],
            "outputs": [
                {key: output.get(key) for key in ("asset_id", "name", "kind") if output.get(key) is not None}
                for output in manifest.get("outputs", []) if isinstance(output, dict)
            ],
        })
        if len(rows) >= limit:
            break
    return {"jobs": rows, "count": len(rows)}


def _all_job_manifests() -> list[dict]:
    manifests = []
    for item_path in JOBS.glob("*.json"):
        try:
            raw_manifest = item_path.read_bytes()
            value = json.loads(raw_manifest.decode("utf-8"))
            if isinstance(value, dict):
                value["_manifest_sha256"] = hashlib.sha256(raw_manifest).hexdigest()
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(value, dict):
            manifests.append(value)
    return manifests


def read_only_job_snapshot(base: str = "") -> dict:
    """Read queue/history only. Never updates manifests or submits work."""
    manifests = _all_job_manifests()
    pending = [row for row in manifests if str(row.get("state", "")).lower() in {
        "preparing", "queued", "running", "submitting", "submission_unknown", "polling", "waiting_job"
    }]
    if not base:
        result = classify_job_snapshot(pending, set(), {})
        result["reconciliation"] = "not_requested"
        return result
    try:
        base = comfy_base(base)
        queue = json.loads(comfy_request(f"{base}/queue"))
        queue_ids: set[str] = set()
        history: dict[str, dict] = {}
        history_probe_errors: list[str] = []
        for state, key in (("running", "queue_running"), ("queued", "queue_pending")):
            for row in queue.get(key, []) if isinstance(queue, dict) else []:
                prompt_id = str(row.get("prompt_id") or "") if isinstance(row, dict) else (str(row[1]) if isinstance(row, (list, tuple)) and len(row) > 1 else "")
                if prompt_id:
                    queue_ids.add(prompt_id)
                    history[prompt_id] = {"queue_state": state}
        for row in pending:
            prompt_id = str(row.get("prompt_id") or "")
            if not prompt_id or prompt_id in queue_ids:
                continue
            try:
                raw = json.loads(comfy_request(f"{base}/history/{urllib.parse.quote(prompt_id)}"))
                record = raw.get(prompt_id) if isinstance(raw, dict) else None
                if not isinstance(record, dict):
                    continue
                status = record.get("status") or {}
                events = []
                for event in status.get("messages", []) if isinstance(status, dict) else []:
                    if isinstance(event, (list, tuple)) and event:
                        events.append(str(event[0]))
                history[prompt_id] = {"status": status.get("status_str", "") if isinstance(status, dict) else "",
                                      "completed": bool(status.get("completed", False)) if isinstance(status, dict) else False,
                                      "events": events}
            except Exception as exc:
                # Probe failure must not count as evidence that a job is stale.
                history_probe_errors.append(f"{prompt_id}:{type(exc).__name__}")
        result = classify_job_snapshot(pending, queue_ids, history)
        result["reconciliation"] = "unavailable" if history_probe_errors else "comfy_read_only"
        if history_probe_errors:
            result["history_probe_errors"] = history_probe_errors[:20]
        else:
            try:
                approvals = json.loads((ROOT / "work" / "reconciliation" / "acknowledged-unknown-jobs.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                approvals = {}
            result = reconcile_approved_historical_unknowns(result, pending, approvals, queue_ids, history)
        result["comfy_queue_running"] = len(queue.get("queue_running", [])) if isinstance(queue, dict) else None
        result["comfy_queue_pending"] = len(queue.get("queue_pending", [])) if isinstance(queue, dict) else None
        return result
    except Exception as exc:
        result = classify_job_snapshot(pending, set(), {})
        result.update({"reconciliation": "unavailable", "reconciliation_error": str(exc)[:300]})
        return result


def compile_scene_route_preflight(data: dict) -> dict:
    """Compile a Scene intent and build the same active graph as /api/run, without GPU effects."""
    if str(data.get("asset_type", "SCENE")).upper() != "SCENE":
        raise ValueError("Scene preflight requires asset_type=SCENE")
    if not identity_files_match(BUILD_IDENTITY):
        raise ValueError("SERVICE_BUILD_DRIFT: source or workflow files changed since Workbench startup")
    raw_prompt = str(data.get("prompt", ""))
    requested_layout = str(data.get("scene_layout_mode", "reference_sheet"))
    prompt_mode = str(data.get("prompt_mode", "literal"))
    if data.get("reference_asset_ids") or data.get("sources") or data.get("source"):
        raise ValueError("Scene preflight uses the published text-only reference policy")
    global _DIRECTOR_IMAGE_STANDARD
    if _DIRECTOR_IMAGE_STANDARD is None:
        spec = importlib.util.spec_from_file_location("director_image_standard_preflight", DIRECTOR_IMAGE_STANDARD_FILE)
        if not spec or not spec.loader:
            raise ValueError("Director image_standard compiler is unavailable")
        _DIRECTOR_IMAGE_STANDARD = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_DIRECTOR_IMAGE_STANDARD)
    compiled = _DIRECTOR_IMAGE_STANDARD.apply_standard(
        "generate_image_batch", {"prompts": [raw_prompt], "prompt_mode": prompt_mode}, asset_type="SCENE"
    )
    prompt = str(compiled["prompts"][0])
    layout = str(compiled.get("scene_layout_mode", ""))
    if requested_layout != layout:
        raise ValueError(f"Scene compiler resolved scene_layout_mode={layout}, requested {requested_layout}")
    catalog = json.loads(WORKFLOW_CATALOG_FILE.read_text(encoding="utf-8"))
    entry = next((row for row in catalog if row.get("file") == SCENE_WORKFLOW_FILE.name
                  and row.get("runner") == "asset" and row.get("verified") is True), None)
    if not entry:
        raise ValueError("Verified Scene workflow is missing from the Workbench catalog")
    raw = SCENE_WORKFLOW_FILE.read_bytes()
    raw_hash = hashlib.sha256(raw).hexdigest().upper()
    if raw_hash != str(entry.get("sha256", "")).upper():
        raise ValueError("Scene workflow/catalog hash mismatch")
    catalog_hash = hashlib.sha256(WORKFLOW_CATALOG_FILE.read_bytes()).hexdigest().upper()
    if raw_hash != str(BUILD_IDENTITY.get("workflow_hash", "")).upper() or catalog_hash != str(BUILD_IDENTITY.get("catalog_hash", "")).upper():
        raise ValueError("SERVICE_BUILD_DRIFT: Scene workflow or catalog differs from startup identity")
    workflow = json.loads(raw.decode("utf-8"))
    prompt_node = str((workflow.get("director_route") or {}).get("prompt_input_node", ""))
    output_node = str((workflow.get("director_route") or {}).get("text_output_node", ""))
    prompt_graph = ui_to_api(workflow, prompt, prompt_node)
    resolution_info = apply_image_resolution(workflow, prompt_graph, str(data.get("resolution", "720p")))
    normalize_workflow_model_names(prompt_graph)
    compiled = prepare_scene_execution_graph(
        workflow=workflow, prompt_graph=prompt_graph, prompt=prompt,
        prompt_node_id=prompt_node, target_output_node=output_node,
        scene_layout_mode=layout, prompt_mode=prompt_mode,
        reference_asset_ids=[], prune_execution_graph=prune_execution_graph,
    )
    route = compiled["route_assertion"]
    return {
        "asset_type": "SCENE", "route_assertion_verdict": "PASS",
        "workflow_id": route["workflow_id"], "workflow_hash": raw_hash,
        "catalog_hash": catalog_hash,
        "graph_hash": compiled["graph_sha256"],
        "active_prompt_node": route["active_prompt_node"],
        "consumer_node": route["consumer_node"], "output_node": route["output_node"],
        "prompt_sha": compiled["prompt_sha256"], "reference_policy": route["reference_policy"],
        "reference_asset_ids": [], "scene_layout_mode": layout,
        "workflow_version": route["workflow_version"], "resolution": resolution_info,
        "route_assertion": route, "failure_reason": None,
        "gpu_submitted": False, "model_loaded": False, "task_state_changed": False,
    }


def compile_shot_execution_graph(workflow: dict, prompt: str, reference_asset_ids: list[str],
                                 source_names: dict[str, str], resolution: str,
                                 prompt_mode: str = "literal") -> dict:
    """Build and validate one identity-bound SHOT graph without submitting it."""
    route = workflow.get("director_route") or {}
    if route.get("asset_type") != "SHOT" or route.get("version") != "shot-route-v1":
        raise ValueError("SHOT_WORKFLOW_ROUTE_INVALID")
    if route.get("supported_layout_modes") != ["single_frame"] or route.get("aspect_ratio") != "16:9 (Widescreen)":
        raise ValueError("SHOT_LAYOUT_CONTRACT_INVALID")
    prompt_node = str(route.get("prompt_input_node") or "")
    output_node = str(route.get("image_output_node") or "")
    reference_nodes = [str(x) for x in route.get("reference_input_nodes", [])]
    if not prompt_node or not output_node or len(reference_nodes) != 1:
        raise ValueError("SHOT_ROUTE_NODE_CONTRACT_INVALID")
    if prompt_mode != "literal":
        raise ValueError("SHOT_REQUIRES_LITERAL_PROMPT")
    if not isinstance(prompt, str) or len(prompt.strip()) < 8 or len(prompt) > 12000:
        raise ValueError("SHOT_PROMPT_LENGTH_INVALID")
    if "16:9" not in prompt or not re.search(r"single[- ]frame|单幅|单张", prompt, re.I):
        raise ValueError("SHOT_PROMPT_MUST_SPECIFY_SINGLE_LANDSCAPE_FRAME")
    allowed_ids = [str(x) for x in route.get("allowed_reference_asset_ids", [])]
    reference_ids = [str(x) for x in reference_asset_ids]
    if len(reference_ids) != 1 or reference_ids != allowed_ids:
        raise ValueError("SHOT_REFERENCE_POLICY_REQUIRES_THE_REGISTERED_49_REFERENCE")
    if set(source_names) != {reference_nodes[0]} or not source_names[reference_nodes[0]]:
        raise ValueError("SHOT_REFERENCE_NODE_BINDING_INVALID")

    prompt_graph = ui_to_api(workflow, prompt, prompt_node_id=prompt_node, source_names=source_names)
    resolution_info = apply_image_resolution(workflow, prompt_graph, resolution)
    normalize_workflow_model_names(prompt_graph)
    prompt_graph = prune_execution_graph(prompt_graph, root_ids=(output_node,))
    if output_node not in prompt_graph:
        raise ValueError("SHOT_OUTPUT_NODE_NOT_REACHABLE")
    sinks = [(key, value) for key, value in prompt_graph.items()
             if value.get("class_type") in {"SaveImageAdvanced", "SaveImage"}]
    encoders = [(key, value) for key, value in prompt_graph.items()
                if value.get("class_type") == "TextEncodeQwenImage21"]
    if len(sinks) != 1 or sinks[0][0] != output_node:
        raise ValueError("SHOT_MUST_HAVE_EXACTLY_ONE_SELECTED_IMAGE_OUTPUT")
    if len(encoders) != 1:
        raise ValueError("SHOT_MUST_HAVE_EXACTLY_ONE_ACTIVE_QWEN_ENCODER")
    encoder_id, encoder = encoders[0]
    if encoder["inputs"].get("prompt") != [prompt_node, 0]:
        raise ValueError("SHOT_PROMPT_INPUT_NOT_CONNECTED_TO_ENCODER")
    if encoder["inputs"].get("images.image_1") != [reference_nodes[0], 0]:
        raise ValueError("SHOT_REFERENCE_NOT_CONNECTED_TO_ENCODER")
    # Validate the UI prompt-node connection before literal binding replaces
    # that link with the exact prompt text in the API graph.
    prompt_graph, prompt_binding = bind_image_prompt(prompt_graph, prompt, "literal")
    encoder = prompt_graph[encoder_id]
    load = prompt_graph.get(reference_nodes[0])
    if not load or load.get("class_type") != "LoadImage" or load.get("inputs", {}).get("image") != source_names[reference_nodes[0]]:
        raise ValueError("SHOT_REFERENCE_FILE_NOT_BOUND_TO_LOADIMAGE")

    model_fields = {
        "UNETLoader": ("unet_name", "qwen_image_2.1_int8_convrot.safetensors", "diffusion_models"),
        "CLIPLoader": ("clip_name", "qwen3vl_8b_bf16.safetensors", "text_encoders"),
        "VAELoader": ("vae_name", "qwen_image_2.1_vae_bf16.safetensors", "vae"),
    }
    model_paths = {}
    for cls, (field, expected, folder) in model_fields.items():
        matches = [node for node in prompt_graph.values() if node.get("class_type") == cls]
        if len(matches) != 1 or Path(str(matches[0].get("inputs", {}).get(field, ""))).name != expected:
            raise ValueError(f"SHOT_REQUIRED_MODEL_BINDING_INVALID:{cls}")
        model_path = COMFY_PORTABLE / "ComfyUI" / "models" / folder / expected
        if not model_path.is_file():
            raise ValueError(f"SHOT_REQUIRED_MODEL_FILE_MISSING:{model_path}")
        model_paths[cls] = str(model_path)

    resolution_node = str(route.get("resolution_node") or "")
    dimension = resolution_info.get("dimensions", {}).get(resolution_node)
    expected_dims = {"720p": (1280, 720), "1080p": (1920, 1080)}.get(str(resolution).lower())
    if not expected_dims or not dimension or tuple(dimension[:2]) != expected_dims:
        raise ValueError("SHOT_RESOLUTION_NOT_EXACT_LANDSCAPE_16_9")
    graph_hash = hashlib.sha256(json.dumps(prompt_graph, ensure_ascii=False, sort_keys=True,
                                           separators=(",", ":")).encode("utf-8")).hexdigest().upper()
    return {
        "prompt_graph": prompt_graph, "prompt_binding": prompt_binding,
        "resolution": {"tier": resolution, "width": dimension[0], "height": dimension[1],
                       "selector_node": resolution_node},
        "model_paths": model_paths,
        "route_assertion": {
            "asset_type": "SHOT", "version": "shot-route-v1", "workflow_id": str(workflow.get("id") or ""),
            "active_prompt_node": prompt_node, "consumer_node": encoder_id,
            "output_node": output_node, "output_count": len(sinks),
            "reference_input_nodes": reference_nodes, "reference_asset_ids": reference_ids,
            "aspect_ratio": "16:9", "resolution": {"width": dimension[0], "height": dimension[1]},
            "graph_sha256": graph_hash,
        },
    }


def compile_shot_route_preflight(data: dict) -> dict:
    """Read-only SHOT route preflight: no GPU handoff, uploads, task, or model load."""
    if str(data.get("asset_type", "SHOT")).upper() != "SHOT":
        raise ValueError("SHOT preflight requires asset_type=SHOT")
    if not identity_files_match(BUILD_IDENTITY):
        raise ValueError("SERVICE_BUILD_DRIFT: source or workflow files changed since Workbench startup")
    catalog = json.loads(WORKFLOW_CATALOG_FILE.read_text(encoding="utf-8"))
    entry = next((row for row in catalog if row.get("file") == SHOT_WORKFLOW_FILE.name
                  and row.get("runner") == "asset" and row.get("verified") is True), None)
    if not entry:
        raise ValueError("Verified SHOT workflow is missing from the Workbench catalog")
    raw = SHOT_WORKFLOW_FILE.read_bytes()
    raw_hash = hashlib.sha256(raw).hexdigest().upper()
    catalog_hash = hashlib.sha256(WORKFLOW_CATALOG_FILE.read_bytes()).hexdigest().upper()
    if raw_hash != str(entry.get("sha256", "")).upper():
        raise ValueError("SHOT workflow/catalog hash mismatch")
    if raw_hash != str(BUILD_IDENTITY.get("shot_workflow_hash", "")).upper() or catalog_hash != str(BUILD_IDENTITY.get("catalog_hash", "")).upper():
        raise ValueError("SERVICE_BUILD_DRIFT: SHOT workflow or catalog differs from startup identity")
    workflow = json.loads(raw.decode("utf-8"))
    reference_ids = [str(x) for x in data.get("reference_asset_ids", [])]
    if len(reference_ids) != 1 or not re.fullmatch(r"[a-f0-9]{12}", reference_ids[0]):
        raise ValueError("SHOT_PREFLIGHT_REQUIRES_ONE_REGISTERED_REFERENCE_ASSET")
    meta_path = ASSETS / f"{reference_ids[0]}.json"
    if not meta_path.is_file():
        raise ValueError("SHOT_REFERENCE_ASSET_NOT_FOUND")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if meta.get("id") != reference_ids[0] or meta.get("kind") != "image" or meta.get("role") not in {"candidate", "approved"}:
        raise ValueError("SHOT_REFERENCE_ASSET_NOT_IMAGE_OR_NOT_REGISTERED")
    file_name = str(meta.get("file") or "")
    if not file_name or Path(file_name).name != file_name:
        raise ValueError("SHOT_REFERENCE_ASSET_FILENAME_INVALID")
    reference_file = ASSETS / file_name
    if not reference_file.is_file() or reference_file.stat().st_size > 20 * 1024 * 1024:
        raise ValueError("SHOT_REFERENCE_ASSET_FILE_MISSING_OR_TOO_LARGE")
    reference_sha = hashlib.sha256(reference_file.read_bytes()).hexdigest()
    if meta.get("source_sha256") and reference_sha.lower() != str(meta["source_sha256"]).lower():
        raise ValueError("SHOT_REFERENCE_ASSET_HASH_MISMATCH")
    compiled = compile_shot_execution_graph(
        workflow, str(data.get("prompt", "")), reference_ids,
        {str((workflow.get("director_route") or {}).get("reference_input_nodes", [""])[0]): file_name},
        str(data.get("resolution", "720p")), str(data.get("prompt_mode", "literal")),
    )
    return {
        "asset_type": "SHOT", "route_assertion_verdict": "PASS",
        "workflow_id": str(workflow.get("id") or ""), "workflow_hash": raw_hash,
        "catalog_hash": catalog_hash, "graph_hash": compiled["route_assertion"]["graph_sha256"],
        "route_assertion": compiled["route_assertion"], "resolution": compiled["resolution"],
        "model_paths": compiled["model_paths"],
        "reference_asset_ids": reference_ids,
        "reference_sha256": reference_sha, "reference_file": str(reference_file),
        "gpu_submitted": False, "model_loaded": False, "task_state_changed": False,
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")

    def handle_one_request(self):
        LIFECYCLE.request_started()
        try:
            return super().handle_one_request()
        finally:
            LIFECYCLE.request_finished()

    def parse_request(self):
        if not super().parse_request():
            return False
        path = urllib.parse.urlparse(self.path).path
        if LIFECYCLE.is_draining() and path not in {
            "/health", "/admin/identity", "/admin/lifecycle", "/admin/preflight",
            "/admin/maintenance", "/admin/safe-to-stop", "/admin/shutdown",
            "/api/scene/preflight",
        }:
            self.close_connection = True
            self._json(503, {"ok": False, "error": "Workbench is draining and does not accept requests."})
            return False
        return True

    def _admin_authorized(self) -> bool:
        return authorize_admin(
            self.client_address[0] if self.client_address else "",
            self.headers.get("X-Director-Maintenance-Token", ""),
            MAINTENANCE_TOKEN,
        )

    def _read_json_body(self, maximum: int = 1024 * 1024) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > maximum:
            raise ValueError("Request body is empty or too large.")
        value = json.loads(self.rfile.read(length))
        if not isinstance(value, dict):
            raise ValueError("Request body must be a JSON object.")
        return value

    def _handle_lifecycle_post(self, path: str) -> None:
        if not self._admin_authorized():
            LIFECYCLE.record_audit("MAINTENANCE_UNAUTHORIZED", "unknown", path,
                                   {"peer": self.client_address[0] if self.client_address else "unknown"})
            self._json(403, {"ok": False, "error": "Authorized loopback maintenance token required."})
            return
        try:
            data = self._read_json_body()
            operator = getpass.getuser()
            reason = str(data.get("reason", ""))[:500]
            if path == "/admin/maintenance":
                result = LIFECYCLE.begin_maintenance(operator, reason)
                self._json(200, {"ok": True, **result})
                return
            if path == "/admin/safe-to-stop":
                base = str(data.get("comfy_base", ""))
                jobs = read_only_job_snapshot(base)
                LIFECYCLE.set_job_snapshot(jobs.get("active_job_ids", []), jobs.get("unknown_job_ids", []))
                result = LIFECYCLE.mark_safe_to_stop(
                    operator, reason,
                    acknowledged_unknown_ids=data.get("acknowledge_unknown_job_ids", []),
                )
                self._json(200, {"ok": True, **result, "job_reconciliation": jobs})
                return
            if path == "/admin/shutdown":
                result = LIFECYCLE.request_shutdown(operator, reason)
                self._json(202, {"ok": True, "shutdown": "scheduled", **result})
                threading.Thread(target=self._shutdown_after_response, daemon=True).start()
                return
            self._json(404, {"ok": False, "error": "Unknown lifecycle action."})
        except LifecycleError as exc:
            self._json(exc.status_code, {"ok": False, "error": str(exc), **LIFECYCLE.snapshot()})
        except (ValueError, json.JSONDecodeError) as exc:
            self._json(400, {"ok": False, "error": str(exc)})

    def _shutdown_after_response(self):
        time.sleep(0.2)
        server = HTTP_SERVER
        if server is not None:
            server.shutdown()

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/health":
            state = LIFECYCLE.snapshot()
            self._json(200, {"ok": True, "service": "director-workbench", **state})
            return
        if path == "/admin/identity":
            self._json(200, {**BUILD_IDENTITY, **LIFECYCLE.snapshot(),
                             "disk_matches_startup": identity_files_match(BUILD_IDENTITY),
                             "admin_configured": len(MAINTENANCE_TOKEN) >= 43})
            return
        if path == "/admin/lifecycle":
            self._json(200, LIFECYCLE.snapshot())
            return
        if path == "/admin/preflight":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            jobs = read_only_job_snapshot(query.get("base", [""])[0])
            LIFECYCLE.set_job_snapshot(jobs.get("active_job_ids", []), jobs.get("unknown_job_ids", []))
            self._json(200, {"ok": True, "identity": BUILD_IDENTITY,
                             "disk_matches_startup": identity_files_match(BUILD_IDENTITY),
                             "admin_configured": len(MAINTENANCE_TOKEN) >= 43,
                             **LIFECYCLE.snapshot(), "job_reconciliation": jobs})
            return
        if path == "/api/edit/assets":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                result = EDIT_ENGINE.call_tool("list_media_assets", {"query": query.get("q", [""])[0], "limit": int(query.get("limit", ["100"])[0])})
                self._json(200, result)
            except Exception as exc:
                self._json(400, {"error": str(exc), "assets": []})
            return
        if path == "/api/edit/project":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                timeline_path, project = EDIT_ENGINE.load_project(query.get("project_id", [""])[0])
                self._json(200, {"project": project, "timeline_path": str(timeline_path)})
            except Exception as exc:
                self._json(404, {"error": str(exc)})
            return
        if path.startswith("/edit-exports/"):
            filename = Path(path.removeprefix("/edit-exports/")).name
            target = (EDIT_ENGINE.EXPORTS / filename).resolve()
            if EDIT_ENGINE.EXPORTS.resolve() not in target.parents or not target.is_file():
                self.send_error(404)
                return
            self._send_file(target, mimetypes.guess_type(filename)[0] or "application/octet-stream")
            return
        if path == "/api/assets":
            self._json(200, {"assets": load_assets()})
            return
        if path == "/api/3d-models/status":
            self._json(200, {"ok": True, "supported": [".glb", ".gltf", ".obj", ".ply", ".stl"],
                             "source_roots": [str(root) for root in three_d_source_roots()],
                             "workbench_assets": sum(1 for item in load_assets() if item.get("kind") == "model3d")})
            return
        if path == "/api/trash":
            self._json(200, {"assets": load_trash_assets()})
            return
        if path == "/api/characters":
            self._json(200, {"characters": load_character_packages()})
            return
        if path == "/api/status":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                base = comfy_base(query.get("base", [""])[0])
                stats = json.loads(comfy_request(f"{base}/system_stats"))
                self._json(200, {"ok": True, "stats": stats})
            except Exception as exc:
                self._json(200, {"ok": False, "error": str(exc)})
            return
        if path == "/api/jobs":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                limit = int(query.get("limit", ["20"])[0])
            except (TypeError, ValueError):
                limit = 20
            reconciliation = read_only_job_snapshot("http://127.0.0.1:8188")
            jobs = list_job_manifests(limit)
            jobs["jobs"] = project_historical_job_states(jobs.get("jobs", []), reconciliation)
            jobs["job_reconciliation"] = {
                "status": reconciliation.get("reconciliation", "unavailable"),
                "historical_unknown_job_ids": reconciliation.get("historical_unknown_job_ids", []),
                "unknown_job_count": reconciliation.get("unknown_job_count"),
                "active_job_count": reconciliation.get("active_job_count"),
                "automatic_retry": False,
                "automatic_resubmit": False,
            }
            self._json(200, jobs)
            return
        if path.startswith("/api/job/"):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                base = comfy_base(query.get("base", [""])[0])
                prompt_id = path.rsplit("/", 1)[-1]
                reconciliation = read_only_job_snapshot("http://127.0.0.1:8188")
                if prompt_id in set(reconciliation.get("historical_unknown_job_ids", [])):
                    manifest = read_job_manifest(prompt_id) or {}
                    self._json(200, {
                        "status": "historical_unknown",
                        "recorded_state": manifest.get("state", "unknown"),
                        "assets": [],
                        "error": "该历史任务已保留为遗留记录，不会重试或重新提交。",
                        "automatic_retry": False,
                        "automatic_resubmit": False,
                        "preserve_original_manifest": True,
                    })
                    return
                status, assets, error = fetch_comfy_outputs(base, prompt_id)
                manifest = read_job_manifest(prompt_id) or {}
                elapsed = None
                try:
                    elapsed = max(0, int((datetime.now() - datetime.fromisoformat(manifest["submitted_at"])).total_seconds()))
                except (KeyError, TypeError, ValueError):
                    pass
                self._json(200, {"status": status, "assets": assets, "error": error, "runtime": manifest.get("runtime", {}), "elapsed_since_submit_seconds": elapsed})
            except Exception as exc:
                self._json(400, {"status": "error", "error": str(exc), "assets": []})
            return
        if path.startswith("/assets/"):
            filename = Path(path.removeprefix("/assets/")).name
            target = (ASSETS / filename).resolve()
            if ASSETS not in target.parents or not target.is_file():
                self.send_error(404)
                return
            content = target.read_bytes()
            start, end, status = 0, len(content) - 1, 200
            range_header = self.headers.get("Range", "")
            if range_header.startswith("bytes=") and len(content):
                try:
                    first, last = range_header[6:].split(",", 1)[0].strip().split("-", 1)
                    if first:
                        start = int(first)
                        end = min(int(last), len(content) - 1) if last else len(content) - 1
                    else:
                        suffix_length = int(last)
                        start = max(0, len(content) - suffix_length)
                        end = len(content) - 1
                    if start < 0 or start >= len(content) or end < start:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{len(content)}")
                        self.end_headers()
                        return
                    status = 206
                except (ValueError, IndexError):
                    start, end, status = 0, len(content) - 1, 200
            payload = content[start:end + 1]
            self.send_response(status)
            self.send_header("Content-Type", mimetypes.guess_type(filename)[0] or "application/octet-stream")
            if Path(filename).suffix.lower() in {".glb", ".gltf", ".obj", ".ply", ".stl"}:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(payload)))
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(content)}")
            self.end_headers()
            self.wfile.write(payload)
            return
        if path == "/":
            path = "/index.html"
        target = (ROOT / path.lstrip("/")).resolve()
        if ROOT not in target.parents or not target.is_file():
            self.send_error(404)
            return
        content = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(target.suffix, "application/octet-stream"))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path != "/api/run":
            return self._do_POST_admitted()
        try:
            # Admission is intentionally read-only. Resource handoff is a separate
            # explicit operation; /api/run never stops or unloads another service.
            with gpu_lock():
                ensure_comfy_idle()
                validate_or_claim_standalone_media()
                return self._do_POST_admitted()
        except ResourceBusy as exc:
            self._json(409, {"ok": False, "error": str(exc), "code": "MEDIA_ADMISSION_REJECTED"})
        except Exception as exc:
            self._json(503, {"ok": False, "error": str(exc), "code": "MEDIA_ADMISSION_CHECK_FAILED"})
    def _do_POST_admitted(self):
        path = urllib.parse.urlparse(self.path).path
        if path in {"/admin/maintenance", "/admin/safe-to-stop", "/admin/shutdown"}:
            self._handle_lifecycle_post(path)
            return
        try:
            if path == "/api/shot/preflight":
                data = self._read_json_body(1024 * 1024)
                try:
                    result = compile_shot_route_preflight(data)
                    self._json(200, {"ok": True, **result})
                except ValueError as exc:
                    self._json(422, {"ok": False, "error": str(exc), "route_assertion_verdict": "FAIL",
                                    "failure_reason": str(exc), "gpu_submitted": False,
                                    "model_loaded": False, "task_state_changed": False})
                return
            if path == "/api/scene/preflight":
                data = self._read_json_body(1024 * 1024)
                try:
                    result = compile_scene_route_preflight(data)
                    self._json(200, {"ok": True, **result})
                except ValueError as exc:
                    self._json(422, {"ok": False, "error": str(exc), "route_assertion_verdict": "FAIL",
                                    "failure_reason": str(exc), "gpu_submitted": False,
                                    "model_loaded": False, "task_state_changed": False})
                return
            data = self._read_json_body(MAX_REQUEST)
            if self.path == "/api/compile-video-prompt":
                timeline = build_video_timeline(data.get("video_data") or data, "", upload_refs=False)
                timeline["installedEffectivePlan"] = installed_preflight(timeline, asset_root=ASSETS)
                execution_graph = None
                if timeline["requestedSettings"].get("task_type") == "i2v":
                    official_workflow = json.loads(I2V_WORKFLOW_FILE.read_text(encoding="utf-8"))
                    graph, graph_proof = prepare_i2v_execution_graph(official_workflow, timeline)
                    execution_graph = {
                        "mode": "i2v",
                        "node_classes": sorted({str(node.get("class_type", "")) for node in graph.values()}),
                        "model_files": graph_proof["model_names"],
                        "first_frame_binding": graph_proof["binding"].get("first_frame_binding"),
                        "binding_status": graph_proof["binding"].get("status"),
                        "graph_sha256": canonical_sha256(graph),
                    }
                self._json(200, {"ok": True, "generation_submitted": False, "reference_uploads": False,
                                 "task_type": timeline["requestedSettings"]["task_type"],
                                 "effective_prompts": effective_prompt_records(timeline),
                                 "installed_effective_plan": timeline["installedEffectivePlan"],
                                 "diagnostics": [segment["promptDiagnostics"] for segment in timeline["segments"]],
                                 "selected_assets": timeline["selectionManifest"],
                                 "requested_settings": timeline["requestedSettings"],
                                 "execution_graph": execution_graph})
                return
            if self.path == "/api/edit/project":
                self._json(200, EDIT_ENGINE.call_tool("create_edit_timeline", data))
                return
            if self.path == "/api/edit/audio":
                self._json(200, EDIT_ENGINE.call_tool("replace_video_audio", data))
                return
            if self.path == "/api/edit/subtitles":
                self._json(200, EDIT_ENGINE.call_tool("attach_subtitles", data))
                return
            if self.path == "/api/edit/preview":
                preview = EDIT_ENGINE.call_tool("preview_edit_file", data)
                self._send_file(Path(preview["frame_path"]), "image/jpeg")
                return
            if self.path == "/api/edit/export":
                self._json(200, EDIT_ENGINE.call_tool("export_edit", data))
                return
            if self.path == "/api/trash/empty":
                entries = []
                kept_files = set()
                for meta_path in ASSETS.glob("*.json"):
                    try:
                        item = json.loads(meta_path.read_text(encoding="utf-8"))
                    except Exception:
                        continue
                    if item.get("role") == "trash":
                        asset_id = str(item.get("id", ""))
                        filename = item.get("file", "")
                        if not re.fullmatch(r"[A-Fa-f0-9]{8,32}", asset_id) or meta_path.resolve() != (ASSETS / f"{asset_id}.json").resolve():
                            raise ValueError(f"Invalid trash metadata: {meta_path.name}")
                        if not isinstance(filename, str) or not filename or Path(filename).name != filename:
                            raise ValueError(f"Invalid trash filename: {meta_path.name}")
                        media_path = (ASSETS / filename).resolve()
                        if media_path.parent != ASSETS.resolve():
                            raise ValueError(f"Trash path escapes assets directory: {filename}")
                        entries.append((meta_path, media_path))
                    elif isinstance(item.get("file"), str):
                        kept_files.add(Path(item["file"]).name)
                if any(media.name in kept_files for _, media in entries):
                    raise ValueError("A trash file is also referenced by a retained asset; nothing was deleted.")
                reclaimed_bytes = 0
                deleted_files = 0
                for meta_path, media_path in entries:
                    if media_path.is_file():
                        reclaimed_bytes += media_path.stat().st_size
                        media_path.unlink()
                        deleted_files += 1
                    meta_path.unlink()
                self._json(200, {"ok": True, "deleted_records": len(entries), "deleted_files": deleted_files, "reclaimed_bytes": reclaimed_bytes})
                return
            if self.path == "/api/assets/import-3d":
                source_raw = str(data.get("source_path", "")).strip()
                if not source_raw:
                    raise ValueError("source_path is required")
                source = Path(source_raw).resolve(strict=True)
                roots = three_d_source_roots()
                if not source.is_file() or source.suffix.lower() not in {".glb", ".gltf", ".obj", ".ply", ".stl"}:
                    raise ValueError("仅允许导入 GLB/GLTF/OBJ/PLY/STL 文件")
                if not any(source == root or root in source.parents for root in roots):
                    raise ValueError("模型文件必须位于已登记的 3D 模型输出目录")
                size = source.stat().st_size
                if size <= 0 or size > 2 * 1024 * 1024 * 1024:
                    raise ValueError("模型文件大小必须在 1 byte 到 2 GiB 之间")
                digest = hashlib.sha256()
                with source.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                        digest.update(chunk)
                sha256 = digest.hexdigest()
                existing = next((item for item in load_assets()
                                 if item.get("kind") == "model3d" and item.get("sha256") == sha256), None)
                if existing:
                    self._json(200, {"ok": True, "already_imported": True, "asset": existing})
                    return
                asset_id = uuid.uuid4().hex[:12]
                filename = f"{asset_id}{source.suffix.lower()}"
                shutil.copyfile(source, ASSETS / filename)
                item = {"id": asset_id, "file": filename,
                        "name": str(data.get("name") or source.stem)[:200],
                        "kind": "model3d", "role": "candidate", "category": "other",
                        "parent": "", "created": datetime.now().isoformat(timespec="seconds"),
                        "bytes": size, "sha256": sha256, "source_path": str(source),
                        "source_group": "Hunyuan3D / TRELLIS.2 本地模型输出", "url": f"/assets/{filename}"}
                (ASSETS / f"{asset_id}.json").write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
                self._json(200, {"ok": True, "already_imported": False, "asset": item})
                return
            if self.path == "/api/assets":
                raw = data.get("data", "")
                if "," not in raw:
                    raise ValueError("资产文件缺少有效数据。")
                blob = base64.b64decode(raw.split(",", 1)[1], validate=True)
                if len(blob) > 40 * 1024 * 1024:
                    raise ValueError("单个资产不能超过 40 MB。")
                item = store_asset(blob, data.get("filename", "asset.png"), data.get("kind", "image"), data.get("name", ""), data.get("role", "candidate"), data.get("parent", ""))
                for key in ("category", "derived_from_asset_id", "derivation", "source_path", "source_group"):
                    if key in data:
                        item[key] = data[key]
                if any(key in data for key in ("category", "derived_from_asset_id", "derivation", "source_path", "source_group")):
                    (ASSETS / f"{item['id']}.json").write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
                self._json(200, {"ok": True, "asset": item})
                return
            if self.path == "/api/assets/promote":
                asset_id = str(data.get("id", ""))
                meta_path = ASSETS / f"{asset_id}.json"
                if not meta_path.is_file():
                    raise ValueError("找不到该候选资产。")
                item = json.loads(meta_path.read_text(encoding="utf-8"))
                if item.get("role") != "candidate":
                    raise ValueError("只有候选素材可以定稿。")
                validated_at = datetime.now().isoformat(timespec="seconds")
                item["validated_at"] = validated_at
                if data.get("validation_summary"):
                    item["validation_summary"] = str(data["validation_summary"])[:500]
                gate = (item.get("run_summary") or {}).get("quality_gate") or {}
                requires_gate = gate.get("status") in ("requires_human_review", "requires_quality_review")
                supplied_checks = data.get("quality_checks") if isinstance(data.get("quality_checks"), dict) else {}
                if requires_gate:
                    optional_checks = {key: supplied_checks[key] for key in ("identity", "wardrobe_props") if isinstance(supplied_checks.get(key), bool)}
                    gate["status"] = "validated_and_kept"
                    gate["validated_at"] = validated_at
                    gate["optional_visual_checks"] = optional_checks
                    item["run_summary"]["quality_gate"] = gate
                item["role"] = "approved"
                item["category"] = str(data.get("category", item.get("category", "other")))
                if data.get("name"):
                    item["name"] = str(data["name"])[:80]
                meta_path.write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
                self._json(200, {"ok": True, "asset": item})
                return
            if self.path == "/api/characters":
                name = str(data.get("name", "")).strip()[:80]
                refs = data.get("refs") or []
                if not name:
                    raise ValueError("请给这个角色包起一个容易辨认的名字。")
                if data.get("same_person_confirmed") is not True:
                    raise ValueError("请确认所选图片都属于同一个人。")
                if not isinstance(refs, list) or not 1 <= len(refs) <= 9:
                    raise ValueError("请从资产库选择 1–9 张已定稿图片。")
                ids = [str(value) for value in refs]
                if len(set(ids)) != len(ids):
                    raise ValueError("同一张图片不能重复选择。")
                for asset_id in ids:
                    meta_path = ASSETS / f"{asset_id}.json"
                    if not meta_path.is_file():
                        raise ValueError("找不到角色包中的一张图片，请刷新资产库后重选。")
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    if meta.get("role") != "approved" or meta.get("kind") not in ("image", "video"):
                        raise ValueError("角色包只能使用资产库里已定稿的图片或视频。")
                rows = load_character_packages()
                edit_id = str(data.get("id", "")).strip()
                if edit_id:
                    character = next((row for row in rows if str(row.get("id")) == edit_id), None)
                    if not character:
                        raise ValueError("找不到要编辑的角色包，请刷新后重试。")
                    character.update({"name": name, "refs": ids, "updated": datetime.now().isoformat(timespec="seconds"), "same_person_confirmed": True})
                else:
                    character = {"id": uuid.uuid4().hex[:12], "name": name, "refs": ids, "created": datetime.now().isoformat(timespec="seconds"), "same_person_confirmed": True}
                    rows.append(character)
                CHARACTERS.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
                self._json(200, {"ok": True, "character": character})
                return
            if self.path in ("/api/assets/trash", "/api/assets/restore"):
                asset_id = str(data.get("id", ""))
                if not re.fullmatch(r"[A-Fa-f0-9]{8,32}", asset_id):
                    raise ValueError("资产编号无效，请刷新后重试。")
                meta_path = ASSETS / f"{asset_id}.json"
                if not meta_path.is_file():
                    raise ValueError("找不到这项素材。")
                item = json.loads(meta_path.read_text(encoding="utf-8"))
                if self.path == "/api/assets/trash":
                    if item.get("role") not in ("candidate", "approved"):
                        raise ValueError("只能将候选素材或正式资产移入回收站。")
                    item["previous_role"] = item.get("role", "candidate")
                    item["role"] = "trash"
                    item["trashed_at"] = datetime.now().isoformat(timespec="seconds")
                else:
                    if item.get("role") != "trash":
                        raise ValueError("这项素材不在回收站中。")
                    item["role"] = item.pop("previous_role", "candidate")
                    item.pop("trashed_at", None)
                meta_path.write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
                self._json(200, {"ok": True, "asset": item})
                return
            if self.path == "/api/assets/trash-batch":
                ids = data.get("ids") or []
                if not isinstance(ids, list) or not ids or len(ids) > 1000:
                    raise ValueError("请选择 1–1000 项候选素材。")
                ids = list(dict.fromkeys(str(value) for value in ids))
                rows = []
                for asset_id in ids:
                    if not re.fullmatch(r"[A-Fa-f0-9]{8,32}", asset_id):
                        raise ValueError("选中的素材编号无效，请刷新后重试。")
                    meta_path = ASSETS / f"{asset_id}.json"
                    if not meta_path.is_file():
                        raise ValueError(f"找不到候选素材 {asset_id}。")
                    item = json.loads(meta_path.read_text(encoding="utf-8"))
                    if item.get("role") not in ("candidate", "approved"):
                        raise ValueError(f"“{item.get('name', asset_id)}”不是候选或正式素材；本次未移动任何文件。")
                    rows.append((meta_path, item))
                stamp = datetime.now().isoformat(timespec="seconds")
                for meta_path, item in rows:
                    item["previous_role"] = item.get("role", "candidate")
                    item["role"] = "trash"
                    item["trashed_at"] = stamp
                    meta_path.write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
                self._json(200, {"ok": True, "count": len(rows)})
                return
            if self.path == "/api/assets/promote-batch":
                ids = data.get("ids") or []
                if not isinstance(ids, list) or not ids or len(ids) > 1000:
                    raise ValueError("请选择 1–1000 项候选素材。")
                validated_at = datetime.now().isoformat(timespec="seconds")
                ids = list(dict.fromkeys(str(value) for value in ids))
                rows = []
                for asset_id in ids:
                    if not re.fullmatch(r"[A-Fa-f0-9]{8,32}", asset_id):
                        raise ValueError("选中的素材编号无效，请刷新后重试。")
                    meta_path = ASSETS / f"{asset_id}.json"
                    if not meta_path.is_file():
                        raise ValueError(f"找不到候选素材 {asset_id}。")
                    item = json.loads(meta_path.read_text(encoding="utf-8"))
                    if item.get("role") != "candidate":
                        raise ValueError(f"“{item.get('name', asset_id)}”不是候选素材；本次未定稿任何素材。")
                    rows.append((meta_path, item))
                for meta_path, item in rows:
                    item["role"] = "approved"
                    item["category"] = str(item.get("category", "other"))
                    item["validated_at"] = validated_at
                    if data.get("validation_summary"):
                        item["validation_summary"] = str(data["validation_summary"])[:500]
                    gate = (item.get("run_summary") or {}).get("quality_gate") or {}
                    if gate.get("status") == "requires_human_review":
                        gate["status"] = "validated_and_kept"
                        gate["validated_at"] = validated_at
                        item["run_summary"]["quality_gate"] = gate
                    meta_path.write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
                self._json(200, {"ok": True, "count": len(rows)})
                return
            if self.path == "/api/inspect":
                self._json(200, workflow_inspect(data.get("workflow") or {}))
                return
            if self.path == "/api/run":
                base = comfy_base(data.get("base", ""))
                timeline = None
                if data.get("video_data"):
                    start_local_comfy(base)
                    timeline = build_video_timeline(data["video_data"], "", upload_refs=False)
                    timeline["installedEffectivePlan"] = installed_preflight(timeline, asset_root=ASSETS)
                workflow = data.get("workflow") or {}
                if data.get("video_data"):
                    preview_effective = timeline["installedEffectivePlan"]
                    timeline = upload_compiled_references(timeline, base)
                    timeline["installedEffectivePlan"] = installed_preflight(timeline)
                    if [s["prompt_sha256"] for s in preview_effective["segments"]] != [s["prompt_sha256"] for s in timeline["installedEffectivePlan"]["segments"]] or [[r["float32_pixels_sha256"] for r in s["reference_inputs"]] for s in preview_effective["segments"]] != [[r["float32_pixels_sha256"] for r in s["reference_inputs"]] for s in timeline["installedEffectivePlan"]["segments"]]:
                        raise ValueError("上传后实际解析文本或参考像素与预检不一致；未提交生成。")
                    task_key = str(timeline.get("requestedSettings", {}).get("task_type") or "r2v")
                    # Keep the executable node value canonical. The timeline's
                    # global taskType is a UI label (for example, "i2v — ..."),
                    # which the installed Director node rejects as a task mode.
                    task_type = director_node_task_type(
                        task_key, (timeline.get("global") or {}).get("taskType"))
                    prompt_graph = ui_to_api(workflow)
                    if task_key == "i2v":
                        inject_i2v_execution_nodes(prompt_graph, timeline)
                    validate_h3_task_models(prompt_graph, task_key)
                    directors = [node for node in prompt_graph.values() if node.get("class_type") == "MiniMaxH3Director" and "timeline_data" in node.get("inputs", {})]
                    if not directors:
                        raise ValueError("所选工作流中没有 MiniMaxH3Director 节点。请加载你的 H3 Director 工作流 JSON。")
                    motion_lora = str(data["video_data"].get("motion_lora", "none") or "none")
                    motion_lora_strength = float(data["video_data"].get("motion_lora_strength", 0.4) or 0.4)
                    lms_lora_strength = 0.5
                    if motion_lora not in ("none", "crash_zoom"):
                        raise ValueError("不支持的动作 LoRA 选项。")
                    if not 0.0 <= motion_lora_strength <= 1.0:
                        raise ValueError("Crash Zoom 权重须在 0 到 1 之间。")
                    if motion_lora != "none" and task_key != "rv2v":
                        raise ValueError("Crash Zoom 仅适用于白模动作替换（RV2V）模式。")
                    # LMS is the always-on detail LoRA for H3 video generation.
                    # Crash Zoom, when selected, is stacked after LMS as a motion-only enhancement.
                    director_model = directors[0]["inputs"].get("model")
                    source_id = str(director_model[0]) if isinstance(director_model, list) and len(director_model) > 1 else ""
                    if not source_id or source_id not in prompt_graph:
                        raise ValueError("当前 H3 工作流没有可用的模型输入连线，无法叠加常驻 LMS LoRA。")
                    prompt_graph["codex_lms_detail_lora"] = {
                        "class_type": "LoraLoaderModelOnly",
                        "inputs": {
                            "model": director_model,
                            "lora_name": "minimax_h3_lms_v1.0_r64.safetensors",
                            "strength_model": lms_lora_strength,
                        },
                    }
                    model_after_lms = ["codex_lms_detail_lora", 0]
                    if motion_lora == "crash_zoom":
                        prompt_graph["codex_crash_zoom_lora"] = {
                            "class_type": "LoraLoaderModelOnly",
                            "inputs": {
                                "model": model_after_lms,
                                "lora_name": "Crash_Zoom_MinimaxH3_v1.safetensors",
                                "strength_model": motion_lora_strength,
                            },
                        }
                        model_after_lms = ["codex_crash_zoom_lora", 0]
                    for director in directors:
                        director["inputs"]["model"] = model_after_lms
                    for node in directors:
                        # The supplied UI workflow predates fields added to
                        # MiniMaxH3Director. Its positional widget list shifts
                        # sampler values into width/FPS fields when compiled
                        # against the installed node schema, so set the live
                        # API inputs explicitly while leaving the template
                        # itself untouched.
                        inputs = node["inputs"]
                        inputs.update({
                            "task_type": task_type,
                            "global_prompt": timeline["global"]["prompt"],
                            "cfg": 1.0,
                            "seed": int(timeline["requestedSettings"]["seed"]),
                            "frame_rate": float(timeline["frameRate"]),
                            "width": int(timeline["width"]),
                            "height": int(timeline["height"]),
                            "ref_max_size": int(timeline["refMaxSize"]),
                            "total_frames": int(timeline["totalFrames"]),
                            "timeline_data": json.dumps(timeline, ensure_ascii=False),
                            "bd_grp_advanced": "高级采样 Advanced",
                            "steps": 25,
                            "sampler": "res_multistep",
                            "scheduler": "simple",
                            "shift_video": 12.0,
                            "shift_audio": 3.0,
                            "bd_grp_perf": "性能 Performance",
                            "clear_vram_between_segments": True,
                            "clear_vram_before_refine": False,
                            "clear_vram_before_face_refine": False,
                            "export_source_images": False,
                            "export_pre_face_refine": False,
                        })
                    submission_binding = verify_video_submission_bindings(prompt_graph, timeline, timeline.get("selectionManifest", []))
                    client_operation_id = str(data.get("client_operation_id", ""))
                    workbench_prompt_id = str(data.get("workbench_prompt_id", "")) or None
                    result = submit_video_once(base, prompt_graph, timeline, comfy_request, save_job_manifest,
                                               reserve_manifest=reserve_job_manifest,
                                               prompt_id=workbench_prompt_id,
                                               client_operation_id=client_operation_id,
                                               task_type=task_key)
                    if result.get("duplicate_operation"):
                        self._json(409, {"ok": False, **result})
                        return
                    prompt_id = result.get("prompt_id")
                    if prompt_id:
                        submitted_at = datetime.now().isoformat(timespec="seconds")
                        selected_manifest = timeline.get("selectionManifest", [])
                        director_inputs = directors[0].get("inputs", {})
                        model_files = [
                            {"node_class": node.get("class_type"), **node.get("inputs", {})}
                            for node in prompt_graph.values()
                            if node.get("class_type") in {"UNETLoader", "CLIPLoader", "VAELoader", "DualCLIPLoader", "CLIPVisionLoader", "LoraLoaderModelOnly"}
                        ]
                        known_fingerprints = read_model_fingerprints()
                        for model_file in model_files:
                            model_name = next((str(model_file.get(key, "")) for key in ("unet_name", "clip_name", "clip_name1", "clip_name2", "vae_name", "clip_vision_name", "lora_name") if model_file.get(key)), "")
                            model_file.update(known_fingerprints.get(model_name, {"fingerprint_status": "not_available"}))
                        sampling_settings = {
                            key: director_inputs.get(key)
                            for key in ("cfg", "seed", "frame_rate", "width", "height", "total_frames", "steps", "sampler", "scheduler", "shift_video", "shift_audio")
                        }
                        save_job_manifest(prompt_id, {
                            "prompt_id": prompt_id,
                            "mode": "video",
                            "task_type": task_key,
                            "client_operation_id": str(data.get("client_operation_id", "")),
                            "state": result.get("submission_state", "queued"),
                            "submission_reconciliation": result.get("reconciliation"),
                            "created_at": submitted_at,
                            "submitted_at": submitted_at,
                            "workflow_title": str(data.get("workflow_title") or ("MiniMax H3 I2V · FL2VA 首帧图生视频" if task_key == "i2v" else "MiniMax H3 R2V · Ref2VA 人物参考视频")),
                            "workflow_sha256": workflow_fingerprint(workflow),
                            "submission": submission_binding,
                            "user_prompt": str(data["video_data"].get("prompt", "")),
                            "prompt": effective_prompt_records(timeline)[0]["prompt"],
                            "effective_prompts": effective_prompt_records(timeline),
                            "installed_effective_plan": timeline["installedEffectivePlan"],
                            "submitted_graph": prompt_graph,
                            "requested": {**timeline.get("requestedSettings", {}), "scene": data["video_data"].get("scene", ""), "style": data["video_data"].get("style", ""), "soundscape": data["video_data"].get("soundscape", ""), "music": data["video_data"].get("music", "N/A"), "storyboard": data["video_data"].get("shots", []), "detail_lora": "minimax_h3_lms_v1.0_r64.safetensors", "detail_lora_strength": lms_lora_strength, "motion_lora": motion_lora, "motion_lora_strength": motion_lora_strength if motion_lora != "none" else None},
                            "identity_contract": timeline.get("identityContract", {}),
                            "effective": {"task_type": task_key, "model_files": model_files, "sampling_settings": sampling_settings, "seed": sampling_settings["seed"], "seed_policy": timeline["requestedSettings"].get("seed_policy"), "width": timeline["width"], "height": timeline["height"], "fps": timeline["frameRate"], "frames": timeline["totalFrames"], "sampler": sampling_settings["sampler"], "scheduler": sampling_settings["scheduler"], "steps": sampling_settings["steps"], "detail_lora": "minimax_h3_lms_v1.0_r64.safetensors", "detail_lora_strength": lms_lora_strength, "motion_lora": motion_lora, "motion_lora_strength": motion_lora_strength if motion_lora != "none" else None, "reference_files": [item.get("comfy_filename") for item in selected_manifest]},
                            "selected_assets": selected_manifest,
                            "quality_gate": {"status": "requires_quality_review", "checks": ["character_identity", "wardrobe_and_props", "action_source_fidelity" if task_key == "rv2v" else "action_completion", "segment_handoff_or_scene_continuity", "audio_and_dialogue", "actual_duration_and_resolution"], "recommended_editing_reviews": ["action_source_fidelity_review" if task_key == "rv2v" else "action_completion_review", "segment_handoff_review" if len(timeline.get("segments", [])) > 1 else "scene_continuity_review", "audio_and_dialogue_review", "actual_duration_and_resolution_review"], "segment_states": timeline.get("requestedSettings", {}).get("segment_states", []), "promotion_requires_manual_approval": False},
                        })
                    self._json(200, {"ok": True, "prompt_id": prompt_id, "submission_state": result.get("submission_state", "queued"), "reconciliation": result.get("reconciliation"), "number": result.get("number"), "node_errors": result.get("node_errors", {}), "selected_assets": timeline.get("selectionManifest", []), "submission": submission_binding, "effective": {"width": timeline["width"], "height": timeline["height"], "fps": timeline["frameRate"], "frames": timeline["totalFrames"], "task_type": task_key, "seed": timeline["requestedSettings"]["seed"], "seed_policy": timeline["requestedSettings"]["seed_policy"], "detail_lora": "minimax_h3_lms_v1.0_r64.safetensors", "detail_lora_strength": lms_lora_strength, "motion_lora": motion_lora, "motion_lora_strength": motion_lora_strength if motion_lora != "none" else None}})
                    return
                prompt_value = str(data.get("prompt", ""))
                asset_type = str(data.get("asset_type", "")).upper()
                if asset_type not in {"CHARACTER", "SCENE", "SHOT"}:
                    raise ValueError("图片生产必须明确 asset_type=CHARACTER|SCENE|SHOT")
                workflow_text = "\n".join(str(value) for node in (workflow.get("nodes") or [])
                    if node.get("type") == "TextInput_"
                    for value in (node.get("widgets_values") or []) if isinstance(value, str))
                if asset_type == "SCENE" and ("SCENE" not in workflow_text or "不得出现人物" not in workflow_text):
                    raise ValueError("SCENE asset_type 必须绑定独立的无人物场景工作流")
                if asset_type == "CHARACTER" and "角色设定板" not in workflow_text:
                    raise ValueError("CHARACTER asset_type 必须绑定角色设定板工作流")
                scene_layout_mode = str(data.get("scene_layout_mode", "single_frame" if asset_type == "SHOT" else "reference_sheet"))
                required_layout = ("Create exactly NINE separate portraits of ONE identical person" if asset_type == "CHARACTER" else
                                   ("MANDATORY SCENE REFERENCE SHEET" if asset_type == "SCENE" and scene_layout_mode == "reference_sheet" else
                                    ("single-frame" if asset_type == "SHOT" else "single scene")))
                if asset_type == "SHOT" and (scene_layout_mode != "single_frame" or workflow.get("director_route", {}).get("asset_type") != "SHOT"):
                    raise ValueError("SHOT requires the published single_frame SHOT workflow")
                if required_layout.lower() not in prompt_value.lower():
                    raise ValueError(f"{asset_type} prompt 未包含对应的强类型场景布局编译结果")
                prompt_node = str(data.get("prompt_node", ""))
                raw_scene_sources = data.get("sources") or []
                if not raw_scene_sources and (data.get("source") or {}).get("data"):
                    raw_scene_sources = [data["source"]]
                if asset_type == "SCENE":
                    assert_scene_intent(
                        asset_type=asset_type,
                        workflow=workflow,
                        prompt=prompt_value,
                        reference_asset_ids=[str(source.get("asset_id") or "") for source in raw_scene_sources],
                        scene_layout_mode=scene_layout_mode,
                    )
                elif asset_type == "SHOT":
                    shot_refs = [str(source.get("asset_id") or "") for source in raw_scene_sources]
                    compile_shot_route_preflight({"asset_type": "SHOT", "prompt": prompt_value,
                        "reference_asset_ids": shot_refs, "resolution": str(data.get("resolution", "720p")),
                        "prompt_mode": str(data.get("prompt_mode", "literal"))})
                    shot_route_meta = workflow.get("director_route") or {}
                    if prompt_node != str(shot_route_meta.get("prompt_input_node") or ""):
                        raise ValueError("SHOT prompt node differs from published route")
                    if [str(x) for x in (data.get("source_nodes") or [])] != [str(x) for x in shot_route_meta.get("reference_input_nodes", [])]:
                        raise ValueError("SHOT source nodes differ from published reference route")
                source_name = ""
                source_names = {}
                source_items = data.get("sources") or []
                if not source_items and (data.get("source") or {}).get("data"):
                    source_items = [data["source"]]
                source_node_ids = [str(x) for x in (data.get("source_nodes") or [])]
                if asset_type == "SHOT" and (len(source_items) != 1 or len(source_node_ids) != 1):
                    raise ValueError("SHOT requires exactly one bound reference image")
                if source_items and len(source_items) != len(source_node_ids):
                    raise ValueError(f"已选 {len(source_items)} 个参考素材，但勾选了 {len(source_node_ids)} 个工作流输入位置；请保持数量一致并按顺序对应。")
                if source_items:
                    start_local_comfy(base)
                selected_source_manifest = []
                for index, source in enumerate(source_items):
                    if not source.get("data"):
                        continue
                    header, encoded = source["data"].split(",", 1)
                    blob = base64.b64decode(encoded, validate=True)
                    ext = Path(source.get("filename", "source.png")).suffix or ".png"
                    file_name = f"source_{uuid.uuid4().hex[:10]}{ext}"
                    upload = upload_media_to_comfy(base, blob, file_name)
                    uploaded_name = upload.get("name", file_name)
                    source_name = uploaded_name
                    if source_node_ids:
                        source_names[source_node_ids[index]] = uploaded_name
                    source_id = str(source.get("asset_id", ""))
                    source_meta = {}
                    if source_id:
                        source_meta_path = ASSETS / f"{source_id}.json"
                        if source_meta_path.is_file():
                            try:
                                source_meta = json.loads(source_meta_path.read_text(encoding="utf-8"))
                            except json.JSONDecodeError:
                                source_meta = {}
                    selected_source_manifest.append({"slot": f"reference_{index + 1}", "asset_id": source_id or None, "name": source_meta.get("name") or source.get("filename", "参考图"), "file": source_meta.get("file") or source.get("filename", ""), "sha256": hashlib.sha256(blob).hexdigest(), "workflow_node": source_node_ids[index] if index < len(source_node_ids) else "", "comfy_filename": uploaded_name})
                if "nodes" in workflow:
                    prompt_graph = ui_to_api(workflow, prompt_value, prompt_node, source_name, str(data.get("source_node", "")), source_names)
                else:
                    prompt_graph = workflow.get("prompt", workflow)
                    if prompt_node in prompt_graph and prompt_value:
                        prompt_graph[prompt_node].setdefault("inputs", {})[str(data.get("prompt_input", "text"))] = prompt_value
                    for node_id, uploaded_name in source_names.items():
                        node = prompt_graph.get(node_id, {})
                        inputs = node.setdefault("inputs", {})
                        input_key = next((k for k in inputs if k in ("image", "video", "upload")), None)
                        if input_key:
                            inputs[input_key] = uploaded_name
                # Refuse to queue silently if any selected picture failed to
                # land on its selected LoadImage node. This makes the chosen
                # assets authoritative instead of trusting stale node widgets.
                for node_id, uploaded_name in source_names.items():
                    node = prompt_graph.get(str(node_id)) or {}
                    inputs = node.get("inputs") or {}
                    input_key = next((key for key in ("image", "video", "upload") if key in inputs), None)
                    if not input_key or inputs.get(input_key) != uploaded_name:
                        raise ValueError(f"参考图没有接入工作流节点 {node_id}，已取消生成，避免误用旧图片。请恢复自动匹配后重试。")
                resolution_info = apply_image_resolution(workflow, prompt_graph, str(data.get("resolution", "720p")))
                normalize_workflow_model_names(prompt_graph)
                effective_prompt_node = prompt_node
                qwen_ids = {str(node.get("id")) for node in workflow.get("nodes", []) if node.get("type") == "QwenImage21Cache"}
                target_output = (str((workflow.get("director_route") or {}).get("image_output_node") or "") if asset_type == "SHOT" else
                                 (("461" if source_names else "483") if qwen_ids else ""))
                prompt_mode = str(data.get("prompt_mode", "enhance"))
                scene_route = None
                if asset_type == "SCENE":
                    prepared_scene = prepare_scene_execution_graph(
                        workflow=workflow, prompt_graph=prompt_graph, prompt=prompt_value,
                        prompt_node_id=prompt_node, target_output_node=target_output,
                        scene_layout_mode=scene_layout_mode, prompt_mode=prompt_mode,
                        reference_asset_ids=[str(item.get("asset_id") or "") for item in selected_source_manifest if item.get("asset_id")],
                        prune_execution_graph=prune_execution_graph,
                    )
                    prompt_graph = prepared_scene["prompt_graph"]
                    prompt_binding = prepared_scene["prompt_binding"]
                    scene_route = prepared_scene["route_assertion"]
                    effective_prompt_node = prepared_scene["effective_prompt_node"]
                elif asset_type == "SHOT":
                    prepared_shot = compile_shot_execution_graph(
                        workflow, prompt_value,
                        [str(item.get("asset_id") or "") for item in selected_source_manifest],
                        source_names, str(data.get("resolution", "720p")), prompt_mode,
                    )
                    prompt_graph = prepared_shot["prompt_graph"]
                    prompt_binding = prepared_shot["prompt_binding"]
                    resolution_info = prepared_shot["resolution"]
                    scene_route = prepared_shot["route_assertion"]
                    effective_prompt_node = str((workflow.get("director_route") or {}).get("prompt_input_node") or "")
                else:
                    if qwen_ids:
                        # This supplied Qwen graph contains separate t2i and
                        # reference-guided i2i outputs. Route a request with refs
                        # only through the i2i branch; without refs use t2i.
                        prompt_graph = prune_execution_graph(prompt_graph, (target_output,))
                    else:
                        prompt_graph = prune_execution_graph(prompt_graph)
                    # Multi-branch graphs may expose an editor for a different
                    # branch; redirect only when a single active text input remains.
                    if effective_prompt_node not in prompt_graph and "nodes" in workflow:
                        active_text_inputs = [
                            str(node.get("id")) for node in workflow.get("nodes", [])
                            if node.get("type") == "TextInput_"
                            and str(node.get("id")) in prompt_graph
                            and "text" in (prompt_graph[str(node.get("id"))].get("inputs") or {})
                        ]
                        if len(active_text_inputs) == 1:
                            effective_prompt_node = active_text_inputs[0]
                            prompt_graph[effective_prompt_node]["inputs"]["text"] = prompt_value
                    prompt_graph, prompt_binding = bind_image_prompt(prompt_graph, prompt_value, prompt_mode)
                if prompt_mode == "literal" and asset_type != "SCENE":
                    prompt_graph = prune_execution_graph(prompt_graph)
                    effective_prompt_node = prompt_binding["consumer_node"]
                    if prompt_graph[effective_prompt_node]["inputs"].get("prompt") != prompt_value:
                        raise ValueError("Exact image edit instructions were not bound; cancelled before submission")
                bound_sources = []
                for node_id, uploaded_name in source_names.items():
                    node = prompt_graph.get(str(node_id))
                    inputs = (node or {}).get("inputs") or {}
                    input_key = next((key for key in ("image", "video", "upload") if key in inputs), None)
                    if not node or not input_key or inputs.get(input_key) != uploaded_name:
                        raise ValueError(f"所选参考素材对应的工作流节点 {node_id} 已被当前分支裁掉或改写；本次已取消提交，避免生成结果使用其他图片。请在活动分支中重新选择输入位置。")
                    bound_sources.append({"workflow_node": str(node_id), "workflow_input": input_key, "comfy_filename": uploaded_name})
                submission_binding = {
                    "status": "verified" if source_names else "no_reference_images",
                    "submitted_graph_sha256": canonical_sha256(prompt_graph),
                    "source_bindings": selected_source_manifest,
                    "active_graph_bindings": bound_sources,
                    "prompt_node": effective_prompt_node,
                    "prompt_binding": prompt_binding,
                    "route_assertion": scene_route or {"asset_type": asset_type, "status": "not_scene_route"},
                }
                client_operation_id = str(data.get("client_operation_id", ""))
                if not re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}", client_operation_id):
                    raise ValueError("图片生产必须提供稳定 UUID client_operation_id")
                reserved_at = datetime.now().isoformat(timespec="seconds")
                reserved, previous = reserve_job_manifest(client_operation_id, {
                    "prompt_id": client_operation_id,
                    "client_operation_id": client_operation_id,
                    "mode": "asset", "task_type": "qwen_image",
                    "state": "preparing", "created_at": reserved_at,
                    "workflow_title": str(data.get("workflow_title") or "本地图片工作流"),
                    "workflow_id": str(workflow.get("id") or ""),
                    "workflow_sha256": workflow_fingerprint(workflow),
                    "requested": {"asset_type": asset_type, "scene_layout_mode": scene_layout_mode if asset_type == "SCENE" else None},
                    "auto_resume": False, "auto_resubmit": False,
                })
                if not reserved:
                    prior_state = str((previous or {}).get("state", "unknown"))
                    raise ValueError(f"DUPLICATE_OPERATION_ID: {client_operation_id} already exists in state {prior_state}; no resubmission occurred")
                start_local_comfy(base)
                submitted_at = datetime.now().isoformat(timespec="seconds")
                provenance = {
                    "asset_type": asset_type,
                    "scene_layout_mode": scene_layout_mode if asset_type == "SCENE" else None,
                    "workflow_id": str(workflow.get("id") or ""),
                    "workflow_revision": workflow.get("revision"),
                    "workflow_sha256": workflow_fingerprint(workflow),
                    "graph_sha256": submission_binding["submitted_graph_sha256"],
                    "active_prompt_node": (scene_route or {}).get("active_prompt_node") or effective_prompt_node,
                    "prompt_consumer_node": (scene_route or {}).get("consumer_node") or prompt_binding.get("consumer_node"),
                    "prompt_sha256": prompt_binding.get("prompt_sha256") or hashlib.sha256(prompt_value.encode("utf-8")).hexdigest(),
                    "reference_asset_ids": [str(item.get("asset_id")) for item in selected_source_manifest if item.get("asset_id")],
                    "client_operation_id": client_operation_id,
                    "workbench_prompt_id": client_operation_id,
                    "target_output_node": target_output,
                    "route_assertion": scene_route,
                }
                save_job_manifest(client_operation_id, {
                    "prompt_id": client_operation_id,
                    "client_operation_id": client_operation_id,
                    "mode": "asset",
                    "task_type": "qwen_image" if any(node.get("class_type") == "QwenImage21Cache" for node in prompt_graph.values()) else "comfy_workflow",
                    "state": "submission_unknown",
                    "created_at": submitted_at,
                    "submitted_at": submitted_at,
                    "workflow_title": str(data.get("workflow_title") or "本地图片工作流"),
                    "workflow_id": str(workflow.get("id") or ""),
                    "workflow_sha256": workflow_fingerprint(workflow),
                    "provenance": provenance,
                    "submission": submission_binding,
                    "prompt": prompt_value,
                    "requested": {"asset_type": asset_type, "reference_input_nodes": source_node_ids,
                        "prompt_input_node": prompt_node, "resolution": resolution_info},
                    "selected_assets": selected_source_manifest,
                })
                payload = json.dumps({"prompt": prompt_graph, "prompt_id": client_operation_id,
                                      "client_id": "codex-director-workbench"}).encode()
                result = json.loads(comfy_request(f"{base}/prompt", "POST", payload, "application/json"))
                prompt_id = result.get("prompt_id")
                if prompt_id != client_operation_id:
                    raise ValueError("ComfyUI did not preserve client_operation_id as prompt_id; submission must be reconciled")
                if prompt_id:
                    save_job_manifest(prompt_id, {
                        "prompt_id": prompt_id,
                        "client_operation_id": str(data.get("client_operation_id", "")),
                        "mode": "asset",
                        "task_type": "qwen_image" if any(node.get("class_type") == "QwenImage21Cache" for node in prompt_graph.values()) else "comfy_workflow",
                        "state": "queued",
                        "created_at": submitted_at,
                        "submitted_at": submitted_at,
                        "workflow_title": str(data.get("workflow_title") or "本地图片工作流"),
                        "workflow_id": str(workflow.get("id") or ""),
                        "workflow_sha256": workflow_fingerprint(workflow),
                        "provenance": {**provenance, "workbench_prompt_id": prompt_id},
                        "submission": submission_binding,
                        "prompt": prompt_value,
                        "requested": {"asset_type": asset_type, "reference_input_nodes": source_node_ids, "prompt_input_node": prompt_node, "resolution": resolution_info},
                        "effective": {"reference_input_nodes": source_node_ids, "uploaded_reference_files": [item.get("comfy_filename") for item in selected_source_manifest], "prompt_input_node": effective_prompt_node, "resolution": resolution_info},
                        "selected_assets": selected_source_manifest,
                    })
                self._json(200, {"ok": True, "prompt_id": prompt_id, "number": result.get("number"), "node_errors": result.get("node_errors", {}), "selected_assets": selected_source_manifest, "submission": submission_binding, "effective_prompt_node": effective_prompt_node})
                return
            if self.path != "/api/export":
                self.send_error(404)
                return
            pack = make_pack(data)
            filename = f"{safe_name(data.get('name', 'character_project'))}_{datetime.now():%Y%m%d_%H%M%S}.mmxpack.zip"
            target = EXPORTS / filename
            target.write_bytes(pack)
            self._json(200, {"ok": True, "file": f"/exports/{filename}", "name": filename, "bytes": len(pack)})
        except (ValueError, json.JSONDecodeError) as exc:
            self._json(400, {"ok": False, "error": str(exc)})
        except urllib.error.HTTPError as exc:
            reason = exc.read().decode("utf-8", "replace")
            self._json(502, {"ok": False, "error": f"ComfyUI 返回 HTTP {exc.code}: {reason[:1200]}"})
        except Exception as exc:
            self._json(502, {"ok": False, "error": str(exc)})

    def _json(self, status: int, value: dict):
        result = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(result)))
        self.end_headers()
        self.wfile.write(result)

    def _send_file(self, path: Path, content_type: str):
        content = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)


if __name__ == "__main__":
    try:
        urllib.request.urlopen("http://127.0.0.1:8766/", timeout=0.5).close()
    except Exception:
        pass
    else:
        print("新导演工作台已经在运行，正在打开浏览器。")
        if os.environ.get("DIRECTOR_WORKBENCH_NO_BROWSER") != "1":
            webbrowser.open("http://127.0.0.1:8766")
        raise SystemExit(0)
    print("新导演工作台已启动：http://127.0.0.1:8766")
    print("关闭此窗口即可停止。导出目录：", EXPORTS)
    if os.environ.get("DIRECTOR_WORKBENCH_NO_BROWSER") != "1":
        threading.Timer(1.0, lambda: webbrowser.open("http://127.0.0.1:8766")).start()
    HTTP_SERVER = ThreadingHTTPServer(("127.0.0.1", 8766), Handler)
    HTTP_SERVER.daemon_threads = False
    HTTP_SERVER.block_on_close = True
    try:
        HTTP_SERVER.serve_forever(poll_interval=0.25)
    finally:
        LIFECYCLE.mark_stopped()
        HTTP_SERVER.server_close()
