"""逐镜头制作、合格版本隔离及视频验收恢复。"""
import asyncio
import json
import shutil
import uuid
from pathlib import Path

from config import settings
from core.agents.base_agent import AgentInterface
from models.image_client import ImageClient
from models.video_client import VideoClient
from models.config_model import get_max_concurrency, get_model_config
from models.image_seedream import validate_seedream_size
from models.config_model import resolve_provider
from path_security import resolve_allowed_local_file
from scenarios.ecommerce_ad.agents import CommerceReferenceGenerator
from scenarios.ecommerce_ad.quality import acceptable, read_review, save_review, service_failure, discard_generated
from .plan import signature, video_model, facts_of
from .media import check_video


def segments_of(data):
    return [seg for ep in data.get('_session_artifacts', {}).get('storyboard', {}).get('episodes', []) for seg in ep.get('segments', [])]


def clean_id(value):
    import re
    value = str(value)
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', value):
        raise ValueError('项目或镜头ID无效')
    return value


def valid_versions(item):
    versions = []
    for path in item.get('versions', []):
        if Path(path).is_file() and acceptable(read_review(path)):
            resolve_allowed_local_file(path, [settings.RESULT_DIR])
            versions.append(path)
    return versions


def cached_item(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def save_item(path, item):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(item, ensure_ascii=False))
    temporary.replace(path)


def asset_previews(segments, previous, targets, *, video=False):
    """预览只重置本次请求的镜头；其他镜头保留路径、验收结果和提示词。"""
    result = []
    for segment in segments:
        key = segment['segment_id']
        prompt = segment['visual_prompt']
        if video:
            prompt += '\n动作与运镜：' + segment['motion']
        item = {'id': key, 'name': f"镜头{segment['segment_number']} · {segment['purpose']}",
                'episode': segment['episode_number'], 'index': segment['segment_number'],
                'duration': segment['total_duration'], 'description': prompt, 'selected': '',
                'versions': [], 'accepted_versions': [], 'status': 'pending', **previous.get(key, {})}
        if key in targets:
            item.update(selected='', versions=[], accepted_versions=[], status='running')
        result.append(item)
    return result


