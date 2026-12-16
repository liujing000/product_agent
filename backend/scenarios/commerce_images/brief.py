"""商品资料编辑与规范化；以本页已确认事实覆盖旧输入，不叠加矛盾资料。"""

def supplementary_text(idea, ui):
    intro = ui.get("brief_intro", "")
    before, separator, document = str(idea).partition(intro) if intro else (str(idea), "", "")
    marker = f"【{ui.get('requirements_label', '创作要求')}】"
    if marker in before:
        requirements = before.split(marker, 1)[1].strip()
    elif before.lstrip().startswith(f"【{ui.get('brief_title', '资料')}】"):
        requirements = ""
    else:
        requirements = before.strip()
    return requirements, document.strip() if separator else ""


def compose_idea(facts, requirements, document, ui):
    rows = []
    for field in ui.get("brief_fields", []):
        value = facts.get(field["id"], "")
        if value:
            label = next((option["label"] for option in field.get("options", []) if option["value"] == value), value)
            rows.append(f"{field['label']}：{label}")
    return "\n\n".join(part for part in (
        f"【{ui.get('brief_title', '资料')}】\n" + "\n".join(rows) if rows else "",
        f"【{ui.get('requirements_label', '创作要求')}】\n{requirements}" if requirements else "",
        ui.get("brief_intro", ""),
        "【资料优先级】本页已确认的商品资料优先于旧附件与补充要求；有冲突时不得使用旧值，无法确认的内容留空。" if document else "",
        document,
    ) if part)
