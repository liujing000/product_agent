"""电商视频新流程：预算、配音失败阻断、复用实图、抽帧恢复和实际FFmpeg成片。"""
import asyncio
import copy
import json
import wave
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from config import settings
from core.orchestrator import WorkflowEngine
from core.scenarios import ScenarioRegistry
from models.llm_client import LLM
from models.video_client import VideoClient
from scenarios.ecommerce_ad.quality import save_review, service_failure
from scenarios.ecommerce_ad.video.plan import VideoPlanAgent, VideoShotAgent, duration_budget
from scenarios.ecommerce_ad.video.generation import VideoFrameAgent, CommerceVideoDirector
from scenarios.ecommerce_ad.video.delivery import CommerceVideoEditor
from scenarios.ecommerce_ad.video.media import command, probe, check_video

PASSED = {'score': 8, 'is_acceptable': True, 'hard_failures': [], 'issues': []}


@pytest.fixture
def video_data(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(settings, 'RESULT_DIR', str(tmp_path / 'code/result'))
    monkeypatch.setattr(settings, 'SESSION_DIR', str(tmp_path / 'sessions'))
    source = Path(settings.RESULT_DIR) / 'source.png'
    source.parent.mkdir(parents=True)
    Image.new('RGB', (320, 180), '#d0c2aa').save(source)
    return {'session_id': 'video_demo', 'reference_image': str(source), 'video_ratio': '16:9', 'video_resolution': '720P',
        'video_generation_mode': 'first_frame', 'video_first_frame_model': 'doubao-seedance-1-0-pro-fast-251015',
        'llm_model': 'deepseek-chat', 'vlm_model': 'qwen3.7-plus', 'image_it2i_model': 'doubao-seedream-4-0-20260415',
        'episodes': 1, 'brief_values': {'product_name': '陶瓷杯', 'specifications': '350ml，陶瓷', 'selling_points': '哑光釉面',
        'duration': '15秒', 'video_format': '商品演示，不出镜', 'audio_mode': '旁白配音', 'subtitles': '显示字幕'},
        '_session_artifacts': {'script_generation': {'reference_image': str(source)}}}


def episode():
    return [{'episode_title': '陶瓷杯的日常', 'segments': [{'purpose': purpose, 'visual_prompt': '实图商品完整居中',
        'motion': '镜头缓慢推进', 'narration': '哑光釉面，日常好用', 'frame_mode': 'source'} for purpose in ['开头展示', '卖点细节', '结尾引导']]}]


async def fake_tts(text, path, **kwargs):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), 'wb') as audio:
        audio.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        audio.writeframes(b'\0\0' * 16000)
    return path


def prepared(data):
    with patch('scenarios.ecommerce_ad.video.plan.generate_edge_tts', side_effect=fake_tts):
        return asyncio.run(VideoPlanAgent().prepare(data, episode()))


def test_video_manifest_and_budgets_are_commerce_specific():
    scenario = ScenarioRegistry().get('ecommerce_ad')
    assert scenario.stages[0].options['commerce_view'] == 'brief'
    assert scenario.stages[1].options['commerce_video_view'] == 'plan'
    assert 'image_t2i_model' not in scenario.required_model_fields()
    assert scenario.ui['reference_image_required']
    for target in (15, 30, 45):
        budgets = duration_budget(target, 'doubao-seedance-1-0-pro-fast-251015')
        assert sum(budgets) == target
        assert all(2 <= seconds <= 12 for seconds in budgets)


def test_one_plan_call_and_shot_stage_reuses_measured_voice(video_data):
    agent = VideoPlanAgent()
    with patch.object(LLM, 'query', return_value=json.dumps({'episodes': episode()})) as llm, patch(
            'scenarios.ecommerce_ad.video.plan.generate_edge_tts', side_effect=fake_tts) as tts:
        plan = asyncio.run(agent.process(video_data))['payload']
        video_data['_session_artifacts']['character_design'] = plan
        shots = asyncio.run(VideoShotAgent().process(video_data))['payload']
    llm.assert_called_once()
    assert tts.call_count == 1  # 三个镜头同一句旁白也只合成一次。
    assert sum(s['total_duration'] for s in shots['episodes'][0]['segments']) == 15
    assert all(s['audio_duration'] == 1 for s in shots['episodes'][0]['segments'])
    assert shots['episodes'][0]['segments'][0]['frame_mode'] == 'source'


