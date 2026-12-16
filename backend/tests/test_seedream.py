import json

import httpx
import pytest
from unittest.mock import patch
from openai import InternalServerError
from openai import OpenAI

from models.image_seedream import SeedreamClient


@pytest.mark.parametrize("model", [
    "doubao-seedream-4-0",
    "doubao-seedream-4-0-250828",  # 已保存的旧项目
    "doubao-seedream-4-0-20260415",
])
def test_seedream_4_requests_supported_version(model):
    def handle(request):
        body = json.loads(request.content)
        assert body["model"] == "doubao-seedream-4-0-20260415"
        return httpx.Response(200, json={"created": 0, "data": []})

    client = SeedreamClient(api_key="test-key")
    client.client.close()
    client.client = OpenAI(
        api_key="test-key", base_url="https://ark.example/api/v3",
        http_client=httpx.Client(transport=httpx.MockTransport(handle)),
    )
    try:
        client.generate_image("摄影棚背景", "test-session", model=model)
    finally:
        client.client.close()


def test_seedream_sdk_does_not_add_hidden_generation_retries():
    requests = []
    def handle(request):
        requests.append(request)
        return httpx.Response(500, json={"error": {"message": "temporary server error"}})
    def create_client(**kwargs):
        configured_client = kwargs.pop("http_client", None)
        if configured_client:
            configured_client.close()
        return OpenAI(http_client=httpx.Client(transport=httpx.MockTransport(handle)), **kwargs)
    with patch("models.image_seedream.OpenAI", side_effect=create_client):
        client = SeedreamClient(api_key="test-key")
    try:
        with pytest.raises(InternalServerError):
            client.generate_image("背景", "test", model="doubao-seedream-4-0")
    finally:
        client.client.close()
    assert len(requests) == 1


@pytest.mark.parametrize("size", ["1280*720", "720*1280", "1920*1080"])
def test_seedream_preserves_requested_pixel_size(size):
    received = []
    def handle(request):
        received.append(json.loads(request.content)["size"])
        return httpx.Response(200, json={"created": 0, "data": []})
    client = SeedreamClient(api_key="test-key")
    client.client.close()
    client.client = OpenAI(api_key="test-key", base_url="https://ark.example/api/v3", http_client=httpx.Client(transport=httpx.MockTransport(handle)))
    try:
        client.generate_image("背景", "test", model="doubao-seedream-4-0", size=size)
    finally:
        client.client.close()
    assert received == [size.replace("*", "x")]


def test_seedream_rejects_unsupported_square_720_without_calling_api():
    client = SeedreamClient(api_key="test-key")
    try:
        with patch.object(client.client.images, "generate") as generate:
            with pytest.raises(ValueError, match="720.*720"):
                client.generate_image("背景", "test", model="doubao-seedream-4-0", size="720*720")
            generate.assert_not_called()
    finally:
        client.client.close()


def test_selected_wide_ratio_does_not_fall_back_to_16_9():
    from models.image_client import ImageClient
    assert ImageClient.resolve_size("21:9", "720P") == "1680*720"
    with pytest.raises(ValueError):
        ImageClient.resolve_size("unknown", "720P")


def test_seedream_background_mode_returns_url_without_downloading():
    from types import SimpleNamespace
    client = SeedreamClient(api_key="test-key")
    try:
        with patch.object(client.client.images, "generate", return_value=SimpleNamespace(data=[SimpleNamespace(url="https://provider.example/image.png")])) as generate, patch.object(client, "_download_image") as download:
            assert client.generate_image("背景", "test", model="doubao-seedream-4-0", size="1280*720", download=False) == ["https://provider.example/image.png"]
            generate.assert_called_once()
            download.assert_not_called()
    finally:
        client.client.close()


def test_tls_connect_retry_does_not_repeat_submitted_http_request():
    import httpcore
    class Backend:
        connections = 0
        submitted = 0
        def connect_tcp(self, **kwargs):
            self.connections += 1
            return Stream(self)
        def sleep(self, seconds):
            pass
    class Stream:
        def __init__(self, backend):
            self.backend = backend
            body = b'{"created":0,"data":[]}'
            self.response = b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ' + str(len(body)).encode() + b'\r\n\r\n' + body
        def start_tls(self, **kwargs):
            if self.backend.connections == 1:
                raise httpcore.ConnectError("SSL UNEXPECTED_EOF_WHILE_READING")
            return self
        def write(self, buffer, **kwargs):
            if b'POST ' in buffer:
                self.backend.submitted += 1
        def read(self, *args, **kwargs):
            result, self.response = self.response, b''
            return result
        def close(self):
            pass
        def get_extra_info(self, name):
            return None
    client = SeedreamClient(api_key="test-key", base_url="https://provider.example/v1")
    backend = Backend()
    client.client._client._transport._pool._network_backend = backend
    try:
        client.generate_image("背景", "test", model="doubao-seedream-4-0", size="1280*720", download=False)
    finally:
        client.client.close()
    assert backend.connections == 2
    assert backend.submitted == 1
