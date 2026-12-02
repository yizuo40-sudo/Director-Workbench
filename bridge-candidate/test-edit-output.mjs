import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { encodeEditPreserving } from './edit-output.mjs';
import { editDimensions } from './edit-dimensions.mjs';
async function fixture(t) {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'director-edit-test-'));
  t.after(() => fs.rm(dir, { recursive: true, force: true }));
  return { dir, target: path.join(dir, 'out.mp4') };
}
const encoder = async args => fs.writeFile(args.at(-1), Buffer.alloc(2048, 8), { flag: 'wx' });
test('existing destination survives collision', async t => {
  const {dir,target} = await fixture(t); await fs.writeFile(target, 'original');
  await assert.rejects(encodeEditPreserving(target, [], encoder));
  assert.equal(await fs.readFile(target, 'utf8'), 'original');
  assert.deepEqual(await fs.readdir(dir), ['out.mp4']);
});
test('encoding failure preserves prior destination including overwrite', async t => {
  const {dir,target} = await fixture(t); await fs.writeFile(target, 'original');
  await assert.rejects(encodeEditPreserving(target, [], async args => {
    await fs.writeFile(args.at(-1), 'partial'); throw Error('encode failed');
  }, {overwrite:true}));
  assert.equal(await fs.readFile(target,'utf8'),'original');
  assert.deepEqual(await fs.readdir(dir),['out.mp4']);
});
test('small output never published', async t => {
  const {dir,target} = await fixture(t);
  await assert.rejects(encodeEditPreserving(target, [], async args => fs.writeFile(args.at(-1),'partial')));
  assert.deepEqual(await fs.readdir(dir),[]);
});
test('fresh output receipt and scratch cleanup', async t => {
  const {dir,target} = await fixture(t);
  assert.deepEqual(await encodeEditPreserving(target,[],encoder),{output_file:target,bytes:2048});
  assert.deepEqual(await fs.readdir(dir),['out.mp4']);
});
test('explicit overwrite only after successful encode', async t => {
  const {target} = await fixture(t); await fs.writeFile(target,'original');
  await encodeEditPreserving(target,[],encoder,{overwrite:true});
  assert.deepEqual(await fs.readFile(target),Buffer.alloc(2048,8));
});
test('concurrent writers preserve winner', async t => {
  const {dir,target} = await fixture(t);
  const results = await Promise.allSettled([encodeEditPreserving(target,[],encoder),encodeEditPreserving(target,[],encoder)]);
  assert.equal(results.filter(x=>x.status==='fulfilled').length,1);
  assert.deepEqual(await fs.readFile(target),Buffer.alloc(2048,8));
  assert.deepEqual(await fs.readdir(dir),['out.mp4']);
});
import { readFileSync } from 'node:fs';
const source = readFileSync(new URL('./server.mjs', import.meta.url),'utf8');
const tool = source.slice(source.indexOf("  server.registerTool('create_edit_timeline'"),source.indexOf("  server.registerTool('register_edit_video'"));
const handlerSource = tool.slice(tool.indexOf('async (args) =>'),tool.lastIndexOf('\n  });'))+'}';
async function handlerFixture(t) {
  const f=await fixture(t);
  const make = new Function('editSource','videoInfo','path','EDIT_OUTPUT_DIR','fs','encodeEdit','editDimensions','audit','textResult','mcpError','return '+handlerSource);
  f.handler = (audit=async()=>{},encoderFn=encoder) => make(
    async()=>({file:'fixture-original',item:{name:'source'},cleanup:async()=>{}}),
    async()=>({duration_seconds:3,has_audio:true}),path,f.dir,fs,
    (target,args,options)=>encodeEditPreserving(target,args,encoderFn,options),editDimensions,audit,x=>x,e=>({error:e.message})
  );
  f.args={output_filename:'out.mp4',aspect:'16:9',clips:[{asset_id:'real',start_seconds:0,duration_seconds:3}],overwrite:false};
  return f;
}
test('actual timeline handler preserves file on preflight collision',async t=>{
 const {target,args,handler}=await handlerFixture(t);await fs.writeFile(target,'original');
 const result=await handler()(args);assert.match(result.error,/Output already exists/);
 assert.equal(await fs.readFile(target,'utf8'),'original');
});
test('actual timeline handler preserves published file after audit failure',async t=>{
 const {target,args,handler}=await handlerFixture(t);
 const result=await handler(async()=>{throw Error('audit unavailable')})(args);
 assert.match(result.error,/audit unavailable/);assert.deepEqual(await fs.readFile(target),Buffer.alloc(2048,8));
});
test('actual timeline handler preserves original on overwrite encode failure',async t=>{
 const {target,args,handler}=await handlerFixture(t);await fs.writeFile(target,'original');
 const result=await handler(async()=>{},async()=>{throw Error('encoding failed')})({...args,overwrite:true});
 assert.match(result.error,/encoding failed/);assert.equal(await fs.readFile(target,'utf8'),'original');
});