def test_tts_failure_keeps_editable_draft_and_blocks_continue(video_data):
    data = copy.deepcopy(video_data)
    with patch.object(LLM, 'query', return_value=json.dumps({'episodes': episode()})), patch(
            'scenarios.ecommerce_ad.video.plan.generate_edge_tts', side_effect=RuntimeError('offline')):
        result = asyncio.run(VideoPlanAgent().process(data))
    assert result['payload']['ready_for_confirmation'] is False
    assert result['payload']['episodes']
    engine = WorkflowEngine()
    engine.create_session('draft', {'scenario': 'ecommerce_ad'})
    state = engine.get_state('draft')
    state.current_stage = 'character_design'
    state.artifacts['character_design'] = result['payload']
    state.status['character_design'] = 'waiting'
    assert asyncio.run(engine.continue_workflow('draft'))['status'] == 'waiting'


def test_unauthorized_numeric_claim_rejected_before_tts(video_data):
    episodes = episode()
    episodes[0]['segments'][0]['narration'] = '保温24小时'
    with patch('scenarios.ecommerce_ad.video.plan.generate_edge_tts') as tts, pytest.raises(ValueError, match='未提供的数字'):
        asyncio.run(VideoPlanAgent().prepare(video_data, episodes))
    tts.assert_not_called()


@pytest.mark.parametrize('error,expected', [
    (type('HandshakeRejected', (RuntimeError,), {'status': 403})(), 'HTTP 403'),
    (TimeoutError(), '超时'),
])
def test_tts_reports_actionable_failure_and_keeps_original_plan(video_data, error, expected):
    with patch.object(LLM, 'query', return_value=json.dumps({'episodes': episode()})), patch(
            'scenarios.ecommerce_ad.video.plan.generate_edge_tts', side_effect=error):
        result = asyncio.run(VideoPlanAgent().process(video_data))
    assert result['payload']['ready_for_confirmation'] is False
    assert expected in result['payload']['validation_errors'][0]
    assert result['payload']['episodes'][0]['segments'][0]['narration'] == '哑光釉面，日常好用'


def test_real_intervention_input_does_not_treat_plan_list_as_version_count(video_data):
    engine = WorkflowEngine()
    engine.create_session('video_demo', {**video_data, 'scenario': 'ecommerce_ad'})
    state = engine.get_state('video_demo')
    state.artifacts['script_generation'] = {'reference_image': video_data['reference_image']}
    state.artifacts['character_design'] = {'episodes': episode(), 'commerce_video_workflow': True,
        'ready_for_confirmation': False, 'validation_errors': ['配音连接失败']}
    modifications = {'modified_video_plan': copy.deepcopy(state.artifacts['character_design']['episodes'])}
    _, inputs = engine.prepare_intervention_execution('video_demo', 'character_design', modifications)
    assert isinstance(inputs['episodes'], list)  # 与实际路由收到的数据完全一致。
    with patch.object(LLM, 'query', side_effect=AssertionError('重试现有方案不能重新策划')), patch(
            'scenarios.ecommerce_ad.video.plan.generate_edge_tts', side_effect=fake_tts):
        result = asyncio.run(engine.execute_stage(state, 'character_design', inputs, intervention=modifications))
    assert result['stage_completed']
    assert len(result['payload']['episodes']) == 1
    assert not result['payload'].get('validation_errors')


