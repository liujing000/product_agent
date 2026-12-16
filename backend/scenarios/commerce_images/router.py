"""电商图片导出：只打包合格图片；跨尺寸复用不调用模型。"""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED
import re
import uuid
from PIL import Image

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from api.dependencies import workflow_engine
from config import settings
from models.image_client import ImageClient
from path_security import resolve_allowed_local_file
from scenarios.ecommerce_ad.quality import acceptable, read_review
from .render import render_card
from .design import normalize_design, consumer_copy, INTERNAL_TITLES, RENDER_REVISION
import json

router = APIRouter(tags=["Commerce images"])


class BriefEdit(BaseModel):
    model_config = {"extra": "forbid"}
    brief_values: dict[str, str]
    requirements: str = Field(default="", max_length=10000)
    reference_image: str | None = None


def _brief_context(session_id):
    state = workflow_engine.get_state(session_id)
    if not state:
        raise HTTPException(404, "项目不存在")
    scenario = workflow_engine.scenario_for(state)
    stage = scenario.stage("script_generation")
    if not stage or stage.options.get("commerce_view") != "brief":
        raise HTTPException(400, "此项目不使用商品资料确认流程")
    from .brief import supplementary_text
    requirements, document = supplementary_text(state.meta.get("idea", ""), scenario.ui)
    return state, scenario, state.meta.get("requirements", requirements), state.meta.get("source_document_text", document)


@router.get("/api/project/{session_id}/brief")
def get_brief(session_id: str):
    state, scenario, requirements, _ = _brief_context(session_id)
    return {"ui": scenario.ui, "brief_values": state.meta.get("brief_values", {}),
            "reference_image": state.meta.get("reference_image", ""), "requirements": requirements,
            "has_downstream_content": any(state.artifacts.get(key) for key in state.stage_ids[1:])}


@router.patch("/api/project/{session_id}/brief")
def edit_brief(session_id: str, edit: BriefEdit):
    from api.routers.files import persist_reference_image
    from .brief import compose_idea

    state, scenario, _, document = _brief_context(session_id)
    fields = {field["id"]: field for field in scenario.ui.get("brief_fields", [])}
    if set(edit.brief_values) - set(fields):
        raise HTTPException(400, "包含当前功能不支持的商品字段")
    facts = {}
    for key, field in fields.items():
        value = edit.brief_values.get(key, "").strip()
        if not value and field.get("options"):
            value = field["options"][0]["value"]
        if len(value) > 10000 or (field.get("required") and not value):
            raise HTTPException(400, f"请填写有效的{field['label']}")
        if field.get("options") and value not in {option["value"] for option in field["options"]}:
            raise HTTPException(400, f"{field['label']}的选项无效")
        facts[key] = value
    if "running" in state.status.values():
        raise HTTPException(409, "项目正在制作，请停止或等待完成后再修改资料")
    source = state.meta.get("reference_image")
    copied = None
    try:
        if edit.reference_image and edit.reference_image != source:
            # 每次更换另存版本，不能覆盖旧图导致已生成素材与历史引用一起变化。
            copied = persist_reference_image(edit.reference_image, session_id + "/revisions/" + uuid.uuid4().hex)
            source = copied
        source = resolve_allowed_local_file(source, [settings.RESULT_DIR])
        requirements = edit.requirements.strip()
        idea = compose_idea(facts, requirements, document, scenario.ui)
        updates = {"brief_values": facts, "requirements": requirements, "source_document_text": document,
                   "idea": idea, "user_textbox_input": idea, "reference_image": source}
        old = state.artifacts.get("script_generation", {})
        is_video = scenario.category == "video"
        artifact = {**old, "title": facts.get("product_name") or "商品内容制作", "brief_values": facts,
                    "original_text": idea, "requirements": requirements, "reference_image": source, "image_workflow": not is_video,
                    "commerce_video_workflow": is_video}
        return workflow_engine.replace_stage_inputs(session_id, "script_generation", updates, artifact)
    except RuntimeError as exc:
        if copied:
            Path(copied).unlink(missing_ok=True)
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        if copied:
            Path(copied).unlink(missing_ok=True)
        raise HTTPException(400, str(exc)) from exc
    except Exception:
        if copied:
            Path(copied).unlink(missing_ok=True)
        raise


