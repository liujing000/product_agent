"""电商视频专用资料和镜头计划，不生成影视角色或独立环境素材。"""
import asyncio
import copy
import hashlib
import json
import logging
import math
import re
from pathlib import Path

from config import settings
from core.agents.base_agent import AgentInterface
from core.agents.video_agent import VideoDirectorAgent
from models.config_model import get_model_config
from models.llm_client import LLM
from path_security import resolve_allowed_local_file
from pipelines.tts import generate_edge_tts
from scenarios.commerce_images.agents import ProductBriefAgent
from .media import probe, command

logger = logging.getLogger(__name__)


def signature(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def version_count(data):
    """重试输入中的episodes可能是方案列表；版本数量应取会话参数。"""
    value = data.get('episodes')
    if isinstance(value, list):
        value = (data.get('_session_meta') or {}).get('episodes', len(value) or 1)
    if value is None or value == '':
        value = 1
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).isdigit():
        raise ValueError('视频版本数量无效，请填写1至10的整数')
    count = int(value)
    if not 1 <= count <= 10:
        raise ValueError('视频版本数量必须在1至10之间')
    return count


def video_model(data):
    mode, model = VideoDirectorAgent()._select_video_model(data, data.get('_session_meta') or {})
    required = {'first_frame': 'first_frame_i2v', 'start_end_frame': 'start_end_frame_i2v', 'reference': 'reference_to_video'}.get(mode)
    capabilities = get_model_config(model).get('capabilities') or {}
    if not required or required not in capabilities.get('adapter_ability_types', []):
        raise ValueError('所选视频模型不支持当前生成方式，请在对应的首帧、首尾帧或参考图选项中重新选择')
    resolutions = [str(v).lower() for v in capabilities.get('resolutions', [])]
    if resolutions and str(data.get('video_resolution', '720P')).lower() not in resolutions:
        raise ValueError('所选视频模型不支持当前分辨率，请调整配置；尚未开始生成')
    return mode, model


def duration_budget(target, model):
    limits = get_model_config(model).get('capabilities', {}).get('duration', {})
    low, high = math.ceil(limits.get('min', 3)), math.floor(limits.get('max', 12))
    count = max(math.ceil(target / min(6, high)), math.ceil(target / high))
    if count * low > target:
        raise ValueError('所选视频模型不能组合出目标时长，请调整模型或目标时长')
    base, remainder = divmod(target, count)
    return [base + (i < remainder) for i in range(count)]


def facts_of(data):
    return data.get('brief_values') or data.get('_session_meta', {}).get('brief_values') or {}


class VideoBriefAgent(ProductBriefAgent):
    async def process(self, input_data, intervention=None):
        data = self._merge_session_params(input_data)
        facts = facts_of(data)
        if not str(facts.get('product_name', '')).strip():
            raise ValueError('请填写商品名称，并上传真实商品图片')
        video_model(data)
        for program in ('ffmpeg', 'ffprobe'):
            try:
                await asyncio.to_thread(command, [program, '-version'], 10)
            except (OSError, ValueError) as exc:
                raise ValueError('缺少可用的FFmpeg/FFprobe，请安装后再开始视频制作；尚未调用生成模型') from exc
        if facts.get('subtitles', '显示字幕') == '显示字幕':
            from scenarios.commerce_images.render import font
            font(24)
        result = await super().process(input_data, intervention)
        result['payload'].update(image_workflow=False, commerce_video_workflow=True,
            note='核对商品事实、投放平台、时长、出镜方式及配音。后续只生成镜头实际需要的画面；未提供的功效、价格、优惠和认证不补写。旁白配音需要联网，服务不可用时会在生图前停止。')
        return result


