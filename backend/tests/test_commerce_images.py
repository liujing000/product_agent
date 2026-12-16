"""验证图片/视频分流、实际调用数量、合格门槛和历史会话兼容。"""

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from config import settings
from core.orchestrator import WorkflowEngine
from core.scenarios import ScenarioRegistry
from models.image_client import ImageClient
from models.llm_client import LLM
from scenarios.commerce_images.agents import ProductBriefAgent, ImagePlanAgent, CommerceImageGenerator, POSTER_ROLES, DETAIL_ROLES
from scenarios.ecommerce_ad.quality import save_review, rejected, service_failure


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(settings, "RESULT_DIR", str(tmp_path / "code/result"))
    monkeypatch.setattr(settings, "SESSION_DIR", str(tmp_path / "sessions"))
    monkeypatch.setattr(CommerceImageGenerator, "_review_finished", lambda *args: {"score": 8, "is_acceptable": True, "hard_failures": []})
    source = Path(settings.RESULT_DIR) / "source/product.png"
    source.parent.mkdir(parents=True)
    Image.new("RGB", (240, 300), "#eee3cc").save(source)
    return source


def plan_data(source, detail=False, mode="mixed"):
    agent = ImagePlanAgent()
    agent.stage_options = {"detail": detail}
    facts = {"product_name": "陶瓷杯", "specifications": "350ml，陶瓷", "selling_points": "哑光釉面", "production_mode": mode}
    roles = DETAIL_ROLES if detail else POSTER_ROLES
    return agent.build_plan({}, {"reference_image": str(source), "brief_values": facts}, [{"composition": role + "，柔和侧光，保持商品结构"} for role in roles])


def input_for(plan, source):
    return {"session_id": "demo", "reference_image": str(source), "brief_values": plan["brief_values"],
            "video_ratio": "1:1", "video_resolution": "1080P", "style": "realistic",
            "image_it2i_model": "doubao-seedream-4-0-20260415", "vlm_model": "qwen3.7-plus",
            "enable_concurrency": True, "_session_artifacts": {"storyboard": plan}}


def test_image_and_video_have_different_stages_fields_and_models():
    registry = ScenarioRegistry()
    for sid in ("product_poster", "product_detail"):
        scenario = registry.get(sid)
        assert scenario.stage_ids == ["script_generation", "storyboard", "reference_generation"]
        assert "image_t2i_model" not in scenario.required_model_fields()
        assert scenario.required_model_fields({"production_mode": "original"}) == ["llm_model"]
        assert scenario.ui["reference_image_required"]
    poster = {f["id"] for f in registry.get("product_poster").ui["brief_fields"]}
    detail = {f["id"] for f in registry.get("product_detail").ui["brief_fields"]}
    video = {f["id"] for f in registry.get("ecommerce_ad").ui["brief_fields"]}
    assert "specifications_table" in detail - poster
    assert {"duration", "platform", "video_format", "call_to_action"} <= video - poster
    assert "video_generation" in registry.get("ecommerce_ad").stage_ids


@pytest.mark.parametrize("detail,count", [(False, 3), (True, 5)])
def test_one_plan_call_and_no_video_planning(workspace, detail, count):
    scenario = ScenarioRegistry().get("product_detail" if detail else "product_poster")
    brief = asyncio.run(ProductBriefAgent().process({"reference_image": str(workspace), "idea": "350ml陶瓷杯"}))["payload"]
    agent = ImagePlanAgent()
    agent.prompt_dirs, agent.stage_options = scenario.prompt_dirs, {"detail": detail}
    response = json.dumps({"images": [{"composition": "同一商品，柔和侧光"}] * count,
                           "facts": {"product_name": "陶瓷杯", "selling_points": "抗菌99%"}}, ensure_ascii=False)
    with patch.object(LLM, "query", return_value=response) as llm:
        result = asyncio.run(agent.process({"llm_model": "deepseek-chat", "_session_artifacts": {"script_generation": brief}}))
    llm.assert_called_once()
    plan = result["payload"]
    assert len(plan["episodes"][0]["segments"]) == count
    assert sum(s["render_mode"] == "ai" for s in plan["episodes"][0]["segments"]) == 1
    assert plan["brief_values"]["product_name"] == "陶瓷杯"
    assert "selling_points" not in plan["brief_values"]  # 不能把模型捏造的卖点带入排版。