class LayoutEdit(BaseModel):
    title: str = Field(max_length=160)
    body: str = Field(max_length=1000)
    design: dict | None = None


@router.post("/api/project/{session_id}/images/{image_id}/layout")
def edit_layout(session_id: str, image_id: str, edit: LayoutEdit):
    from .agents import CommerceImageGenerator
    from scenarios.ecommerce_ad.quality import save_review

    if not re.fullmatch(r"[a-zA-Z0-9_-]+", session_id) or not re.fullmatch(r"seg_\d{2}_\d{2}", image_id):
        raise HTTPException(400, "图片 ID 无效")
    snapshot = workflow_engine.get_status_snapshot(session_id)
    if not snapshot:
        raise HTTPException(404, "项目不存在")
    artifact = snapshot.get("artifacts", {}).get("reference_generation", {})
    scene = next((s for s in artifact.get("scenes", []) if s.get("id") == image_id), None)
    if not artifact.get("image_workflow") or not scene or not scene.get("selected"):
        raise HTTPException(409, "请先完成这张图片，再修改文案")
    if scene.get("status") == "running":
        raise HTTPException(409, "这张图片正在制作，请完成后再修改文案")
    if any(snapshot.get("status", {}).get(stage) == "running" for stage in snapshot.get("status", {})):
        raise HTTPException(409, "图片正在制作，请完成后再修改文案")
    try:
        selected = resolve_allowed_local_file(str(Path(scene["selected"]).resolve()), [settings.RESULT_DIR])
        review = read_review(selected)
        if not acceptable(review) or selected not in [str(Path(p).resolve()) for p in scene.get("accepted_versions", [])]:
            raise ValueError("这张图片尚未通过验收")
        source = resolve_allowed_local_file(str(Path(selected if "_upload" in Path(selected).stem else scene.get("render_source") or selected).resolve()), [settings.RESULT_DIR])
        meta = snapshot.get("meta", {})
        size = ImageClient.resolve_size(meta.get("video_ratio", "1:1"), meta.get("video_resolution", "1080P"))
        # 标题、正文仅由商家主动修改，直接排版，完全不触发模型。
        target = CommerceImageGenerator()._next_version_path(session_id, image_id)
        design = normalize_design(edit.design or scene.get("design"), (scene.get("index") or 1) - 1)
        render_card(source, target, size, edit.title, edit.body, design)
        save_review(target, {**review, "review_stage": "manual_layout_edit",
                             "layout_validation": json.loads(Path(target + ".layout.json").read_text(encoding="utf-8"))})
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    versions = list(dict.fromkeys(scene.get("accepted_versions", []) + [target]))
    updated = {**scene, "title": edit.title, "body": edit.body, "layout_override": True,
               "design": design, "render_revision": RENDER_REVISION,
               "render_source": source,
               "selected": target, "versions": versions, "accepted_versions": versions, "status": "done"}
    return workflow_engine.update_artifact(session_id, "reference_generation", {"scenes": [updated]})


