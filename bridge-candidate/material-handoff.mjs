// Tool glue only: CPU crops, existing Workbench assets/packages and existing audio mixer.
import fs from 'node:fs/promises';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';

const sha = bytes => createHash('sha256').update(bytes).digest('hex');
// Pin tool evidence to actual module bytes, including edits made before a version bump.
export const VERSION = 'material-handoff@1.0.0+' + sha(await fs.readFile(fileURLToPath(import.meta.url))).slice(0,16);
const inside = (root, file) => { const r = path.relative(root, file); return r && !r.startsWith('..') && !path.isAbsolute(r); };
const statuses = ['pass', 'fail', 'unknown'];
const categories = ['face', 'profile', 'fullbody', 'sidebody', 'other'];
function bind(source_sha, context) { return { source_sha, ...context, tool_version: VERSION }; }
function validateContext(c) {
  const keys = ['shot_id', 'script_version', 'board_version', 'predicate_id'];
  if (!c || Object.keys(c).length !== 4 || keys.some(k => typeof c[k] !== 'string' || !c[k].trim() || c[k].length > 120)) throw Error('Complete version context required; use unknown rather than invented values.');
}
function same(a, b) { return JSON.stringify(a) === JSON.stringify(b); }
function equalBinding(a, b) { return Object.keys(b).length === Object.keys(a || {}).length && Object.entries(b).every(([k,v]) => a[k] === v); }

