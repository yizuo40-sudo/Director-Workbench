# Director Edit MCP sidecar

This is a separate editing service alongside the Director Workbench. It does not change the generator service or call H3. FFmpeg is resolved from `DIRECTOR_FFMPEG` or `PATH`. Media imports are restricted to the path-separated roots in `DIRECTOR_MEDIA_IMPORT_ROOTS`; by default only this Workbench's `assets` directory is readable. Set `DIRECTOR_SOURCE_PROJECT` to enable the optional project asset browser for an approved project directory. New projects and exports stay under this Workbench installation.

Available MCP tools: `list_media_assets`, `create_edit_timeline`, `replace_video_audio`, `attach_subtitles`, `preview_edit_file`, and `export_edit`.

`create_edit_timeline` requires exact source in/out times and verifies the duration. It never guesses shot timing. Every export is a new H.264/AAC MP4; original media are not changed.

## OpenClaw registration

The sidecar is a stdio MCP server. Register a distinct server named `director_edit` in the local OpenClaw `mcp.servers` config, then restart/reload that OpenClaw runtime:

```json5
{
  mcp: {
    servers: {
      director_edit: {
        command: "D:\\LocalAI\\MiniMax-H3\\ComfyUI_windows_portable\\python_embeded\\python.exe",
        args: ["C:\\Users\\PC\\Documents\\Codex\\2026-09-23\\y\\outputs\\导演台工作台\\director-edit-mcp\\server.py"],
        cwd: "C:\\Users\\PC\\Documents\\Codex\\2026-09-23\\y\\outputs\\导演台工作台\\director-edit-mcp",
        toolFilter: {
          include: ["list_media_assets", "create_edit_timeline", "replace_video_audio", "attach_subtitles", "preview_edit_file", "export_edit"]
        }
      }
    }
  }
}
```

Then verify with `openclaw mcp doctor director_edit --probe` and `openclaw mcp tools director_edit`. The user-facing tool namespace will use `director_edit`; the existing generator server remains separate.
