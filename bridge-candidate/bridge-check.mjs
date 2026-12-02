// Temporary check script: verifies the bridge's edit-output helpers work
// without restarting the live MCP server (which would break other agents).
import fs from 'node:fs/promises';
import path from 'node:path';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';

const run = promisify(execFile);
const EDIT_OUTPUT_DIR = 'C:\\LocalAI\\Deliverables\\AgentEdits';

async function videoInfo(file) {
  const ffprobe = 'C:\\LocalAI\\FFmpeg\\ffprobe.exe';
  if (!ffprobe) return null;
  try {
    const { stdout } = await run(ffprobe, ['-v', 'error', '-select_streams', 'v:0',
      '-show_entries', 'stream=width,height,avg_frame_rate,nb_frames,duration',
      '-of', 'json', file]);
    const data = JSON.parse(stdout);
    const s = (data.streams || [])[0] || {};
    const [num, den] = String(s.avg_frame_rate || '0/1').split('/').map(Number);
    return { width: s.width, height: s.height, fps: den ? +(num / den).toFixed(3) : null, frames: s.nb_frames, duration: s.duration };
  } catch { return null; }
}

await fs.mkdir(EDIT_OUTPUT_DIR, { recursive: true });
const names = (await fs.readdir(EDIT_OUTPUT_DIR, { withFileTypes: true })).filter((e) => e.isFile()).map((e) => e.name).sort();
const files = [];
for (const name of names.slice(0, 50)) {
  if (path.extname(name).toLowerCase() !== '.mp4') continue;
  files.push({ name, ...(await videoInfo(path.join(EDIT_OUTPUT_DIR, name)) || {}) });
}
console.log(JSON.stringify({ root: EDIT_OUTPUT_DIR, total: names.length, files }, null, 2));
