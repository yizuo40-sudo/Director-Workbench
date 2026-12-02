from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "server.py"
HTML = ROOT / "index.html"
STAMP = datetime.now().strftime("%Y%m%d-%H%M%S")

NAV_OLD = '<button data-page="video"><span class="ico">▶</span><span>视频生成台</span></button><button data-page="models">'
NAV_NEW = '<button data-page="video"><span class="ico">▶</span><span>视频生成台</span></button><button data-page="edit"><span class="ico">✂</span><span>剪辑工作台</span></button><button data-page="models">'

PAGES_OLD = "models:['LoRA 与模型','训练模型单独管理，再回流到生成工作流','人物 LoRA 和风格 LoRA 是模型资产；使用前核对其训练基底与视频任务模式。']};"
PAGES_NEW = PAGES_OLD[:-2] + ",edit:['剪辑工作台','从镜头素材搭建新时间线','硬切拼接、对白/配乐、字幕、预览和独立导出；不会覆盖原素材，也不调用 H3 生成。']};"

PANEL = r'''<section class="workspace" id="page-edit">
 <div class="card"><div class="head"><div><h2>新建剪辑项目</h2><p>从工作台资产与《她们在等你》项目素材中选镜头，按源入出点创建硬切时间线。</p></div><span class="badge">FFmpeg 本地处理 · 原素材只读</span></div>
  <div class="note">剪辑只用现有素材。请先核准每段的源入点、源出点和总长，再连接声音与字幕；导出会产生新文件，不改写现有版本。</div>
  <div class="row" style="align-items:flex-end;margin:12px 0"><div class="field" style="flex:2"><label for="edit-search">搜索现有镜头</label><div style="display:flex;gap:6px"><input id="edit-search" value="她们在等你-S" placeholder="名称或资产 ID"><button class="btn" id="edit-search-button" type="button">查找</button></div></div><div class="field" style="flex:1"><label>所选素材片长</label><input id="edit-source-duration" disabled value="—"></div></div>
  <div class="grid" id="edit-source-list"><div class="empty">读取本机素材目录中…</div></div>
  <div class="configrow" style="margin-top:12px"><div class="field"><label for="edit-source-in">源入点（秒）</label><input id="edit-source-in" type="number" min="0" step="0.01" value="0"></div><div class="field"><label for="edit-source-out">源出点（秒）</label><input id="edit-source-out" type="number" min="0.01" step="0.01" placeholder="选择素材后填入片长"></div><div class="field"><label for="edit-clip-label">镜头备注</label><input id="edit-clip-label" placeholder="例如：S01 走廊推进"></div></div>
  <div class="btnrow" style="margin-top:9px"><button class="btn primary" id="edit-add-clip" type="button">加入时间线</button><div class="field" style="max-width:150px"><label for="edit-black-duration">黑场时长（秒）</label><input id="edit-black-duration" type="number" min="0.01" step="0.01" value="0.5"></div><button class="btn" id="edit-add-black" type="button">加入黑场</button></div>
 </div>
 <div class="card"><div class="head"><div><h2>时间线</h2><p>按列表顺序硬切；每段可单独移除后重新加入。</p></div><span class="badge" id="edit-total">总长 0.00 秒 · 0 段</span></div><div id="edit-timeline-list" class="empty">先从素材库加入镜头。</div>
  <div class="configrow" style="margin-top:12px"><div class="field"><label for="edit-project-name">项目名称</label><input id="edit-project-name" value="她们在等你-新重剪"></div><div class="field"><label for="edit-target-duration">目标片长（秒）</label><input id="edit-target-duration" type="number" min="0.1" step="0.01" value="60"></div><div class="field"><label for="edit-output-size">导出规格</label><select id="edit-output-size"><option value="1920x1080">1920×1080 · 24 fps</option><option value="1280x720">1280×720 · 24 fps</option><option value="864x480">864×480 · 24 fps</option></select></div></div>
  <div class="btnrow" style="margin-top:10px"><button class="btn primary" id="edit-create-project" type="button">建立剪辑时间线</button><span class="status" id="edit-status">时间线尚未建立。</span></div>
 </div>
 <div class="card"><div class="head"><div><h2>声音、字幕与画面复核</h2><p>声音/字幕文件使用 Documents\Codex 下的完整路径；预览后再导出。</p></div><span class="badge" id="edit-project-badge">未载入项目</span></div>
  <div class="configrow"><div class="field"><label for="edit-audio-path">音频文件路径</label><input id="edit-audio-path" placeholder="选择本机音频文件路径"></div><div class="field"><label for="edit-audio-mode">音频处理</label><select id="edit-audio-mode"><option value="replace">替换原片音轨</option><option value="mix">与原片音轨混合</option></select></div><div class="field"><label>&nbsp;</label><button class="btn" id="edit-attach-audio" type="button">接入音频</button></div></div>
  <div class="configrow" style="margin-top:8px"><div class="field"><label for="edit-subtitle-path">ASS / SRT 字幕路径</label><input id="edit-subtitle-path" placeholder="选择本机字幕文件路径"></div><div class="field"><label><input id="edit-burn-subtitles" type="checkbox"> 导出时烧录字幕</label><small>不勾选时保留为单独字幕文件。</small></div><div class="field"><label>&nbsp;</label><button class="btn" id="edit-attach-subtitles" type="button">接入字幕</button></div></div>
  <div class="configrow" style="margin-top:8px"><div class="field"><label for="edit-preview-time">时间线预览点（秒）</label><input id="edit-preview-time" type="number" min="0" step="0.01" value="0"></div><div class="field"><label>&nbsp;</label><button class="btn" id="edit-preview-button" type="button">抽帧预览</button></div><div class="field"><label for="edit-crf">画质</label><select id="edit-crf"><option value="18">高</option><option value="20">标准</option><option value="23">压缩优先</option></select></div></div>
  <div class="btnrow" style="margin-top:10px"><button class="btn primary" id="edit-export-button" type="button">导出新 MP4</button><span class="status" id="edit-output-status"></span></div><div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(280px,1fr));margin-top:12px"><div><p class="muted">时间线抽帧</p><img id="edit-preview-image" alt="剪辑预览" style="display:block;width:100%;max-height:420px;object-fit:contain;background:#080a09;border-radius:8px"></div><div><p class="muted">导出预览</p><video id="edit-export-video" controls style="width:100%;max-height:420px;background:#080a09;border-radius:8px"></video></div></div>
 </div>
</section>
'''

