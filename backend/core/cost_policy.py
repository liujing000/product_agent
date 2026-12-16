"""百炼模型费用边界；其他服务商沿用原配置，不受此策略限制。"""

from config import Config


class ModelCostPolicyError(PermissionError):
    pass


def assert_model_call_allowed(model, *, web_search=False):
    billing = Config.CONFIG.get("billing", {})
    if not billing.get("free_only"):
        return
    from models.config_model import resolve_provider
    if resolve_provider(model) != "dashscope":
        return
    if model not in billing.get("free_tier_only_confirmed_models", []):
        raise ModelCostPolicyError(
            f"仅限百炼免费额度模式：已停止调用 {model}。尚未确认该模型在百炼控制台已开启‘免费额度用完即停’，请先核对模型 Code、额度及云端保护开关。")
    if web_search:
        raise ModelCostPolicyError("仅限免费额度模式不允许联网搜索等可能单独计费的工具调用。")
