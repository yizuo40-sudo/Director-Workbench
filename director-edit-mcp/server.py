"""Local editing MCP sidecar for Director Workbench.

The server uses the Python runtime bundled with the user's existing H3 ComfyUI
installation and its imageio-ffmpeg binary. It only reads media under the
Codex workspace and writes projects/exports under the Director Workbench.
"""
from __future__ import annotations

import json
import base64
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
WORKBENCH = ROOT.parent
ASSETS = WORKBENCH / "assets"
PROJECTS = ROOT / "projects"
PREVIEWS = ROOT / "previews"
EXPORTS = WORKBENCH / "exports" / "edits"
PROJECTS.mkdir(parents=True, exist_ok=True)
PREVIEWS.mkdir(parents=True, exist_ok=True)
EXPORTS.mkdir(parents=True, exist_ok=True)
MEDIA_ROOTS = [Path(value).expanduser().resolve() for value in os.environ.get("DIRECTOR_MEDIA_IMPORT_ROOTS", str(WORKBENCH / "assets")).split(os.pathsep) if value.strip()]
SOURCE_PROJECT = Path(os.environ["DIRECTOR_SOURCE_PROJECT"]).expanduser() if os.environ.get("DIRECTOR_SOURCE_PROJECT") else None
FFMPEG = os.environ.get("DIRECTOR_FFMPEG") or shutil.which("ffmpeg") or "ffmpeg"
MAX_TOOL_SECONDS = 1800
MAX_ASSET_RESULTS = 40
_PROBE_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}


def under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def resolve_media(asset_id: str = "", path: str = "") -> Path:
    if asset_id:
        if not re.fullmatch(r"[A-Fa-f0-9]{8,32}", asset_id):
            raise ValueError("asset_id 格式无效。")
        meta_path = ASSETS / f"{asset_id}.json"
        if not meta_path.is_file():
            raise ValueError(f"工作台找不到素材资产 {asset_id}。")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        media = (ASSETS / str(meta.get("file", ""))).resolve()
        if not under(media, ASSETS) or not media.is_file():
            raise ValueError("工作台资产文件不存在或路径越界。")
        return media
    if not path:
        raise ValueError("每段素材必须提供 asset_id 或 path。")
    media = Path(path).expanduser().resolve()
    if not media.is_file() or not any(under(media, allowed_root) for allowed_root in MEDIA_ROOTS):
        raise ValueError("只接受 Documents\\Codex 下已经存在的媒体文件。")
    if media.suffix.lower() not in {".mp4", ".mov", ".mkv", ".m4v", ".webm", ".wav", ".mp3", ".m4a", ".aac", ".ass", ".srt"}:
        raise ValueError("不支持此文件类型。")
    return media


