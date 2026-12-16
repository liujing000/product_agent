"""本地媒体探测、关键帧验收和字幕；失败不启动新的生成任务。"""
import json
import subprocess
from pathlib import Path
from scenarios.ecommerce_ad.quality import query_review


def command(args, timeout=180):
    result = subprocess.run(args, capture_output=True, timeout=timeout)
    if result.returncode:
        # FFmpeg尾部通常是错误原因，避免把长输入或完整内部路径暴露给界面。
        raise ValueError('本地媒体处理失败，请检查FFmpeg、媒体文件及输出权限：' + result.stderr.decode(errors='replace')[-350:])
    return result.stdout


def probe(path):
    result = json.loads(command(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)], 30))
    streams = result.get('streams') or []
    video = next((stream for stream in streams if stream.get('codec_type') == 'video'), {})
    duration = float(result.get('format', {}).get('duration') or video.get('duration') or 0)
    if duration <= 0:
        raise ValueError('媒体时长无效，停止制作')
    return {'duration': duration, 'width': video.get('width', 0), 'height': video.get('height', 0),
            'has_audio': any(stream.get('codec_type') == 'audio' for stream in streams)}


def check_video(path, source, segment, model, directory, ratio, resolution=None):
    meta = probe(path)
    target = segment['total_duration']
    if not meta['width'] or meta['duration'] < target - .25:
        return {'score': 0, 'is_acceptable': False, 'hard_failures': ['视频缺帧或时长不足'], 'issues': ['生成片段短于镜头预算']}
    w, h = (int(x) for x in ratio.split(':'))
    if abs(meta['width'] / meta['height'] - w / h) > .04:
        return {'score': 0, 'is_acceptable': False, 'hard_failures': ['视频比例与选择不一致'], 'issues': []}
    if resolution:
        import re
        expected = int(re.search(r'\d+', resolution).group())
        if min(meta['width'], meta['height']) < expected*.95:
            return {'score': 0, 'is_acceptable': False, 'hard_failures': ['视频分辨率低于所选规格'], 'issues': ['不能通过后期放大冒充所选分辨率']}
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    frames = []
    try:
        for index, fraction in enumerate((.05, .3, .5, .7, .95)):
            image = directory / f'frame_{index}.jpg'
            command(['ffmpeg', '-v', 'error', '-y', '-ss', str(min(target, meta['duration']) * fraction), '-i', str(path),
                     '-frames:v', '1', '-vf', 'scale=768:768:force_original_aspect_ratio=decrease', str(image)], 30)
            frames.append(str(image))
        prompt = ('你是电商视频抽帧验收员。第1张是商品实图，其余5张是同一视频按时间顺序抽取的关键帧。'
            '逐帧对照商品品类、结构、把手、包装、颜色、材质、标识和数量；检查明显变形、穿模、异常肢体、'
            '无关物体、虚构商品或文字水印。商品在运动中被替换或变形必须失败。'
            '只评价这些抽样帧，不声称检查了全部视频或音轨。'
            f'\n镜头目的：{segment.get("purpose")}\n动作：{segment.get("motion")}\n'
            '只输出JSON：score(1-10)、is_acceptable(boolean)、hard_failures(array)、issues(array)。有硬性失败或低于7分不通过。')
        review = query_review(prompt, [str(source)] + frames, model)
        return {**review, 'sampled_frames': 5, 'media': meta, 'review_stage': 'video_keyframes'}
    finally:
        for image in frames:
            Path(image).unlink(missing_ok=True)


def subtitle_cues(text, seconds):
    """短句按字符权重分配到已测量的旁白音频时长，不冒充逐词语音对齐。"""
    import re
    parts = [part.strip() for part in re.split(r'[，。！？；,!?;\n]', text) if part.strip()]
    parts = [part[start:start + 18] for part in parts for start in range(0, len(part), 18)]
    total = sum(len(part) for part in parts) or 1
    current, cues = 0., []
    for part in parts:
        end = current + seconds * len(part) / total
        cues.append((current, end, part))
        current = end
    return cues


def ass_time(seconds):
    seconds = max(0, round(seconds * 100))
    hour, remaining = divmod(seconds, 360000)
    minute, remaining = divmod(remaining, 6000)
    sec, centis = divmod(remaining, 100)
    return f'{hour}:{minute:02}:{sec:02}.{centis:02}'


def subtitles_file(path, segments, width, height):
    size = max(20, round(min(width, height) * .038))
    # 不依赖系统字体名称；字体文件通过fontsdir提供给libass。
    lines = ['[Script Info]', f'PlayResX: {width}', f'PlayResY: {height}', 'WrapStyle: 2',
        '[V4+ Styles]', 'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding',
        f'Style: Default,Noto Sans CJK SC,{size},&H00FFFFFF,&H00FFFFFF,&H90000000,&H90000000,0,0,0,0,100,100,0,0,3,6,0,2,50,50,{round(height*.14)},1',
        '[Events]', 'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
    offset = 0.
    for seg in segments:
        for start, end, text in subtitle_cues(seg.get('narration', ''), seg.get('audio_duration') or seg['total_duration']):
            text = text.replace('\\', '＼').replace('{', '（').replace('}', '）')
            lines.append(f'Dialogue: 0,{ass_time(offset+start)},{ass_time(offset+end)},Default,,0,0,0,,{text}')
        offset += seg['total_duration']
    Path(path).write_text('\n'.join(lines), encoding='utf-8')
    return str(path)


def ambient_music(path, seconds):
    """本地合成低音量和弦氛围，不使用无授权商业音乐。"""
    import array
    import math
    import wave
    rate = 22050
    notes = (130.81, 164.81, 196.00)
    samples = array.array('h', (int(1100 * min(1, t / rate, (seconds * rate - t) / rate) *
        sum(math.sin(2 * math.pi * note * t / rate) for note in notes) / 3) for t in range(int(seconds * rate))))
    with wave.open(str(path), 'wb') as out:
        out.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        out.writeframes(samples.tobytes())