export class MaterialHandoff {
  constructor({wb, getAsset, readImage, runEditor, scratchRoot, deliverables, importRoots, viewedAt, promoteImage, createPackage}) {
    Object.assign(this, {wb, getAsset, readImage, runEditor, scratchRoot, deliverables, importRoots, viewedAt, promoteImage, createPackage});
    this.locks = new Set();
  }
  async locked(id, fn) {
    if (this.locks.has(id)) throw Error('Handoff is already executing; do not duplicate the request.');
    this.locks.add(id); try { return await fn(); } finally { this.locks.delete(id); }
  }
  async save(file, value) {
    const tmp = file + '.tmp';
    await fs.writeFile(tmp, JSON.stringify(value, null, 2), {flag:'wx'});
    await fs.rename(tmp, file);
  }
  async inspect(args) {
    validateContext(args.context);
    const asset=await this.getAsset(args.asset_id);
    if(asset.kind!=='image' || !['candidate','approved'].includes(asset.role))throw Error('Current Workbench image required.');
    const bytes=await this.readImage(asset);
    if(bytes.length>40*1024*1024)throw Error('Image exceeds 40 MiB.');
    return {asset_id:asset.id,binding:bind(sha(bytes),args.context),expected_source_sha:sha(bytes),checks:{identity:'unknown',grid_layout:'unknown'},next_action:'View the source through get_asset_image; confirm a 3x3 layout and map row-major slots explicitly, then split with this SHA.'};
  }
  async split(args) {
    validateContext(args.context);
    if (!/^[a-f0-9]{64}$/.test(args.expected_source_sha)) throw Error('Expected raw image SHA256 required.');
    if (!Array.isArray(args.slots) || args.slots.length !== 9 || new Set(args.slots.map(s => s.slot)).size !== 9 || args.slots.some(s => !/^[a-z][a-z0-9_-]{0,39}$/.test(s.slot) || !categories.includes(s.category))) throw Error('Exactly nine distinct named slots required.');
    if (!args.slots.some(s => s.category === 'face') || !args.slots.some(s => s.category === 'fullbody') || !args.slots.some(s => s.category === 'profile')) throw Error('Map face, fullbody and profile explicitly; no semantic guessing.');
    const asset = await this.getAsset(args.asset_id);
    if (asset.kind !== 'image' || !['candidate','approved'].includes(asset.role)) throw Error('Source must be a current Workbench image.');
    const bytes = await this.readImage(asset);
    if (bytes.length > 40*1024*1024 || sha(bytes) !== args.expected_source_sha) throw Error('Source SHA changed or source exceeds 40 MiB.');
    const intent = {asset_id:asset.id, source_sha:sha(bytes), slots:args.slots, context:args.context,tool_version:VERSION};
    const id = sha(Buffer.from(JSON.stringify(intent)));
    return this.locked(id, async () => {
      const root = path.join(this.scratchRoot, 'grid-'+id);
      await fs.mkdir(root, {recursive:true});
      const manifestPath = path.join(root, 'handoff.json');
      let record;
      try { record = JSON.parse(await fs.readFile(manifestPath,'utf8')); } catch(e) { if (e.code !== 'ENOENT') throw e; }
      if (record && !same(record.intent,intent)) throw Error('Stored handoff differs; reconcile.');
      if (record?.needs_reconciliation) throw Error('Previous write outcome ambiguous; reconcile before retry.');
      if (!record) {
        const input = path.join(root,'source.image');
        await fs.writeFile(input,bytes,{flag:'wx'});
        const probe = await this.runEditor(['-hide_banner','-i',input],{acceptNonzero:true, timeoutMs:15000});
        const videoLine = probe.stderr.split(/\r?\n/).find(l => /Stream #.*Video:/.test(l)) || '';
        const dimensions = videoLine.match(/\b(\d{2,5})x(\d{2,5})\b/);
        if (!dimensions) throw Error('Source image dimensions unavailable.');
        const [width,height] = dimensions.slice(1).map(Number);
        if (width < 96 || height < 96 || width*height > 40_000_000) throw Error('Unsupported image dimensions.');
        record = {handoff_id:id,intent,width,height,binding:bind(sha(bytes),args.context),slots:[],checks:{structure:'unknown',identity:'unknown'},needs_reconciliation:false};
        await this.save(manifestPath,record);
      }
      for (let i=record.slots.length;i<9;i++) {
        const slot = args.slots[i], row = Math.floor(i/3), col = i%3;
        // Floor each boundary independently so no pixels disappear at uneven dimensions.
        const x = Math.floor(col*record.width/3), y = Math.floor(row*record.height/3);
        const w = Math.floor((col+1)*record.width/3)-x, h = Math.floor((row+1)*record.height/3)-y;
        const file = path.join(root,`${i}.png`);
        await this.runEditor(['-v','error','-nostdin','-y','-i',path.join(root,'source.image'),'-vf',`crop=${w}:${h}:${x}:${y}:exact=1`,'-frames:v','1','-pix_fmt','rgb24',file],{timeoutMs:30000});
        const crop = await fs.readFile(file), digest = sha(crop);
        record.needs_reconciliation = true; await this.save(manifestPath,record);
        // Same candidate asset endpoint used by the existing browser crop tool.
        const result = await this.wb('/api/assets',{method:'POST',body:{data:'data:image/png;base64,'+crop.toString('base64'),filename:`grid_${id.slice(0,12)}_${i}.png`,kind:'image',name:`Grid ${slot.slot}`,role:'candidate',category:slot.category,parent:asset.id,derived_from_asset_id:asset.id,derivation:{method:'raw-pixel-3x3-crop',source_asset_id:asset.id,source_sha256:sha(bytes),crop:{x,y,width:w,height:h,source_width:record.width,source_height:record.height},slot:slot.slot,binding:bind(digest,args.context)}}});
        if (!result.asset?.id) throw Error('No asset id returned; reconcile unknown write outcome.');
        record.slots.push({...slot,index:i,row,col,asset_id:result.asset.id,crop:{x,y,width:w,height:h},binding:bind(digest,args.context),identity:'unknown'});
        record.needs_reconciliation = false; await this.save(manifestPath,record);
      }
      record.checks.structure = 'pass'; await this.save(manifestPath,record);
      return {...record,next_action:'Use get_asset_image on each slot, review identity against source; finalize only with bound pass reviews. Crops remain candidates.',package_id:record.package_id || null};
    });
  }
  async finalize(args) {
    validateContext(args.context);
    if (!/^[a-f0-9]{64}$/.test(args.handoff_id)) throw Error('Invalid handoff ID.');
    return this.locked(args.handoff_id, async () => {
      const file = path.join(this.scratchRoot,'grid-'+args.handoff_id,'handoff.json');
      const record = JSON.parse(await fs.readFile(file,'utf8'));
      if (!equalBinding(args.context,record.intent.context) || record.binding.tool_version!==VERSION) throw Error('Current version context/tool differs; prior handoff evidence invalid.');
      if (sha(Buffer.from(JSON.stringify(record.intent))) !== args.handoff_id || record.handoff_id!==args.handoff_id || new Set(record.slots.map(s=>s.asset_id)).size!==9 || record.slots.some((s,i)=>s.slot!==record.intent.slots[i]?.slot || s.category!==record.intent.slots[i]?.category || !equalBinding(s.binding,bind(s.binding.source_sha,record.intent.context)))) throw Error('Stored handoff identity/binding mismatch.');
      if (record.needs_reconciliation || record.slots.length !== 9) throw Error('Incomplete/ambiguous handoff; reconcile.');
      const source = await this.readImage(await this.getAsset(record.intent.asset_id));
      if (sha(source) !== record.intent.source_sha) throw Error('Source changed; prior evidence invalid.');
      if (!Array.isArray(args.reviews) || args.reviews.length !== 9 || new Set(args.reviews.map(r=>r.slot)).size !== 9) throw Error('Nine distinct identity reviews required.');
      // Validate ALL evidence before any promotion or package write.
      for (const slot of record.slots) {
        const review = args.reviews.find(r=>r.slot === slot.slot);
        if (!review || !statuses.includes(review.status) || !equalBinding(review.binding,slot.binding) || typeof review.summary !== 'string' || review.summary.trim().length < 12) throw Error('Missing/stale/invalid identity evidence: '+slot.slot);
        const asset = await this.getAsset(slot.asset_id);
        if (asset.kind !== 'image' || !['candidate','approved'].includes(asset.role) || sha(await this.readImage(asset)) !== slot.binding.source_sha) throw Error('Crop changed; evidence invalid: '+slot.slot);
      }
      const failed = args.reviews.some(r=>r.status === 'fail');
      const unknown = args.reviews.some(r=>r.status === 'unknown');
      if (failed || unknown) return {handoff_id:record.handoff_id,binding:record.binding,checks:{structure:'pass',identity:failed?'fail':'unknown'},package_id:null,accepted:false,reason:'Identity review is not all pass; candidates preserved.'};
      for (const slot of record.slots) {
        const asset = await this.getAsset(slot.asset_id);
        if (asset.role === 'candidate' && Date.now()-this.viewedAt(slot.asset_id) > 30*60000) throw Error('Visually inspect every candidate through get_asset_image before finalize.');
      }
      const name = String(args.name || '').trim();
      if (!name || name.length>80) throw Error('Character name required.');
      if (record.package_id) { if (name!==record.package_name) throw Error('Package already exists under a different name.'); return {...record,reused:true}; }
      // Reuse the old visual-review promotion and character package endpoints, never a new approval system.
      for (const slot of record.slots) {
        const asset = await this.getAsset(slot.asset_id);
        if (asset.role === 'candidate') await this.promoteImage({id:slot.asset_id,name:`${name} ${slot.slot}`.slice(0,80),category:slot.category,review_summary:args.reviews.find(r=>r.slot===slot.slot).summary});
      }
      record.needs_reconciliation=true;await this.save(file,record);
      const result=await this.createPackage({name,reference_asset_ids:record.slots.map(s=>s.asset_id),same_person_confirmed:true});
      const packageId=result.character?.id || result.id;
      if (!packageId) throw Error('No package ID returned; reconcile before retry.');
      record.package_id=packageId;record.package_name=name;record.checks.identity='pass';record.identity_reviews=args.reviews;record.needs_reconciliation=false;
      await this.save(file,record);return {...record,package_result:result};
    });
  }
  async importBgm(args) {
    validateContext(args.context);
    if (args.expected_source_sha!==undefined && !/^[a-f0-9]{64}$/.test(args.expected_source_sha)) throw Error('Expected raw audio SHA256 invalid.');
    if (typeof args.source_path !== 'string' || !path.isAbsolute(args.source_path)) throw Error('Explicit absolute audio path required; no directory scan.');
    const file = await fs.realpath(args.source_path), roots=[];
    for(const r of this.importRoots) { try {roots.push(await fs.realpath(r));} catch(e) {if(e.code!=='ENOENT')throw e;} }
    if (!roots.some(root=>inside(root,file))) throw Error('Source outside allowed imports (uploads, Downloads, Music, AudioLibrary).');
    const ext=path.extname(file).toLowerCase(), formats={'.wav':'wav','.mp3':'mp3','.flac':'flac','.ogg':'ogg'};
    if (!formats[ext]) throw Error('Only WAV/MP3/FLAC/OGG supported in v1.');
    const st=await fs.stat(file);
    if (!st.isFile() || st.size<=0 || st.size>64*1024*1024) throw Error('Source must be nonempty audio <=64 MiB.');
    const bytes=await fs.readFile(file), digest=sha(bytes);
    if (args.expected_source_sha!==undefined && digest !== args.expected_source_sha) throw Error('Audio SHA mismatch.');
    // Forced audio demuxer: never interpret a disguised network/playlist resource.
    const probe=await this.runEditor(['-hide_banner','-f',formats[ext],'-i',file],{acceptNonzero:true,timeoutMs:15000});
    const m=probe.stderr.match(/Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)/);
    const duration=m ? +m[1]*3600 + +m[2]*60 + +m[3] : 0;
    if (!duration || duration>600 || !/Stream #.*Audio:/.test(probe.stderr)) throw Error('Decodable bounded audio (<=600s) required.');
    // Decode once before import; malformed/truncated sources must not be passed to the mixer.
    await this.runEditor(['-v','error','-nostdin','-xerror','-f',formats[ext],'-i',file,'-map','0:a:0','-f','null','-'],{timeoutMs:60000});
    if (sha(await fs.readFile(file))!==digest) throw Error('Audio changed during validation.');
    await fs.mkdir(this.deliverables,{recursive:true});
    const filename=`bgm_${digest}${ext}`, output=path.join(this.deliverables,filename);
    let reused=false;
    try { await fs.writeFile(output,bytes,{flag:'wx'}); } catch(e) { if(e.code!=='EEXIST')throw e; const target=await fs.realpath(output);if(path.dirname(target)!==await fs.realpath(this.deliverables) || sha(await fs.readFile(target))!==digest)throw Error('Existing import differs or escapes output root; preserve and reconcile.');reused=true; }
    return {binding:bind(digest,args.context),audio_filename:filename,source_path:file,output_path:output,audio_sha256:digest,duration_seconds:duration,reused,checks:{transport:'pass',sound_quality:'unknown',usage_rights:'unknown'},media_approval_changed:false,next_tool:'prepare_postproduction_audio',tracks:[{filename,role:'music',start:0,source_in:0,source_out:duration,gain_db:0}],note:'Choose timeline trim and gain explicitly; no looping, padding or quality approval.'};
  }
}

export function registerMaterialTools(server,z,service,textResult,mcpError) {
  const boundError=(e,args)=>{
    const context=Object.fromEntries(['shot_id','script_version','board_version','predicate_id'].map(k=>[k,typeof args.context?.[k]==='string'?args.context[k]:'unknown']));
    return {...textResult({binding:bind('unknown',context),accepted:false,checks:{transport:'fail',quality:'unknown'},error:String(e.message || e)}),isError:true};
  };
  const context=z.object({shot_id:z.string().min(1).max(120),script_version:z.string().min(1).max(120),board_version:z.string().min(1).max(120),predicate_id:z.string().min(1).max(120)}).strict();
  const binding=context.extend({source_sha:z.string().regex(/^[a-f0-9]{64}$/),tool_version:z.literal(VERSION)}).strict();
  const split=z.object({action:z.literal('split'),asset_id:z.string().regex(/^[a-fA-F0-9]{8,32}$/),expected_source_sha:z.string().regex(/^[a-f0-9]{64}$/),context,slots:z.array(z.object({slot:z.string().regex(/^[a-z][a-z0-9_-]{0,39}$/),category:z.enum(categories)}).strict()).length(9)}).strict();
  const inspect=z.object({action:z.literal('inspect'),asset_id:split.shape.asset_id,context}).strict();
  const finalize=z.object({action:z.literal('finalize'),handoff_id:z.string().regex(/^[a-f0-9]{64}$/),context,name:z.string().min(1).max(80),reviews:z.array(z.object({slot:z.string(),status:z.enum(statuses),binding,summary:z.string().min(12).max(500)}).strict()).length(9)}).strict();
  // SDK tools/list only publishes object schemas. Validate the exact per-action object again in dispatch.
  const gridSchema=z.object({action:z.enum(['inspect','split','finalize']),asset_id:split.shape.asset_id.optional(),expected_source_sha:split.shape.expected_source_sha.optional(),context:context.optional(),slots:split.shape.slots.optional(),handoff_id:finalize.shape.handoff_id.optional(),name:finalize.shape.name.optional(),reviews:finalize.shape.reviews.optional()}).strict();
  server.registerTool('handoff_character_grid',{description:'CPU handoff of an existing W01 3x3 image. Read current project context first. inspect requires asset_id/context and returns actual byte SHA; split requires asset_id, expected_source_sha, context and nine row-major slots; finalize requires handoff_id, current context, name and nine bound reviews. Use get_asset_image to review each crop. Unknown/fail never promotes or packages. Context assertions do not independently authenticate project state. Reuses existing character promotion and packaging; no models or H3.',inputSchema:gridSchema},async args=>{try{const parsed=({inspect,split,finalize}[args.action]).parse(args);return textResult(await service[parsed.action](parsed));}catch(e){return boundError(e,args);}});
  server.registerTool('import_bgm_source',{description:'Import one explicitly user-supplied WAV/MP3/FLAC/OGG from allowlisted local roots, compute actual SHA (check expected_source_sha if supplied) and decoding, preserve original bytes, return music track arguments for existing prepare_postproduction_audio. No generation, download, search, sound approval or production DB.',inputSchema:z.object({source_path:z.string().min(1).max(500),expected_source_sha:z.string().regex(/^[a-f0-9]{64}$/).optional(),context}).strict()},async args=>{try{return textResult(await service.importBgm(args));}catch(e){return boundError(e,args);}});
}
