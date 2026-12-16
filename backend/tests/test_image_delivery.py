import io
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests
from PIL import Image


def png_bytes():
    output = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(output, format="PNG")
    return output.getvalue()


def response():
    return SimpleNamespace(raise_for_status=lambda: None, iter_content=lambda **kw: iter([png_bytes()]), close=lambda: None)


@pytest.fixture
def delivery_env(tmp_path, monkeypatch):
    import models.image_delivery as storage
    monkeypatch.setattr(storage, "JOB_ROOT", tmp_path / "private_jobs")
    return tmp_path


def test_download_timeout_retries_same_url_without_regeneration(delivery_env, monkeypatch):
    from scenarios.ecommerce_ad.delivery import deliver_image
    target = delivery_env / "asset.png"
    generator = Mock(return_value=["https://provider.example/result.png"])
    download = Mock(side_effect=[requests.Timeout(), response()])
    monkeypatch.setattr("requests.get", download)
    result, review = deliver_image("asset", "same-request", target, generator, lambda image: {"score": 9, "is_acceptable": True, "hard_failures": []})
    assert result == str(target)
    assert target.exists()
    assert generator.call_count == 1
    assert download.call_count == 2
    assert all(call.args[0] == "https://provider.example/result.png" for call in download.call_args_list)


def test_manual_retry_resumes_download_and_reuses_passed_review(delivery_env, monkeypatch):
    from scenarios.ecommerce_ad.delivery import deliver_image
    target = delivery_env / "asset.png"
    generator = Mock(return_value=["https://provider.example/result.png"])
    judge = Mock(return_value={"score": 9, "is_acceptable": True, "hard_failures": []})
    monkeypatch.setattr("requests.get", Mock(side_effect=requests.Timeout()))
    selected, review = deliver_image("asset", "same-request", target, generator, judge)
    assert selected is None
    assert review["retry_action"] == "download"
    monkeypatch.setattr("requests.get", Mock(return_value=response()))
    selected, _ = deliver_image("asset", "same-request", target, generator, judge)
    assert selected == str(target)
    assert generator.call_count == 1
    assert judge.call_count == 1


def test_download_and_review_run_in_parallel(delivery_env, monkeypatch):
    from scenarios.ecommerce_ad.delivery import deliver_image
    download_started, review_started = Event(), Event()
    def download(*args, **kwargs):
        download_started.set()
        assert review_started.wait(2), "下载不应阻塞视觉验收"
        return response()
    def judge(image):
        assert download_started.wait(2)
        review_started.set()
        return {"score": 9, "is_acceptable": True, "hard_failures": []}
    monkeypatch.setattr("requests.get", download)
    result, _ = deliver_image("asset", "request", delivery_env / "asset.png", lambda: ["https://provider.example/image"], judge)
    assert result is not None


def test_judge_service_error_can_resume_without_regeneration(delivery_env, monkeypatch):
    from scenarios.ecommerce_ad.delivery import deliver_image
    generator = Mock(return_value=["https://provider.example/image"])
    monkeypatch.setattr("requests.get", lambda *a, **kw: response())
    target = delivery_env / "asset.png"
    selected, review = deliver_image("asset", "request", target, generator, lambda image: {"is_acceptable": False, "service_error": True, "issues": ["offline"]})
    assert selected is None
    assert review["retry_action"] == "review"
    selected, _ = deliver_image("asset", "request", target, generator, lambda image: {"score": 9, "is_acceptable": True, "hard_failures": []})
    assert selected is not None
    assert generator.call_count == 1


def test_preview_url_stays_transient_when_saving_session(delivery_env, monkeypatch):
    import json
    from config import settings
    from core.orchestrator import WorkflowEngine
    monkeypatch.setattr(settings, "SESSION_DIR", str(delivery_env))
    engine = WorkflowEngine()
    engine.create_session("preview", {"scenario": "product_poster"})
    state = engine.get_state("preview")
    state.artifacts["character_design"] = {"settings": [{"id": "a", "preview_url": "https://provider.example/signed-image", "transfer_phase": "保存中"}]}
    engine.save_session_to_disk("preview")
    saved = json.loads((delivery_env / "preview.json").read_text())
    assert "preview_url" not in saved["artifacts"]["character_design"]["settings"][0]
    assert state.artifacts["character_design"]["settings"][0]["preview_url"]


def test_tls_failure_is_reported_as_network_not_model_failure(delivery_env):
    import ssl
    import httpx
    from openai import APIConnectionError
    from models.image_client import ImageClient
    from scenarios.ecommerce_ad.delivery import deliver_image
    cause = ssl.SSLError("UNEXPECTED_EOF_WHILE_READING")
    error = APIConnectionError(request=httpx.Request("POST", "https://ark.example/images/generations"))
    error.__cause__ = cause
    client = ImageClient()
    client._seedream_client = SimpleNamespace(generate_image=Mock(side_effect=error))
    selected, review = deliver_image("tls", "request", delivery_env / "image.png",
        lambda: client.generate_image("背景", model="doubao-seedream-4-0-20260415", video_ratio="16:9", resolution="720P", download=False),
        Mock())
    assert selected is None
    assert review["error_code"] == "network_tls"
    assert "TLS" in review["issues"][0]
    assert client._seedream_client.generate_image.call_count == 1
