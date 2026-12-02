import { MaterialHandoff, registerMaterialTools } from './material-handoff.mjs';
import { encodeEditPreserving } from './edit-output.mjs';
import { editDimensions } from './edit-dimensions.mjs';
import express from 'express';
import { workbenchVideoArgs } from './video-clip-args.mjs';
import http from 'node:http';
import https from 'node:https';
import { randomUUID, createHash } from 'node:crypto';
import { spawn } from 'node:child_process';
import { createWriteStream } from 'node:fs';
import { Readable, Transform } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import fs from 'node:fs/promises';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { homedir } from 'node:os';
import { fileURLToPath } from 'node:url';
import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { StreamableHTTPServerTransport } from '@modelcontextprotocol/sdk/server/streamableHttp.js';
import { z } from 'zod';
import { ADMIN_HEADER, LIFECYCLE_PROTOCOL, ServiceLifecycle, authorizeMaintenance, isLoopbackAddress } from './service-lifecycle.mjs';

const bridgeRoot = path.dirname(fileURLToPath(import.meta.url));
const WORKBENCH = process.env.DIRECTOR_WORKBENCH_URL || 'http://127.0.0.1:8766';
const COMFY = 'http://127.0.0.1:8188';
const OLLAMA = 'http://127.0.0.1:11435';
const WORKBENCH_ROOT = path.resolve(process.env.DIRECTOR_WORKBENCH_ROOT || path.resolve(bridgeRoot, '..'));
const DATA_ROOT = path.resolve(process.env.DIRECTOR_BRIDGE_DATA_ROOT || path.join(homedir(), 'DirectorWorkbenchData'));
const AGENT_UPLOADS_ROOT = path.resolve(process.env.DIRECTOR_BRIDGE_UPLOADS_ROOT || path.join(DATA_ROOT, 'uploads'));
const TOKEN = process.env.DIRECTOR_BRIDGE_TOKEN || '';
const ADMIN_TOKEN = process.env.DIRECTOR_BRIDGE_ADMIN_TOKEN || '';
const HOST = process.env.DIRECTOR_BRIDGE_BIND || '127.0.0.1';
const PORT = Number(process.env.DIRECTOR_BRIDGE_PORT || 18790);
const sessions = new Map();
const reviewedImages = new Map();
const auditFile = path.join(DATA_ROOT, 'Logs', 'director-bridge-audit.jsonl');
const lifecycleAuditFile = path.join(DATA_ROOT, 'Logs', 'director-bridge-lifecycle.jsonl');
let generationQueue = Promise.resolve();
let httpServer = null;
let activeHttpRequests = 0;
let activeGenerationOperations = 0;
let pendingGenerationOperations = 0;
if (!TOKEN) throw new Error('DIRECTOR_BRIDGE_TOKEN is required');

function fileSha256(file) {
  try { return createHash('sha256').update(readFileSync(file)).digest('hex').toUpperCase(); }
  catch { return null; }
}
const bridgeStartupAt = new Date().toISOString();

const bridgeIdentityFiles = [path.join(bridgeRoot, 'server.mjs'),
  path.join(bridgeRoot, 'service-lifecycle.mjs'),
  path.join(bridgeRoot, 'package-lock.json'),
  path.join(WORKBENCH_ROOT, 'image_standard.py'),
  path.join(WORKBENCH_ROOT, 'image_route.py'),
  path.join(WORKBENCH_ROOT, 'templates', 'library', '01-qwen-image-2.1-scene-bible.json'),
  path.join(WORKBENCH_ROOT, 'templates', 'library', 'catalog.json')];
const bridgeFileHashes = bridgeIdentityFiles.map((file) => ({ path: file, sha256: fileSha256(file) }));
const bridgeBuildId = 'director-bridge-' + createHash('sha256').update(JSON.stringify(bridgeFileHashes)).digest('hex').slice(0, 16);
const BRIDGE_IDENTITY = Object.freeze({
  service_name: 'director-bridge', build_id: bridgeBuildId,
  source_revision: process.env.DIRECTOR_BRIDGE_SOURCE_REVISION || null,
  startup_time: bridgeStartupAt, pid: process.pid,
  protocol_version: LIFECYCLE_PROTOCOL,
  scene_route_assertion_version: 'scene-route-v1',
  workflow_hash: bridgeFileHashes.find((row) => row.path.endsWith('01-qwen-image-2.1-scene-bible.json'))?.sha256 || null,
  catalog_hash: bridgeFileHashes.find((row) => row.path.endsWith(path.join('templates', 'library', 'catalog.json')))?.sha256 || null,
  source_hashes: bridgeFileHashes,
  supported_capabilities: ['maintenance_drain', 'graceful_shutdown', 'readiness', 'scene_route_preflight', 'route_assertion_receipt'],
});
const lifecycle = new ServiceLifecycle('director-bridge', BRIDGE_IDENTITY, lifecycleAuditFile);
function bridgeDiskMatchesStartup() {
  return bridgeFileHashes.every((entry) => entry.sha256 && fileSha256(entry.path) === entry.sha256);
}
// Use Node's built-in HTTP client for local service traffic. Node 24.19.0 undici
// can assert in Parser.finish when a peer closes an HTTP response during long work.
function request(url, options = {}) {
  return new Promise((resolve, reject) => {
    const target = new URL(url);
    const client = target.protocol === 'https:' ? https : http;
    const req = client.request(target, { method: options.method || 'GET', headers: options.headers || {}, agent: false }, (res) => {
      const chunks = [];
      res.on('data', (chunk) => chunks.push(Buffer.from(chunk)));
      res.on('error', (error) => { cleanup(); reject(error); });
      res.on('end', () => {
        cleanup();
        const bytes = Buffer.concat(chunks);
        const headers = { get: (name) => res.headers[String(name).toLowerCase()] || null };
        resolve({ ok: res.statusCode >= 200 && res.statusCode < 300, status: res.statusCode, headers, body: Readable.toWeb(Readable.from([bytes])),
          text: async () => bytes.toString('utf8'), json: async () => JSON.parse(bytes.toString('utf8')),
          arrayBuffer: async () => Uint8Array.from(bytes).buffer });
      });
      res.on('aborted', () => { cleanup(); reject(new Error('HTTP response was aborted by the local service.')); });
    });
    const signal = options.signal;
    const onAbort = () => req.destroy(signal?.reason instanceof Error ? signal.reason : new Error('HTTP request aborted.'));
    const cleanup = () => signal?.removeEventListener('abort', onAbort);
    if (signal) {
      if (signal.aborted) { cleanup(); reject(signal.reason || new Error('HTTP request aborted.')); return; }
      signal.addEventListener('abort', onAbort, { once: true });
    }
    req.on('error', (error) => { cleanup(); reject(error); });
    if (options.body === undefined) req.end(); else req.end(options.body);
  });
}

