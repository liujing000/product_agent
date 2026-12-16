"""电商成片交付：完整镜头、准确总时长、统一旁白、字幕与可选原创氛围音。"""
import asyncio
import json
import shutil
import uuid
from pathlib import Path
from PIL import Image, ImageDraw

from config import settings
from core.agents.base_agent import AgentInterface
from models.image_client import ImageClient
from path_security import resolve_allowed_local_file
from scenarios.commerce_images.render import font, wrapped
from scenarios.ecommerce_ad.quality import acceptable, read_review
from .generation import clean_id
from .media import command, probe, subtitle_cues, subtitles_file, ambient_music
from .plan import facts_of, signature


def caption_png(path, text, width, height):
    image = Image.new('RGBA', (width, height))
    draw = ImageDraw.Draw(image)
    face = font(max(22, round(min(width, height)*.037)))
    lines = wrapped(draw, text, face, width*.78)
    line_height = round(face.size*1.5)
    y = round(height*.85)
    for line in lines[:2]:
        x = round((width - draw.textlength(line, font=face))/2)
        draw.text((x, y), line, font=face, fill='white', anchor='lt')
        y += line_height
    image.save(path)


class CommerceVideoEditor(AgentInterface):
    async def process(self, input_data, intervention=None):
        data = self._merge_session_params(input_data)
        sid = clean_id(data['session_id'])
        episodes = self._session_artifact(data, 'storyboard').get('episodes') or []
        clips = {c['id']: c for c in self._session_artifact(data, 'video_generation').get('clips', [])}
        if not episodes:
            raise ValueError('缺少已确认的镜头方案')
        facts = facts_of(data)
        narration = facts.get('audio_mode', '旁白配音') == '旁白配音'
        subtitles = facts.get('subtitles', '显示字幕') == '显示字幕'
        music = facts.get('music') == '轻柔氛围音乐（本地合成）'
        width, height = map(int, ImageClient.resolve_size(data.get('video_ratio', '9:16'), data.get('video_resolution', '720P')).replace('x', '*').split('*'))
        if subtitles:
            font(24)  # 在合成前验证字体，而不是静默丢弃字幕。
        directory = Path(settings.RESULT_DIR) / 'video' / sid / 'output'
        directory.mkdir(parents=True, exist_ok=True)
        outputs = []
        for ep in episodes:
            segments = ep.get('segments') or []
            if not segments:
                raise ValueError('存在没有镜头的视频版本，停止交付')
            selected, audios = [], []
            for seg in segments:
                item = clips.get(seg['segment_id']) or {}
                path = str(resolve_allowed_local_file(item.get('selected'), [settings.RESULT_DIR]))
                if path not in item.get('accepted_versions', []) or not acceptable(read_review(path)):
                    raise ValueError(f"镜头{seg['segment_number']}没有通过视频验收，不能跳过缺失镜头拼成残片")
                meta = await asyncio.to_thread(probe, path)
                if meta['duration'] < seg['total_duration']-.25:
                    raise ValueError('视频镜头实际时长不足，停止交付')
                selected.append(path)
                audio = ''
                if narration:
                    audio = str(resolve_allowed_local_file(seg.get('audio_path'), [settings.RESULT_DIR]))
                    if (await asyncio.to_thread(probe, audio))['duration'] > seg['total_duration']-.1:
                        raise ValueError('旁白超出镜头时长，请回到镜头设计缩短旁白')
                audios.append(audio)
            stamp = signature([segments, selected, audios, facts, width, height])[:16]
            final = directory / f'version_{ep["episode_number"]}_{stamp}.mp4'
            report_file = Path(str(final)+'.delivery.json')
            if final.is_file() and report_file.is_file():
                report = json.loads(report_file.read_text())
            else:
                work = directory / ('.render_' + uuid.uuid4().hex)
                work.mkdir()
                try:
                    self._report_progress('成片交付', f"视频版本{ep['episode_number']}：统一旁白、字幕和镜头时长", 10)
                    normalized = []
                    for index, (seg, source, audio) in enumerate(zip(segments, selected, audios)):
                        self._check_cancel()
                        args = ['ffmpeg', '-v', 'error', '-y', '-i', source]
                        if audio:
                            args += ['-i', audio]
                        else:
                            args += ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
                        caption_height = int(height*.8) if subtitles else height
                        filters = [f'[0:v]scale={width}:{caption_height}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:0:color=0x171717,setsar=1,fps=25[v0]']
                        label = 'v0'
                        cues = subtitle_cues(seg.get('narration', ''), seg.get('audio_duration') or seg['total_duration']) if subtitles else []
                        for cue_index, (start, end, text) in enumerate(cues):
                            png = work / f'caption_{index}_{cue_index}.png'
                            caption_png(png, text, width, height)
                            args += ['-loop', '1', '-i', str(png)]
                            next_label = f'v{cue_index+1}'
                            filters.append(f'[{label}][{cue_index+2}:v]overlay=0:0:enable=\'between(t,{start:.3f},{end:.3f})\'[{next_label}]')
                            label = next_label
                        filters.append('[1:a]aformat=sample_rates=48000:channel_layouts=stereo,apad,loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[a]')
                        piece = work / f'part_{index}.mp4'
                        args += ['-filter_complex', ';'.join(filters), '-map', f'[{label}]', '-map', '[a]', '-t', str(seg['total_duration']),
                                 '-c:v', 'libx264', '-preset', 'fast', '-crf', '22', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-ar', '48000', '-ac', '2', str(piece)]
                        await asyncio.to_thread(command, args)
                        normalized.append(piece)
                        self._report_progress('成片交付', f'镜头合成 {index+1}/{len(segments)}', 15+65*(index+1)/len(segments))
                    # 相对文件名由程序生成，避免concat路径转义和缺片跳过问题。
                    listing = work / 'parts.txt'
                    listing.write_text('\n'.join(f"file '{p.name}'" for p in normalized))
                    joined = work / 'joined.mp4'
                    await asyncio.to_thread(command, ['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '1', '-i', str(listing),
                        '-c', 'copy', '-movflags', '+faststart', str(joined)])
                    target_duration = sum(seg['total_duration'] for seg in segments)
                    if music:
                        bed = work / 'ambient.wav'
                        await asyncio.to_thread(ambient_music, bed, target_duration)
                        mixed = work / 'mixed.mp4'
                        await asyncio.to_thread(command, ['ffmpeg', '-v', 'error', '-y', '-i', str(joined), '-i', str(bed),
                            '-filter_complex', '[1:a]volume=0.35[bg];[0:a][bg]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a]',
                            '-map', '0:v', '-map', '[a]', '-c:v', 'copy', '-c:a', 'aac', '-t', str(target_duration), '-movflags', '+faststart', str(mixed)])
                        joined = mixed
                    media = await asyncio.to_thread(probe, joined)
                    if abs(media['duration']-target_duration) > .3 or media['width'] != width or media['height'] != height or not media['has_audio']:
                        raise ValueError('成片时长、尺寸或音轨检查未通过，已停止交付')
                    self._check_cancel()
                    joined.replace(final)
                    report = {'duration': media['duration'], 'target_duration': target_duration, 'width': width, 'height': height,
                        'shots': len(segments), 'voiceover': narration, 'subtitles': subtitles, 'music': music,
                        'subtitle_alignment': '按镜头实测配音时长分配短句，不是逐字识别对齐',
                        'validation': '所有镜头抽帧验收通过；成片校验完整镜头、总时长、尺寸和音轨',
                        'needs_human_review': True}
                    report_file.write_text(json.dumps(report, ensure_ascii=False))
                    subtitles_file(final.with_suffix('.ass'), segments, width, height)
                finally:
                    shutil.rmtree(work, ignore_errors=True)
            outputs.append({'episode': ep['episode_number'], 'name': ep.get('episode_title'), 'path': str(final),
                            'subtitle_path': str(final.with_suffix('.ass')), 'delivery_report': report})
        self._report_progress('成片交付', '成片已完成技术检查，请播放审核商品、字幕和声音后下载投放', 100)
        return {'payload': {'commerce_video_workflow': True, 'final_videos': outputs, 'final_video': outputs[0]['path'],
                'note': '抽帧验收不能保证视频每一帧都正确，请人工审核后投放。'}, 'stage_completed': True}
