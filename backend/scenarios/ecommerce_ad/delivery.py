"""电商图片交付：后台保存与验收并行，下载/验收故障不触发生图。"""

import os
import threading
from pathlib import Path

from models.image_delivery import ImageTransfer, ImageDownloadError, ImageGenerationError
from .quality import acceptable, service_failure


def deliver_image(key, signature, target, generate, evaluate, *, provider="ark", progress=None):
    try:
        job = ImageTransfer(key, signature)
    except ImageDownloadError as exc:
        return None, {**service_failure(str(exc)), "retry_action": "download"}
    try:
        job.begin(generate)
    except ImageGenerationError as exc:
        return None, {**service_failure(str(exc)), "error_code": exc.code, "failure_stage": "generation"}
    except Exception:
        return None, service_failure("生图请求失败，请检查模型服务后重试")
    source = job.record["source"]
    active = threading.Event()
    active.set()
    def report(message):
        if progress and active.is_set() and not job.cancelled.is_set():
            progress(message, source if str(source).startswith(("https://", "http://")) else "")
    report("已生成，后台保存中")
    future = job.start_download(provider, lambda message: report(message))
    review = job.record.get("review")
    if not acceptable(review):
        report("验收中，后台保存继续进行")
        try:
            review = evaluate(str(job.cache) if job.cache.is_file() else source)
        except Exception:
            review = service_failure("视觉评估接口异常，请修复服务后重试验收")
        if review.get("service_error"):
            active.clear()
            return None, {**review, "retry_action": "review"}
        if not acceptable(review):
            active.clear()
            job.forget()
            return None, review
        job.record["review"] = review
        job.save()
    report("验收通过，等待后台保存完成")
    try:
        downloaded = future.result()
    except ImageDownloadError as exc:
        active.clear()
        return None, {**service_failure(str(exc)), "retry_action": "download"}
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    os.replace(downloaded, target)
    active.clear()
    job.forget()
    return str(target), review
