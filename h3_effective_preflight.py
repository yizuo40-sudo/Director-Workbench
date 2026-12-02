"""Reject shadow planes and capabilities ignored by the installed parser."""
from pathlib import Path
import hashlib,json,os,subprocess
ROOT=Path(__file__).resolve().parent
import os
PORTABLE=Path(os.environ.get('DIRECTOR_COMFY_HOME', str(Path(__file__).resolve().parent / 'runtime' / 'ComfyUI_windows_portable'))).expanduser()
RUNTIME=Path(os.environ.get('DIRECTOR_COMFY_RUNTIME', str(ROOT / 'data' / 'comfy'))).expanduser()

def reject_shadowed_settings(timeline,node_prompt=''):
    shared=timeline.get('global') or {}
    if timeline.get('editMode')=='segment':
        if shared.get('commonEnabled'): raise ValueError('完整分段提示词必须关闭commonEnabled；未提交生成。')
        if node_prompt or shared.get('prompt') or any(shared.get(k) for k in ('refs','refAudios','refVideos')):
            raise ValueError('分段模式未生效的全局提示词/参考层必须为空；请重新编译，未提交生成。')
        for segment in timeline.get('segments') or []:
            if not str(segment.get('prompt','')).strip(): raise ValueError('分段提示词为空；禁止静默回退到全局提示词。')
    elif timeline.get('editMode')=='global':
        if node_prompt and node_prompt!=shared.get('prompt',''): raise ValueError('节点与时间线全局提示词冲突；未提交生成。')
        for segment in timeline.get('segments') or []:
            if segment.get('prompt') and segment['prompt']!=shared.get('prompt',''): raise ValueError('未生效分段提示词与全局提示词冲突。')
            if segment.get('refs') and segment['refs']!=shared.get('refs',[]): raise ValueError('未生效分段参考与全局参考冲突。')
    else: raise ValueError('必须明确指定global或segment模式。')

def installed_preflight(timeline,*,asset_root=None,node_prompt=''):
    reject_shadowed_settings(timeline,node_prompt)
    overrides={}
    if asset_root is not None:
        asset_root=Path(asset_root).resolve()
        for entry in timeline.get('selectionManifest',[]):
            path=(asset_root/entry['file']).resolve()
            if not path.is_relative_to(asset_root) or not path.is_file(): raise ValueError('预检素材路径无效。')
            if hashlib.sha256(path.read_bytes()).hexdigest()!=entry['sha256']: raise ValueError('预检素材哈希变化。')
            overrides[entry['comfy_filename']]=str(path)
    # ComfyUI was launched without --input-directory, so it uses the portable
    # install's default input folder. After upload, the second preflight must
    # inspect that same folder rather than the launcher's separate runtime tree.
    refs=[]
    refs.extend((timeline.get('global') or {}).get('refs') or [])
    for segment in timeline.get('segments') or []:
        refs.extend(segment.get('refs') or [])
    candidates=[PORTABLE/'ComfyUI'/'input',RUNTIME/'input']
    input_directory=None
    if asset_root is not None:
        input_directory=next((p for p in candidates if p.is_dir()),candidates[0])
    elif refs:
        for candidate in candidates:
            if all((candidate/str(r.get('subfolder') or '')/str(r.get('imageFile') or r.get('image_file') or r.get('fileName') or '')).is_file() for r in refs):
                input_directory=candidate
                break
        if input_directory is None:
            missing=[str(r.get('imageFile') or r.get('image_file') or r.get('fileName') or '') for r in refs]
            raise ValueError('上传后的参考图不在 ComfyUI 实际 input 目录；未提交生成：'+', '.join(missing))
    else:
        input_directory=next((p for p in candidates if p.is_dir()),candidates[0])
    request={'timeline':timeline,'comfy_root':str(PORTABLE/'ComfyUI'),'input_directory':str(input_directory),'asset_path_overrides':overrides,
             'defaults':{'global_task_type':timeline['global']['taskType'],'global_prompt':node_prompt,'total_frames':timeline['totalFrames'],
                         'frame_rate':timeline['frameRate'],'width':timeline['width'],'height':timeline['height'],'ref_max_size':timeline['refMaxSize']}}
    if timeline.get('requestedSettings',{}).get('task_type')=='i2v':
        frame=timeline.get('i2vFirstFrame') or {}
        row=next((x for x in timeline.get('selectionManifest',[]) if x.get('slot')=='i2v_first_frame'),None)
        if not row or not frame.get('comfy_filename'):
            raise ValueError('I2V 首帧来源记录缺失，未提交生成。')
        source_path=overrides.get(frame['comfy_filename']) or str((input_directory/str(frame['comfy_filename'])).resolve())
        if not Path(source_path).is_file():
            raise ValueError('I2V 首帧尚未出现在 ComfyUI 实际 input 目录；未提交生成。')
        request['external_i2v_first_frame']={'image_path':source_path,
            'image_file':frame['comfy_filename'],'asset_id':frame['asset_id'],'sha256':frame['sha256'],
            'duration_sec':timeline['requestedSettings']['planned_duration_seconds'],
            'prompt':(timeline.get('segments') or [{}])[0].get('prompt','')}
    env=dict(os.environ,PYTHONIOENCODING='utf-8',PYTHONUTF8='1',CUDA_VISIBLE_DEVICES='-1')
    result=subprocess.run([str(PORTABLE/'python_embeded/python.exe'),'-X','utf8',str(ROOT/'h3_installed_parser.py')],
                          input=json.dumps(request,ensure_ascii=False),capture_output=True,text=True,encoding='utf-8',env=env,timeout=90,
                          creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    try: response=json.loads(result.stdout)
    except Exception as exc: raise ValueError('安装版解析器预检无有效回执；未提交生成。') from exc
    if result.returncode or not response.get('ok'): raise ValueError('安装版解析器拒绝：'+str(response.get('error','unknown')))
    effective=response['effective']
    requested=(timeline.get('output') or {}).get('continuityEnabled',False)
    if requested and not effective['continuity_enabled']:
        raise ValueError('请求了段间连续性，但安装版解析器未启用；单段无需交接，请明确关闭。未提交生成。')
    if any(effective[k]!=timeline[v] for k,v in [('width','width'),('height','height'),('fps','frameRate'),('frames','totalFrames')]):
        raise ValueError('安装版解析器生效画布/帧数与请求不一致。')
    expected=timeline.get('segments') or []
    if len(effective['segments'])!=len(expected): raise ValueError('安装版解析器生效分段数量与请求不一致。')
    for row,segment in zip(effective['segments'],expected):
        source=segment if timeline['editMode']=='segment' else timeline['global']
        expected_refs=([timeline['i2vFirstFrame']['comfy_filename']] if timeline.get('requestedSettings',{}).get('task_type')=='i2v' else [r['imageFile'] for r in source.get('refs',[])])
        if row['prompt']!=source['prompt'] or row['reference_files']!=expected_refs:
            raise ValueError('安装版解析器生效提示词/参考与请求不一致。')
        if row['start_frame']!=segment['start'] or row['sample_frames']!=segment['length']:
            raise ValueError('安装版解析器生效片段范围与请求不一致。')
    return effective
