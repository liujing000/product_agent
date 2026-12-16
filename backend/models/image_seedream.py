"""
Seedream 图像生成 API 客户端
字节跳动 ARK - doubao-seedream-5-0-260128 模型
"""

import os
import sys

models_dir = os.path.dirname(os.path.abspath(__file__))
backend_dir = os.path.dirname(models_dir)
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import time
import logging
import httpx
from typing import Optional, List, Dict
from openai import OpenAI
from config import Config

# 模型名称映射表（旧名称 -> 新名称）
MODEL_NAME_MAP: Dict[str, str] = {
    # doubao-seedream-5-0 系列
    "doubao-seedream-5-0": "doubao-seedream-5-0-260128",
    # doubao-seedream-4-5 系列
    "doubao-seedream-4-5": "doubao-seedream-4-5-251128",
    # doubao-seedream-4-0 系列
    "doubao-seedream-4-0": "doubao-seedream-4-0-20260415",
    # 方舟已替换旧版本；兼容已保存项目中的模型 ID。
    "doubao-seedream-4-0-250828": "doubao-seedream-4-0-20260415",
}


def normalize_model_name(model: str) -> str:
    """
    规范化模型名称

    Args:
        model: 传入的模型名称

    Returns:
        规范化后的模型名称
    """
    return MODEL_NAME_MAP.get(model, model)


def validate_seedream_size(model, size):
    try:
        width, height = map(int, str(size).lower().replace("x", "*").split("*"))
        if width <= 0 or height <= 0:
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError(f"无效图片尺寸：{size}，请填写明确的宽高像素") from None
    if normalize_model_name(model).startswith("doubao-seedream-4-0") and width * height < 921600:
        raise ValueError(
            f"Seedream 4.0 不支持所选尺寸 {width}×{height}：总像素至少为 921600。"
            "720P 可使用 16:9（1280×720）或 9:16（720×1280）；"
            "保留 1:1 时需选择受支持的更高尺寸，或更换模型。系统不会自动放大。")
    return width, height


