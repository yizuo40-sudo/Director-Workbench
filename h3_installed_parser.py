"""Installed H3 parser on CPU; no model or sampler."""
from pathlib import Path
import hashlib, importlib, json, sys, types

def parse(request):
    import torch
    root=Path(request['comfy_root']).resolve()
    plugin=root/'custom_nodes/ComfyUI_MiniMaxH3_Director'
    sys.path.insert(0,str(root))
    mm=types.ModuleType('comfy.model_management')
    mm.intermediate_device=lambda:torch.device('cpu')
    mm.intermediate_dtype=lambda:torch.float32
    sys.modules['comfy.model_management']=mm
    for name,path in [('effective_h3',plugin),('effective_h3.director',plugin/'director'),('effective_h3.lib',plugin/'lib')]:
        module=types.ModuleType(name);module.__path__=[str(path)];sys.modules[name]=module
    import folder_paths
    folder_paths.set_input_directory(request['input_directory'])
    overrides=request.get('asset_path_overrides',{})
    original=folder_paths.get_annotated_filepath
    folder_paths.get_annotated_filepath=lambda name,*a,**kw:overrides.get(name) or original(name,*a,**kw)
    module=importlib.import_module('effective_h3.director.plan')
    # Workbench preflight binds approved assets by their verified file paths.
    # The installed H3 plan loader reads imageFile from Comfy's input directory
    # directly, so get_annotated_filepath alone cannot see those paths. Decode
    # the exact override bytes for this CPU-only parser check; generation still
    # receives the separately uploaded, hash-verified files.
    original_load_reference_tensor=module.load_reference_tensor
    def load_reference_tensor_with_overrides(ref):
        image_name=str(ref.get('imageFile') or ref.get('image_file') or ref.get('fileName') or '')
        resolved=overrides.get(image_name)
        if resolved and Path(resolved).is_file():
            import base64
            image_b64=base64.b64encode(Path(resolved).read_bytes()).decode('ascii')
            return original_load_reference_tensor({**ref,'imageFile':'','imageB64':image_b64})
        return original_load_reference_tensor(ref)
    module.load_reference_tensor=load_reference_tensor_with_overrides
    external_i2v=request.get('external_i2v_first_frame')
    external_i2v_witness=None
    if external_i2v:
        from PIL import Image
        import numpy as np
        from effective_h3.director.external_groups import build_plan_from_external_groups, pack_i2v_group
        image_path=Path(external_i2v.get('image_path') or '')
        if not image_path.is_file():
            raise ValueError('I2V external first-frame source file is missing.')
        if hashlib.sha256(image_path.read_bytes()).hexdigest()!=str(external_i2v.get('sha256','')).lower():
            raise ValueError('I2V external first-frame source SHA-256 mismatch.')
        with Image.open(image_path) as im:
            rgb=np.asarray(im.convert('RGB'),dtype=np.float32)/255.0
        frame_tensor=torch.from_numpy(rgb.copy()).unsqueeze(0)
        group=pack_i2v_group(prompt=external_i2v['prompt'],duration_sec=float(external_i2v['duration_sec']),first_frame=frame_tensor)
        plan=build_plan_from_external_groups(
            [group],family='i2v',timeline_data=json.dumps(request['timeline'],ensure_ascii=False),
            task_type=request['defaults']['global_task_type'],global_prompt=request['defaults']['global_prompt'],
            total_frames=request['defaults']['total_frames'],frame_rate=request['defaults']['frame_rate'],
            width=request['defaults']['width'],height=request['defaults']['height'],ref_max_size=request['defaults']['ref_max_size'])
        external_i2v_witness={'file':external_i2v['image_file'],'asset_id':external_i2v['asset_id'],'sha256':external_i2v['sha256'],
                              'shape':list(frame_tensor.shape),'dtype':str(frame_tensor.dtype),
                              'float32_pixels_sha256':hashlib.sha256(frame_tensor.contiguous().float().numpy().tobytes()).hexdigest()}
    else:
        plan=module.build_director_plan(json.dumps(request['timeline'],ensure_ascii=False),**request['defaults'])
    versions={name:hashlib.sha256((plugin/'director'/name).read_bytes()).hexdigest() for name in ['plan.py','gen_timeline.py','segment_continuity.py','executor_core.py','prompt_audit.py']}
    segments=[]
    for segment in plan.segments:
        refs=[{'key':f'ref_image_{r.index}','source_file':r.image_file,'shape':list(r.tensor.shape),'dtype':str(r.tensor.dtype),
               'float32_pixels_sha256':hashlib.sha256(r.tensor.detach().cpu().contiguous().float().numpy().tobytes()).hexdigest()} for r in segment.refs]
        reference_files=[r.image_file for r in segment.refs]
        if external_i2v_witness and segment.task_key=='i2v':
            refs=[{'key':'first_frame','source_file':external_i2v_witness['file'],'asset_id':external_i2v_witness['asset_id'],
                   'sha256':external_i2v_witness['sha256'],'shape':external_i2v_witness['shape'],'dtype':external_i2v_witness['dtype'],
                   'float32_pixels_sha256':external_i2v_witness['float32_pixels_sha256']}]
            reference_files=[external_i2v_witness['file']]
        segments.append({'segment_index':segment.index,'prompt':segment.prompt,'prompt_sha256':hashlib.sha256(segment.prompt.encode('utf-8')).hexdigest(),
                         'reference_files':reference_files,'reference_inputs':refs,'task_key':segment.task_key,
                         'start_frame':segment.start_frame,'end_frame':segment.end_frame,'sample_frames':segment.end_frame-segment.start_frame})
    return {'schema':1,'scope':'installed_parser_cpu_preflight_not_conditioning_or_media_acceptance','plugin_files_sha256':versions,
            'edit_mode':plan.edit_mode,'width':plan.width,'height':plan.height,'fps':plan.frame_rate,'frames':plan.total_frames,
            'continuity_enabled':plan.continuity_enabled,'continuity_overlap_frames':plan.continuity_overlap_frames,'segments':segments,'media_approval':'unknown'}

if __name__=='__main__':
    try: print(json.dumps({'ok':True,'effective':parse(json.load(sys.stdin))},ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({'ok':False,'error':type(exc).__name__+': '+str(exc)},ensure_ascii=False));sys.exit(1)
