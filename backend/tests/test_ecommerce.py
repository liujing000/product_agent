import asyncio
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from PIL import Image

from config import DEFAULT_CONFIG, settings
from core.scenarios import ScenarioRegistry


def test_commerce_home_has_three_distinct_workflows():
    registry = ScenarioRegistry()
    visible = [s for s in registry.list() if not s.ui.get("hidden")]
    assert [(s.id, s.name) for s in visible] == [
        ("product_poster", "商品主图与卖点图"),
        ("product_detail", "商品详情图"),
        ("ecommerce_ad", "带货短视频"),
    ]
    assert DEFAULT_CONFIG["workflow"]["default_scenario"] == "product_poster"
    assert registry.get("product_poster").defaults["video_ratio"] == "1:1"
    detail = registry.get("product_detail")
    assert not detail.needs_video_model
    assert len(detail.stages) == 3
    assert detail.stages[1].options["detail"] is True
    assert detail.required_model_fields() == ["llm_model", "image_it2i_model", "vlm_model"]
    assert registry.get("ecommerce_ad").needs_video_model
    # 隐藏模板继续加载，旧会话仍然能找到其场景和阶段。
    assert registry.resolve("comic_drama").has_stage("video_generation")
    assert registry.resolve(None).id == "short_film"


def test_reference_image_is_validated_and_persisted(tmp_path):
    from api.routers.files import persist_reference_image

    uploads, results = tmp_path / "uploads", tmp_path / "results"
    uploads.mkdir()
    source = uploads / "product.png"
    Image.new("RGB", (20, 30), "white").save(source)
    with patch.object(settings, "TEMP_DIR", str(uploads)), patch.object(settings, "RESULT_DIR", str(results)):
        saved = Path(persist_reference_image(str(source), "demo"))
        source.unlink()
        assert saved.is_relative_to(results)
        with Image.open(saved) as image:
            assert image.size == (20, 30)


@pytest.mark.parametrize("kind", ["outside", "invalid", "video"])
def test_reference_rejects_non_uploaded_or_invalid_images(tmp_path, kind):
    from api.routers.files import persist_reference_image

    uploads = tmp_path / "uploads"
    uploads.mkdir()
    source = (tmp_path if kind == "outside" else uploads) / ("clip.mp4" if kind == "video" else "product.png")
    source.write_bytes(b"not an image")
    with patch.object(settings, "TEMP_DIR", str(uploads)):
        with pytest.raises(HTTPException) as exc:
            persist_reference_image(str(source), "demo")
        assert exc.value.status_code == 400


def test_commerce_designer_reuses_real_product_not_human(tmp_path, monkeypatch):
    from scenarios.ecommerce_ad.agents import CommerceCharacterDesigner

    monkeypatch.chdir(tmp_path)
    source = tmp_path / "source.png"
    Image.new("RGB", (20, 30), "white").save(source)
    data = {
        "session_id": "demo",
        "reference_image": str(source),
        "_session_artifacts": {"script_generation": {"characters": [
            {"character_id": "char_model", "name": "模特", "species": "人类"},
            {"character_id": "char_cup", "name": "杯子", "species": "商品"},
        ]}},
    }
    agent = CommerceCharacterDesigner()
    with patch.object(settings, "RESULT_DIR", str(tmp_path)):
        agent.seed_reference_image(data)
        assert not agent._list_versions("demo", "characters", "char_model")
        versions = agent._list_versions("demo", "characters", "char_cup")
        assert len(versions) == 1
        assert Path(versions[0]).read_bytes() == source.read_bytes()
        # 重跑不得覆盖已经选择的图片或新增一个版本。
        agent.seed_reference_image(data)
        assert agent._list_versions("demo", "characters", "char_cup") == versions
        data["_session_artifacts"]["script_generation"]["characters"] = [{"character_id": "char_model", "species": "人类"}]
        with pytest.raises(ValueError, match="商品"):
            agent.seed_reference_image(data)