class VideoFrameAgent(CommerceReferenceGenerator):
    def _next_version_path(self, sid, segment_id):
        target = Path(settings.RESULT_DIR) / 'image' / clean_id(sid) / 'Scenes' / f'{clean_id(segment_id)}_{uuid.uuid4().hex[:8]}.png'
        target.parent.mkdir(parents=True, exist_ok=True)
        return str(target)

    async def process(self, input_data, intervention=None):
        data = self._merge_session_params(input_data)
        sid = clean_id(data['session_id'])
        segments = segments_of(data)
        if not segments:
            raise ValueError('请先确认镜头设计')
        mode, _ = video_model(data)
        source = str(resolve_allowed_local_file(data.get('reference_image') or self._session_artifact(data, 'script_generation').get('reference_image'), [settings.RESULT_DIR]))
        old = {s['id']: s for s in self._session_artifact(data, 'reference_generation').get('scenes', [])}
        forced = set((intervention or {}).get('regenerate_scenes') or [])
        model = self._require_input(data, 'image_it2i_model')
        ratio, resolution = data.get('video_ratio', '9:16'), data.get('video_resolution', '720P')
        needs_ai = any(s.get('frame_mode', 'ai') != 'source' for s in segments) or mode == 'start_end_frame'
        if needs_ai and resolve_provider(model) == 'ark':
            validate_seedream_size(model, ImageClient.resolve_size(ratio, resolution))
        client = ImageClient()
        scenes, count = [], 0
        actor_ref = None
        if forced and facts_of(data).get('video_format') == '人物使用展示':
            first = old.get(segments[0]['segment_id'], {})
            if first.get('selected') in valid_versions(first):
                actor_ref = first['selected']
        async def one(segment):
            nonlocal count, actor_ref
            key = clean_id(segment['segment_id'])
            previous = old.get(key, {})
            if forced and key not in forced:
                return previous or next(item for item in preview if item['id'] == key)
            saved = valid_versions(previous)
            prompt = previous.get('description') if key in forced else None
            prompt = prompt or segment['visual_prompt']
            ai_frame = segment.get('frame_mode') != 'source'
            stamp = signature([prompt, segment.get('frame_mode'), segment['source_signature'], model if ai_frame or mode == 'start_end_frame' else None,
                               ratio if ai_frame else None, resolution if ai_frame else None, mode == 'start_end_frame', actor_ref])
            cache = Path('.video_jobs') / sid / f'{key}_frame_{stamp}.json'
            if key not in forced and previous.get('input_signature') != stamp:
                previous = cached_item(cache) or previous
                saved = valid_versions(previous)
            if key not in forced and previous.get('input_signature') == stamp and previous.get('selected') in saved:
                if mode != 'start_end_frame' or (previous.get('last_frame') and acceptable(read_review(previous['last_frame']))):
                    if facts_of(data).get('video_format') == '人物使用展示' and not actor_ref:
                        actor_ref = previous['selected']
                    return previous
            archived = saved
            saved = []  # 本次失败不能靠自动选中旧版本冒充成功。
            scene = {'id': key, 'name': f"镜头{segment['segment_number']} · {segment['purpose']}", 'episode': segment['episode_number'],
                'index': segment['segment_number'], 'description': prompt, 'versions': saved,
                'accepted_versions': saved, 'selected': '', 'status': 'running', 'input_signature': stamp}
            scene['render_mode'] = 'ai' if ai_frame else 'original'
            scene['historical_versions'] = archived
            try:
                self._check_cancel()
                if segment.get('frame_mode') == 'source':
                    path = str(Path(settings.RESULT_DIR) / 'image' / sid / 'Scenes' / f'{key}_{uuid.uuid4().hex[:8]}_source{Path(source).suffix.lower()}')
                    Path(path).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, path)
                    review = {'score': 10, 'is_acceptable': True, 'hard_failures': [], 'source': 'original_product_photo',
                              'note': '复用商家实图，未调用生图与视觉模型重绘商品'}
                    save_review(path, review)
                else:
                    refs = [source] + ([actor_ref] if actor_ref else [])
                    _, path, review = await asyncio.to_thread(self._generate_one, client, sid, segment, prompt, refs,
                        data.get('style', 'realistic'), model, data.get('image_t2i_model', ''), ratio, resolution,
                        self._require_input(data, 'vlm_model'), str(facts_of(data).get('specifications', '')), '')
                if not path or not acceptable(review):
                    scene.update(status='failed', evaluation=review)
                    return scene
                if facts_of(data).get('video_format') == '人物使用展示' and not actor_ref:
                    actor_ref = path
                scene['last_frame'] = ''
                if mode == 'start_end_frame':
                    end = {**segment, 'segment_id': key + '_end'}
                    prompt = segment['visual_prompt'] + '。这是同一镜头的结束画面，延续首帧商品和人物。动作结束状态：' + segment['motion']
                    _, tail, tail_review = await asyncio.to_thread(self._generate_one, client, sid, end, prompt, [source, path],
                        data.get('style', 'realistic'), model, data.get('image_t2i_model', ''), ratio, resolution, data['vlm_model'], '', '')
                    if not tail or not acceptable(tail_review):
                        scene.update(status='failed', evaluation=tail_review)
                        return scene
                    scene['last_frame'] = tail
                versions = list(dict.fromkeys((archived if previous.get('input_signature') == stamp else []) + [path]))
                scene.update(selected=path, versions=versions, accepted_versions=versions, status='done', evaluation=review)
                save_item(cache, scene)
                return scene
            except Exception as exc:
                self._check_cancel()
                scene.update(status='failed', evaluation=service_failure(str(exc)))
                return scene
            finally:
                count += 1
                self._report_progress('画面确认', f"镜头完成 {count}/{len(segments)}", 10 + 85*count/len(segments),
                    data={'asset_complete': {'type': 'scenes', **scene}})
        preview = asset_previews(segments, old, forced)
        self._report_progress('画面确认', '只制作实际镜头首帧，不预生成独立背景素材', 5,
            data={'assets_preview': {'scenes': preview, 'quality_control': True, 'commerce_video_workflow': True}})
        # 出镜视频先固定人物参考，避免并发时各镜头生成不同人物。
        if facts_of(data).get('video_format') == '人物使用展示':
            for segment in segments:
                scenes.append(await one(segment))
                if not scenes[-1].get('selected'):
                    break
            for segment in segments[len(scenes):]:
                scenes.append({**preview[len(scenes)], 'status': 'pending'})
        else:
            semaphore = asyncio.Semaphore(min(3, get_max_concurrency(model, data.get('enable_concurrency', True))))
            async def limited(segment):
                async with semaphore:
                    return await one(segment)
            scenes = await asyncio.gather(*(limited(segment) for segment in segments))
        ready = all(s.get('selected') for s in scenes)
        return {'payload': {'scenes': scenes, 'quality_control': True, 'commerce_video_workflow': True},
                'stage_completed': ready, 'requires_intervention': not ready,
                'invalidate_stages': ['video_generation', 'post_production']}


