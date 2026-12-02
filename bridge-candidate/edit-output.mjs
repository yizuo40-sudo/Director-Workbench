import fs from 'node:fs/promises';
import path from 'node:path';
import { randomUUID } from 'node:crypto';
// Encode in an owned scratch file; never clean up a pre-existing destination.
export async function encodeEditPreserving(target, args, runEditor, { overwrite = false } = {}) {
  const scratch = path.join(path.dirname(target), `.director-edit-${randomUUID()}.mp4`);
  try {
    await runEditor(['-hide_banner', '-nostdin', '-n', '-loglevel', 'warning', ...args, '-threads', '4', '-movflags', '+faststart', scratch]);
    const stat = await fs.stat(scratch);
    if (!stat.isFile() || stat.size < 1024) throw new Error('FFmpeg produced an unexpectedly small file.');
    if (overwrite) await fs.rename(scratch, target);
    else await fs.link(scratch, target);
    return { output_file: target, bytes: stat.size };
  } finally { await fs.rm(scratch, { force: true }).catch(() => {}); }
}