SCRIPT = r'''
let editAssets=[],editSelected=null,editClips=[],editProjectId=localStorage.getItem('directorEditProjectId')||'';
function editStatus(text,bad=false){const e=$('#edit-status');if(e){e.textContent=text;e.style.color=bad?'#ff9a9a':''}}
function editOutputStatus(text,bad=false){const e=$('#edit-output-status');if(e){e.textContent=text;e.style.color=bad?'#ff9a9a':''}}
async function loadEditAssets(){const box=$('#edit-source-list');box.innerHTML='<div class="empty">正在检索本机视频素材…</div>';try{const q=encodeURIComponent($('#edit-search').value||'');const r=await fetch('/api/edit/assets?q='+q+'&limit=100');const j=await r.json();if(!r.ok)throw Error(j.error||'素材读取失败');editAssets=j.assets||[];box.innerHTML=editAssets.length?editAssets.map((a,i)=>`<div style="padding:10px;border:1px solid #343b36;border-radius:9px;background:#171b18"><div style="font-size:12px;color:#e2eadf">${escapeHtml(a.name)}</div><small style="display:block;color:#929d93;margin:5px 0">${Number(a.duration||0).toFixed(2)}s · ${a.asset_id?'资产 '+escapeHtml(a.asset_id):'项目文件'} · ${escapeHtml(a.path)}</small><button class="btn" data-edit-source="${i}" type="button">选作当前素材</button></div>`).join(''):'<div class="empty">没有匹配的视频素材。</div>';box.querySelectorAll('[data-edit-source]').forEach(b=>b.onclick=()=>selectEditSource(Number(b.dataset.editSource)));}catch(e){box.innerHTML=`<div class="empty">${escapeHtml(e.message)}</div>`}}
function selectEditSource(i){editSelected=editAssets[i];if(!editSelected)return;$('#edit-source-duration').value=Number(editSelected.duration||0).toFixed(2)+' 秒';$('#edit-source-out').value=Number(editSelected.duration||0).toFixed(2);$('#edit-clip-label').value=editSelected.name||''}
function drawEditTimeline(){const box=$('#edit-timeline-list');let cursor=0;const rows=editClips.map((c,i)=>{const d=c.black?Number(c.duration):Number(c.source_out)-Number(c.source_in);const row=`<div style="display:grid;grid-template-columns:54px 1fr auto;gap:10px;align-items:center;padding:9px;border:1px solid #343b36;border-radius:8px;margin:5px 0"><b>${String(i+1).padStart(2,'0')}</b><span>${escapeHtml(c.label||c.path||'黑场')}<small style="display:block;color:#929d93">成片 ${cursor.toFixed(2)}–${(cursor+d).toFixed(2)}s · ${c.black?'黑场':`源 ${Number(c.source_in).toFixed(2)}–${Number(c.source_out).toFixed(2)}s`}</small></span><button class="btn danger" data-edit-remove="${i}" type="button">移除</button></div>`;cursor+=d;return row});box.className=rows.length?'':'empty';box.innerHTML=rows.join('')||'先从素材库加入镜头。';box.querySelectorAll('[data-edit-remove]').forEach(b=>b.onclick=()=>{editClips.splice(Number(b.dataset.editRemove),1);drawEditTimeline()});$('#edit-total').textContent=`总长 ${cursor.toFixed(2)} 秒 · ${editClips.length} 段`}
function addEditClip(){if(!editSelected)throw Error('请先选择一个视频素材。');const a=Number($('#edit-source-in').value),b=Number($('#edit-source-out').value);if(!Number.isFinite(a)||!Number.isFinite(b)||a<0||b<=a||b>Number(editSelected.duration)+0.02)throw Error('源入出点不在该视频时长范围内。');const c={source_in:a,source_out:b,label:$('#edit-clip-label').value||editSelected.name};if(editSelected.asset_id)c.asset_id=editSelected.asset_id;else c.path=editSelected.path;editClips.push(c);drawEditTimeline()}
async function loadEditProject(id){if(!id)return;try{const r=await fetch('/api/edit/project?project_id='+encodeURIComponent(id));const j=await r.json();if(!r.ok)throw Error(j.error||'项目不存在');const p=j.project;editProjectId=id;editClips=p.clips||[];drawEditTimeline();$('#edit-project-badge').textContent='项目 '+id+' · '+p.duration.toFixed(2)+' 秒';editStatus('已载入剪辑草案。');if(p.audio)$('#edit-audio-path').value=p.audio.path;if(p.subtitles)$('#edit-subtitle-path').value=p.subtitles.path;}catch(e){localStorage.removeItem('directorEditProjectId');editProjectId='';}}
$$('.nav button[data-page="edit"]').forEach(b=>b.addEventListener('click',()=>{loadEditAssets();if(editProjectId)loadEditProject(editProjectId)}));
$('#edit-search-button').onclick=loadEditAssets;$('#edit-search').addEventListener('keydown',e=>{if(e.key==='Enter')loadEditAssets()});$('#edit-add-clip').onclick=()=>{try{addEditClip()}catch(e){editStatus(e.message,true)}};$('#edit-add-black').onclick=()=>{const d=Number($('#edit-black-duration').value);if(!Number.isFinite(d)||d<=0)return editStatus('黑场时长必须大于 0。',true);editClips.push({black:true,duration:d,label:'黑场'});drawEditTimeline()};
$('#edit-create-project').onclick=async()=>{try{const [w,h]=$('#edit-output-size').value.split('x').map(Number);const body={name:$('#edit-project-name').value,clips:editClips,width:w,height:h,fps:24,target_duration:Number($('#edit-target-duration').value)};const j=await jsonReq('/api/edit/project',body);editProjectId=j.project_id;localStorage.setItem('directorEditProjectId',editProjectId);$('#edit-project-badge').textContent='项目 '+editProjectId+' · '+Number(j.duration).toFixed(2)+' 秒';editStatus(`时间线已建立：${j.clip_count} 段 / ${Number(j.duration).toFixed(2)} 秒。`);}catch(e){editStatus(e.message,true)}};
$('#edit-attach-audio').onclick=async()=>{try{if(!editProjectId)throw Error('请先建立时间线。');const j=await jsonReq('/api/edit/audio',{project_id:editProjectId,audio_path:$('#edit-audio-path').value,mode:$('#edit-audio-mode').value});editStatus('音频轨已接入草案：'+j.audio.path)}catch(e){editStatus(e.message,true)}};
$('#edit-attach-subtitles').onclick=async()=>{try{if(!editProjectId)throw Error('请先建立时间线。');const j=await jsonReq('/api/edit/subtitles',{project_id:editProjectId,subtitle_path:$('#edit-subtitle-path').value,burn:$('#edit-burn-subtitles').checked});editStatus('字幕已接入草案：'+j.subtitles.path)}catch(e){editStatus(e.message,true)}};
$('#edit-preview-button').onclick=async()=>{try{if(!editProjectId)throw Error('请先建立时间线。');const r=await fetch('/api/edit/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({project_id:editProjectId,time_seconds:Number($('#edit-preview-time').value)})});if(!r.ok){const j=await r.json();throw Error(j.error||'预览失败')}const url=URL.createObjectURL(await r.blob());$('#edit-preview-image').src=url;editStatus('已生成时间线抽帧预览。')}catch(e){editStatus(e.message,true)}};
$('#edit-export-button').onclick=async()=>{try{if(!editProjectId)throw Error('请先建立时间线。');editOutputStatus('正在本机导出…');const j=await jsonReq('/api/edit/export',{project_id:editProjectId,filename:$('#edit-project-name').value,crf:Number($('#edit-crf').value)});const url='/edit-exports/'+encodeURIComponent(j.export_path.split(/[\\/]/).pop());$('#edit-export-video').src=url;editOutputStatus(`导出完成：${j.export_path} · ${(j.bytes/1024/1024).toFixed(1)} MB`)}catch(e){editOutputStatus(e.message,true)}};
if(editProjectId)loadEditProject(editProjectId);
'''