@router.post("/api/project/{session_id}/images/redesign")
def redesign_images(session_id: str):
    """复用合格素材重排现有整组图片，保留旧版本，不调用生成或视觉模型。"""
    from .agents import CommerceImageGenerator
    from scenarios.ecommerce_ad.quality import save_review

    snapshot = workflow_engine.get_status_snapshot(session_id)
    if not snapshot:
        raise HTTPException(404, "项目不存在")
    artifact = snapshot.get("artifacts", {}).get("reference_generation", {})
    scenes = artifact.get("scenes") or []
    if not artifact.get("image_workflow") or not scenes:
        raise HTTPException(400, "此项目没有可重排的电商图片")
    if "running" in snapshot.get("status", {}).values() or any(s.get("status") == "running" for s in scenes):
        raise HTTPException(409, "请等待图片制作完成后再更新版式")
    meta = snapshot.get("meta", {})
    facts = snapshot.get("artifacts", {}).get("storyboard", {}).get("brief_values") or meta.get("brief_values", {})
    size = ImageClient.resolve_size(meta.get("video_ratio", "1:1"), meta.get("video_resolution", "1080P"))
    created, updated = [], []
    try:
        for index, scene in enumerate(scenes):
            if not re.fullmatch(r"seg_\d{2}_\d{2}", scene.get("id", "")):
                raise ValueError("图片编号无效")
            path = scene.get("selected")
            if not path or path not in scene.get("accepted_versions", []) or not acceptable(read_review(path)):
                raise ValueError("请先完成所有图片验收，再更新整组版式")
            source = resolve_allowed_local_file(str(Path(scene.get("render_source") or path).resolve()), [settings.RESULT_DIR])
            if scene.get("render_mode") == "ai" and not acceptable(read_review(source)):
                raise ValueError("AI基础图没有合格记录，不能直接复用")
            title, body = scene.get("title", ""), scene.get("body", "")
            if not scene.get("layout_override") and (scene.get("render_revision", 0) < RENDER_REVISION or title in INTERNAL_TITLES):
                title, body = consumer_copy(scene.get("name", ""), facts)
            design = normalize_design(scene.get("design"), index)
            target = CommerceImageGenerator()._next_version_path(session_id, scene['id'])
            created.append(target)
            render_card(source, target, size, title, body, design)
            review = {**read_review(path), "review_stage": "programmatic_relayout",
                      "layout_validation": json.loads(Path(target + ".layout.json").read_text(encoding="utf-8")),
                      "note": "复用已合格商品素材；本轮仅程序验收排版，没有重新调用视觉模型"}
            save_review(target, review)
            versions = list(dict.fromkeys(scene.get("accepted_versions", []) + [target]))
            updated.append({**scene, "title": title, "body": body, "design": design, "render_revision": RENDER_REVISION,
                "selected": target, "versions": versions, "accepted_versions": versions, "evaluation": review})
        return workflow_engine.update_artifact(session_id, "reference_generation", {"scenes": updated})
    except (ValueError, OSError) as exc:
        for target in created:
            for suffix in ("", ".quality.json", ".layout.json"):
                Path(target + suffix).unlink(missing_ok=True)
        raise HTTPException(409, str(exc)) from exc


@router.get("/api/project/{session_id}/images/export")
def export_images(session_id: str, ratio: str = "", resolution: str = ""):
    snapshot = workflow_engine.get_status_snapshot(session_id)
    if not snapshot:
        raise HTTPException(404, "项目不存在")
    artifact = snapshot.get("artifacts", {}).get("reference_generation", {})
    if not artifact.get("image_workflow"):
        raise HTTPException(400, "此项目不支持电商图片整组导出")
    scenes = artifact.get("scenes") or []
    if not scenes or any(not s.get("selected") or s["selected"] not in s.get("accepted_versions", []) for s in scenes):
        raise HTTPException(409, "请先完成全部图片的制作与验收，再导出整组")
    size = None
    if ratio or resolution:
        meta = snapshot.get("meta", {})
        try:
            size = ImageClient.resolve_size(ratio or meta.get("video_ratio", "1:1"), resolution or meta.get("video_resolution", "1080P"))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    output = BytesIO()
    with TemporaryDirectory() as temp, ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for index, scene in enumerate(scenes, 1):
            try:
                path = resolve_allowed_local_file(str(Path(scene["selected"]).resolve()), [settings.RESULT_DIR])
                if not acceptable(read_review(path)):
                    raise ValueError("图片验收记录无效，请重新验收后导出")
                if size:
                    source = resolve_allowed_local_file(str(Path(scene.get("render_source") or path).resolve()), [settings.RESULT_DIR])
                    if scene.get("render_mode") == "ai" and not acceptable(read_review(source)):
                        raise ValueError("AI场景原图缺少合格记录，无法复用尺寸")
                    path = render_card(source, Path(temp) / f"{index:02d}.png", size, scene.get("title", ""), scene.get("body", ""), scene.get("design"))
                with Image.open(path) as image:
                    encoded = BytesIO()
                    image.convert("RGB").save(encoded, format="PNG")
                archive.writestr(f"{index:02d}_product.png", encoded.getvalue())
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
    return Response(output.getvalue(), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="product-images.zip"'})
