"""百炼视频能力路由和官方输入协议；不调用真实付费接口。"""
import base64
import io
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image

from models.config_model import list_api_models, resolve_provider
from models.video_dashscope import DashscopeVideoClient


def available(ability):
    return {r['model'] for r in list_api_models('video', [ability], verified_only=True)}


def test_bailian_models_only_appear_in_compatible_modes():
    assert {'happyhorse-1.1-i2v', 'wan3.0-video'} <= available('first_frame_i2v')
    assert {'happyhorse-1.1-r2v', 'wan3.0-video'} <= available('reference_to_video')
    assert 'wan3.0-video' in available('start_end_frame_i2v')
    assert 'happyhorse-1.1-i2v' not in available('start_end_frame_i2v')
    assert 'happyhorse-1.1-t2v' in available('text_to_video')
    assert 'happyhorse-1.1-t2v' not in available('first_frame_i2v')
    assert 'happyhorse-1.0-video-edit' in available('video_editing')
    assert 'happyhorse-1.0-video-edit' not in available('first_frame_i2v')
    for model in ('happyhorse-1.1-i2v', 'happyhorse-1.1-r2v', 'happyhorse-1.1-t2v', 'wan3.0-video', 'happyhorse-1.0-video-edit'):
        assert resolve_provider(model) == 'dashscope'


@pytest.fixture
def picture(tmp_path):
    path = tmp_path / 'product.png'
    Image.new('RGB', (640, 360), '#a89888').save(path)
    return str(path)


def request(model, image=None, **kwargs):
    return DashscopeVideoClient(api_key='test-key')._modern_video_kwargs(
        model, '展示商品', image, 5, '720P', '9:16', **kwargs)


def test_happyhorse_i2v_preserves_product_and_requested_ratio_without_unsupported_parameters(picture):
    payload = request('happyhorse-1.1-i2v', picture, prompt_extend=True, negative_prompt='无文字', audio=False)
    assert set(payload) == {'model', 'prompt', 'media', 'duration', 'resolution', 'watermark'}
    url = payload['media'][0]['url']
    with Image.open(io.BytesIO(base64.b64decode(url.split(',', 1)[1]))) as image:
        assert image.width / image.height == pytest.approx(9 / 16, abs=.002)
        assert image.getpixel((image.width // 2, image.height // 2)) == (168, 152, 136)


def test_happyhorse_text_model_rejects_product_reference(picture):
    with pytest.raises(ValueError, match='文生视频模型不接受'):
        request('happyhorse-1.1-t2v', picture)
    payload = request('happyhorse-1.1-t2v')
    assert 'media' not in payload
    assert payload['ratio'] == '9:16'


def test_happyhorse_reference_model_deduplicates_only_images(picture):
    payload = request('happyhorse-1.1-r2v', picture, reference_image_paths=[picture, picture])
    assert len(payload['media']) == 1
    assert payload['media'][0]['type'] == 'reference_image'
    with pytest.raises(ValueError, match='仅接受'):
        request('happyhorse-1.1-r2v', picture, reference_video_paths=['video.mp4'])


def test_wan3_first_last_and_reference_modes_use_distinct_media(picture):
    payload = request('wan3.0-video', picture, last_image_path=picture, audio=False)
    assert [m['type'] for m in payload['media']] == ['first_frame', 'last_frame']
    assert payload['audio'] is False
    payload = request('wan3.0-video', picture, reference_image_paths=[picture], reference_audio_path='voice.wav')
    assert [m['type'] for m in payload['media']] == ['reference_image', 'reference_audio']
    with pytest.raises(ValueError, match='不能混用'):
        request('wan3.0-video', picture, reference_image_paths=[picture], last_image_path=picture)


def test_edit_requires_video_and_omits_duration_and_ratio(picture):
    with pytest.raises(ValueError, match='需要上传已有视频'):
        request('happyhorse-1.0-video-edit', picture)
    payload = request('happyhorse-1.0-video-edit', picture, first_clip_path='existing.mp4')
    assert [m['type'] for m in payload['media']] == ['video', 'reference_image']
    assert 'duration' not in payload and 'ratio' not in payload


def test_modern_model_submission_and_selected_resolution(tmp_path, picture):
    client = DashscopeVideoClient(api_key='test-key')
    response = SimpleNamespace(status_code=200, output={'video_url': 'https://example.invalid/result.mp4'})
    download = SimpleNamespace(status_code=200, iter_content=lambda chunk_size: [b'video'])
    with patch('models.video_dashscope.VideoSynthesis.call', return_value=response) as submit, patch(
            'models.video_dashscope.requests.get', return_value=download):
        client.generate_video('展示商品', picture, str(tmp_path / 'result.mp4'), model='wan3.0-video',
                              duration=5, video_ratio='9:16', resolution='720P', audio=False)
    assert submit.call_args.kwargs['resolution'] == '720P'
    assert submit.call_args.kwargs['media'][0]['type'] == 'first_frame'
    assert 'img_url' not in submit.call_args.kwargs
    submit.assert_called_once()


def test_submit_timeout_does_not_create_another_task(tmp_path, picture):
    import requests
    with patch('models.video_dashscope.VideoSynthesis.call', side_effect=requests.Timeout('timeout')) as submit:
        with pytest.raises(requests.Timeout):
            DashscopeVideoClient(api_key='test-key').generate_video('商品', picture, str(tmp_path/'out.mp4'), model='wan3.0-video')
    submit.assert_called_once()