class SeedreamClient:
    """
    Seedream 图像生成客户端（字节跳动 ARK）
    支持文生图功能
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: int = 120,
    ) -> None:
        """
        初始化 Seedream 客户端

        Args:
            api_key: ARK API Key
            base_url: ARK API 基础 URL
            timeout: HTTP请求超时时间（秒）
        """
        self.api_key = api_key or Config.ARK_API_KEY
        self.base_url = base_url or Config.ARK_BASE_URL or "https://ark.cn-beijing.volces.com/api/v3"
        self.timeout = timeout

        if not self.api_key:
            logging.warning(
                "SeedreamClient missing api_key. Set ARK_API_KEY."
            )

        kwargs = {
            "base_url": self.base_url,
            "api_key": self.api_key,
            "timeout": timeout,
            # 重试由工作流计数；SDK 默认重试会扩大生图请求次数。
            "max_retries": 0,
        }
        proxy = Config.provider_proxy("ark")
        # 只重试 TCP/TLS 建连失败；请求已发送后的错误不自动重发，避免重复生图。
        transport = httpx.HTTPTransport(proxy=proxy or None, retries=1)
        kwargs["http_client"] = httpx.Client(transport=transport, timeout=timeout, trust_env=False)
        self.client = OpenAI(**kwargs)

    def generate_image(
        self,
        prompt: str,
        session_id: str,
        model: str = "doubao-seedream-4-5-251128",
        size: str = "1920*1080",
        image_paths: Optional[List[str]] = None,
        **kwargs
    ) -> List[str]:
        """
        生成图片

        Args:
            prompt: 提示词
            session_id: 任务或会话ID，用于构建存储路径
            model: 模型名称
            size: 生成图片的分辨率，如 "1920*1080", "1024*1024"
            image_paths: 参考图路径或URL列表 (图生图)
            **kwargs: 其他生成参数

        Returns:
            生成的图片路径列表
        """
        if not self.api_key:
            raise RuntimeError("ARK_API_KEY not set.")

        # 规范化模型名称（旧名称 -> 新名称）
        model = normalize_model_name(model)

        width, height = validate_seedream_size(model, size)

        # 构建 extra_body
        extra_body = {
            "watermark": False,
            "sequential_image_generation": "disabled",
        }

        # 添加其他参数
        if "seed" in kwargs:
            extra_body["seed"] = kwargs["seed"]
        if "quality" in kwargs:
            extra_body["quality"] = kwargs["quality"]
        if "style" in kwargs:
            extra_body["style"] = kwargs["style"]

        # 处理参考图 (图生图)
        image_urls = []
        if image_paths and len(image_paths) > 0:
            # 处理参考图：支持 URL 和本地文件
            ref_images = []
            for p in image_paths:
                if p.startswith("http"):
                    ref_images.append(p)
                elif os.path.exists(p):
                    # 转换为 base64 URL
                    import base64
                    with open(p, "rb") as f:
                        img_data = base64.b64encode(f.read()).decode("utf-8")
                    ext = os.path.splitext(p)[1].lower()
                    mime = "image/png" if ext == ".png" else "image/jpeg"
                    ref_images.append(f"data:{mime};base64,{img_data}")
            extra_body["image"] = ref_images

        # 调用 API
        if image_paths and len(image_paths) > 0:
            # 图生图 - image 放在 extra_body 中
            response = self.client.images.generate(
                model=model,
                prompt=prompt,
                size=f"{width}x{height}",
                response_format="url",
                extra_body=extra_body,
            )
        else:
            # 文生图
            response = self.client.images.generate(
                model=model,
                prompt=prompt,
                size=f"{width}x{height}",
                response_format="url",
                extra_body=extra_body,
            )

        if kwargs.get("download", True) is False:
            return [item.url for item in response.data or [] if item.url]

        # 兼容调用方：同步模式的下载失败必须抛出，不能伪装成生图失败。
        generated_paths = []
        if response.data:
            for idx, img_data in enumerate(response.data):
                if img_data.url:
                    local_path = self._download_image(
                        img_data.url, session_id, idx
                    )
                    if local_path:
                        generated_paths.append(local_path)

        return generated_paths

    def _download_image(self, url: str, session_id: str, idx: int) -> Optional[str]:
        """从URL下载图片到本地"""
        import requests

        # 构建存储路径
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        result_dir = os.path.join(base_dir, "code", "result", "image", str(session_id))
        os.makedirs(result_dir, exist_ok=True)

        file_name = f"seedream_{int(time.time())}_{idx}.png"
        file_path = os.path.join(result_dir, file_name)

        try:
            response = requests.get(url, timeout=self.timeout, proxies=Config.requests_proxies("ark"))
            response.raise_for_status()
            with open(file_path, "wb") as f:
                f.write(response.content)
            return file_path
        except Exception:
            from models.image_delivery import ImageDownloadError
            raise ImageDownloadError("图片已生成，但下载失败，请重试下载") from None


if __name__ == "__main__":
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from config import Config

    print("=== Seedream 可用性测试 ===")
    api_key = Config.ARK_API_KEY
    base_url = Config.ARK_BASE_URL
    if not api_key:
        print("✗ ARK_API_KEY 未设置，跳过")
        sys.exit(1)
    print(f"  API Key: {api_key[:6]}***{api_key[-4:]}")
    print(f"  Base URL: {base_url}")

    client = SeedreamClient(api_key=api_key, base_url=base_url)

    # === 测试1: 文生图 ===
    prompt = "星际穿越，黑洞，黑洞里冲出一辆支离破碎的复古列车，视觉冲击力，电影大片，末日既视感"
    print(f"\n[测试1: 文生图] Prompt: {prompt}")
    t0 = time.time()
    try:
        paths = client.generate_image(
            prompt=prompt,
            session_id="test_avail",
            model="doubao-seedream-5-0-260128",
            size="1920*1080",
        )
        elapsed = time.time() - t0
        if paths:
            print(f"✓ 生成 {len(paths)} 张图片 ({elapsed:.1f}s): {paths}")
        else:
            print(f"✗ 返回空列表 ({elapsed:.1f}s)")
    except Exception as e:
        print(f"✗ 图片生成失败: {e}")

    # === 测试2: 图生图 ===
    # 需要一张已有的参考图路径
    ref_image_path = "code/result/image/test_avail/test_input.png"
    if os.path.exists(ref_image_path):
        prompt_i2i = "将这只猫变成赛博朋克风格"
        print(f"\n[测试2: 图生图] Prompt: {prompt_i2i}")
        print(f"  参考图: {ref_image_path}")
        t0 = time.time()
        try:
            paths = client.generate_image(
                prompt=prompt_i2i,
                session_id="test_avail",
                model="doubao-seedream-5-0-260128",
                size="1920*1080",
                image_paths=[ref_image_path],
            )
            elapsed = time.time() - t0
            if paths:
                print(f"✓ 生成 {len(paths)} 张图片 ({elapsed:.1f}s): {paths}")
            else:
                print(f"✗ 返回空列表 ({elapsed:.1f}s)")
        except Exception as e:
            print(f"✗ 图生图失败: {e}")
    else:
        print(f"\n[测试2: 图生图] ✗ 参考图不存在: {ref_image_path}")
        print("  跳过图生图测试，请先运行文生图测试生成参考图")