def test_overlong_voice_keeps_measured_duration_visible_in_editable_draft(video_data):
    with patch.object(LLM, 'query', return_value=json.dumps({'episodes': episode()})), patch(
            'scenarios.ecommerce_ad.video.plan.generate_edge_tts', side_effect=fake_tts), patch(
            'scenarios.ecommerce_ad.video.plan.probe', return_value={'duration': 5.4}):
        result = asyncio.run(VideoPlanAgent().process(video_data))
    assert result['payload']['ready_for_confirmation'] is False
    segment = result['payload']['episodes'][0]['segments'][0]
    assert segment['audio_duration'] == 5.4
    assert Path(segment['audio_path']).is_file()


def test_simple_frames_reuse_source_without_image_or_vlm(video_data):
    plan = prepared(video_data)
    video_data['_session_artifacts']['storyboard'] = plan
    with patch('models.image_client.ImageClient.generate_image', side_effect=AssertionError('不应生图')), patch(
            'scenarios.ecommerce_ad.quality.query_review', side_effect=AssertionError('不应评估上传原图')):
        frames = asyncio.run(VideoFrameAgent().process(video_data))['payload']['scenes']
    assert len(frames) == 3
    assert all(s['selected'] for s in frames)
    assert all(Path(s['selected']).read_bytes() == Path(video_data['reference_image']).read_bytes() for s in frames)


