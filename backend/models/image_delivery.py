"""可恢复的图片后台下载。生成链接仅存放在不对外提供的运行目录。"""

import hashlib
import json
import os
import shutil
import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import requests
from PIL import Image

from config import Config

JOB_ROOT = Path(__file__).resolve().parents[1] / ".image_jobs"
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="image-download")
_INFLIGHT = {}
_LOCK = threading.RLock()


class ImageDownloadError(RuntimeError):
    pass


class ImageGenerationError(RuntimeError):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


def generation_error(exc):
    chain, seen = [], set()
    current = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(type(current).__name__ + ":" + str(current))
        current = current.__cause__ or current.__context__
    details = " ".join(chain).lower()
    if "ssl" in details or "unexpected_eof" in details or "tls" in details:
        return ImageGenerationError("连接方舟时 SSL/TLS 连接中断，请检查网络后重试；尚未确认生成结果，已停止自动重试。", "network_tls")
    if "timeout" in details or "timed out" in details:
        return ImageGenerationError("生图请求超时，尚未确认服务端结果，已停止自动重试以避免重复生成。", "generation_timeout")
    if "connection" in details or "connecterror" in details:
        return ImageGenerationError("无法连接生图服务，请检查网络或代理设置后重试。", "network_connection")
    status = getattr(exc, "status_code", None)
    if status:
        return ImageGenerationError(f"生图服务返回 HTTP {status}，请核对服务商返回的权限、额度或参数错误。", f"provider_http_{status}")
    return ImageGenerationError("生图请求发生异常，已停止自动重试。", "generation_error")


class ImageTransfer:
    def __init__(self, key, signature):
        JOB_ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.record_path = JOB_ROOT / (hashlib.sha256(str(key).encode()).hexdigest() + ".json")
        self.signature = hashlib.sha256(str(signature).encode()).hexdigest()
        self.cancelled = threading.Event()
        self.record = {}
        try:
            self.record = json.loads(self.record_path.read_text())
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            raise ImageDownloadError("下载恢复记录无法读取，为避免重复生图已停止") from None
        if not isinstance(self.record, dict):
            raise ImageDownloadError("下载恢复记录无效，为避免重复生图已停止")
        if self.record and self.record.get("signature") != self.signature:
            self.forget()

    def save(self):
        temp = self.record_path.with_suffix("." + uuid.uuid4().hex + ".tmp")
        fd = os.open(temp, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            json.dump(self.record, stream, ensure_ascii=False)
        os.replace(temp, self.record_path)

    @property
    def cache(self):
        return JOB_ROOT / self.record["cache"]

    def begin(self, generate):
        if self.record:
            return
        images = generate()
        if not images:
            raise RuntimeError("生图服务未返回图片")
        self.record = {"signature": self.signature, "source": images[0], "cache": uuid.uuid4().hex + ".png"}
        if not str(images[0]).startswith(("https://", "http://")):
            shutil.move(images[0], self.cache)
        self.save()

    def start_download(self, provider, progress=None):
        if self.cache.is_file():
            future = Future()
            future.set_result(str(self.cache))
            return future
        key = str(self.cache)
        with _LOCK:
            future = _INFLIGHT.get(key)
            if future is None:
                future = _POOL.submit(self._download, provider, progress, self.record["source"], self.cache)
                _INFLIGHT[key] = future
                def finished(done):
                    with _LOCK:
                        if _INFLIGHT.get(key) is done:
                            _INFLIGHT.pop(key, None)
                    # 即使验收先失败退出，也读取下载异常，避免孤立任务告警。
                    if not done.cancelled():
                        done.exception()
                future.add_done_callback(finished)
            return future

    def _download(self, provider, progress, source, cache):
        if urlparse(source).scheme not in {"http", "https"}:
            raise ImageDownloadError("生成链接无效，请检查模型服务")
        part = cache.with_suffix(".part")
        for attempt in range(2):
            response = None
            try:
                if self.cancelled.is_set():
                    raise ImageDownloadError("图片处理已取消")
                if progress:
                    progress("保存中" if attempt == 0 else "下载超时或失败，重试下载 1/1")
                response = requests.get(source, timeout=(10, 30), stream=True, proxies=Config.requests_proxies(provider))
                response.raise_for_status()
                total = 0
                with part.open("wb") as stream:
                    for chunk in response.iter_content(chunk_size=65536):
                        if self.cancelled.is_set():
                            raise ImageDownloadError("图片处理已取消")
                        total += len(chunk)
                        if total > 50 * 1024 * 1024:
                            raise ImageDownloadError("生成图片超过保存大小限制")
                        stream.write(chunk)
                with Image.open(part) as image:
                    image.verify()
                if self.cancelled.is_set():
                    raise ImageDownloadError("图片处理已取消")
                os.replace(part, cache)
                return str(cache)
            except (requests.RequestException, OSError, ValueError, ImageDownloadError):
                part.unlink(missing_ok=True)
                if self.cancelled.is_set():
                    break
            finally:
                if response is not None:
                    response.close()
        raise ImageDownloadError("图片已生成，但下载未完成；请重试下载，不会重新生图")

    def forget(self):
        self.cancelled.set()
        if self.record.get("cache"):
            self.cache.unlink(missing_ok=True)
            self.cache.with_suffix(".part").unlink(missing_ok=True)
        self.record_path.unlink(missing_ok=True)
        self.record = {}
