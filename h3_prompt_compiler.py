"""R2V prompt structure checks. These checks do not certify media quality."""
import re

H3_SECTIONS = tuple(x + ':' for x in ('subject_definitions', 'summary', 'retention_analysis', 'detailed_description', 'overall_soundscape', 'non_diegetic_music'))
CJK = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]')
HEAD = re.compile(r'(?m)^(subject_definitions|summary|retention_analysis|detailed_description|overall_soundscape|non_diegetic_music):[ \t]*')
BANS = re.compile(r'\b(?:no\s+\w|(?:do|must|should|shall)\s+not\s+|don.t\s+|without\s+(?:subtitles?|watermarks?|logos?))', re.I)

def sections(prompt):
    matches = list(HEAD.finditer(prompt))
    if [m.group(0).strip() for m in matches] != list(H3_SECTIONS):
        raise ValueError('R2V 必须按顺序填写六个区段，不能缺失或重复。')
    if prompt[:matches[0].start()].strip():
        raise ValueError('R2V 提示词必须从 subject_definitions 开始。')
    result = {m.group(1): prompt[m.end():matches[i+1].start() if i+1<len(matches) else len(prompt)].strip() for i,m in enumerate(matches)}
    for key, value in result.items():
        if not value: raise ValueError(f'R2V 区段 {key} 不能为空。')
    return result

def language_check(value, field, *, visible_text=False, dialogue=False):
    """Allow CJK only in explicit dialogue or contextual on-screen double quotes."""
    masked = value
    if dialogue:
        if value.count('<d>') != value.count('</d>'):
            raise ValueError(f'{field}: 对白标签未闭合。')
        for match in re.finditer(r'<d>(.*?)</d>', value, re.S):
            if not re.fullmatch(r'\[[A-Za-z][A-Za-z -]*\]\s+[^<>]+', match.group(1)):
                raise ValueError(f'{field}: 对白必须为 <d>[Language] 原话</d>。')
            preceding = value[max(0,match.start()-400):match.start()]
            if not re.search(r'\(S\d+(?:,S\d+)*\)', preceding):
                raise ValueError(f'{field}: 对白前缺少说话人 ID。')
        masked = re.sub(r'<d>.*?</d>', '', masked, flags=re.S)
        if '<d>' in masked or '</d>' in masked:
            raise ValueError(f'{field}: 对白标签不能嵌套或错位。')
    if visible_text:
        def remove_text(m):
            context = masked[max(0,m.start()-100):m.start()]
            if not re.search(r'\b(?:reading|reads|text|label|sign|screen|display|banner|inscription)\b', context, re.I):
                if CJK.search(m.group(0)):
                    raise ValueError(f'{field}: 引号里的中文需要明确的画面文字位置；不能用引号隐藏中文指令。')
                return m.group(0)
            return ''
        masked = re.sub(r'"[^"\n]*"', remove_text, masked)
    if CJK.search(masked):
        raise ValueError(f'{field}: 视觉和声音描述须用英文；中文仅保留在显式对白或画面文字内。请补齐英文制作字段，勿重复补拍。')
    return masked

def render_dialogue(lines):
    if not isinstance(lines,list): raise ValueError('dialogue_lines 必须是列表。')
    result = []
    for line in lines:
        if not isinstance(line,dict): raise ValueError('对白行格式错误。')
        speaker, identity, delivery, language, text = (str(line.get(k,'')).strip() for k in ('speaker_id','speaker_en','delivery_en','language','text'))
        if not re.fullmatch(r'S[1-9]\d*',speaker) or not identity or not delivery or not re.fullmatch(r'[A-Za-z][A-Za-z -]*',language) or not text or any(x in text for x in '<>\n\r'):
            raise ValueError('对白需显式填写 speaker_id、speaker_en、delivery_en、language、text；语言标签需另行实测。')
        language_check(identity+' '+delivery,'dialogue speaker')
        verb = 'says in an off-screen voiceover' if line.get('voiceover') is True else 'says'
        tail = ' The on-screen character\'s lips remain closed.' if line.get('voiceover') is True else ''
        result.append(f'{identity} ({speaker}), {delivery}, {verb}, <d>[{language}] {text}</d>.{tail}')
    return ' '.join(result)

def validate_h3_prompt(prompt: str, reference_count: int) -> set[int]:
    fields = sections(prompt)
    if 'integrated_multimodal_description:' in prompt: raise ValueError('不能混用 base 和 R2V 格式。')
    for key,value in fields.items():
        masked = language_check(value,key,visible_text=key=='detailed_description',dialogue=key=='detailed_description')
        if BANS.search(masked): raise ValueError(f'{key}: 请将否定禁令改成具体可见/可听的正向描述；审核禁令保留在元数据中。')
        if key in ('overall_soundscape','non_diegetic_music') and ('<d>' in value or re.search(r'\b(?:spoken .*dialogue|says[, :]|speech:)',value,re.I)):
            raise ValueError(f'{key}: 对白应放在对应镜头的 dialogue_lines 中。')
    numbers = {int(v) for v in re.findall(r'<Picture\s+(\d+)>',prompt)}
    if numbers != set(range(1, reference_count+1)):
        raise ValueError('H3 参考图编号须与本次上传图片一一对应，不能漏写或越界。')
    return numbers

def prompt_diagnostics(prompt, reference_count):
    validate_h3_prompt(prompt, reference_count)
    fields = sections(prompt)
    count = len(re.findall(r'\b[A-Za-z]+(?:[-\'][A-Za-z]+)*\b', fields['detailed_description']))
    warnings = []
    if not 350 <= count <= 500: warnings.append('详细正文超出通常建议的 350–500 英文词；核对动作、构图、环境和声音完整度，勿为凑字数虚构剧情。对白密集/编辑任务可按内容调整。')
    for key,limit in [('overall_soundscape',4),('non_diegetic_music',3)]:
        if fields[key] != 'N/A' and len(re.findall(r'[.!?](?:\s|$)',fields[key])) > limit: warnings.append(f'{key} 句数超过通常建议，请检查是否混入对白或重复描述。')
    return {'mode':'r2v','sections':list(fields),'detailed_english_word_count':count,'warnings':warnings,'language_tag_audio_validation':'not established by syntax checks','scope':'compiled planner input; runtime conditioning audit is separate; media quality unknown'}