def probe(path: Path) -> dict[str, Any]:
    resolved = path.resolve()
    stat = resolved.stat()
    key = str(resolved).casefold()
    cached = _PROBE_CACHE.get(key)
    if cached and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
        return dict(cached[2])
    if os.path.isabs(FFMPEG) and not Path(FFMPEG).is_file():
        raise RuntimeError(f"找不到 FFmpeg：{FFMPEG}")
    proc = subprocess.run([FFMPEG, "-hide_banner", "-i", str(resolved)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    info = proc.stderr + "\n" + proc.stdout
    duration_match = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", info)
    if not duration_match:
        raise ValueError(f"无法读取媒体时长：{path.name}")
    hours, minutes, seconds = duration_match.groups()
    duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    video_match = re.search(r"\bVideo:", info)
    audio_match = re.search(r"\bAudio:", info)
    size_match = re.search(r"(\d{2,5})x(\d{2,5})", info) if video_match else None
    fps_match = re.search(r"([\d.]+)\s*fps", info) if video_match else None
    result = {
        "duration": duration,
        "has_video": bool(video_match),
        "has_audio": bool(audio_match),
        "width": int(size_match.group(1)) if size_match else None,
        "height": int(size_match.group(2)) if size_match else None,
        "fps": float(fps_match.group(1)) if fps_match else None,
    }
    _PROBE_CACHE[key] = (stat.st_mtime_ns, stat.st_size, result)
    return dict(result)


def scan_assets(query: str, limit: int, offset: int = 0) -> dict[str, Any]:
    q = query.strip().casefold()
    candidates: dict[str, dict[str, Any]] = {}
    for meta_path in ASSETS.glob("*.json"):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("kind") != "video":
                continue
            media = (ASSETS / str(meta.get("file", ""))).resolve()
            if not under(media, ASSETS) or not media.is_file():
                continue
            searchable = f"{meta.get('name', '')} {meta.get('id', '')} {meta.get('file', '')}".casefold()
            if q and q not in searchable:
                continue
            candidates[str(media).casefold()] = {"asset_id": meta.get("id"), "name": meta.get("name") or media.stem, "path": str(media)}
        except (OSError, ValueError, TypeError):
            continue
    if SOURCE_PROJECT.exists():
        for folder_name in ("outputs", "work"):
            folder = SOURCE_PROJECT / folder_name
            if not folder.is_dir():
                continue
            for media in folder.rglob("*"):
                if not media.is_file() or media.suffix.lower() not in {".mp4", ".mov", ".mkv", ".m4v", ".webm"}:
                    continue
                if q and q not in media.name.casefold():
                    continue
                resolved = media.resolve()
                candidates.setdefault(str(resolved).casefold(), {"asset_id": None, "name": media.stem, "path": str(resolved)})
    ordered = sorted(candidates.values(), key=lambda item: (0 if item.get("asset_id") else 1, str(item.get("name", "")).casefold()))
    total = len(ordered)
    page_limit = max(1, min(int(limit), MAX_ASSET_RESULTS))
    page_offset = max(0, int(offset))
    selected = ordered[page_offset:page_offset + page_limit]
    assets = []
    for item in selected:
        media = Path(item["path"])
        try:
            info = probe(media)
            assets.append({**item, "duration": info["duration"], "kind": "video"})
        except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError):
            continue
    return {"assets": assets, "total": total, "offset": page_offset, "limit": page_limit, "has_more": page_offset + page_limit < total}


def project_dir(project_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{12}", project_id):
        raise ValueError("project_id 无效。")
    folder = (PROJECTS / project_id).resolve()
    if not under(folder, PROJECTS):
        raise ValueError("project_id 路径无效。")
    return folder


def load_project(project_id: str) -> tuple[Path, dict[str, Any]]:
    folder = project_dir(project_id)
    path = folder / "edit_timeline.json"
    if not path.is_file():
        raise ValueError(f"找不到剪辑项目 {project_id}。")
    return path, json.loads(path.read_text(encoding="utf-8"))


def save_project(folder: Path, project: dict[str, Any]) -> None:
    temp = folder / "edit_timeline.json.tmp"
    target = folder / "edit_timeline.json"
    temp.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(target)


TOOLS = [
    {
        "name": "list_media_assets",
        "description": "Search approved Director Workbench video assets and existing production files. Read-only; returns exact file paths and asset IDs. Search by one specific scene ID (e.g. S07BF or S10); avoid project-wide searches. Results are capped at 40 per request.",
        "inputSchema": {"type": "object", "properties": {"query": {"type": "string", "description": "Specific substring in file name or asset ID, e.g. S01, S07BF, or S10."}, "limit": {"type": "integer", "minimum": 1, "maximum": 40, "default": 20}, "offset": {"type": "integer", "minimum": 0, "default": 0}}, "required": []},
    },
    {
        "name": "create_edit_timeline",
        "description": "Create a non-destructive hard-cut edit project. VIDEO clips use exact field names source_in, source_out, and path OR asset_id. Example: {\"path\":\"C:\\\\Users\\\\PC\\\\Documents\\\\Codex\\\\clip.mp4\",\"source_in\":0,\"source_out\":2,\"label\":\"S01\"}. BLACK segments use {\"black\":true,\"duration\":0.5,\"label\":\"placeholder\"}. Do not use src/srcStart/srcEnd; timeline times are derived in array order. Source files are never modified. Project remains a draft until exported.",
        "inputSchema": {"type": "object", "properties": {"name": {"type": "string", "minLength": 1}, "clips": {"type": "array", "minItems": 1, "items": {"oneOf": [{"type": "object", "properties": {"asset_id": {"type": "string", "minLength": 1}, "path": {"type": "string", "minLength": 1}, "source_in": {"type": "number", "minimum": 0}, "source_out": {"type": "number", "exclusiveMinimum": 0}, "label": {"type": "string"}}, "required": ["source_in", "source_out"], "anyOf": [{"required": ["asset_id"]}, {"required": ["path"]}]}, {"type": "object", "properties": {"black": {"type": "boolean", "const": True}, "duration": {"type": "number", "exclusiveMinimum": 0}, "label": {"type": "string"}}, "required": ["black", "duration"]}]}}, "width": {"type": "integer", "default": 1920}, "height": {"type": "integer", "default": 1080}, "fps": {"type": "integer", "default": 24}, "target_duration": {"type": "number", "exclusiveMinimum": 0}}, "required": ["name", "clips"]},
    },
    {
        "name": "replace_video_audio",
        "description": "Attach an existing audio file to an edit project. Use exact field audio_path (not path); for example {project_id:\"...\",audio_path:\"C:\\\\Users\\\\PC\\\\Documents\\\\Codex\\\\music.wav\",mode:\"mix\",gain:0.25}. This only updates the timeline; it does not render or overwrite media.",
        "inputSchema": {"type": "object", "properties": {"project_id": {"type": "string", "minLength": 1}, "audio_path": {"type": "string", "minLength": 1}, "path": {"type": "string", "description": "Legacy alias for audio_path."}, "mode": {"type": "string", "enum": ["replace", "mix"]}, "gain": {"type": "number", "minimum": 0, "maximum": 4}}, "required": ["project_id"]},
    },
    {
        "name": "attach_subtitles",
        "description": "Attach an existing ASS/SRT subtitle file to an edit project. Use exact field subtitle_path (not path). Optional burn=true burns it into the exported picture; otherwise the sidecar stays separate.",
        "inputSchema": {"type": "object", "properties": {"project_id": {"type": "string", "minLength": 1}, "subtitle_path": {"type": "string", "minLength": 1}, "path": {"type": "string", "description": "Legacy alias for subtitle_path."}, "burn": {"type": "boolean", "default": False}}, "required": ["project_id"]},
    },
    {
        "name": "preview_edit_file",
        "description": "Extract a preview frame at a timeline time from an existing source clip. Returns an image for visual review. Does not render or change the edit.",
        "inputSchema": {"type": "object", "properties": {"project_id": {"type": "string"}, "time_seconds": {"type": "number", "minimum": 0}}, "required": ["project_id", "time_seconds"]},
    },
    {
        "name": "export_edit",
        "description": "Render a new H.264/AAC MP4 under Director Workbench exports/edits using the project's hard-cut timeline. Does not overwrite sources or existing outputs.",
        "inputSchema": {"type": "object", "properties": {"project_id": {"type": "string"}, "filename": {"type": "string"}, "crf": {"type": "integer", "minimum": 16, "maximum": 28, "default": 18}}, "required": ["project_id"]},
    },
]


def call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "list_media_assets":
        return scan_assets(str(args.get("query", "")), int(args.get("limit", 20)), int(args.get("offset", 0)))
    if name == "create_edit_timeline":
        clips_in = args.get("clips") or []
        if not isinstance(clips_in, list) or not clips_in:
            raise ValueError("至少需要一段剪辑。")
        width = int(args.get("width", 1920)); height = int(args.get("height", 1080)); fps = int(args.get("fps", 24))
        if width < 16 or height < 16 or fps not in (24, 25, 30, 50, 60):
            raise ValueError("输出尺寸无效；fps 支持 24/25/30/50/60。")
        clips = []
        cursor = 0.0
        for i, raw in enumerate(clips_in):
            legacy_src = str(raw.get("src", ""))
            if raw.get("black") or legacy_src.casefold() == "black":
                duration = float(raw.get("duration", raw.get("srcEnd", raw.get("src_out", 0))))
                if duration <= 0:
                    raise ValueError(f"第 {i+1} 段黑场需要正数 duration。")
                clips.append({"kind": "black", "duration": duration, "label": raw.get("label", raw.get("name", "black")), "timeline_start": cursor})
                cursor += duration
                continue
            source_path = str(raw.get("path", "") or (legacy_src if legacy_src.casefold() != "black" else ""))
            source = resolve_media(str(raw.get("asset_id", "")), source_path)
            start = float(raw.get("source_in", raw.get("srcStart", raw.get("src_start", 0))))
            end = float(raw.get("source_out", raw.get("srcEnd", raw.get("src_end", 0))))
            meta = probe(source)
            if not meta["has_video"] or start < 0 or end <= start or end > meta["duration"] + 0.02:
                raise ValueError(f"第 {i+1} 段源入出点无效：{source.name} 时长 {meta['duration']:.3f}s。")
            duration = end - start
            clips.append({"kind": "video", "path": str(source), "asset_id": raw.get("asset_id") or None, "source_in": start, "source_out": end, "duration": duration, "has_audio": meta["has_audio"], "label": raw.get("label", raw.get("name", source.stem)), "timeline_start": cursor})
            cursor += duration
        target_duration = args.get("target_duration")
        if target_duration is not None and abs(cursor - float(target_duration)) > 0.02:
            raise ValueError(f"时间线合计 {cursor:.3f}s，与 target_duration {float(target_duration):.3f}s 不符。")
        project_id = secrets.token_hex(6)
        folder = project_dir(project_id); folder.mkdir(parents=True, exist_ok=False)
        project = {"project_id": project_id, "name": str(args.get("name", "Edit")), "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "width": width, "height": height, "fps": fps, "duration": cursor, "clips": clips, "audio": None, "subtitles": None, "status": "draft"}
        save_project(folder, project)
        return {"project_id": project_id, "timeline_path": str(folder / "edit_timeline.json"), "duration": cursor, "clip_count": len(clips), "status": "draft", "clips": clips}
    if name in ("replace_video_audio", "attach_subtitles"):
        path, project = load_project(str(args.get("project_id", "")))
        folder = path.parent
        if name == "replace_video_audio":
            audio = resolve_media(path=str(args.get("audio_path") or args.get("path", "")))
            info = probe(audio)
            if not info["has_audio"]:
                raise ValueError("所选文件没有音轨。")
            project["audio"] = {"path": str(audio), "mode": str(args.get("mode", "replace")), "gain": float(args.get("gain", 1.0))}
        else:
            subtitle = resolve_media(path=str(args.get("subtitle_path") or args.get("path", "")))
            if subtitle.suffix.lower() not in {".ass", ".srt"}:
                raise ValueError("字幕只支持 ASS 或 SRT。")
            project["subtitles"] = {"path": str(subtitle), "burn": bool(args.get("burn", False))}
        save_project(folder, project)
        return {"project_id": project["project_id"], "duration": project["duration"], "audio": project.get("audio"), "subtitles": project.get("subtitles"), "status": "draft"}
    if name == "preview_edit_file":
        _, project = load_project(str(args.get("project_id", "")))
        t = float(args.get("time_seconds", 0))
        if t < 0 or t >= float(project["duration"]):
            raise ValueError("预览时间必须在时间线范围内。")
        clip = next((c for c in project["clips"] if c["timeline_start"] <= t < c["timeline_start"] + c["duration"]), None)
        if not clip:
            raise ValueError("该时间点没有可预览的片段。")
        target = PREVIEWS / f"{project['project_id']}_{t:.3f}.jpg"
        if clip["kind"] == "black":
            cmd = [FFMPEG, "-y", "-f", "lavfi", "-i", f"color=c=black:s={project['width']}x{project['height']}:d=0.04", "-frames:v", "1", str(target)]
        else:
            seek = clip["source_in"] + (t - clip["timeline_start"])
            cmd = [FFMPEG, "-y", "-ss", f"{seek:.6f}", "-i", clip["path"], "-frames:v", "1", "-vf", f"scale={project['width']}:{project['height']}:force_original_aspect_ratio=decrease,pad={project['width']}:{project['height']}:(ow-iw)/2:(oh-ih)/2", str(target)]
        run_ffmpeg(cmd, 120)
        return {"project_id": project["project_id"], "timeline_time": t, "source": clip.get("path"), "frame_path": str(target)}
    if name == "export_edit":
        _, project = load_project(str(args.get("project_id", "")))
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", str(args.get("filename") or project["name"]))[:60].strip("_") or "edit"
        target = (EXPORTS / f"{safe}_{project['project_id']}.mp4").resolve()
        if not under(target, EXPORTS):
            raise ValueError("输出路径无效。")
        render(project, target, int(args.get("crf", 18)))
        project["status"] = "exported"
        project["export_path"] = str(target)
        save_project(project_dir(project["project_id"]), project)
        return {"project_id": project["project_id"], "export_path": str(target), "bytes": target.stat().st_size, "duration": project["duration"], "status": "exported"}
    raise ValueError(f"Unknown tool: {name}")


def run_ffmpeg(cmd: list[str], timeout: int = MAX_TOOL_SECONDS) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout)[-4000:] or f"FFmpeg exited {proc.returncode}")


def ff_escape(path: str) -> str:
    return path.replace("\\", "/").replace(":", r"\:").replace("'", r"\'").replace(",", r"\,")


def render(project: dict[str, Any], target: Path, crf: int) -> None:
    cmd = [FFMPEG, "-y"]
    filters: list[str] = []
    vlabels: list[str] = []
    alabels: list[str] = []
    inputs: list[dict[str, Any]] = []
    width, height, fps = int(project["width"]), int(project["height"]), int(project["fps"])
    audio = project.get("audio")
    keep_source_audio = not audio or audio.get("mode") == "mix"
    for idx, clip in enumerate(project["clips"]):
        if clip["kind"] == "black":
            cmd += ["-f", "lavfi", "-t", f"{clip['duration']:.6f}", "-i", f"color=c=black:s={width}x{height}:r={fps}"]
            filters.append(f"[{idx}:v]trim=duration={clip['duration']:.6f},setpts=PTS-STARTPTS,format=yuv420p[v{idx}]")
            if keep_source_audio:
                filters.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={clip['duration']:.6f}[a{idx}]")
        else:
            cmd += ["-i", clip["path"]]
            video_chain = f"[{idx}:v]trim=start={clip['source_in']:.6f}:end={clip['source_out']:.6f},setpts=PTS-STARTPTS,fps={fps},scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1,format=yuv420p"
            subtitles = project.get("subtitles")
            if subtitles and subtitles.get("burn"):
                ext = Path(subtitles["path"]).suffix.lower()
                filt = "ass" if ext == ".ass" else "subtitles"
                video_chain += f",{filt}=filename='{ff_escape(subtitles['path'])}'"
            filters.append(video_chain + f"[v{idx}]")
            if keep_source_audio and clip.get("has_audio"):
                filters.append(f"[{idx}:a]atrim=start={clip['source_in']:.6f}:end={clip['source_out']:.6f},asetpts=PTS-STARTPTS,aresample=48000,apad=pad_dur={clip['duration']:.6f},atrim=duration={clip['duration']:.6f}[a{idx}]")
            elif keep_source_audio:
                filters.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={clip['duration']:.6f}[a{idx}]")
        vlabels.append(f"[v{idx}]")
        if keep_source_audio:
            alabels.append(f"[a{idx}]")
    filters.append("".join(vlabels) + f"concat=n={len(vlabels)}:v=1:a=0[vout]")
    if keep_source_audio:
        filters.append("".join(alabels) + f"concat=n={len(alabels)}:v=0:a=1[aorig]")
    if audio:
        audio_path = resolve_media(path=audio["path"])
        cmd += ["-i", str(audio_path)]
        audio_index = len(project["clips"])
        filters.append(f"[{audio_index}:a]aresample=48000,volume={float(audio.get('gain', 1)):.4f},apad,atrim=duration={float(project['duration']):.6f}[aext]")
        if audio.get("mode") == "mix":
            filters.append("[aorig][aext]amix=inputs=2:duration=first:dropout_transition=0[aout]")
        else:
            filters.append("[aext]anull[aout]")
    else:
        filters.append("[aorig]anull[aout]")
    cmd += ["-filter_complex", ";".join(filters), "-map", "[vout]", "-map", "[aout]", "-t", f"{float(project['duration']):.6f}", "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(target)]
    run_ffmpeg(cmd)


def reply(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def main() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    for line in sys.stdin:
        try:
            req = json.loads(line)
        except Exception:
            continue
        method = req.get("method")
        req_id = req.get("id")
        if method == "notifications/initialized" or method == "notifications/cancelled":
            continue
        if method == "initialize":
            params = req.get("params") or {}
            reply({"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": params.get("protocolVersion", "2025-03-26"), "capabilities": {"tools": {"listChanged": False}}, "serverInfo": {"name": "director-edit", "version": "1.0.0"}}})
        elif method == "ping":
            reply({"jsonrpc": "2.0", "id": req_id, "result": {}})
        elif method == "tools/list":
            reply({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            params = req.get("params") or {}
            try:
                tool_name = str(params.get("name", ""))
                result = call_tool(tool_name, params.get("arguments") or {})
                content = [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]
                if tool_name == "preview_edit_file" and result.get("frame_path"):
                    frame = Path(result["frame_path"])
                    content.append({"type": "image", "mimeType": "image/jpeg", "data": base64.b64encode(frame.read_bytes()).decode("ascii")})
                reply({"jsonrpc": "2.0", "id": req_id, "result": {"content": content, "structuredContent": result, "isError": False}})
            except Exception as exc:
                reply({"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": str(exc)}], "isError": True}})
        elif req_id is not None:
            reply({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})


if __name__ == "__main__":
    main()
