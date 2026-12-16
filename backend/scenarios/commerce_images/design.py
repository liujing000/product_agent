"""图片设计约束与面向消费者的文案，兼容旧项目的内部用途标签。"""
import re

RENDER_REVISION = 3
SUBJECT_TEXT_CONSTRAINT = "文字安全区为硬约束：标题、正文、卖点、装饰线和提亮蒙版都不得遮挡商品主体，包括完整轮廓、把手、边缘、细节和标识；商品与文字区之间保留安全间距，留白不足时调整构图，不裁切或遮住商品来迁就文字。"
LAYOUTS = ("top_left", "top_right", "bottom_left", "bottom_right")
FONT_STYLES = ("editorial", "modern")
INTERNAL_TITLES = {"商品主图", "核心卖点图", "使用场景图", "商品概览", "已确认卖点", "外观细节", "规格参数", "使用场景"}
NEUTRAL_HEADLINES = {"日常，自有好时光", "看得见的细节", "认真对待每一处", "让喜欢融入日常"}


def normalize_design(value=None, index=0):
    value = value if isinstance(value, dict) else {}
    layout = value.get("layout") or ("top_right" if index % 3 == 1 else "top_left")
    if layout not in LAYOUTS or value.get("font_style", "editorial") not in FONT_STYLES:
        raise ValueError("请选择受支持的图文版式与字体风格")
    return {"layout": layout, "font_style": value.get("font_style", "editorial"), "revision": RENDER_REVISION}


def phrases(value):
    return [part.strip() for part in re.split(r"[，,；;。\n]+", str(value or "")) if part.strip()]


def consumer_copy(role, facts, proposed=None):
    name = str(facts.get("product_name") or "").strip()
    specifications = phrases(facts.get("specifications_table") or facts.get("specifications"))
    selling = phrases(facts.get("selling_points"))
    details = phrases(facts.get("detail_features"))
    if role in ("商品主图", "商品概览"):
        title, parts = name or "让喜欢融入日常", specifications + selling
    elif role in ("使用场景", "使用场景图"):
        title, parts = "日常，自有好时光", phrases(facts.get("audience"))
    elif role == "外观细节":
        title, parts = (details or specifications[-1:] or ["看得见的细节"])[0], details[1:] + specifications
    elif role == "规格参数":
        title, parts = (specifications or [name or "认真对待每一处"])[0], specifications[1:]
    else:
        title, parts = (selling or specifications or [name or "认真对待每一处"])[0], selling[1:] + specifications
    proposed = str(proposed or "").strip()
    factual_keys = ("product_name", "specifications", "selling_points", "audience", "detail_features", "specifications_table")
    if 2 <= len(proposed) <= 28 and proposed not in INTERNAL_TITLES and (proposed in NEUTRAL_HEADLINES or any(proposed in str(facts.get(key, "")) for key in factual_keys)):
        title = proposed
    body = " · ".join(dict.fromkeys(part for part in parts if part and part != title))
    return title, body
