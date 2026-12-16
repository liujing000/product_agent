"""电商素材逐图验收记录；历史候选图片不能代替合格结果。"""

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def acceptable(review):
    return (isinstance(review, dict) and review.get("is_acceptable") is True
            and not review.get("hard_failures")
            and isinstance(review.get("score"), (int, float)) and review["score"] >= 7)


def rejected(message):
    return {"score": 0, "is_acceptable": False, "hard_failures": [message], "issues": [message]}


def read_review(path):
    if not path:
        return rejected("尚未选择图片")
    # 上传动作代表商家提供的参考素材，不声称已通过模型验收。
    if "_upload" in Path(path).stem and Path(path).is_file():
        return {"score": 10, "is_acceptable": True, "hard_failures": [], "source": "user_upload"}
    try:
        return json.loads(Path(path + ".quality.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return rejected("历史图片尚未按电商标准验收，请重新生成或上传确认过的素材")


def save_review(path, review):
    Path(path + ".quality.json").write_text(json.dumps(review, ensure_ascii=False), encoding="utf-8")


def discard_generated(path):
    """只清理项目生成目录内的候选，永不删除用户上传的素材。"""
    from config import settings
    target = Path(path).resolve()
    roots = [Path(settings.RESULT_DIR).resolve(), Path("code/result").resolve()]
    if "_upload" in target.stem or not any(target.is_relative_to(root) for root in roots):
        return
    target.unlink(missing_ok=True)
    Path(str(target) + ".quality.json").unlink(missing_ok=True)


def service_failure(message):
    return {**rejected(message), "service_error": True}


def query_review(prompt, paths, model):
    from models.vlm_client import VLM
    try:
        response = VLM().query(prompt=prompt, image_paths=paths, model=model)
        text = response[0] if isinstance(response, list) and response else response
        text = str(text)
        review = json.loads(text[text.index("{"):text.rindex("}") + 1])
        if not isinstance(review.get("hard_failures"), list) or not isinstance(review.get("is_acceptable"), bool):
            return service_failure("视觉评估结果缺少必要字段，无法确认合格")
        review["is_acceptable"] = bool(acceptable(review))
        return review
    except Exception as exc:
        logger.warning("电商视觉验收未完成：%s", type(exc).__name__)
        if "access denied" in str(exc).lower() or "overdue-payment" in str(exc).lower():
            return service_failure("视觉评估服务拒绝访问，请到模型服务商检查账户状态、可用额度及模型权限后重试")
        return service_failure("视觉评估失败或返回格式无效，请检查评估模型后重试")


def apply_quality(item):
    versions = item.get("versions", [])
    reviews = {path: read_review(path) for path in versions}
    passed = [path for path in versions if acceptable(reviews[path]) and Path(path).is_file()]
    last_review = reviews.get(versions[-1], {}) if versions else item.get("evaluation", {})
    for path in versions:
        if path not in passed:
            discard_generated(path)
    selected = item.get("selected")
    selected = selected if selected in passed else (passed[-1] if passed else "")
    item.update(selected=selected, status="done" if selected else "failed",
                versions=passed, accepted_versions=passed, version_reviews={p: reviews[p] for p in passed},
                evaluation=reviews.get(selected) or last_review or rejected("尚无合格图片"))
    return item


def finish_quality(result, keys):
    payload = result["payload"]
    items = [apply_quality(item) for key in keys for item in payload.get(key, [])]
    ready = bool(items) and all(item["status"] == "done" for item in items)
    payload["quality_control"] = True
    result.update(stage_completed=ready, requires_intervention=not ready)
    return result
