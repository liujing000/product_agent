"""Pro Fast 下拉可选性及 Ark 提交协议；不消耗真实视频额度。"""
from unittest.mock import patch

from models.config_model import list_api_models, resolve_provider
from models.video_seedance import SeedanceVideoClient


MODEL = 'doubao-seedance-1-0-pro-fast-251015'


def test_pro_fast_available_for_first_frame_only():
    records = list_api_models('video', ['first_frame_i2v'], verified_only=True)
    assert any(record['model'] == MODEL for record in records)
    assert resolve_provider(MODEL) == 'ark'
    for ability in ('start_end_frame_i2v', 'reference_to_video', 'native_audio'):
        assert not any(record['model'] == MODEL for record in list_api_models('video', [ability], verified_only=True))


def test_pro_fast_submits_selected_model_and_resolution_without_null_audio(tmp_path):
    source = tmp_path / 'product.png'
    source.write_bytes(b'fake-image')
    client = SeedanceVideoClient(api_key='test-key', base_url='https://example.invalid/api/v3')
    with patch('models.video_seedance.requests.post') as post:
        post.return_value.ok = True
        post.return_value.json.return_value = {'id': 'task-test'}
        task = client._submit_task('展示商品', str(source), MODEL, 5, ratio='9:16', resolution='720p',
                                   seed=None, watermark=False, generate_audio=None)
    payload = post.call_args.kwargs['json']
    assert task == 'task-test'
    assert payload['model'] == MODEL
    assert payload['resolution'] == '720p'
    assert payload['ratio'] == '9:16'
    assert payload['duration'] == 5
    assert payload['content'][1]['role'] == 'first_frame'
    assert payload['watermark'] is False
    assert 'generate_audio' not in payload
    assert 'seed' not in payload


def test_seedance_download_failure_resumes_same_paid_task(tmp_path, monkeypatch):
    import requests
    monkeypatch.chdir(tmp_path)
    source = tmp_path / 'product.png'
    source.write_bytes(b'image')
    client = SeedanceVideoClient(api_key='test-key')
    with patch.object(client, '_submit_task', return_value='existing-task') as submit, patch.object(
            client, '_poll_until_done', return_value='https://example.invalid/video.mp4') as poll, patch.object(
            client, '_download_video', side_effect=[requests.Timeout('timeout'), None]):
        import pytest
        with pytest.raises(requests.Timeout):
            client.generate_video('展示商品', str(source), str(tmp_path/'result.mp4'), model=MODEL)
        client.generate_video('展示商品', str(source), str(tmp_path/'result.mp4'), model=MODEL)
    submit.assert_called_once()
    poll.assert_called_once()