@pytest.mark.parametrize("detail,count", [(False, 3), (True, 5)])
def test_original_mode_has_no_image_or_vlm_calls_and_exact_selected_size(workspace, detail, count):
    plan = plan_data(workspace, detail, "original")
    data = input_for(plan, workspace)
    data.update(video_resolution="720P", image_it2i_model="", vlm_model="")
    with patch.object(ImageClient, "generate_image", side_effect=AssertionError("原图排版不生图")), patch("models.vlm_client.VLM.query", side_effect=AssertionError("原图不重绘，无需视觉对照")):
        result = asyncio.run(CommerceImageGenerator().process(data))
    assert result["stage_completed"] is True
    assert len(result["payload"]["scenes"]) == count
    for scene in result["payload"]["scenes"]:
        with Image.open(scene["selected"]) as image:
            assert image.size == (720, 720)
        assert scene["evaluation"]["source"] == "original_photo_layout"


def test_default_mixed_only_generates_one_ai_image_and_reuses_finished_files(workspace):
    plan = plan_data(workspace)
    data = input_for(plan, workspace)
    agent = CommerceImageGenerator()

    def fake_generate(client, sid, segment, *args):
        target = agent._next_version_path(sid, segment["segment_id"])
        Image.new("RGB", (1080, 1080), "white").save(target)
        review = {"score": 8, "is_acceptable": True, "hard_failures": []}
        save_review(target, review)
        return segment["segment_id"], target, review

    with patch.object(agent, "_generate_one", side_effect=fake_generate) as generate:
        result = asyncio.run(agent.process(data))
        assert generate.call_count == 1
        assert result["stage_completed"] is True
        data["_session_artifacts"]["reference_generation"] = result["payload"]
        again = asyncio.run(agent.process(data))
        assert generate.call_count == 1
        assert again["stage_completed"]
        # 重新策划只改文字时，仍复用合格AI基础图。
        plan["episodes"][0]["segments"][-1]["body"] = "商家确认的新文案"
        data["_session_artifacts"].pop("reference_generation")
        changed = asyncio.run(agent.process(data))
        assert changed["stage_completed"]
        assert generate.call_count == 1


@pytest.mark.parametrize("review", [rejected("商品结构不一致"), {**service_failure("验收接口异常"), "retry_action": "review"}])
def test_failed_ai_is_not_selected_and_does_not_discard_other_completed_cards(workspace, review):
    data = input_for(plan_data(workspace), workspace)
    agent = CommerceImageGenerator()
    with patch.object(agent, "_generate_one", return_value=("seg_01_03", None, review)) as generate:
        result = asyncio.run(agent.process(data))
    assert generate.call_count == 1  # 质量重试在共享电商生图方法内，外层不能叠加重试。
    scenes = result["payload"]["scenes"]
    assert len([s for s in scenes if s["selected"]]) == 2
    assert not scenes[-1]["versions"]
    assert result["requires_intervention"] is True


def test_invalid_ai_size_is_blocked_before_any_generation(workspace):
    data = input_for(plan_data(workspace), workspace)
    data["video_resolution"] = "720P"
    with patch.object(ImageClient, "generate_image") as generate:
        with pytest.raises(ValueError):
            asyncio.run(CommerceImageGenerator().process(data))
    generate.assert_not_called()


