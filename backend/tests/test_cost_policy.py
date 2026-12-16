from unittest.mock import patch

import pytest

from config import Config


@pytest.mark.parametrize("model", ["qwen3.5-plus", "qwen3.7-plus"])
def test_free_only_blocks_unconfirmed_models(model):
    from core.cost_policy import ModelCostPolicyError, assert_model_call_allowed
    with patch.dict(Config.CONFIG, {"billing": {"free_only": True, "free_tier_only_confirmed_models": []}}):
        with pytest.raises(ModelCostPolicyError):
            assert_model_call_allowed(model)


def test_only_confirmed_bailian_model_is_allowed():
    from core.cost_policy import ModelCostPolicyError, assert_model_call_allowed
    with patch.dict(Config.CONFIG, {"billing": {"free_only": True, "free_tier_only_confirmed_models": ["qwen3.7-plus", "deepseek-chat"]}}):
        assert_model_call_allowed("qwen3.7-plus")
        assert_model_call_allowed("deepseek-chat")


def test_disabled_policy_preserves_existing_workflows():
    from core.cost_policy import assert_model_call_allowed
    with patch.dict(Config.CONFIG, {"billing": {"free_only": False}}):
        assert_model_call_allowed("deepseek-chat")


def test_vlm_is_blocked_before_remote_call():
    from core.cost_policy import ModelCostPolicyError
    from models.vlm_client import VLM
    with patch.dict(Config.CONFIG, {"billing": {"free_only": True}}), patch("models.vlm_dashscope.QwenVLClient.chat") as chat:
        with pytest.raises(ModelCostPolicyError):
            VLM().query("检查", model="qwen3.7-plus")
        chat.assert_not_called()


@pytest.mark.parametrize("kind", ["llm", "image", "video"])
def test_all_generation_facades_fail_closed(kind):
    from core.cost_policy import ModelCostPolicyError
    from models.llm_client import LLM
    from models.image_client import ImageClient
    from models.video_client import VideoClient
    with patch.dict(Config.CONFIG, {"billing": {"free_only": True}}):
        with pytest.raises(ModelCostPolicyError):
            if kind == "llm":
                LLM().query("test", model="qwen3.5-plus")
            elif kind == "image":
                ImageClient().generate_image("test", model="wan2.7-image")
            else:
                VideoClient().generate_video("test", None, "unused.mp4", model="wan2.7-i2v")


@pytest.mark.parametrize("model", ["deepseek-chat", "doubao-seedream-4-0-20260415", "gpt-5.4"])
def test_bailian_policy_does_not_restrict_other_providers(model):
    from core.cost_policy import assert_model_call_allowed
    with patch.dict(Config.CONFIG, {"billing": {"free_only": True, "free_tier_only_confirmed_models": []}}):
        assert_model_call_allowed(model, web_search=True)