class CommerceVideoDirector(AgentInterface):
    async def process(self, input_data, intervention=None):
        data = self._merge_session_params(input_data)
        sid = clean_id(data['session_id'])
        segments = segments_of(data)
        if not segments:
            raise ValueError('缺少镜头设计')
        frames = {s['id']: s for s in self._session_artifact(data, 'reference_generation').get('scenes', [])}
        old = {s['id']: s for s in self._session_artifact(data, 'video_generation').get('clips', [])}
        forced = set((intervention or {}).get('regenerate_clips') or [])
        mode, model = video_model(data)
        ratio, resolution = data.get('video_ratio', '9:16'), data.get('video_resolution', '720P')
        source = str(resolve_allowed_local_file(data.get('reference_image') or self._session_artifact(data, 'script_generation').get('reference_image'), [settings.RESULT_DIR]))
        root = Path(settings.RESULT_DIR) / 'video' / sid
        root.mkdir(parents=True, exist_ok=True)
        # 候选视频不通过公开/code目录暴露，评估服务异常时只恢复评估。
        private = Path('.video_jobs') / sid
        private.mkdir(parents=True, exist_ok=True)
        count = 0
        semaphore = asyncio.Semaphore(min(3, get_max_concurrency(model, data.get('enable_concurrency', True))))
        preview = asset_previews(segments, old, forced, video=True)
        async def one(segment):
            nonlocal count
            key = clean_id(segment['segment_id'])
            previous = old.get(key, {})
            if forced and key not in forced:
                return previous or next(item for item in preview if item['id'] == key)
            versions = valid_versions(previous)
            frame = frames.get(key) or {}
            description = previous.get('description') if key in forced else None
            prompt = description or (segment['visual_prompt'] + '\n动作与运镜：' + segment['motion'])
            constraint = '\n电商商品展示，保持商品完整结构与标识，不虚构功效，不生成文字、字幕、水印；旁白由后期统一配音。'
            if constraint not in prompt:
                prompt += constraint
            stamp = signature([prompt, frame.get('selected'), frame.get('last_frame'), segment['total_duration'], model, mode, ratio, resolution])
            cache = private / f'{key}_accepted_{stamp}.json'
            if key not in forced and previous.get('input_signature') != stamp:
                previous = cached_item(cache) or previous
                versions = valid_versions(previous)
            clip = {'id': key, 'name': f"镜头{segment['segment_number']} · {segment['purpose']}", 'episode': segment['episode_number'],
                    'index': segment['segment_number'], 'duration': segment['total_duration'], 'description': prompt,
                    'versions': versions, 'accepted_versions': versions, 'selected': '', 'status': 'running', 'input_signature': stamp}
            if key not in forced and previous.get('input_signature') == stamp and previous.get('selected') in versions:
                return previous
            approved_history = versions if previous.get('input_signature') == stamp else []
            clip.update(historical_versions=versions, versions=[], accepted_versions=[])
            versions = []
            candidate = private / (key + '_' + stamp + '.mp4')
            async with semaphore:
                try:
                    self._check_cancel()
                    image = str(resolve_allowed_local_file(frame.get('selected'), [settings.RESULT_DIR]))
                    if not acceptable(read_review(image)):
                        raise ValueError('镜头首帧尚未通过验收')
                    tail = None
                    if mode == 'start_end_frame':
                        tail = str(resolve_allowed_local_file(frame.get('last_frame'), [settings.RESULT_DIR]))
                        if not acceptable(read_review(tail)):
                            raise ValueError('该镜头尾帧未通过验收，不能退化为首帧模式')
                    if not candidate.is_file():
                        self._report_progress('视频制作', f"镜头{segment['segment_number']}：提交视频任务", 10)
                        await asyncio.to_thread(VideoClient().generate_video, prompt=prompt, image_path=image,
                            save_path=str(candidate), model=model, duration=segment['total_duration'], video_ratio=ratio,
                            resolution=resolution, sound='off', last_image_path=tail,
                            generate_audio=False if 'native_audio' in get_model_config(model).get('capabilities', {}).get('adapter_ability_types', []) else None,
                            reference_image_paths=[source, image] if mode == 'reference' else None)
                    self._check_cancel()
                    self._report_progress('视频验收', f"镜头{segment['segment_number']}：抽取5帧检查商品与动作", 60)
                    review = await asyncio.to_thread(check_video, candidate, source, segment, self._require_input(data, 'vlm_model'), private / key, ratio, resolution)
                    if not acceptable(review):
                        if not review.get('service_error'):
                            candidate.unlink(missing_ok=True)
                        clip.update(status='failed', evaluation=review, retry_action='review' if review.get('service_error') else 'regenerate')
                        return clip
                    target = root / f'{key}_{uuid.uuid4().hex[:8]}.mp4'
                    candidate.replace(target)
                    save_review(str(target), review)
                    versions = list(dict.fromkeys(approved_history + [str(target)]))
                    clip.update(selected=str(target), status='done', versions=versions, accepted_versions=versions, evaluation=review)
                    save_item(cache, clip)
                    return clip
                except Exception as exc:
                    self._check_cancel()
                    clip.update(status='failed', evaluation=service_failure(str(exc)), retry_action='review' if candidate.is_file() else 'regenerate')
                    return clip
                finally:
                    count += 1
                    self._report_progress('视频制作', f'视频镜头完成 {count}/{len(segments)}', 10+85*count/len(segments),
                        data={'asset_complete': {'type': 'clips', **clip}})
        self._report_progress('视频制作', '按镜头生成并抽帧验收；不自动重生成付费视频', 5,
            data={'assets_preview': {'clips': preview,
                'quality_control': True, 'commerce_video_workflow': True}})
        clips = await asyncio.gather(*(one(seg) for seg in segments))
        ready = all(c.get('selected') for c in clips)
        return {'payload': {'clips': clips, 'quality_control': True, 'commerce_video_workflow': True},
                'stage_completed': ready, 'requires_intervention': not ready, 'invalidate_stages': ['post_production']}