def test_legacy_four_stage_session_keeps_old_agents(workspace):
    sessions = Path(settings.SESSION_DIR)
    sessions.mkdir()
    stages = ["script_generation", "character_design", "storyboard", "reference_generation"]
    (sessions / "legacy.json").write_text(json.dumps({"session_id": "legacy", "meta": {"scenario": "product_poster"},
        "status": {key: "completed" for key in stages}, "artifacts": {}, "current_stage": "reference_generation"}))
    engine = WorkflowEngine()
    state = engine.get_state("legacy")
    assert state.stage_ids == stages
    assert engine.scenario_for(state).stage("reference_generation").agent.endswith(":CommerceReferenceGenerator")
    engine.save_session_to_disk("legacy")
    assert WorkflowEngine().get_state("legacy").stage_ids == stages


def test_full_new_workflow_engine_without_model_spend(workspace):
    engine = WorkflowEngine()
    engine.create_session("demo", {"scenario": "product_poster", "reference_image": str(workspace),
        "idea": "陶瓷杯", "brief_values": {"product_name": "陶瓷杯", "production_mode": "original"},
        "llm_model": "deepseek-chat", "video_ratio": "1:1", "video_resolution": "720P"})
    state = engine.get_state("demo")
    response = json.dumps({"images": [{"composition": "清晰完整展示同一商品"}] * 3})
    with patch.object(LLM, "query", return_value=response) as llm, patch.object(ImageClient, "generate_image", side_effect=AssertionError("不应调用生图")):
        for stage in state.stage_ids:
            _, data = engine.prepare_stage_execution("demo", stage, {})
            result = asyncio.run(engine.execute_stage(state, stage, data))
            assert result["stage_completed"], result
            if stage != state.stage_ids[-1]:
                continued = asyncio.run(engine.continue_workflow("demo"))
                assert continued["next_stage"] == state.stage_ids[state.stage_ids.index(stage) + 1]
    llm.assert_called_once()
    assert len(state.artifacts["reference_generation"]["scenes"]) == 3
    assert WorkflowEngine().get_state("demo").stage_ids == state.stage_ids
    previous_files = [scene["selected"] for scene in state.artifacts["reference_generation"]["scenes"]]
    changed = json.loads(json.dumps(state.artifacts["storyboard"]["episodes"]))
    changed[0]["segments"][0]["title"] = "新标题"
    edits = {"modified_storyboard": changed}
    _, data = engine.prepare_intervention_execution("demo", "storyboard", edits)
    result = asyncio.run(engine.execute_stage(state, "storyboard", data, intervention=edits))
    assert result["invalidate_stages"] == ["reference_generation"]
    assert state.status["reference_generation"] == "pending"
    assert all(Path(path).is_file() for path in previous_files)


def test_export_reflows_accepted_images_without_model_calls_and_blocks_missing(workspace):
    from fastapi import HTTPException
    from io import BytesIO
    from zipfile import ZipFile
    from scenarios.commerce_images.router import export_images

    data = input_for(plan_data(workspace, mode="original"), workspace)
    generated = asyncio.run(CommerceImageGenerator().process(data))["payload"]
    snapshot = {"meta": {"video_ratio": "1:1", "video_resolution": "1080P"}, "artifacts": {"reference_generation": generated}}
    with patch("scenarios.commerce_images.router.workflow_engine.get_status_snapshot", return_value=snapshot), patch.object(ImageClient, "generate_image", side_effect=AssertionError("导出不能生图")):
        response = export_images("demo", "3:4", "720P")
        with ZipFile(BytesIO(response.body)) as archive:
            assert len(archive.namelist()) == 3
            with Image.open(BytesIO(archive.read(archive.namelist()[0]))) as image:
                assert image.size == (720, 960)
        generated["scenes"][-1]["selected"] = ""
        with pytest.raises(HTTPException) as exc:
            export_images("demo")
        assert exc.value.status_code == 409