const idSchema = z.string().regex(/^[a-fA-F0-9]{8,32}$/);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function wb(pathname, options = {}) {
  const method = options.method || 'GET';
  const headers = options.body === undefined ? {} : { 'content-type': 'application/json' };
  const response = await request(WORKBENCH + pathname, {
    method,
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    signal: AbortSignal.timeout(options.timeoutMs || 30000),
  });
  const contentType = response.headers.get('content-type') || '';
  const raw = await response.text();
  let data = raw;
  if (contentType.includes('json')) { try { data = JSON.parse(raw); } catch {} }
  if (!response.ok) throw new Error('Director Workbench returned HTTP ' + response.status + ': ' + (typeof data === 'string' ? data.slice(0, 500) : JSON.stringify(data).slice(0, 1200)));
  if (data && typeof data === 'object' && data.error && !data.ok) throw new Error(String(data.error));
  return data;
}
async function getAsset(id) {
  if (!idSchema.safeParse(id).success) throw new Error('Invalid asset id');
  const { assets = [] } = await wb('/api/assets');
  const item = assets.find((entry) => String(entry.id).toLowerCase() === String(id).toLowerCase());
  if (!item) throw new Error('Asset not found: ' + id);
  return item;
}
function shortAsset(item) {
  const run = item.run_summary || {};
  return { id: item.id, name: item.name, kind: item.kind, role: item.role, category: item.category || 'other', url: item.url,
    run_summary: Object.keys(run).length ? { task_type: run.task_type, workflow_title: run.workflow_title, effective: run.effective ? { width: run.effective.width, height: run.effective.height, fps: run.effective.fps, frames: run.effective.frames } : undefined, requested: run.requested ? { duration_seconds: run.requested.duration_seconds, planned_duration_seconds: run.requested.planned_duration_seconds } : undefined } : undefined };
}
async function verifiedWorkflow(runner, preferred) {
  const catalog = await wb('/templates/library/catalog.json');
  const rows = Array.isArray(catalog) ? catalog : [];
  const selected = rows.find((entry) => entry.file === preferred && entry.runner === runner && entry.verified === true);
  if (!selected) throw new Error('The requested verified ' + runner + ' workflow is not available in the Workbench catalog.');
  const workflow = await wb('/templates/library/' + encodeURIComponent(selected.file));
  return { workflow, selected };
}
async function unloadQwenForGpuJob() {
  try {
    const ps = await request(OLLAMA + '/api/ps', { signal: AbortSignal.timeout(5000) }).then((r) => r.json());
    const active = (ps.models || []).some((m) => String(m.name || m.model || '').includes('qwen3.8:27b'));
    if (!active) return;
    await request(OLLAMA + '/api/generate', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ model: 'qwen3.8:27b', prompt: '', stream: false, keep_alive: 0 }),
      signal: AbortSignal.timeout(90000),
    });
    const deadline = Date.now() + 60000;
    while (Date.now() < deadline) {
      const state = await request(OLLAMA + '/api/ps', { signal: AbortSignal.timeout(5000) }).then((r) => r.json());
      if (!(state.models || []).some((m) => String(m.name || m.model || '').includes('qwen3.8:27b'))) return;
      await sleep(1500);
    }
    throw new Error('Qwen is still holding GPU memory; generation was not submitted.');
  } catch (error) {
    if (String(error.message || error).includes('still holding')) throw error;
    // Ollama may be unavailable or already stopped; the Workbench can still run its queue.
  }
}
async function withGenerationLock(fn) {
  pendingGenerationOperations += 1;
  const run = async () => {
    pendingGenerationOperations = Math.max(0, pendingGenerationOperations - 1);
    activeGenerationOperations += 1;
    lifecycle.activeGenerationOperations = activeGenerationOperations;
    lifecycle.pendingGenerationOperations = pendingGenerationOperations;
    try { return await fn(); }
    finally {
      activeGenerationOperations = Math.max(0, activeGenerationOperations - 1);
      lifecycle.activeGenerationOperations = activeGenerationOperations;
    }
  };
  lifecycle.pendingGenerationOperations = pendingGenerationOperations;
  const result = generationQueue.then(run, run);
  generationQueue = result.then(() => undefined, () => undefined);
  return result;
}
function compactJobResult(job) {
  const errorText = String(job?.error || '');
  const message = errorText.match(/"exception_message":\s*"([^"]*)/);
  return { prompt_id: job?.prompt_id, status: job?.status, assets: Array.isArray(job?.assets) ? job.assets : [], ...(errorText ? { error: message ? message[1].replace(/\\n/g, ' ') + ' (ComfyUI sampler failure)' : errorText.slice(0, 500) } : {}) };
}async function waitForJob(promptId, timeoutMinutes = 120) {
  const deadline = Date.now() + timeoutMinutes * 60000;
  let lastError = '';
  while (Date.now() < deadline) {
    try {
      const job = await wb('/api/job/' + encodeURIComponent(promptId) + '?base=' + encodeURIComponent(COMFY), { timeoutMs: 20000 });
      if (job.status === 'done' || job.status === 'error') return compactJobResult({ prompt_id: promptId, ...job });
      lastError = '';
    } catch (error) { lastError = String(error.message || error); }
    await sleep(8000);
  }
  return { prompt_id: promptId, status: 'timeout', error: lastError || 'Wait limit reached; the Workbench job may still be running.' };
}
async function runAndWait(payload, timeoutMinutes) {
  return withGenerationLock(async () => {
    await unloadQwenForGpuJob();
    const submitted = await wb('/api/run', { method: 'POST', body: payload, timeoutMs: 900000 });
    if (!submitted.prompt_id) return { submitted, status: 'submitted_without_prompt_id' };
    return { submitted, result: await waitForJob(submitted.prompt_id, timeoutMinutes) };
  });
}
const FFMPEG = process.env.DIRECTOR_FFMPEG || 'ffmpeg';
const EDIT_OUTPUT_DIR = path.join(DATA_ROOT, 'DirectorWorkspace', 'Deliverables', 'AgentEdits');
const EDIT_TEMP_DIR = path.join(DATA_ROOT, 'OpenClaw', 'Temp', 'MediaEdit');
const MAX_EDIT_ASSET_BYTES = 512 * 1024 * 1024;
function safeEditFilename(value, label = 'filename') {
  if (typeof value !== 'string' || value !== path.basename(value) || value === '.' || value === '..' || /[<>:"/\\|?*\0]/.test(value) || value.length > 140) throw new Error(`Invalid ${label}; provide only a filename.`);
  if (!/^[\p{L}\p{N}][\p{L}\p{N}._ -]{0,119}$/u.test(path.parse(value).name)) throw new Error(`Invalid ${label}.`);
  return value;
}
async function safeEditInput(value) {
  const filename = safeEditFilename(value);
  if (path.extname(filename).toLowerCase() !== '.mp4') throw new Error('Only MP4 edit outputs can be used as local edit inputs.');
  const full = path.resolve(EDIT_OUTPUT_DIR, filename);
  if (!full.startsWith(path.resolve(EDIT_OUTPUT_DIR) + path.sep)) throw new Error('Input is outside the edit output directory.');
  const st = await fs.stat(full);
  if (!st.isFile() || st.size < 1024 || st.size > MAX_EDIT_ASSET_BYTES) throw new Error('Edit input must be a regular MP4 no larger than 512 MiB.');
  return full;
}
async function safeEditOutput(value) {
  const filename = safeEditFilename(value, 'output filename');
  if (path.extname(filename).toLowerCase() !== '.mp4') throw new Error('Output filename must end in .mp4.');
  await fs.mkdir(EDIT_OUTPUT_DIR, { recursive: true });
  const full = path.join(EDIT_OUTPUT_DIR, filename);
  try { await fs.access(full); throw new Error('Output already exists; choose another filename.'); } catch (error) { if (String(error.message).includes('Output already exists')) throw error; }
  return full;
}
function runEditor(args, { timeoutMs = 2 * 60 * 60 * 1000, maxStdout = 5 * 1024 * 1024, acceptNonzero = false } = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(FFMPEG, args, { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
    const stdout = []; const stderr = []; let outBytes = 0; let errBytes = 0; let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; child.kill(); }, timeoutMs);
    child.stdout.on('data', (chunk) => { outBytes += chunk.length; if (outBytes > maxStdout) { child.kill(); return; } stdout.push(chunk); });
    child.stderr.on('data', (chunk) => { errBytes += chunk.length; if (errBytes < 1024 * 1024) stderr.push(chunk); });
    child.on('error', (error) => { clearTimeout(timer); reject(error); });
    child.on('close', (code) => {
      clearTimeout(timer); const out = Buffer.concat(stdout); const err = Buffer.concat(stderr).toString('utf8');
      if (timedOut) return reject(new Error('FFmpeg exceeded the time limit. Partial output was removed.'));
      if (outBytes > maxStdout) return reject(new Error('FFmpeg preview exceeded the 5 MiB limit.'));
      if (code !== 0 && !acceptNonzero) return reject(new Error(err.slice(-4000) || `FFmpeg exited with code ${code}.`));
      resolve({ stdout: out, stderr: err, code });
    });
  });
}
async function videoInfo(file) {
  const { stderr } = await runEditor(['-hide_banner', '-i', file], { timeoutMs: 15000, maxStdout: 64000, acceptNonzero: true });
  const duration = stderr.match(/Duration:\s*([\d:.]+)/)?.[1] || '';
  const h = duration.match(/^(\d+):(\d+):(\d+(?:\.\d+)?)$/);
  const videoLine = stderr.split(/\r?\n/).find((line) => /Stream #.*Video:/.test(line)) || '';
  if (!h || !videoLine) throw new Error('FFmpeg could not read this video stream.');
  const resolution = videoLine.match(/(\d{2,5})x(\d{2,5})/)?.[0] || 'unknown';
  const fps = videoLine.match(/([\d.]+)\s*tbr/)?.[1] || videoLine.match(/([\d.]+)\s*fps/)?.[1] || '';
  return { duration_seconds: Number(h[1]) * 3600 + Number(h[2]) * 60 + Number(h[3]), resolution, fps: fps ? Number(fps) : null, has_audio: /Stream #.*Audio:/.test(stderr) };
}
async function downloadWorkbenchVideo(id) {
  const item = await getAsset(id);
  if (item.kind !== 'video' || !['candidate', 'approved'].includes(item.role) || !String(item.url || '').startsWith('/assets/')) throw new Error('The asset must be a candidate or approved Workbench video.');
  const response = await request(WORKBENCH + item.url, { signal: AbortSignal.timeout(120000) });
  if (!response.ok || !response.body) throw new Error('Could not read video bytes from the Workbench asset.');
  const declared = Number(response.headers.get('content-length') || 0);
  if (declared > MAX_EDIT_ASSET_BYTES) throw new Error('Workbench video exceeds the 512 MiB editing limit.');
  await fs.mkdir(EDIT_TEMP_DIR, { recursive: true });
  const ext = path.extname(new URL(item.url, WORKBENCH).pathname).toLowerCase() || '.mp4';
  const full = path.join(EDIT_TEMP_DIR, randomUUID() + (['.mp4', '.mov', '.mkv'].includes(ext) ? ext : '.mp4'));
  let bytes = 0;
  const limit = new Transform({ transform(chunk, _encoding, callback) { bytes += chunk.length; callback(bytes > MAX_EDIT_ASSET_BYTES ? new Error('Workbench video exceeds the 512 MiB editing limit.') : null, chunk); } });
  try { await pipeline(Readable.fromWeb(response.body), limit, createWriteStream(full, { flags: 'wx' })); }
  catch (error) { await fs.rm(full, { force: true }).catch(() => {}); throw error; }
  return { item, file: full, cleanup: () => fs.rm(full, { force: true }).catch(() => {}) };
}
async function previewFrame(file, seconds) {
  const { stdout } = await runEditor(['-hide_banner', '-loglevel', 'error', '-ss', String(seconds), '-i', file, '-frames:v', '1', '-vf', 'scale=w=min(1280\\,iw):h=-2', '-f', 'image2pipe', '-vcodec', 'png', 'pipe:1'], { timeoutMs: 30000 });
  if (!stdout.length) throw new Error('No frame exists at that timestamp.');
  return stdout;
}
async function encodeEdit(target, args, options = {}) {
  return encodeEditPreserving(target, args, runEditor, options);
}
async function editSource(clip) {
  const hasAsset = typeof clip.asset_id === 'string' && clip.asset_id.length > 0;
  const hasFile = typeof clip.filename === 'string' && clip.filename.length > 0;
  if (hasAsset === hasFile) throw new Error('Each timeline clip must specify exactly one of asset_id or filename.');
  if (hasAsset) return await downloadWorkbenchVideo(clip.asset_id);
  const file = await safeEditInput(clip.filename);
  return { item: { id: null, name: clip.filename }, file, cleanup: async () => {} };
}
async function audit(event) {
  await fs.mkdir(path.dirname(auditFile), { recursive: true });
  await fs.appendFile(auditFile, JSON.stringify({ at: new Date().toISOString(), ...event }) + '\n', 'utf8');
}
function textResult(value) { return { content: [{ type: 'text', text: JSON.stringify(value, null, 2) }] }; }
function mcpError(error) { return { content: [{ type: 'text', text: String(error?.message || error) }], isError: true }; }

const materialService = new MaterialHandoff({
  wb, getAsset, runEditor,
  scratchRoot:path.join(EDIT_TEMP_DIR,'MaterialHandoff'),
  deliverables:path.join(DATA_ROOT,'DirectorWorkspace','Deliverables'),
  importRoots:[AGENT_UPLOADS_ROOT,...(process.env.USERPROFILE ? [path.join(process.env.USERPROFILE, 'Downloads'),path.join(process.env.USERPROFILE, 'Music')] : []),path.join(DATA_ROOT,'DirectorWorkspace','AudioLibrary')],
  viewedAt:id=>reviewedImages.get(id) || 0,
  readImage:async item=>{
    if(item.kind!=='image' || !['candidate','approved'].includes(item.role) || !String(item.url || '').startsWith('/assets/'))throw Error('Current image asset required');
    const r=await request(WORKBENCH+item.url,{signal:AbortSignal.timeout(30000)});
    if(!r.ok)throw Error('Image retrieval failed');
    const bytes=Buffer.from(await r.arrayBuffer());if(bytes.length>40*1024*1024)throw Error('Image too large');return bytes;
  },
  promoteImage:async ({id,name,category,review_summary})=>{
    const a=await getAsset(id);if(a.kind!=='image' || a.role!=='candidate')throw Error('Candidate image required');
    const viewed=reviewedImages.get(a.id) || 0;if(!viewed || Date.now()-viewed>30*60000)throw Error('get_asset_image review required');
    const result=await wb('/api/assets/promote',{method:'POST',body:{id,name,category,validation_summary:review_summary}});
    await audit({action:'promote_character_image',asset_id:id,review_summary});return result;
  },
  createPackage:async ({name,reference_asset_ids,same_person_confirmed})=>{
    const result=await wb('/api/characters',{method:'POST',body:{name,refs:reference_asset_ids,same_person_confirmed}});
    await audit({action:'create_character_package',name,reference_asset_ids});return result;
  }
});

function createMcpServer() {
  const server = new McpServer({ name: 'director-workbench', version: '1.0.0' });

  server.registerTool('status', { description: 'Read the existing Director Workbench and ComfyUI readiness. Read-only.', inputSchema: z.object({}) }, async () => {
    try { return textResult(await wb('/api/status?base=' + encodeURIComponent(COMFY))); } catch (e) { return mcpError(e); }
  });

  server.registerTool('list_workflows', { description: 'List only verified image/video workflows already published by the Director Workbench. Read-only.', inputSchema: z.object({}) }, async () => {
    try {
      const data = await wb('/templates/library/catalog.json');
      return textResult((Array.isArray(data) ? data : []).filter((x) => x.verified === true && ['asset', 'video'].includes(x.runner)).map(({ file, title, runner, use }) => ({ file, title, runner, use })));
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('get_workflow_definition', { description: 'Read the full definition of a verified published Workbench workflow. Read-only; workflow files cannot be edited through this agent tool.', inputSchema: z.object({ file: z.string().min(1).max(160) }) }, async ({ file }) => {
    try {
      if (path.basename(file) !== file || !/^[A-Za-z0-9._-]+\.json$/.test(file)) throw new Error('Provide a workflow JSON filename from list_workflows.');
      const catalog = await wb('/templates/library/catalog.json');
      const entry = (Array.isArray(catalog) ? catalog : []).find((item) => item.file === file && item.verified === true && ['asset', 'video'].includes(item.runner));
      if (!entry) throw new Error('Only verified published image/video workflow definitions can be read with this tool.');
      return textResult({ catalog_entry: entry, workflow: await wb('/templates/library/' + encodeURIComponent(file)) });
    } catch (e) { return mcpError(e); }
  });
  server.registerTool('list_assets', { description: 'List existing Workbench assets without returning media bytes.', inputSchema: z.object({ query: z.string().optional(), role: z.enum(['candidate', 'approved', 'trash']).optional(), kind: z.enum(['image', 'video']).optional(), category: z.string().optional(), limit: z.number().int().min(1).max(100).default(50) }) }, async ({ query, role, kind, category, limit }) => {
    try {
      const { assets = [] } = await wb('/api/assets');
      const q = (query || '').toLocaleLowerCase();
      const filtered = assets.filter((a) => (!role || a.role === role) && (!kind || a.kind === kind) && (!category || a.category === category) && (!q || String(a.name || '').toLocaleLowerCase().includes(q) || String(a.id).includes(q)));
      return textResult({ total_matches: filtered.length, assets: filtered.slice(0, limit).map(shortAsset) });
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('register_qwen_image', { description: 'Register a PNG generated by this Director Agent from its own generated/qwen folder in the Workbench as a candidate image. Use after Qwen generation when the result should appear in the Workbench asset library. The source file is retained.', inputSchema: z.object({ filename: z.string().regex(/^[a-fA-F0-9]{8}_DirectorAgent_Qwen21_[A-Za-z0-9_-]+\.png$/), name: z.string().min(1).max(120), category: z.enum(['face', 'profile', 'fullbody', 'sidebody', 'scene', 'style', 'other']).default('fullbody') }) }, async ({ filename, name, category }) => {
    try {
      const qwenDir = path.resolve(DATA_ROOT, 'DirectorAgent', 'generated', 'qwen');
      const source = path.resolve(qwenDir, filename);
      if (path.dirname(source) !== qwenDir) throw new Error('Image path must stay in the Agent Qwen output folder.');
      const stat = await fs.stat(source);
      if (!stat.isFile() || stat.size <= 0 || stat.size > 40 * 1024 * 1024) throw new Error('Qwen image must be a non-empty PNG no larger than 40 MB.');
      const bytes = await fs.readFile(source);
      const result = await wb('/api/assets', { method: 'POST', timeoutMs: 120000, body: { data: 'data:image/png;base64,' + bytes.toString('base64'), filename, kind: 'image', name, role: 'candidate', category, source_path: source, source_group: 'director_agent_qwen', derivation: 'Generated by Qwen Image 2.1 and registered by Director Agent.' } });
      let auditWarning;
      try { await audit({ action: 'register_qwen_image', asset_id: result.asset?.id, source_path: source, category }); }
      catch (error) { auditWarning = 'Workbench registration succeeded, but bridge audit logging failed: ' + String(error?.message || error); }
      return textResult({ ...result, source_file: source, audit_warning: auditWarning });
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('register_agent_upload', { description: 'Register an image the user attached in the Director Agent chat into the Workbench as a candidate image, so generation tools can use it. Accepts only uploaded images from the Agent uploads folder; it never changes or deletes the source file.', inputSchema: z.object({ file_key: z.string().min(15).max(180).refine((value) => path.basename(value) === value && /^[a-fA-F0-9]{10}_/.test(value) && /\.(png|jpe?g|webp)$/i.test(value)), name: z.string().min(1).max(120), category: z.enum(['face', 'profile', 'fullbody', 'sidebody', 'scene', 'style', 'other']).default('fullbody') }) }, async ({ file_key, name, category }) => {
    try {
      const root = path.resolve(AGENT_UPLOADS_ROOT);
      const source = path.resolve(root, file_key);
      if (path.dirname(source) !== root) throw new Error('Uploaded image path must stay in the Agent uploads folder.');
      const stat = await fs.stat(source);
      if (!stat.isFile() || stat.size <= 0 || stat.size > 40 * 1024 * 1024) throw new Error('Uploaded image must be non-empty and no larger than 40 MB.');
      const bytes = await fs.readFile(source);
      const ext = path.extname(source).toLowerCase();
      const mime = ext === '.jpg' || ext === '.jpeg' ? 'image/jpeg' : ext === '.webp' ? 'image/webp' : 'image/png';
      const result = await wb('/api/assets', { method: 'POST', timeoutMs: 120000, body: { data: `data:${mime};base64,${bytes.toString('base64')}`, filename: path.basename(source), kind: 'image', name, role: 'candidate', category, source_path: source, source_group: 'director_agent_upload', derivation: 'User-provided image attached in Director Agent chat.' } });
      let auditWarning;
      try { await audit({ action: 'register_agent_upload', asset_id: result.asset?.id, source_path: source, category }); }
      catch (error) { auditWarning = 'Workbench registration succeeded, but bridge audit logging failed: ' + String(error?.message || error); }
      return textResult({ ...result, source_file: source, audit_warning: auditWarning });
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('register_agent_video_upload', { description: 'Register a video attached in the Director Agent chat into the Workbench as a candidate video. Accepts only uploaded video files from the protected Agent uploads folder; preserves the source file.', inputSchema: z.object({ file_key: z.string().min(15).max(180).refine((value) => path.basename(value) === value && /^[a-fA-F0-9]{10}_/.test(value) && /\.(mp4|mov|mkv|webm)$/i.test(value)), name: z.string().min(1).max(120).optional() }) }, async ({ file_key, name }) => {
    try {
      const root = path.resolve(AGENT_UPLOADS_ROOT);
      const source = path.resolve(root, file_key);
      if (path.dirname(source) !== root) throw new Error('Uploaded video path must stay in the Agent uploads folder.');
      const stat = await fs.stat(source);
      if (!stat.isFile() || stat.size <= 0 || stat.size > 120 * 1024 * 1024) throw new Error('Uploaded video must be non-empty and no larger than 120 MB.');
      const bytes = await fs.readFile(source);
      const ext = path.extname(source).toLowerCase();
      const mime = ext === '.mov' ? 'video/quicktime' : ext === '.webm' ? 'video/webm' : ext === '.mkv' ? 'video/x-matroska' : 'video/mp4';
      const cleanName = path.basename(source).replace(/^[a-fA-F0-9]{10}_/, '');
      const displayName = (name || path.parse(cleanName).name).slice(0, 120);
      const result = await wb('/api/assets', { method: 'POST', timeoutMs: 180000, body: { data: 'data:' + mime + ';base64,' + bytes.toString('base64'), filename: path.basename(source), kind: 'video', name: displayName, role: 'candidate', category: 'other', source_path: source, source_group: 'director_agent_video_upload', derivation: 'User-provided video attached in Director Agent chat.' } });
      let auditWarning;
      try { await audit({ action: 'register_agent_video_upload', asset_id: result.asset?.id, source_path: source }); }
      catch (error) { auditWarning = 'Workbench registration succeeded, but bridge audit logging failed: ' + String(error?.message || error); }
      return textResult({ ...result, source_file: source, audit_warning: auditWarning });
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('list_characters', { description: 'List approved character packages and their reference asset ids. Read-only.', inputSchema: z.object({}) }, async () => {
    try { return textResult(await wb('/api/characters')); } catch (e) { return mcpError(e); }
  });

  server.registerTool('list_edit_outputs', { description: 'List existing MP4 edit outputs in Deliverables/AgentEdits with duration, resolution and fps. Read-only.', inputSchema: z.object({}) }, async () => {
    try {
      await fs.mkdir(EDIT_OUTPUT_DIR, { recursive: true });
      const names = (await fs.readdir(EDIT_OUTPUT_DIR, { withFileTypes: true })).filter((e) => e.isFile()).map((e) => e.name).sort();
      const files = [];
      for (const name of names.slice(0, 50)) {
        if (path.extname(name).toLowerCase() !== '.mp4') continue;
        const file = path.join(EDIT_OUTPUT_DIR, name);
        let info = {};
        try { info = await videoInfo(file); } catch { info = { readable: false }; }
        files.push({ name, ...info });
      }
      return textResult({ root: EDIT_OUTPUT_DIR, total: names.length, files });
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('inspect_asset_video', { description: 'Read duration, resolution and fps of a candidate/approved Workbench video. Read-only.', inputSchema: z.object({ id: idSchema }) }, async ({ id }) => {
    try {
      const handle = await downloadWorkbenchVideo(id);
      try { const info = await videoInfo(handle.file); return textResult({ id: handle.item.id, name: handle.item.name, ...info }); }
      finally { await handle.cleanup(); }
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('get_asset_image', { description: 'Return an existing approved/candidate image for visual inspection. Call this before promoting a newly generated character image.', inputSchema: z.object({ id: idSchema }) }, async ({ id }) => {
    try {
      const item = await getAsset(id);
      if (item.kind !== 'image' || !String(item.url || '').startsWith('/assets/')) throw new Error('This tool only previews Workbench image assets.');
      const response = await request(WORKBENCH + item.url, { signal: AbortSignal.timeout(30000) });
      if (!response.ok) throw new Error('Unable to retrieve image preview.');
      const mimeType = (response.headers.get('content-type') || 'image/png').split(';')[0];
      if (!mimeType.startsWith('image/')) throw new Error('Asset response is not an image.');
      const bytes = Buffer.from(await response.arrayBuffer());
      if (bytes.length > 15 * 1024 * 1024) throw new Error('Preview exceeds the 15 MiB safety limit.');
      reviewedImages.set(item.id, Date.now());
      return { content: [{ type: 'text', text: JSON.stringify({ id: item.id, name: item.name, category: item.category || 'other', note: 'Image shown below for this agent to inspect.' }) }, { type: 'image', data: bytes.toString('base64'), mimeType }] };
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('promote_character_image', { description: 'Promote one candidate character image after Qwen visual review and a concise QA summary. No per-image user acceptance quote is required.', inputSchema: z.object({ id: idSchema, name: z.string().min(1).max(80), category: z.enum(['face', 'profile', 'fullbody', 'sidebody', 'scene', 'style', 'other']), review_summary: z.string().min(12).max(500) }) }, async ({ id, name, category, review_summary }) => {
    try {
      const item = await getAsset(id);
      if (item.role !== 'candidate' || item.kind !== 'image') throw new Error('Only candidate image assets can be promoted with this tool.');
      const viewedAt = reviewedImages.get(item.id) || 0;
      if (!viewedAt || Date.now() - viewedAt > 30 * 60000) throw new Error('Call get_asset_image and visually inspect the image before promoting it.');
      const result = await wb('/api/assets/promote', { method: 'POST', body: { id, name, category, validation_summary: review_summary } });
      await audit({ action: 'promote_character_image', asset_id: id, review_summary });
      return textResult(result);
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('create_character_package', { description: 'Create a Workbench character package from 1–9 approved images confirmed to show the same person.', inputSchema: z.object({ name: z.string().min(1).max(80), reference_asset_ids: z.array(idSchema).min(1).max(9), same_person_confirmed: z.literal(true) }) }, async ({ name, reference_asset_ids, same_person_confirmed }) => {
    try {
      const distinct = [...new Set(reference_asset_ids)];
      if (distinct.length !== reference_asset_ids.length) throw new Error('Reference asset ids must be unique.');
      const { assets = [] } = await wb('/api/assets');
      for (const id of distinct) {
        const a = assets.find((x) => String(x.id).toLowerCase() === id.toLowerCase());
        if (!a || a.role !== 'approved' || !['image', 'video'].includes(a.kind)) throw new Error('Every character reference must be an approved Workbench image/video asset. Invalid: ' + id);
      }
      const result = await wb('/api/characters', { method: 'POST', body: { name, refs: distinct, same_person_confirmed } });
      await audit({ action: 'create_character_package', name, reference_asset_ids: distinct });
      return textResult(result);
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('preflight_scene_route', {
    description: 'Read-only Scene route dry-run. Uses the same published Scene workflow, graph binding, and Route Assertion as generation; it does not load a model, start ComfyUI, create assets, or submit a job.',
    inputSchema: z.object({ prompt: z.string().min(8).max(12000), scene_layout_mode: z.enum(['reference_sheet', 'single_frame']).default('reference_sheet'), prompt_mode: z.enum(['literal', 'enhance']).default('literal'), resolution: z.enum(['720p', '1080p']).default('720p') }),
  }, async ({ prompt, scene_layout_mode, prompt_mode, resolution }) => {
    try {
      const result = await wb('/api/scene/preflight', { method: 'POST', body: {
        asset_type: 'SCENE', prompt, scene_layout_mode, prompt_mode, resolution,
        reference_asset_ids: [],
      } });
      return textResult(result);
    } catch (error) { return mcpError(error); }
  });

  server.registerTool('generate_image_batch', { description: 'Submit 1–8 typed reference sheets through the verified Director Workbench Qwen Image 2.1 graph. asset_type is mandatory and controls dedicated CHARACTER/SCENE prompt validation and audit metadata. Scene references are text-only unless a future scene-reference graph is explicitly published. Pass a stable client_operation_id for safe receipt reconciliation.', inputSchema: z.object({ prompts: z.array(z.string().min(8).max(12000)).min(1).max(8), asset_type: z.enum(['CHARACTER', 'SCENE']), scene_layout_mode: z.enum(['reference_sheet', 'single_frame']).optional(), client_operation_id: z.string().uuid().optional(), reference_asset_ids: z.array(idSchema).max(9).default([]), resolution: z.enum(['720p', '1080p']).default('720p'), prompt_mode: z.enum(['enhance', 'literal']).default('enhance') }) }, async ({ prompts, asset_type, scene_layout_mode, client_operation_id, reference_asset_ids, resolution, prompt_mode }) => {
    const queued = [];
    try {
      const batch = await withGenerationLock(async () => {
        await unloadQwenForGpuJob();
        const workflowFile = asset_type === 'CHARACTER' ? '01-qwen-image-2.1-character-bible.json' : '01-qwen-image-2.1-scene-bible.json';
        const { workflow, selected } = await verifiedWorkflow('asset', workflowFile);
        const inspection = await wb('/api/inspect', { method: 'POST', body: { workflow } });
        const promptNode = (inspection.prompts || []).find((x) => x.type === 'TextInput_') || (inspection.prompts || [])[0];
        if (!promptNode) throw new Error('Verified Qwen Workbench workflow has no prompt input.');
        const inputNodes = (inspection.images || []).filter((x) => x.type === 'LoadImage');
        const { assets = [] } = await wb('/api/assets');
        const sources = [];
        for (const id of reference_asset_ids) {
          const asset = assets.find((x) => String(x.id).toLowerCase() === id.toLowerCase());
          if (!asset || !['approved', 'candidate'].includes(asset.role) || asset.kind !== 'image' || !String(asset.url || '').startsWith('/assets/')) throw new Error('Every reference must be a candidate or approved Workbench image: ' + id);
          if (asset_type === 'SCENE' && asset.category !== 'scene') throw new Error('SCENE references must have Workbench category=scene: ' + id);
          if (asset_type === 'CHARACTER' && asset.category === 'scene') throw new Error('CHARACTER references cannot use a scene asset: ' + id);
          const response = await request(WORKBENCH + asset.url, { signal: AbortSignal.timeout(30000) });
          if (!response.ok) throw new Error('Could not read reference image ' + id);
          const bytes = Buffer.from(await response.arrayBuffer());
          if (bytes.length > 20 * 1024 * 1024) throw new Error('Reference image is too large: ' + id);
          const mime = (response.headers.get('content-type') || 'image/png').split(';')[0];
          sources.push({ asset_id: asset.id, filename: path.basename(asset.url), data: 'data:' + mime + ';base64,' + bytes.toString('base64') });
        }
        if (sources.length > inputNodes.length) throw new Error('The verified Workbench workflow exposes only ' + inputNodes.length + ' image input slots; received ' + sources.length + ' references.');
        const sourceNodes = inputNodes.slice(0, sources.length).map((x) => x.id);
        for (let index = 0; index < prompts.length; index++) {
          try {
            const operationId = prompts.length === 1 && client_operation_id ? client_operation_id : randomUUID();
            const submitted = await wb('/api/run', { method: 'POST', timeoutMs: 900000, body: { base: COMFY, workflow, workflow_title: selected.title + (sources.length ? ' · I2I reference branch' : ' · T2I text branch'), prompt: prompts[index], prompt_node: promptNode.id, source_nodes: sourceNodes, sources, resolution, prompt_mode, asset_type, scene_layout_mode: scene_layout_mode || 'reference_sheet', client_operation_id: operationId } });
            if (!submitted.prompt_id) throw new Error('Workbench returned no prompt_id: ' + JSON.stringify(submitted).slice(0, 600));
            queued.push({ index: index + 1, prompt_id: submitted.prompt_id, status: 'queued', workflow: selected.title, branch: sources.length ? 'reference_image_to_image' : 'text_to_image', resolution, selected_assets: submitted.selected_assets || [], prompt_mode, prompt_binding: submitted.submission?.prompt_binding, route_assertion: submitted.submission?.route_assertion });
          } catch (error) {
            return { status: queued.length ? 'partial_failure' : 'failed', failed_index: index + 1, error: String(error?.message || error), queued };
          }
        }
        return { status: 'queued', workflow: selected.title, branch: sources.length ? 'reference_image_to_image' : 'text_to_image', count: queued.length, queued };
      });
      await audit({ action: 'generate_image_batch', asset_type, client_operation_id, count: queued.length, prompt_ids: queued.map((x) => x.prompt_id), resolution, reference_asset_ids, prompt_mode });
      return textResult(batch);
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('generate_character_sheet', { description: 'Run Qwen Image 2.1 character-only reference generation. Pass client_operation_id for safe reconciliation.', inputSchema: z.object({ prompt: z.string().min(8).max(12000), client_operation_id: z.string().uuid().optional(), reference_asset_ids: z.array(idSchema).max(9).default([]), resolution: z.enum(['720p', '1080p']).default('720p'), wait_minutes: z.number().int().min(5).max(180).default(90) }) }, async ({ prompt, client_operation_id, reference_asset_ids, resolution, wait_minutes }) => {
    try {
      const result = await withGenerationLock(async () => {
        await unloadQwenForGpuJob();
        const { workflow, selected } = await verifiedWorkflow('asset', '01-qwen-image-2.1-character-bible.json');
        const inspection = await wb('/api/inspect', { method: 'POST', body: { workflow } });
        const promptNode = (inspection.prompts || []).find((x) => x.type === 'TextInput_') || (inspection.prompts || [])[0];
        if (!promptNode) throw new Error('Verified character-board workflow has no prompt input.');
        const inputNodes = (inspection.images || []).filter((x) => x.type === 'LoadImage');
        const { assets = [] } = await wb('/api/assets');
        const sources = [];
        for (const id of reference_asset_ids) {
          const asset = assets.find((x) => String(x.id).toLowerCase() === id.toLowerCase());
          if (!asset || !['approved', 'candidate'].includes(asset.role) || asset.kind !== 'image' || !String(asset.url || '').startsWith('/assets/')) throw new Error('Every reference must be a candidate or approved Workbench image: ' + id);
          const response = await request(WORKBENCH + asset.url, { signal: AbortSignal.timeout(30000) });
          if (!response.ok) throw new Error('Could not read reference image ' + id);
          const bytes = Buffer.from(await response.arrayBuffer());
          if (bytes.length > 20 * 1024 * 1024) throw new Error('Reference image is too large: ' + id);
          const mime = (response.headers.get('content-type') || 'image/png').split(';')[0];
          sources.push({ asset_id: asset.id, filename: path.basename(asset.url), data: 'data:' + mime + ';base64,' + bytes.toString('base64') });
        }
        if (sources.length > inputNodes.length) throw new Error('Workflow does not expose enough image input slots.');
        const sourceNodes = inputNodes.slice(0, sources.length).map((x) => x.id);
        const submitted = await wb('/api/run', { method: 'POST', timeoutMs: 900000, body: { base: COMFY, workflow, workflow_title: selected.title, prompt, prompt_node: promptNode.id, source_nodes: sourceNodes, sources, resolution, asset_type: 'CHARACTER', client_operation_id: client_operation_id || randomUUID() } });
        if (!submitted.prompt_id) return { submitted, status: 'submitted_without_prompt_id' };
        return { submitted, result: await waitForJob(submitted.prompt_id, wait_minutes) };
      });
      await audit({ action: 'generate_character_sheet', prompt_id: result.submitted?.prompt_id, resolution, reference_asset_ids: reference_asset_ids });
      return textResult(result);
    } catch (e) { return mcpError(e); }
  });

  const videoPromptSchema = z.object({ prompt: z.string().min(8).max(12000), client_operation_id: z.string().uuid(), workbench_prompt_id: z.string().uuid(), scene: z.string().max(4000).default(''), style: z.string().max(4000).default(''), soundscape: z.string().max(2000).default(''), music: z.string().max(2000).default('N/A'), camera: z.string().max(2000).default(''), character_package_id: z.string().max(80).default(''), character_asset_ids: z.array(idSchema).min(1).max(9), scene_asset_id: idSchema.optional(), style_asset_id: idSchema.optional(), shots: z.array(z.object({ duration: z.number().int().min(3).max(15), start_state: z.string().max(1200), action: z.string().min(3).max(3000), completion_evidence: z.string().max(1200), end_state: z.string().max(1200), dialogue_lines: z.array(z.object({ speaker_id: z.string().regex(/^S[1-9]\d*$/), speaker_en: z.string().min(1).max(600), delivery_en: z.string().min(1).max(600), language: z.string().regex(/^[A-Za-z][A-Za-z -]*$/), text: z.string().min(1).max(2000), voiceover: z.boolean().default(false) })).max(30).default([]), positive_constraints: z.string().max(1000).default(''), forbidden_shortcuts: z.string().max(1000).default('') })).min(1).max(15), duration: z.number().int().min(5).max(60), resolution: z.enum(['0.4', '0.6', '0.8']).default('0.4'), aspect: z.enum(['16:9', '9:16', '1:1']).default('16:9'), seed_policy: z.enum(['randomize', 'fixed']).default('randomize'), seed: z.number().int().min(0).max(9007199254740991).default(42), continuity_frames: z.union([z.literal(5), z.literal(22), z.literal(39), z.literal(56)]).default(22), continuity_mode: z.enum(['continue', 'guide']).default('continue') });
function videoPromptData(args) {
  return {
        assets: [...args.character_asset_ids.map((id) => ({ slot: 'character', id })), ...(args.scene_asset_id ? [{ slot: 'scene', id: args.scene_asset_id }] : []), ...(args.style_asset_id ? [{ slot: 'style', id: args.style_asset_id }] : [])],
        character_package_id: args.character_package_id, motion_video_id: '', motion_target: 'blue_lead', motion_source_duration: 0,
        dialogue_lines: args.dialogue_lines || [], prompt: args.prompt, scene: args.scene, style: args.style, camera: args.camera, soundscape: args.soundscape, music: args.music,
        shots: args.shots.map((shot) => ({ ...shot, prompt: shot.action })), duration: String(args.duration), aspect: args.aspect, resolution: args.resolution,
        seed_policy: args.seed_policy, seed: args.seed, continuity_frames: args.continuity_frames, continuity_mode: args.continuity_mode,
      };
}
  server.registerTool('compile_video_prompt', {
    description: 'CPU-only R2V prompt preview using the actual Workbench compiler. Returns exact planner input, reference hashes and language/length diagnostics. No uploads, model loading or generation. Fill explicit dialogue_lines; quoted screen text stays visual. Syntax success does not establish Chinese language tags or media quality.',
    inputSchema: videoPromptSchema.partial({ client_operation_id: true, workbench_prompt_id: true }),
    annotations: {readOnlyHint: true, destructiveHint: false, idempotentHint: true},
  }, async args => {
    try { return textResult(await wb('/api/compile-video-prompt', {method:'POST', body:{video_data:videoPromptData(workbenchVideoArgs(args))}})); }
    catch (e) { return mcpError(e); }
  });
  server.registerTool('submit_video', { description: 'Submit one segmented MiniMax H3 Director sequence to the Workbench and return its prompt_id immediately without holding an MCP call open. The Workbench timeline renders the storyboard segments with continuity as one queued project job. Use get_job to poll the same prompt_id; never submit a duplicate while it is running.', inputSchema: videoPromptSchema }, async (args) => {
    try { if (args.client_operation_id !== args.workbench_prompt_id) throw new Error('workbench_prompt_id must equal client_operation_id.'); args = workbenchVideoArgs(args);
      const videoData = videoPromptData(args);
      await wb('/api/compile-video-prompt', {method:'POST', body:{video_data:videoData}});
      const { workflow, selected } = await verifiedWorkflow('video', '02-minimax-h3-director-character-consistency.json');
      const result = await withGenerationLock(async () => {
        await unloadQwenForGpuJob();
        return await wb('/api/run', { method: 'POST', body: { base: COMFY, workflow, workflow_title: selected.title, video_data: videoData, client_operation_id: args.client_operation_id, workbench_prompt_id: args.workbench_prompt_id }, timeoutMs: 900000 });
      });
      await audit({ action: 'submit_video', prompt_id: result.prompt_id, duration: args.duration, shot_count: args.shots.length, resolution: args.resolution, aspect: args.aspect });
      return textResult({ ...result, status: 'submitted', instructions: 'Poll get_job with this prompt_id. Do not call submit_video or run_video again unless this job is confirmed error.' });
    } catch (e) { return mcpError(e); }
  });
  server.registerTool('run_video', { description: 'Submit the verified MiniMax H3 Director R2V workflow using approved Workbench references, wait for completion, and return candidate assets. Uses the single-job GPU queue and unloads Qwen before generation.', inputSchema: z.object({ prompt: z.string().min(8).max(12000), client_operation_id: z.string().uuid(), workbench_prompt_id: z.string().uuid(), scene: z.string().max(4000).default(''), style: z.string().max(4000).default(''), soundscape: z.string().max(2000).default(''), music: z.string().max(2000).default('N/A'), camera: z.string().max(2000).default(''), character_package_id: z.string().max(80).default(''), character_asset_ids: z.array(idSchema).min(1).max(9), scene_asset_id: idSchema.optional(), style_asset_id: idSchema.optional(), shots: z.array(z.object({ duration: z.number().int().min(3).max(8), start_state: z.string().max(1200), action: z.string().min(3).max(3000), completion_evidence: z.string().max(1200), end_state: z.string().max(1200), dialogue_lines: z.array(z.object({ speaker_id: z.string().regex(/^S[1-9]\d*$/), speaker_en: z.string().min(1).max(600), delivery_en: z.string().min(1).max(600), language: z.string().regex(/^[A-Za-z][A-Za-z -]*$/), text: z.string().min(1).max(2000), voiceover: z.boolean().default(false) })).max(30).default([]), positive_constraints: z.string().max(1000).default(''), forbidden_shortcuts: z.string().max(1000).default('') })).min(1).max(15), duration: z.number().int().min(5).max(60), resolution: z.enum(['0.4', '0.6', '0.8']).default('0.4'), aspect: z.enum(['16:9', '9:16', '1:1']).default('16:9'), seed_policy: z.enum(['randomize', 'fixed']).default('randomize'), seed: z.number().int().min(0).max(9007199254740991).default(42), continuity_frames: z.union([z.literal(5), z.literal(22), z.literal(39), z.literal(56)]).default(22), continuity_mode: z.enum(['continue', 'guide']).default('continue'), wait_minutes: z.number().int().min(5).max(180).default(120) }) }, async (args) => {
    try {
      const videoData = {
        assets: [
          ...args.character_asset_ids.map((id) => ({ slot: 'character', id })),
          ...(args.scene_asset_id ? [{ slot: 'scene', id: args.scene_asset_id }] : []),
          ...(args.style_asset_id ? [{ slot: 'style', id: args.style_asset_id }] : []),
        ],
        character_package_id: args.character_package_id,
        motion_video_id: '', motion_target: 'blue_lead', motion_source_duration: 0,
        prompt: args.prompt, scene: args.scene, style: args.style, camera: args.camera,
        soundscape: args.soundscape, music: args.music, shots: args.shots.map((shot) => ({ ...shot, prompt: shot.action })),
        duration: String(args.duration), aspect: args.aspect, resolution: args.resolution,
        seed_policy: args.seed_policy, seed: args.seed, continuity_frames: args.continuity_frames,
        continuity_mode: args.continuity_mode,
      };
      await wb('/api/compile-video-prompt', {method:'POST', body:{video_data:videoData}});
      const { workflow, selected } = await verifiedWorkflow('video', '02-minimax-h3-director-character-consistency.json');
      if (args.client_operation_id !== args.workbench_prompt_id) throw new Error('workbench_prompt_id must equal client_operation_id.');
      const result = await runAndWait({ base: COMFY, workflow, workflow_title: selected.title, video_data: videoData, client_operation_id: args.client_operation_id, workbench_prompt_id: args.workbench_prompt_id }, args.wait_minutes);
      await audit({ action: 'run_video', prompt_id: result.submitted?.prompt_id, duration: args.duration, resolution: args.resolution, aspect: args.aspect });
      return textResult(result);
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('list_jobs', { description: 'List recent persisted Director Workbench jobs, including prompt IDs, state, workflow, selected assets, and candidate outputs. Read-only recovery tool for resuming an existing job; never resubmit a job because a chat turn lost its ID.', inputSchema: z.object({ limit: z.number().int().min(1).max(100).default(20) }) }, async ({ limit }) => {
    try { return textResult(await wb('/api/jobs?limit=' + encodeURIComponent(String(limit)))); } catch (e) { return mcpError(e); }
  });

  server.registerTool('submit_motion_video', { description: 'Submit an H3 RV2V motion-source replacement job through the Director Workbench. Requires one approved source video and approved character references. Uses the same source timing/camera/action; this mode cannot mix with manual storyboard shots. Returns a prompt_id for polling; never submits directly to ComfyUI.', inputSchema: z.object({ prompt: z.string().min(8).max(12000), client_operation_id: z.string().uuid(), workbench_prompt_id: z.string().uuid(), motion_video_id: idSchema, motion_target: z.enum(['blue_lead', 'single_lead']).default('blue_lead'), character_asset_ids: z.array(idSchema).min(1).max(9), scene_asset_id: idSchema.optional(), style_asset_id: idSchema.optional(), composition_asset_id: idSchema.optional(), scene: z.string().max(4000).default(''), style: z.string().max(4000).default(''), soundscape: z.string().max(2000).default(''), music: z.string().max(2000).default('N/A'), camera: z.string().max(2000).default(''), duration: z.union([z.literal(5), z.literal(8), z.literal(10), z.literal(15), z.literal(20), z.literal(25), z.literal(30), z.literal(45), z.literal(60)]).default(15), resolution: z.enum(['0.4', '0.6', '0.8']).default('0.4'), aspect: z.enum(['16:9', '9:16', '1:1']).default('16:9'), seed_policy: z.enum(['randomize', 'fixed']).default('randomize'), seed: z.number().int().min(0).max(9007199254740991).default(42), continuity_frames: z.union([z.literal(5), z.literal(22), z.literal(39), z.literal(56)]).default(22), continuity_mode: z.enum(['continue', 'guide']).default('continue'), motion_lora: z.enum(['none', 'crash_zoom']).default('none'), motion_lora_strength: z.number().min(0).max(1).default(0.4) }) }, async (args) => {
    let handle;
    try {
      if (args.client_operation_id !== args.workbench_prompt_id) throw new Error('workbench_prompt_id must equal client_operation_id.');
      const source = await getAsset(args.motion_video_id);
      if (source.role !== 'approved' || source.kind !== 'video') throw new Error('RV2V requires an approved Workbench video asset as the motion source.');
      handle = await downloadWorkbenchVideo(args.motion_video_id);
      const info = await videoInfo(handle.file);
      await handle.cleanup();
      handle = undefined;
      const assets = [
        ...args.character_asset_ids.map((id) => ({ slot: 'character', id })),
        ...(args.scene_asset_id ? [{ slot: 'scene', id: args.scene_asset_id }] : []),
        ...(args.style_asset_id ? [{ slot: 'style', id: args.style_asset_id }] : []),
        ...(args.composition_asset_id ? [{ slot: 'composition', id: args.composition_asset_id }] : []),
      ];
      const videoData = {
        assets, character_package_id: '', motion_video_id: args.motion_video_id,
        motion_target: args.motion_target, motion_source_duration: info.duration_seconds,
        motion_lora: args.motion_lora, motion_lora_strength: args.motion_lora_strength,
        prompt: args.prompt, scene: args.scene, style: args.style, camera: args.camera,
        soundscape: args.soundscape, music: args.music, shots: [],
        duration: String(args.duration), aspect: args.aspect, resolution: args.resolution,
        seed_policy: args.seed_policy, seed: args.seed, continuity_frames: args.continuity_frames,
        continuity_mode: args.continuity_mode,
      };
      const { workflow, selected } = await verifiedWorkflow('video', '02-minimax-h3-director-character-consistency.json');
      const submitted = await withGenerationLock(async () => {
        await unloadQwenForGpuJob();
        return await wb('/api/run', { method: 'POST', body: { base: COMFY, workflow, workflow_title: selected.title + ' · RV2V', video_data: videoData, client_operation_id: args.client_operation_id, workbench_prompt_id: args.workbench_prompt_id }, timeoutMs: 900000 });
      });
      await audit({ action: 'submit_motion_video', prompt_id: submitted.prompt_id, motion_video_id: args.motion_video_id, duration: args.duration, motion_target: args.motion_target });
      return textResult({ ...submitted, status: 'submitted', task_type: 'rv2v', source_video: { id: source.id, name: source.name, duration_seconds: info.duration_seconds }, instructions: 'Poll get_job or wait_video_job using this prompt_id. Do not submit a duplicate unless this job is confirmed failed.' });
    } catch (e) { return mcpError(e); }
    finally { if (handle) await handle.cleanup(); }
  });

  server.registerTool('wait_video_job', { description: 'Wait on one existing H3 Workbench job for up to 25 minutes and return its terminal status/output, avoiding rapid get_job polling and keeping Qwen unloaded while H3 uses the GPU. This never submits or cancels a job. Repeat only with the same prompt_id if status is timeout.', inputSchema: z.object({ prompt_id: z.string().uuid(), wait_minutes: z.number().int().min(1).max(25).default(25) }) }, async ({ prompt_id, wait_minutes }) => {
    try {
      await unloadQwenForGpuJob();
      return textResult(await waitForJob(prompt_id, wait_minutes));
    } catch (e) { return mcpError(e); }
  });
  server.registerTool('get_job', { description: 'Read the status and resulting assets for a Workbench generation job. Read-only.', inputSchema: z.object({ prompt_id: z.string().uuid() }) }, async ({ prompt_id }) => {
    try { return textResult(compactJobResult(await wb('/api/job/' + encodeURIComponent(prompt_id) + '?base=' + encodeURIComponent(COMFY)))); } catch (e) { return mcpError(e); }
  });

  server.registerTool('export_approved_video', { description: 'Copy an approved Workbench video asset to the E-drive Deliverables folder. Candidate videos are not promoted or exported by this tool.', inputSchema: z.object({ id: idSchema, filename: z.string().min(1).max(100) }) }, async ({ id, filename }) => {
    try {
      const item = await getAsset(id);
      if (item.kind !== 'video' || item.role !== 'approved' || !String(item.url || '').startsWith('/assets/')) throw new Error('Only approved Workbench videos can be exported as final deliverables.');
      const safe = path.basename(filename).replace(/[^\p{L}\p{N}._ -]/gu, '_').replace(/^\.+|\.+$/g, '');
      if (!safe.toLowerCase().endsWith('.mp4')) throw new Error('Filename must end in .mp4.');
      const targetDir = path.join(DATA_ROOT, 'DirectorWorkspace', 'Deliverables');
      await fs.mkdir(targetDir, { recursive: true });
      let target = path.join(targetDir, safe);
      try { await fs.access(target); target = path.join(targetDir, path.parse(safe).name + '-' + new Date().toISOString().replace(/[:.]/g, '-') + '.mp4'); } catch {}
      const response = await request(WORKBENCH + item.url, { signal: AbortSignal.timeout(120000) });
      if (!response.ok) throw new Error('Failed to download approved video from the Workbench.');
      const bytes = Buffer.from(await response.arrayBuffer());
      if (bytes.length < 1024) throw new Error('Video export was unexpectedly small; file was not written.');
      await fs.writeFile(target, bytes, { flag: 'wx' });
      await audit({ action: 'export_approved_video', asset_id: id, bytes: bytes.length, file: path.basename(target) });
      return textResult({ id, name: item.name, bytes: bytes.length, output_file: target, role: item.role });
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('list_trash', { description: 'List all Workbench assets in the recycle bin. Read-only.', inputSchema: z.object({}) }, async () => {
    try { return textResult(await wb('/api/trash')); } catch (e) { return mcpError(e); }
  });

  server.registerTool('promote_asset', { description: 'Promote a candidate Workbench image or video after visual review and concise QA. No per-asset chat approval quote is required.', inputSchema: z.object({ id: idSchema, name: z.string().min(1).max(160), category: z.string().min(1).max(80), quality_checks: z.object({ identity: z.boolean().optional(), wardrobe_props: z.boolean().optional() }).default({}), validation_summary: z.string().min(12).max(500) }) }, async ({ id, name, category, quality_checks, validation_summary }) => {
    try {
      const item = await getAsset(id);
      if (item.role !== 'candidate' || !['image', 'video'].includes(item.kind)) throw new Error('Only candidate image/video assets can be promoted.');
      const result = await wb('/api/assets/promote', { method: 'POST', body: { id, name, category, quality_checks, validation_summary } });
      await audit({ action: 'promote_asset', asset_id: id, name, category, quality_checks });
      return textResult(result);
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('promote_assets_batch', { description: 'Promote selected candidate Workbench assets after Agent quality checks; no per-asset user acceptance quote is required.', inputSchema: z.object({ ids: z.array(idSchema).min(1).max(100), validation_summary: z.string().min(12).max(500) }) }, async ({ ids, validation_summary }) => {
    try {
      const distinct = [...new Set(ids)]; if (distinct.length !== ids.length) throw new Error('Asset ids must be unique.');
      const { assets = [] } = await wb('/api/assets');
      for (const id of distinct) { const item = assets.find((x) => String(x.id).toLowerCase() === id.toLowerCase()); if (!item || item.role !== 'candidate') throw new Error('Every id must identify a candidate asset: ' + id); }
      const result = await wb('/api/assets/promote-batch', { method: 'POST', body: { ids: distinct } });
      await audit({ action: 'promote_assets_batch', asset_ids: distinct, validation_summary });
      return textResult(result);
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('trash_asset', { description: 'Move a Workbench image/video asset to the recycle bin. This is reversible with restore_asset.', inputSchema: z.object({ id: idSchema }) }, async ({ id }) => {
    try {
      const item = await getAsset(id);
      if (!['candidate', 'approved'].includes(item.role)) throw new Error('Only candidate or approved assets can be moved to the recycle bin.');
      const result = await wb('/api/assets/trash', { method: 'POST', body: { id } });
      await audit({ action: 'trash_asset', asset_id: id, prior_role: item.role });
      return textResult(result);
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('trash_assets_batch', { description: 'Move selected candidate or approved Workbench assets to the recycle bin. This is reversible with restore_asset.', inputSchema: z.object({ ids: z.array(idSchema).min(1).max(100) }) }, async ({ ids }) => {
    try {
      const distinct = [...new Set(ids)]; if (distinct.length !== ids.length) throw new Error('Asset ids must be unique.');
      const { assets = [] } = await wb('/api/assets');
      for (const id of distinct) { const item = assets.find((x) => String(x.id).toLowerCase() === id.toLowerCase()); if (!item || !['candidate', 'approved'].includes(item.role)) throw new Error('Every id must identify a candidate or approved asset: ' + id); }
      const result = await wb('/api/assets/trash-batch', { method: 'POST', body: { ids: distinct } });
      await audit({ action: 'trash_assets_batch', asset_ids: distinct });
      return textResult(result);
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('restore_asset', { description: 'Restore a trashed Workbench asset from the recycle bin.', inputSchema: z.object({ id: idSchema }) }, async ({ id }) => {
    try {
      const { assets = [] } = await wb('/api/trash');
      if (!assets.some((item) => String(item.id).toLowerCase() === id.toLowerCase())) throw new Error('Asset is not in the Workbench recycle bin.');
      const result = await wb('/api/assets/restore', { method: 'POST', body: { id } });
      await audit({ action: 'restore_asset', asset_id: id });
      return textResult(result);
    } catch (e) { return mcpError(e); }
  });
  server.registerTool('preview_asset_video', { description: 'Read and visually inspect a candidate or approved video from the Workbench library by asset id. Returns one extracted frame; does not export or modify the asset.', inputSchema: z.object({ id: idSchema, at_seconds: z.number().min(0).max(600).default(0) }) }, async ({ id, at_seconds }) => {
    let downloaded;
    try {
      downloaded = await downloadWorkbenchVideo(id);
      const info = await videoInfo(downloaded.file);
      if (at_seconds > info.duration_seconds) throw new Error('Frame timestamp exceeds the asset duration.');
      const frame = await previewFrame(downloaded.file, at_seconds);
      await audit({ action: 'preview_asset_video', asset_id: id, at_seconds });
      return { content: [{ type: 'text', text: JSON.stringify({ id, name: downloaded.item.name, role: downloaded.item.role, ...info, preview_at_seconds: at_seconds }) }, { type: 'image', data: frame.toString('base64'), mimeType: 'image/png' }] };
    } catch (e) { return mcpError(e); } finally { if (downloaded) await downloaded.cleanup(); }
  });

  server.registerTool('preview_edit_file', { description: 'Visually inspect an MP4 created by the editing tools in Deliverables/AgentEdits. Read-only.', inputSchema: z.object({ filename: z.string().min(1).max(140), at_seconds: z.number().min(0).max(600).default(0) }) }, async ({ filename, at_seconds }) => {
    try {
      const file = await safeEditInput(filename); const info = await videoInfo(file);
      if (at_seconds > info.duration_seconds) throw new Error('Frame timestamp exceeds the edit duration.');
      const frame = await previewFrame(file, at_seconds);
      return { content: [{ type: 'text', text: JSON.stringify({ filename, ...info, preview_at_seconds: at_seconds }) }, { type: 'image', data: frame.toString('base64'), mimeType: 'image/png' }] };
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('create_edit_timeline', { description: 'Cut and assemble a new timeline from Workbench asset IDs and/or prior AgentEdits MP4 files; accepts a single full-video source with optional trim range. Normalizes to H.264/AAC 1080p24, preserves sources, and writes only to Deliverables/AgentEdits. Pass overwrite:true to replace an existing edit output.', inputSchema: z.object({ output_filename: z.string().min(1).max(140), aspect: z.enum(['16:9', '9:16', '1:1']).default('16:9'), clips: z.array(z.object({ asset_id: idSchema.optional(), filename: z.string().min(1).max(140).optional(), start_seconds: z.number().min(0).max(3600), duration_seconds: z.number().min(0.25).max(120) })).min(1).max(20), trim_start_seconds: z.number().min(0).max(3600).optional(), trim_end_seconds: z.number().min(0).max(3600).optional(), target_resolution: z.enum(['720p', '1080p']).default('1080p'), target_fps: z.literal(24).default(24), target_width: z.number().int().min(640).max(7680).optional(), add_background_silence: z.boolean().default(true), normalize_video: z.boolean().default(true), preserve_source: z.literal(true).default(true), overwrite: z.boolean().default(false) }) }, async (args) => {
    const { output_filename, aspect, clips, overwrite } = args;
    const sources = [];
    let output;
    try {
      const totalSeconds = clips.reduce((sum, clip) => sum + clip.duration_seconds, 0);
      if (totalSeconds > 300) throw new Error('A single edit is limited to 300 seconds.');
      for (const clip of clips) {
        const source = await editSource(clip); sources.push(source);
        const info = await videoInfo(source.file);
        if (clip.start_seconds + clip.duration_seconds > info.duration_seconds + 0.1) throw new Error(`Clip range exceeds source duration: ${source.item.name}`);
        source.info = info;
      }
      if (args.trim_start_seconds !== undefined || args.trim_end_seconds !== undefined) {
        if (clips.length !== 1 || totalSeconds < 0.25) throw new Error('Trim options apply only to a single clip with a positive duration.');
        const start = Math.max(0, Number(args.trim_start_seconds) || 0);
        const end = args.trim_end_seconds === undefined ? totalSeconds : Number(args.trim_end_seconds);
        if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start + 0.1) throw new Error('Trim range must be valid and leave at least 0.1 s.');
      }
      output = path.resolve(EDIT_OUTPUT_DIR, path.basename(output_filename));
      if (!output.startsWith(path.resolve(EDIT_OUTPUT_DIR) + path.sep)) throw new Error('Output is outside the edit output directory.');
      const outputExists = await fs.access(output).then(() => true, () => false);
      if (outputExists && !overwrite) throw new Error('Output already exists; pass overwrite:true to replace it.');
      // Preserve the prior output until a replacement has encoded successfully.
      const { width: outWidth, height: outHeight } = editDimensions({
        aspect, targetResolution: args.target_resolution, targetWidth: args.target_width,
      });
      const fps = 24;
      const ffArgs = ['-filter_complex_threads', '4'];
      for (const source of sources) ffArgs.push('-i', source.file);
      const silence = new Map();
      for (let i = 0; i < clips.length; i++) if (!sources[i].info.has_audio) {
        silence.set(i, clips.length + silence.size);
        ffArgs.push('-f', 'lavfi', '-t', String(clips[i].duration_seconds), '-i', 'anullsrc=channel_layout=stereo:sample_rate=48000');
      }
      const filters = []; const concat = [];
      for (let i = 0; i < clips.length; i++) {
        const c = clips[i];
        filters.push(`[${i}:v:0]trim=start=${c.start_seconds}:duration=${c.duration_seconds},setpts=PTS-STARTPTS,scale=${outWidth}:${outHeight}:force_original_aspect_ratio=decrease,pad=${outWidth}:${outHeight}:(ow-iw)/2:(oh-ih)/2:color=black,fps=${fps},setsar=1,format=yuv420p[v${i}]`);
        const audioSource = sources[i].info.has_audio ? `${i}:a:0` : `${silence.get(i)}:a:0`;
        const audioTrim = sources[i].info.has_audio ? `atrim=start=${c.start_seconds}:duration=${c.duration_seconds}` : `atrim=duration=${c.duration_seconds}`;
        filters.push(`[${audioSource}]${audioTrim},asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a${i}]`);
        concat.push(`[v${i}][a${i}]`);
      }
      filters.push(`${concat.join('')}concat=n=${clips.length}:v=1:a=1[vjoined][aout]`);
      filters.push(`[vjoined]tpad=stop_mode=clone:stop_duration=1,fps=${fps},trim=end_frame=${Math.round(totalSeconds * fps)},setpts=N/(${fps}*TB)[vout]`);
      ffArgs.push('-filter_complex', filters.join(';'), '-map', '[vout]', '-map', '[aout]', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k');
      const result = await encodeEdit(output, ffArgs, { overwrite });
      await audit({ action: 'create_edit_timeline', clips: clips.length, duration: totalSeconds, aspect, output: path.basename(output) });
      return textResult({ clip_count: clips.length, duration_seconds: totalSeconds, aspect, target_width: outWidth, target_height: outHeight, fps, ...result });
    } catch (e) { return mcpError(e); }
    finally { await Promise.all(sources.map((source) => source.cleanup())); }
  });

  server.registerTool('register_edit_video', { description: 'Register a completed AgentEdits MP4 as a candidate video in the Director Workbench library. Reads only from the protected Deliverables/AgentEdits folder, preserves the edit file, and does not promote or overwrite the source.', inputSchema: z.object({ filename: z.string().min(1).max(140), name: z.string().min(1).max(160) }) }, async ({ filename, name }) => {
    try {
      const safe = safeEditFilename(filename);
      const source = await safeEditInput(safe);
      const stat = await fs.stat(source);
      if (stat.size > 39 * 1024 * 1024) throw new Error('Workbench video assets are limited to 40 MiB. Export the final MP4 at 720p or a lower bitrate, then register it again.');
      const { assets = [] } = await wb('/api/assets');
      const existing = assets.find((asset) => asset.source_path === source);
      if (existing) return textResult({ existing: true, asset: shortAsset(existing) });
      const bytes = await fs.readFile(source);
      const result = await wb('/api/assets', { method: 'POST', timeoutMs: 120000, body: {
        data: 'data:video/mp4;base64,' + bytes.toString('base64'),
        filename: safe, kind: 'video', name, role: 'candidate',
        parent: 'director-agent-edit:' + path.parse(safe).name,
        category: 'other', source_path: source, source_group: 'director_agent_final_edit',
        derivation: 'Completed and inspected Director Agent edit; source retained in Deliverables/AgentEdits.'
      }});
      await audit({ action: 'register_edit_video', asset_id: result.asset?.id, source_path: source, bytes: stat.size });
      return textResult(result);
    } catch (e) { return mcpError(e); }
  });

  server.registerTool('replace_video_audio', { description: 'Replace audio on a Workbench candidate/approved video or an AgentEdits MP4 with an audio file in Deliverables. Original video and audio are preserved; new output goes into AgentEdits.', inputSchema: z.object({ asset_id: idSchema.optional(), filename: z.string().min(1).max(140).optional(), audio_filename: z.string().min(1).max(140), output_filename: z.string().min(1).max(140), fade_seconds: z.number().min(0).max(5).default(1) }) }, async ({ asset_id, filename, audio_filename, output_filename, fade_seconds }) => {
    let source;
    let output;
    try {
      if ((typeof asset_id === 'string') === (typeof filename === 'string')) throw new Error('Specify exactly one of asset_id or filename for the video source.');
      source = typeof asset_id === 'string' ? await downloadWorkbenchVideo(asset_id) : { file: await safeEditInput(filename), cleanup: async () => {} };
      const audioName = safeEditFilename(audio_filename, 'audio filename');
      if (!['.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg'].includes(path.extname(audioName).toLowerCase())) throw new Error('Audio must be an MP3, WAV, M4A, AAC, FLAC, or OGG in Deliverables.');
      const audio = path.join(DATA_ROOT, 'DirectorWorkspace', 'Deliverables', audioName);
      const audioStat = await fs.stat(audio); if (!audioStat.isFile() || audioStat.size > 512 * 1024 * 1024) throw new Error('Audio source is missing or exceeds 512 MiB.');
      const info = await videoInfo(source.file);
      if (fade_seconds * 2 >= info.duration_seconds) throw new Error('Fade duration must be less than half the video duration.');
      output = await safeEditOutput(output_filename);
      const fade = fade_seconds ? `,afade=t=in:st=0:d=${fade_seconds},afade=t=out:st=${Math.max(0, info.duration_seconds - fade_seconds)}:d=${fade_seconds}` : '';
      const result = await encodeEdit(output, ['-i', source.file, '-stream_loop', '-1', '-i', audio, '-filter_complex', `[1:a:0]atrim=duration=${info.duration_seconds},asetpts=PTS-STARTPTS${fade}[aout]`, '-map', '0:v:0', '-map', '[aout]', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k', '-shortest']);
      await audit({ action: 'replace_video_audio', asset_id: asset_id || null, source: filename || null, audio: audioName, output: path.basename(output) });
      return textResult({ audio: audioName, duration_seconds: info.duration_seconds, ...result });
    } catch (e) { return mcpError(e); }
    finally { if (source) await source.cleanup(); }
  });
  registerMaterialTools(server,z,materialService,textResult,mcpError);
  return server;
}

const app = express();
app.disable('x-powered-by');
app.use((req, res, next) => {
  activeHttpRequests += 1;
  lifecycle.beginRequest();
  let released = false;
  const release = () => {
    if (released) return;
    released = true;
    activeHttpRequests = Math.max(0, activeHttpRequests - 1);
    lifecycle.endRequest();
  };
  res.once('finish', release);
  res.once('close', release);
  if (req.path.startsWith('/admin/') && !isLoopbackAddress(req.socket.remoteAddress)) {
    return res.status(403).json({ ok: false, error: 'Maintenance endpoints are loopback-only.' });
  }
  next();
});
app.use(express.json({ limit: '20mb' }));
app.use((req, res, next) => {
  if (req.path === '/mcp' && lifecycle.isDraining() && req.method === 'POST') {
    const method = req.body?.method;
    const tool = req.body?.params?.name;
    const readOnlyCall = method === 'tools/list'
      || (method === 'tools/call' && new Set(['status', 'list_workflows', 'get_workflow_definition', 'list_assets', 'preflight_scene_route']).has(tool));
    if (!readOnlyCall) return res.status(503).json({ error: 'Director Bridge is draining and does not accept production calls.' });
  }
  next();
});

function bridgeOperator() { return process.env.USERNAME || process.env.USER || 'local-operator'; }
function maintenanceAuthorized(req, res) {
  if (authorizeMaintenance(req.socket.remoteAddress, req.get(ADMIN_HEADER), ADMIN_TOKEN)) return true;
  void lifecycle.audit('MAINTENANCE_UNAUTHORIZED', 'unknown', req.path,
    { peer: req.socket.remoteAddress || 'unknown' }).catch((error) => console.error('Maintenance audit write failed:', error.message));
  res.status(403).json({ ok: false, error: 'Authorized loopback maintenance token required.' });
  return false;
}
async function bridgePreflight() {
  let workbench;
  try {
    workbench = await wb('/admin/preflight?base=' + encodeURIComponent(COMFY));
    const jobs = workbench.job_reconciliation || {};
    lifecycle.setJobSnapshot(jobs.active_job_ids || [], jobs.unknown_job_ids || []);
  } catch (error) {
    lifecycle.setJobSnapshot([], ['WORKBENCH_STATUS_UNAVAILABLE']);
    workbench = { ok: false, error: String(error?.message || error).slice(0, 500), readiness: 'UNKNOWN' };
  }
  return { ok: true, identity: BRIDGE_IDENTITY, disk_matches_startup: bridgeDiskMatchesStartup(), lifecycle: lifecycle.snapshot(),
    admin_configured: ADMIN_TOKEN.length >= 43,
    active_http_requests: activeHttpRequests,
    active_mcp_sessions: sessions.size,
    active_generation_operations: activeGenerationOperations,
    pending_generation_operations: pendingGenerationOperations,
    workbench };
}

app.get('/health', (_req, res) => res.json({ ok: true, service: 'director-workbench-bridge', lifecycle_state: lifecycle.state }));
app.get('/admin/identity', (_req, res) => res.json({ ...BRIDGE_IDENTITY, disk_matches_startup: bridgeDiskMatchesStartup(), admin_configured: ADMIN_TOKEN.length >= 43, ...lifecycle.snapshot() }));
app.get('/admin/lifecycle', (_req, res) => res.json({ ...lifecycle.snapshot(), active_http_requests: activeHttpRequests,
  active_mcp_sessions: sessions.size, active_generation_operations: activeGenerationOperations,
  pending_generation_operations: pendingGenerationOperations, admin_configured: ADMIN_TOKEN.length >= 43 }));
app.get('/admin/preflight', async (_req, res) => {
  try { res.json(await bridgePreflight()); }
  catch (error) { res.status(503).json({ ok: false, error: String(error?.message || error) }); }
});
app.post('/admin/maintenance', async (req, res) => {
  if (!maintenanceAuthorized(req, res)) return;
  try {
    const result = await lifecycle.beginMaintenance(bridgeOperator(), String(req.body?.reason || '').slice(0, 500));
    res.json({ ok: true, ...result });
  } catch (error) { res.status(400).json({ ok: false, error: String(error?.message || error), ...lifecycle.snapshot() }); }
});
app.post('/admin/safe-to-stop', async (req, res) => {
  if (!maintenanceAuthorized(req, res)) return;
  try {
    const preflight = await bridgePreflight();
    const result = await lifecycle.markSafeToStop(bridgeOperator(), String(req.body?.reason || '').slice(0, 500), {
      acknowledgedUnknownIds: Array.isArray(req.body?.acknowledge_unknown_job_ids) ? req.body.acknowledge_unknown_job_ids : [],
      currentAdminRequests: 1,
    });
    res.json({ ok: true, ...result, preflight });
  } catch (error) { res.status(409).json({ ok: false, error: String(error?.message || error), ...lifecycle.snapshot() }); }
});
app.post('/admin/shutdown', async (req, res) => {
  if (!maintenanceAuthorized(req, res)) return;
  try {
    const result = await lifecycle.requestShutdown(bridgeOperator(), String(req.body?.reason || '').slice(0, 500));
    res.once('finish', () => setTimeout(async () => {
      for (const entry of [...sessions.values()]) {
        try { await entry.transport.close(); } catch {}
      }
      if (httpServer) httpServer.close(async () => { await lifecycle.markStopped(); });
    }, 25));
    res.status(202).json({ ok: true, shutdown: 'scheduled', ...result });
  } catch (error) { res.status(409).json({ ok: false, error: String(error?.message || error), ...lifecycle.snapshot() }); }
});
app.all('/mcp', async (req, res) => {
  const auth = req.headers.authorization || '';
  if (auth !== 'Bearer ' + TOKEN) return res.status(401).json({ error: 'Unauthorized' });
  try {
    const id = req.headers['mcp-session-id'];
    let entry = id ? sessions.get(id) : undefined;
    if (!entry) {
      if (req.method !== 'POST' || req.body?.method !== 'initialize') return res.status(400).json({ error: 'Initialize a new MCP session first.' });
      const server = createMcpServer();
      let transport;
      transport = new StreamableHTTPServerTransport({ sessionIdGenerator: () => randomUUID(), onsessioninitialized: (sessionId) => sessions.set(sessionId, { server, transport }) });
      transport.onclose = () => { if (transport.sessionId) sessions.delete(transport.sessionId); };
      await server.connect(transport);
      entry = { server, transport };
    }
    await entry.transport.handleRequest(req, res, req.body);
  } catch (error) {
    console.error('MCP request failed:', error?.stack || error);
    if (!res.headersSent) res.status(500).json({ error: 'MCP request failed.' });
  }
});
httpServer = app.listen(PORT, HOST, () => console.error('Director bridge listening on ' + HOST + ':' + PORT));