def test_commerce_designer_does_not_reseed_during_intervention():
    from core.agents.character_agent import CharacterDesignerAgent
    from scenarios.ecommerce_ad.agents import CommerceCharacterDesigner

    agent = CommerceCharacterDesigner()
    with patch.object(agent, "seed_reference_image") as seed, patch.object(CharacterDesignerAgent, "process", return_value={"payload": {}}):
        asyncio.run(agent.process({"reference_image": "source.png"}, {"select_characters": {}}))
        seed.assert_not_called()


def test_project_start_keeps_document_and_reference_across_reload(tmp_path):
    from fastapi.testclient import TestClient

    from api.app import app
    from core.orchestrator import WorkflowEngine

    uploads, results, sessions = (tmp_path / name for name in ("uploads", "results", "sessions"))
    uploads.mkdir()
    image_path = uploads / "cup.png"
    Image.new("RGB", (20, 30), "white").save(image_path)
    (uploads / "123_specs.txt").write_text("商品容量：350ml。材质：陶瓷。", encoding="utf-8")
    with patch.object(settings, "TEMP_DIR", str(uploads)), patch.object(settings, "RESULT_DIR", str(results)), patch.object(settings, "SESSION_DIR", str(sessions)):
        engine = WorkflowEngine()
        with patch("api.routers.workflow.workflow_engine", engine):
            response = TestClient(app).post("/api/project/start", json={
                "scenario": "product_detail", "idea": "做一套详情图",
                "reference_image": str(image_path), "file_path": "123_specs.txt",
                "llm_model": "deepseek-chat", "vlm_model": "qwen3.5-plus",
                "image_t2i_model": "doubao-seedream-5-0-260128", "image_it2i_model": "doubao-seedream-5-0-260128",
            })
        assert response.status_code == 200, response.text
        created = response.json()
        assert "350ml" in created["params"]["idea"]
        assert len(created["stages"]) == 3
        image_path.unlink()
        reloaded = WorkflowEngine().get_state(created["session_id"])
        assert reloaded.scenario_id == "product_detail"
        assert Path(reloaded.meta["reference_image"]).is_file()
        _, data = engine.prepare_stage_execution(created["session_id"], "script_generation", {})
        assert data["reference_image"] == reloaded.meta["reference_image"]


def test_engine_uses_real_product_without_calling_image_generation(tmp_path, monkeypatch):
    from core.orchestrator import WorkflowEngine
    from models.image_client import ImageClient

    monkeypatch.chdir(tmp_path)
    source = tmp_path / "source.png"
    Image.new("RGB", (20, 30), "white").save(source)
    with patch.object(settings, "RESULT_DIR", str(tmp_path)), patch.object(settings, "SESSION_DIR", str(tmp_path / "sessions")):
        engine = WorkflowEngine()
        engine.create_session("demo", {"scenario": "ecommerce_ad", "reference_image": str(source),
            "workflow_stages": engine.scenarios.get("ecommerce_ad").ui["legacy_stages"],
            "image_t2i_model": "doubao-seedream-5-0-260128", "vlm_model": "qwen3.5-plus"})
        state = engine.get_state("demo")
        state.artifacts["script_generation"] = {"characters": [{
            "character_id": "char_cup", "name": "马克杯", "description": "燕麦白陶瓷马克杯", "species": "商品",
        }], "settings": []}
        _, data = engine.prepare_stage_execution("demo", "character_design", {})
        with patch.object(ImageClient, "generate_image", side_effect=AssertionError("不应重新生成真实商品")):
            result = asyncio.run(engine.execute_stage(state, "character_design", data))
        product = result["payload"]["characters"][0]
        assert product["status"] == "done"
        assert "_upload_" in product["selected"]
        assert Path(product["selected"]).read_bytes() == source.read_bytes()
        assert state.status["character_design"] == "completed"