def test_manual_retry_of_one_image_does_not_generate_other_failed_images(workspace):
    plan = plan_data(workspace, mode="ai")
    data = input_for(plan, workspace)
    agent = CommerceImageGenerator()
    with patch.object(agent, "_generate_one", return_value=("seg_01_02", None, service_failure("网络错误"))) as generate:
        asyncio.run(agent.process(data, {"regenerate_scenes": ["seg_01_02"]}))
    assert generate.call_count == 1
    assert generate.call_args.args[2]["segment_id"] == "seg_01_02"


def test_caption_edit_creates_layout_version_without_generation(workspace):
    from scenarios.commerce_images.router import edit_layout, LayoutEdit

    engine = WorkflowEngine()
    data = input_for(plan_data(workspace, mode="original"), workspace)
    engine.create_session("demo", {"scenario": "product_poster", "video_ratio": "1:1", "video_resolution": "1080P"})
    state = engine.get_state("demo")
    state.artifacts["reference_generation"] = asyncio.run(CommerceImageGenerator().process(data))["payload"]
    with patch("scenarios.commerce_images.router.workflow_engine", engine), patch.object(ImageClient, "generate_image", side_effect=AssertionError("改文案不能生图")):
        result = edit_layout("demo", "seg_01_01", LayoutEdit(title="燕麦白陶瓷杯", body="350ml"))
    scene = result["artifact"]["scenes"][0]
    assert scene["title"] == "燕麦白陶瓷杯"
    assert scene["body"] == "350ml"
    assert len(scene["accepted_versions"]) == 2


def test_redesign_keeps_approved_versions_without_calling_models(workspace):
    from scenarios.commerce_images.router import redesign_images
    engine = WorkflowEngine()
    data = input_for(plan_data(workspace, mode="original"), workspace)
    engine.create_session("demo", {"scenario": "product_poster", "brief_values": data["brief_values"], "video_ratio": "1:1", "video_resolution": "1080P"})
    state = engine.get_state("demo")
    artifact = asyncio.run(CommerceImageGenerator().process(data))["payload"]
    for scene in artifact["scenes"]:
        scene["title"] = scene["name"]
        scene.pop("render_revision", None)
    state.artifacts["reference_generation"] = artifact
    old_paths = [scene["selected"] for scene in artifact["scenes"]]
    with patch('scenarios.commerce_images.router.workflow_engine', engine), patch.object(ImageClient, 'generate_image', side_effect=AssertionError('重排不能生图')), patch('models.vlm_client.VLM.query', side_effect=AssertionError('重排不调用视觉模型')):
        result = redesign_images("demo")
    assert all(Path(path).is_file() for path in old_paths)
    for scene in result['artifact']['scenes']:
        from scenarios.commerce_images.design import RENDER_REVISION
        assert scene['render_revision'] == RENDER_REVISION
        assert len(scene['accepted_versions']) == 2
        assert scene['title'] not in {'商品主图', '核心卖点图', '使用场景图'}


def test_final_layout_failure_retries_review_without_regenerating_ai(workspace):
    data = input_for(plan_data(workspace), workspace)
    agent = CommerceImageGenerator()
    def fake_generate(client, sid, segment, *args):
        target = agent._next_version_path(sid, segment['segment_id'])
        Image.new('RGB', (1080, 1080), 'white').save(target)
        review = {'score': 8, 'is_acceptable': True, 'hard_failures': []}
        save_review(target, review)
        return segment['segment_id'], target, review
    with patch.object(agent, '_generate_one', side_effect=fake_generate) as generate, patch.object(agent, '_review_finished', return_value=service_failure('评估接口异常')):
        failed = asyncio.run(agent.process(data))
        assert not failed['stage_completed']
        assert failed['payload']['scenes'][-1]['versions'] == []
        data['_session_artifacts']['reference_generation'] = failed['payload']
        with patch.object(agent, '_review_finished', return_value={'score': 8, 'is_acceptable': True, 'hard_failures': []}):
            retried = asyncio.run(agent.process(data, {'regenerate_scenes': ['seg_01_03']}))
        assert retried['stage_completed']
        assert generate.call_count == 1