class VideoPlanAgent(AgentInterface):
    async def prepare(self, data, episodes):
        """旁白先合成并测量，超时在付费生视频前停止；按内容缓存，不重复配音。"""
        facts = facts_of(data)
        if not re.fullmatch(r'[a-zA-Z0-9_-]+', str(data['session_id'])):
            raise ValueError('项目ID无效')
        mode, model = video_model(data)
        target = int(re.search(r'\d+', facts.get('duration') or '30').group())
        if target not in (15, 30, 45):
            raise ValueError('目标时长只支持15、30或45秒')
        budgets = duration_budget(target, model)
        count = version_count(data)
        if not isinstance(episodes, list) or len(episodes) != count:
            raise ValueError('视频方案版本数与选择不一致，请重新策划')
        source = self._session_artifact(data, 'script_generation').get('reference_image') or data.get('reference_image')
        source = str(resolve_allowed_local_file(source, [settings.RESULT_DIR]))
        narration_mode = facts.get('audio_mode') or '旁白配音'
        voice = 'zh-CN-XiaoxiaoNeural' if facts.get('voice') == '自然女声' else 'zh-CN-YunjianNeural'
        allowed = '\n'.join(str(v) for k, v in facts.items() if k in ('product_name', 'specifications', 'selling_points', 'audience', 'call_to_action'))
        source_hash = hashlib.sha256(Path(source).read_bytes()).hexdigest()
        for ep_index, episode in enumerate(episodes, 1):
            segments = episode.get('segments', [])
            if len(segments) != len(budgets):
                raise ValueError(f'视频版本{ep_index}需要{len(budgets)}个镜头，不能增删镜头槽位')
            episode.update(episode_number=ep_index, episode_title=str(episode.get('episode_title') or facts.get('product_name'))[:100], total_duration=target)
            for index, (segment, seconds) in enumerate(zip(segments, budgets), 1):
                for field in ('purpose', 'visual_prompt', 'motion', 'narration'):
                    value = segment.get(field, '')
                    if not isinstance(value, str) or len(value) > 1600:
                        raise ValueError('镜头内容格式或长度无效')
                    segment[field] = value.strip()
                if not segment['visual_prompt'] or not segment['purpose'] or not segment['motion']:
                    raise ValueError('每个镜头必须包含表达目的、画面和动作要求')
                copy_text = segment['narration']
                for number in re.findall(r'\d+(?:\.\d+)?', copy_text):
                    if number not in re.findall(r'\d+(?:\.\d+)?', allowed):
                        raise ValueError(f'镜头{index}的旁白含未提供的数字{number}，请修改')
                for claim in ('买一送一', '限时折扣', '全网最低', '国家级', '治愈', '百分百', '认证'):
                    if claim in copy_text and claim not in allowed:
                        raise ValueError(f'镜头{index}含未经提供的宣传信息，请修改旁白')
                actor_text = re.sub(r'(?:不(?:要)?(?:出现|添加|安排|使用|生成)?|无)[^，。；\n]*(?:模特|人物出镜|人物全身|人脸)[^，。；\n]*', '', segment['visual_prompt'])
                if facts.get('video_format', '商品演示，不出镜') != '人物使用展示' and any(
                        word in actor_text for word in ('模特', '人物出镜', '人物全身', '人脸')):
                    raise ValueError('当前选择不出镜，请移除镜头中的出镜人物')
                sid = f'seg_{ep_index:02d}_{index:02d}'
                segment.update(segment_id=sid, segment_number=index, episode_number=ep_index,
                    total_duration=seconds, duration=seconds, location=segment['purpose'],
                    characters=[facts.get('product_name')], reference_image=source,
                    source_signature=source_hash, audio_path='', audio_duration=0)
                frame_mode = segment.get('frame_mode') or ('source' if index == 1 else 'ai')
                if frame_mode not in ('source', 'ai'):
                    raise ValueError('首帧制作方式无效')
                segment['frame_mode'] = frame_mode
                if facts.get('video_format') == '人物使用展示':
                    segment['frame_mode'] = 'ai'
                    if '人物仅作使用演示' not in segment['motion']:
                        segment['motion'] += '。人物仅作使用演示，不要求口型同步，不开口讲台词；声音由后期旁白统一提供。'
                constraint = ('。只参考商品实图中的同一商品，保持轮廓、结构、材质、颜色和标识；'
                    '不虚构背面、内部、功效或包装。完整展示商品，不生成字幕、文字或水印。')
                if constraint not in segment['visual_prompt']:
                    segment['visual_prompt'] += constraint
                if facts.get('video_format') != '人物使用展示' and '不出现人脸、出镜模特或无关人物。' not in segment['visual_prompt']:
                    segment['visual_prompt'] += '不出现人脸、出镜模特或无关人物。'
                if narration_mode == '旁白配音':
                    if not copy_text:
                        raise ValueError(f'镜头{index}缺少旁白，请填写后继续')
                    audio_hash = signature([copy_text, voice, 1.0])
                    audio = Path(settings.RESULT_DIR) / 'video' / str(data['session_id']) / 'audio' / (audio_hash + '.mp3')
                    if not audio.is_file():
                        self._report_progress('配音检查', f'视频版本{ep_index} · 镜头{index}：合成旁白并核对时长', 25)
                        temporary = audio.with_suffix('.tmp.mp3')
                        try:
                            await asyncio.wait_for(generate_edge_tts(copy_text, str(temporary), voice=voice), timeout=45)
                            self._check_cancel()
                            temporary.replace(audio)
                        except Exception as exc:
                            temporary.unlink(missing_ok=True)
                            # 保留可定位的错误类别，不把带签名的服务URL或商品文案写入日志。
                            logger.warning('旁白合成失败：type=%s status=%s', type(exc).__name__, getattr(exc, 'status', None))
                            if getattr(exc, 'status', None) == 403:
                                raise ValueError('配音服务拒绝连接（HTTP 403），请检查配音客户端兼容性或网络后按当前方案重试；尚未调用生图或视频生成') from exc
                            if isinstance(exc, TimeoutError):
                                raise ValueError('配音服务连接或合成超时，请稍后按当前方案重新检查；尚未调用生图或视频生成') from exc
                            raise ValueError('配音服务异常，已停止；尚未调用生图或视频生成，请恢复配音服务后重试') from exc
                    actual = probe(audio)['duration']
                    segment.update(audio_path=str(audio), audio_duration=actual)
                    if actual > seconds - .15:
                        raise ValueError(f'镜头{index}旁白实际{actual:.1f}秒，超过{seconds}秒镜头的可用时长；请缩短旁白后保存，无需重新生图')
                segment['shots'] = [{'shot_number': 1, 'shot_type': '商品展示', 'duration': seconds,
                    'content': segment['motion'], 'visual_prompt': segment['visual_prompt']}]
                self._check_cancel()
        return {'episodes': episodes, 'title': facts.get('product_name'), 'reference_image': source,
            'brief_values': facts, 'commerce_video_workflow': True, 'target_duration': target,
            'video_model': model, 'generation_mode': mode, 'plan_revision': 1,
            'note': '镜头时长由程序分配，旁白已按实际音频时长检查；商品卖点与动作仍需人工确认。'}

    async def process(self, input_data, intervention=None):
        data = self._merge_session_params(input_data)
        previous = self._session_artifact(data, 'character_design')
        if intervention and intervention.get('modified_video_plan') is not None:
            episodes = copy.deepcopy(intervention['modified_video_plan'])
        elif previous.get('episodes') and not intervention:
            episodes = copy.deepcopy(previous['episodes'])
        else:
            facts = facts_of(data)
            _, model = video_model(data)
            target = int(re.search(r'\d+', facts.get('duration') or '30').group())
            budgets = duration_budget(target, model)
            versions = version_count(data)
            prompt = ('你是电商视频策划师。只依据以下商家事实，不补写价格、功效、认证、折扣。'
                '输出JSON：episodes数组，每项含episode_title、segments数组。每镜头包含purpose（表达目的）、'
                'visual_prompt（静态首帧画面，含商品位置、布光与必要道具）、motion（具体动作或运镜）、'
                'narration（口语旁白，按每秒最多3个汉字规划）、frame_mode（source复用原图或ai重新布景）。开头吸引注意，中间展示真实卖点，结尾使用给定行动引导。'
                '尽量复用实图，source镜头必须保留原图环境，只允许平移、推进等运镜，不要求换背景或新增人物。'
                '每个镜头只有一个清楚目的，不能虚构实图未展示的背面、内部、前后效果。'
                '商品演示及痛点对比不出镜时不安排模特，人物使用展示时保持同一人物。'
                '不把单纯换背景当作卖点，不要求生成文字。'
                f'\n版本数：{versions}，每版必须恰好{len(budgets)}个镜头，各镜头秒数：{budgets}。'
                f'\n商家资料：{json.dumps(facts, ensure_ascii=False)}\n补充要求：{data.get("idea", "")}')
            self._report_progress('视频方案', '一次规划完整视频的目的、旁白、镜头和时长', 10)
            response = await asyncio.to_thread(self._cancellable_query, LLM(), prompt, [], self._require_input(data, 'llm_model'))
            text = str(getattr(response, 'content', response))
            try:
                episodes = json.loads(text[text.index('{'):text.rindex('}') + 1])['episodes']
            except (ValueError, KeyError, TypeError):
                raise ValueError('视频方案格式无效，尚未调用生图或视频生成，请重新策划') from None
        try:
            payload = await self.prepare(data, episodes)
        except ValueError as exc:
            # 保留可编辑草稿，不能因配音超时把方案丢掉、迫使用户重新调用LLM。
            payload = {'episodes': episodes, 'commerce_video_workflow': True, 'ready_for_confirmation': False,
                       'validation_errors': [str(exc)]}
        return {'payload': payload, 'stage_completed': payload.get('ready_for_confirmation') is not False, 'requires_intervention': True,
            'invalidate_stages': ['storyboard', 'reference_generation', 'video_generation', 'post_production'] if intervention else []}


class VideoShotAgent(VideoPlanAgent):
    async def process(self, input_data, intervention=None):
        data = self._merge_session_params(input_data)
        plan = self._session_artifact(data, 'character_design')
        episodes = (intervention or {}).get('modified_video_plan', plan.get('episodes'))
        if not episodes:
            raise ValueError('请先确认视频方案')
        episodes = copy.deepcopy(episodes)
        try:
            payload = await self.prepare(data, episodes)
        except ValueError as exc:
            payload = {'episodes': episodes, 'commerce_video_workflow': True, 'ready_for_confirmation': False,
                       'validation_errors': [str(exc)]}
        return {'payload': payload, 'stage_completed': payload.get('ready_for_confirmation') is not False, 'requires_intervention': payload.get('ready_for_confirmation') is False,
            'invalidate_stages': ['reference_generation', 'video_generation', 'post_production'] if intervention else []}