def main() -> None:
    server_text = SERVER.read_text(encoding="utf-8")
    html = HTML.read_text(encoding="utf-8")
    if 'id="page-edit"' in html:
        print("The editing panel is already installed.")
        return
    if server_text.count("EDIT_ENGINE.call_tool") < 5:
        raise SystemExit("The 8766 editing API routes are not installed yet; refusing to add only the UI.")
    if html.count(NAV_OLD) != 1:
        raise SystemExit("Could not uniquely locate the navigation insertion point.")
    if html.count(PAGES_OLD) != 1:
        raise SystemExit("Could not uniquely locate the navigation metadata.")
    if html.count('<section class="workspace" id="page-video">') != 1:
        raise SystemExit("Could not uniquely locate the video workspace insertion point.")
    shutil.copy2(HTML, HTML.with_name(f"index.html.before-director-edit-{STAMP}.bak"))
    html = html.replace(NAV_OLD, NAV_NEW, 1)
    html = html.replace(PAGES_OLD, PAGES_NEW, 1)
    html = html.replace('<section class="workspace" id="page-video">', PANEL + '\n<section class="workspace" id="page-video">', 1)
    if html.count("let editAssets=[]") != 0:
        raise SystemExit("Editing script marker already exists; refusing duplicate insertion.")
    html = html.replace("</script>", SCRIPT + "\n</script>", 1)
    HTML.write_text(html, encoding="utf-8", newline="\n")
    print("Installed the editing panel in 8766 and backed up the previous index.html.")


if __name__ == "__main__":
    main()