def make_clip(path, seconds=2):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    command(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=beige:s=320x180:r=25',
        '-t', str(seconds), '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(path)])


def test_video_review_service_failure_resumes_without_regeneration(video_data):
    plan = prepared(video_data)
    plan['episodes'][0]['segments'] = plan['episodes'][0]['segments'][:1]
    plan['episodes'][0]['segments'][0]['total_duration'] = 2
    video_data['_session_artifacts']['storyboard'] = plan
    frames = asyncio.run(VideoFrameAgent().process(video_data))['payload']
    video_data['_session_artifacts']['reference_generation'] = frames
    def generate(**kwargs):
        make_clip(kwargs['save_path'])
    with patch.object(VideoClient, 'generate_video', side_effect=generate) as client, patch(
            'scenarios.ecommerce_ad.video.generation.check_video', side_effect=[service_failure('offline'), PASSED]):
        first = asyncio.run(CommerceVideoDirector().process(video_data))
        assert not first['stage_completed']
        video_data['_session_artifacts']['video_generation'] = first['payload']
        second = asyncio.run(CommerceVideoDirector().process(video_data, {'regenerate_clips': ['seg_01_01']}))
    client.assert_called_once()
    assert second['stage_completed']
    assert second['payload']['clips'][0]['selected']


def test_keyframe_review_compares_product_and_five_frames(video_data, tmp_path):
    video = tmp_path / 'sample.mp4'
    make_clip(video)
    segment = {'total_duration': 2, 'purpose': '商品展示', 'motion': '推进'}
    with patch('scenarios.ecommerce_ad.video.media.query_review', return_value=PASSED) as vlm:
        review = check_video(video, video_data['reference_image'], segment, 'vision', tmp_path / 'frames', '16:9')
    assert len(vlm.call_args.args[1]) == 6
    assert review['sampled_frames'] == 5
    assert not list((tmp_path / 'frames').glob('*.jpg'))
    low_resolution = check_video(video, video_data['reference_image'], segment, 'vision', tmp_path/'frames', '16:9', '720P')
    assert not low_resolution['is_acceptable']
    assert '分辨率' in low_resolution['hard_failures'][0]


def test_real_delivery_has_exact_duration_audio_subtitles_and_music(video_data, tmp_path):
    plan = prepared(video_data)
    clips = []
    for index, seg in enumerate(plan['episodes'][0]['segments']):
        seg['total_duration'] = 2
        path = Path(settings.RESULT_DIR) / f'clip{index}.mp4'
        make_clip(path)
        save_review(str(path), PASSED)
        clips.append({'id': seg['segment_id'], 'selected': str(path), 'accepted_versions': [str(path)]})
    video_data['brief_values']['music'] = '轻柔氛围音乐（本地合成）'
    video_data['_session_artifacts'].update(storyboard=plan, video_generation={'clips': clips})
    result = asyncio.run(CommerceVideoEditor().process(video_data))
    video = result['payload']['final_videos'][0]
    actual = probe(video['path'])
    assert abs(actual['duration'] - 6) < .3
    assert (actual['width'], actual['height']) == (1280, 720)
    assert actual['has_audio']
    assert Path(video['subtitle_path']).is_file()
    assert video['delivery_report']['subtitles']
    assert video['delivery_report']['music']
    # 同一成片可直接恢复，不重新合成或配音。
    with patch('scenarios.ecommerce_ad.video.delivery.command', side_effect=AssertionError('不应重复合成')):
        assert asyncio.run(CommerceVideoEditor().process(video_data))['stage_completed']
    video_data['_session_artifacts']['video_generation']['clips'].pop()
    with pytest.raises(ValueError):
        asyncio.run(CommerceVideoEditor().process(video_data))


def test_new_six_stage_engine_completes_without_asset_pre_generation(video_data):
    from models.image_client import ImageClient
    engine = WorkflowEngine()
    engine.create_session('video_demo', {**video_data, 'scenario': 'ecommerce_ad'})
    state = engine.get_state('video_demo')
    def generate(**kwargs):
        make_clip(kwargs['save_path'], kwargs['duration'])
    async def run():
        for stage in state.stage_ids:
            _, inputs = engine.prepare_stage_execution('video_demo', stage, {})
            result = await engine.execute_stage(state, stage, inputs)
            assert result['stage_completed'], (stage, result['payload'])
            confirmation = await engine.continue_workflow('video_demo')
            assert confirmation['status'] in ('ready', 'completed')
    with patch.object(LLM, 'query', return_value=json.dumps({'episodes': episode()})) as llm, patch(
            'scenarios.ecommerce_ad.video.plan.generate_edge_tts', side_effect=fake_tts), patch.object(
            ImageClient, 'generate_image', side_effect=AssertionError('简单镜头不应提前生图')), patch.object(
            VideoClient, 'generate_video', side_effect=generate) as video, patch(
            'scenarios.ecommerce_ad.video.generation.check_video', return_value=PASSED):
        asyncio.run(run())
    llm.assert_called_once()
    assert video.call_count == 3
    assert all(value == 'completed' for value in state.status.values())
    final = state.artifacts['post_production']['final_video']
    assert abs(probe(final)['duration'] - 15) < .3


def test_first_last_mode_requires_real_accepted_tail_and_single_retry_scope(video_data):
    plan = prepared(video_data)
    video_data.update(video_generation_mode='start_end_frame', video_start_end_model='wan2.7-i2v')
    video_data['_session_artifacts']['storyboard'] = plan
    calls = []
    def generate(client, sid, segment, prompt, refs, *args):
        calls.append(segment['segment_id'])
        path = Path(settings.RESULT_DIR) / (segment['segment_id'] + '_tail.png')
        Image.new('RGB', (320, 180), '#ddd').save(path)
        save_review(str(path), PASSED)
        return segment['segment_id'], str(path), PASSED
    with patch.object(VideoFrameAgent, '_generate_one', side_effect=generate):
        first = asyncio.run(VideoFrameAgent().process(video_data))
        assert all(Path(s['last_frame']).is_file() for s in first['payload']['scenes'])
        video_data['_session_artifacts']['reference_generation'] = first['payload']
        calls.clear()
        asyncio.run(VideoFrameAgent().process(video_data, {'regenerate_scenes': ['seg_01_02']}))
    assert calls == ['seg_01_02_end']


def test_sequential_single_clip_retries_keep_other_results_during_progress_and_after_reload(video_data):
    """真实编排回调会写 assets_preview；只测 Agent 返回值会漏掉整组覆盖。"""
    plan = prepared(video_data)
    video_data['_session_artifacts']['storyboard'] = plan
    frames = asyncio.run(VideoFrameAgent().process(video_data))['payload']
    engine = WorkflowEngine()
    engine.create_session('video_demo', {**{k: v for k, v in video_data.items() if not k.startswith('_')}, 'scenario': 'ecommerce_ad'})
    state = engine.get_state('video_demo')
    state.current_stage = 'video_generation'
    state.artifacts.update(script_generation=video_data['_session_artifacts']['script_generation'],
                           character_design=plan, storyboard=plan, reference_generation=frames)
    snapshots = []
    def progress(*args):
        snapshots.append(copy.deepcopy(state.artifacts.get('video_generation', {})))
    def generate(**kwargs):
        Path(kwargs['save_path']).write_bytes(b'accepted-video')
    async def retry(key):
        _, inputs = engine.prepare_intervention_execution('video_demo', 'video_generation', {'regenerate_clips': [key]})
        await engine.execute_stage(state, 'video_generation', inputs,
            intervention={'regenerate_clips': [key]}, progress_callback=progress)
    with patch.object(VideoClient, 'generate_video', side_effect=generate) as client, patch(
            'scenarios.ecommerce_ad.video.generation.check_video', return_value=PASSED):
        asyncio.run(retry('seg_01_01'))
        first = copy.deepcopy(state.artifacts['video_generation']['clips'][0])
        assert first['selected'] and first['description']
        snapshots.clear()
        asyncio.run(retry('seg_01_02'))
    assert client.call_count == 2
    assert all(next(c for c in s['clips'] if c['id'] == first['id']) == first for s in snapshots)
    clips = state.artifacts['video_generation']['clips']
    assert clips[0] == first and clips[1]['selected'] and not clips[2]['selected']
    assert state.status['video_generation'] == 'waiting'
    stored = json.loads((Path(settings.SESSION_DIR) / 'video_demo.json').read_text())
    assert stored['artifacts']['video_generation']['clips'][0] == first
    assert clips[2]['status'] == 'pending' and clips[2]['description'] and clips[2]['duration'] == 5


def test_concurrent_single_clip_progress_keeps_both_completed_results(video_data):
    import threading
    plan = prepared(video_data)
    video_data['_session_artifacts']['storyboard'] = plan
    frames = asyncio.run(VideoFrameAgent().process(video_data))['payload']
    engine = WorkflowEngine()
    engine.create_session('video_demo', {**{k: v for k, v in video_data.items() if not k.startswith('_')}, 'scenario': 'ecommerce_ad'})
    state = engine.get_state('video_demo')
    state.current_stage = 'video_generation'
    state.artifacts.update(script_generation=video_data['_session_artifacts']['script_generation'],
                           character_design=plan, storyboard=plan, reference_generation=frames)
    both_started = threading.Barrier(2, timeout=5)
    def generate(**kwargs):
        both_started.wait()
        Path(kwargs['save_path']).write_bytes(b'accepted-video')
    async def retry(key):
        _, inputs = engine.prepare_intervention_execution('video_demo', 'video_generation', {'regenerate_clips': [key]})
        await engine.execute_stage(state, 'video_generation', inputs,
            intervention={'regenerate_clips': [key]}, progress_callback=lambda *args: None)
    async def run():
        await asyncio.gather(retry('seg_01_01'), retry('seg_01_02'))
    with patch.object(VideoClient, 'generate_video', side_effect=generate) as client, patch(
            'scenarios.ecommerce_ad.video.generation.check_video', return_value=PASSED):
        asyncio.run(run())
    clips = state.artifacts['video_generation']['clips']
    assert client.call_count == 2
    assert [c['id'] for c in clips] == ['seg_01_01', 'seg_01_02', 'seg_01_03']
    assert all(c['selected'] and c['status'] == 'done' for c in clips[:2])
    assert clips[2]['status'] == 'pending'


def test_single_frame_retry_preserves_other_accepted_frames(video_data):
    plan = prepared(video_data)
    video_data['_session_artifacts']['storyboard'] = plan
    frames = asyncio.run(VideoFrameAgent().process(video_data))['payload']
    engine = WorkflowEngine()
    engine.create_session('video_demo', {**{k: v for k, v in video_data.items() if not k.startswith('_')}, 'scenario': 'ecommerce_ad'})
    state = engine.get_state('video_demo')
    state.current_stage = 'reference_generation'
    state.artifacts.update(script_generation=video_data['_session_artifacts']['script_generation'],
                           character_design=plan, storyboard=plan, reference_generation=frames)
    before = copy.deepcopy(frames['scenes'])
    snapshots = []
    _, inputs = engine.prepare_intervention_execution('video_demo', 'reference_generation', {'regenerate_scenes': ['seg_01_02']})
    asyncio.run(engine.execute_stage(state, 'reference_generation', inputs,
        intervention={'regenerate_scenes': ['seg_01_02']},
        progress_callback=lambda *args: snapshots.append(copy.deepcopy(state.artifacts['reference_generation']))))
    assert all(s['scenes'][0] == before[0] and s['scenes'][2] == before[2] for s in snapshots)
    after = state.artifacts['reference_generation']['scenes']
    assert after[0] == before[0] and after[2] == before[2]
    assert after[1]['selected'] != before[1]['selected']


def test_quality_control_rejects_unaccepted_video_selection(video_data):
    engine = WorkflowEngine()
    engine.create_session('video_gate', {'scenario': 'ecommerce_ad'})
    state = engine.get_state('video_gate')
    state.current_stage = 'video_generation'
    state.status['video_generation'] = 'waiting'
    state.artifacts['video_generation'] = {'quality_control': True, 'clips': [
        {'id': 'clip', 'selected': 'bad.mp4', 'versions': ['bad.mp4'], 'accepted_versions': []}]}
    assert asyncio.run(engine.continue_workflow('video_gate'))['status'] == 'waiting'
    assert state.artifacts['video_generation']['clips'][0]['selected'] == ''


def test_editing_video_prompt_invalidates_old_clip_and_delivery(video_data):
    engine = WorkflowEngine()
    engine.create_session('edit_video', {'scenario': 'ecommerce_ad'})
    state = engine.get_state('edit_video')
    state.artifacts['video_generation'] = {'quality_control': True, 'clips': [
        {'id': 'seg_01_01', 'description': '旧镜头', 'selected': 'old.mp4', 'versions': ['old.mp4'], 'accepted_versions': ['old.mp4']}]}
    state.artifacts['post_production'] = {'final_video': 'old_final.mp4'}
    state.status['video_generation'] = state.status['post_production'] = 'completed'
    engine.update_artifact('edit_video', 'video_generation', {'seg_01_01': {'description': '新动作'}})
    assert not state.artifacts['video_generation']['clips'][0]['selected']
    assert state.status['post_production'] == 'pending'
    assert 'post_production' not in state.artifacts


def test_voice_only_edit_reuses_accepted_frames_and_videos(video_data):
    plan = prepared(video_data)
    plan['episodes'][0]['segments'] = plan['episodes'][0]['segments'][:1]
    plan['episodes'][0]['segments'][0]['total_duration'] = 2
    video_data['_session_artifacts']['storyboard'] = plan
    frames = asyncio.run(VideoFrameAgent().process(video_data))['payload']
    video_data['_session_artifacts']['reference_generation'] = frames
    def generate(**kwargs):
        make_clip(kwargs['save_path'])
    with patch.object(VideoClient, 'generate_video', side_effect=generate) as client, patch(
            'scenarios.ecommerce_ad.video.generation.check_video', return_value=PASSED):
        first = asyncio.run(CommerceVideoDirector().process(video_data))
        assert first['stage_completed']
        video_data['_session_artifacts'].pop('reference_generation')
        plan['episodes'][0]['segments'][0]['narration'] = '新的旁白'
        refreshed = asyncio.run(VideoFrameAgent().process(video_data))['payload']
        assert refreshed['scenes'][0]['selected'] == frames['scenes'][0]['selected']
        video_data['_session_artifacts']['reference_generation'] = refreshed
        again = asyncio.run(CommerceVideoDirector().process(video_data))
        assert again['payload']['clips'][0]['selected'] == first['payload']['clips'][0]['selected']
    client.assert_called_once()
