import asyncio
from pathlib import Path
from unittest.mock import patch

import pytest

from scenarios.ecommerce_ad.agents import CommerceCharacterDesigner


@pytest.fixture(autouse=True)
def private_delivery_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr("models.image_delivery.JOB_ROOT", tmp_path / "jobs")


def test_rejected_background_is_not_selected_from_disk(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agent = CommerceCharacterDesigner()
    path = Path(agent._next_version_path("demo", "settings", "set_studio"))
    path.write_bytes(b"image")
    result = agent._build_payload("demo", {}, {"set_studio": {"name": "影棚", "description": "空背景"}})
    item = result["payload"]["settings"][0]
    assert item["status"] == "failed"
    assert item["selected"] == ""
    assert item["versions"] == []
    assert not path.exists()
    assert result["requires_intervention"] is True


def test_background_all_retries_rejected_never_falls_back(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agent = CommerceCharacterDesigner()
    rejected = {"score": 4, "is_acceptable": False, "hard_failures": ["无关商品"], "issues": ["护肤品"]}
    def generate(**kwargs):
        path = tmp_path / "generated.png"
        path.write_bytes(b"image")
        return [str(path)]
    from types import SimpleNamespace
    with patch.object(agent, "_evaluate_with_vlm", return_value=rejected), patch("models.vlm_client.VLM.query", side_effect=AssertionError("不能用选优覆盖失败")):
        _, selected, _ = agent._generate_one(SimpleNamespace(generate_image=generate), "set_a", "空影棚", "空背景", "settings", "realistic", "", "seedream", "vlm", "demo", max_iterations=2)
    assert selected is None
    assert not list(Path("code/result/image/demo/Assets/settings").glob("*.png"))


def test_vlm_unavailable_does_not_pass_background(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agent = CommerceCharacterDesigner()
    with patch("models.vlm_client.VLM.query", side_effect=RuntimeError("offline")):
        result = agent._evaluate_with_vlm("missing.png", "空背景", "settings")
    assert result["is_acceptable"] is False


def test_final_image_uses_product_first_and_compares_real_image(tmp_path):
    from scenarios.ecommerce_ad.agents import CommerceReferenceGenerator
    from scenarios.ecommerce_ad.quality import save_review

    product, background, generated = [tmp_path / name for name in ("cup_upload_v1.png", "studio.png", "result.png")]
    for path in (product, background, generated):
        path.write_bytes(b"image")
    save_review(str(background), {"score": 9, "is_acceptable": True, "hard_failures": []})
    agent = CommerceReferenceGenerator()
    asset_map = agent._build_asset_map({"characters": [{"id": "cup", "selected": str(product)}], "settings": [{"id": "studio", "selected": str(background)}]})
    refs = agent._collect_refs({"characters": [], "location": "影棚"}, asset_map, {"杯子": "cup"}, {"影棚": "studio"})
    assert refs == [str(product), str(background)]
    captured = {}
    def query(*args, **kwargs):
        captured.update(kwargs)
        return '{"score": 3, "is_acceptable": false, "hard_failures": ["杯型改变"]}'
    with patch("models.vlm_client.VLM.query", side_effect=query):
        review = agent.evaluate_product_image(str(generated), refs[:1], "杯子", "策划", "提示词", "空影棚", "vlm")
    assert captured["image_paths"] == [str(generated), str(product)]
    assert review["is_acceptable"] is False


def test_final_payload_does_not_promote_rejected_history(tmp_path, monkeypatch):
    from scenarios.ecommerce_ad.agents import CommerceReferenceGenerator
    monkeypatch.chdir(tmp_path)
    agent = CommerceReferenceGenerator()
    path = Path(agent._next_version_path("demo", "shot_1"))
    path.write_bytes(b"image")
    result = agent._build_payload("demo", [{"segment_id": "shot_1"}])
    assert result["payload"]["scenes"][0]["selected"] == ""
    assert result["requires_intervention"] is True


def test_quality_gate_survives_old_selection_and_blocks_continue(tmp_path):
    from config import settings
    from core.orchestrator import WorkflowEngine
    with patch.object(settings, "SESSION_DIR", str(tmp_path)):
        engine = WorkflowEngine()
        engine.create_session("quality", {"scenario": "ecommerce_ad"})
        state = engine.get_state("quality")
        state.current_stage = "character_design"
        state.artifacts["character_design"] = {"quality_control": True, "characters": [], "settings": [
            {"id": "studio", "selected": "rejected.png", "versions": ["rejected.png"], "accepted_versions": [], "status": "done"},
        ]}
        engine._recalculate_all_statuses(state)
        assert state.artifacts["character_design"]["settings"][0]["selected"] == ""
        result = asyncio.run(engine.continue_workflow("quality"))
        assert result["status"] == "waiting"
        assert str(state.current_stage) == "character_design"


def test_accepted_background_survives_agent_reload(tmp_path, monkeypatch):
    from scenarios.ecommerce_ad.quality import save_review
    monkeypatch.chdir(tmp_path)
    path = Path(CommerceCharacterDesigner()._next_version_path("demo", "settings", "set_a"))
    path.write_bytes(b"image")
    save_review(str(path), {"score": 8, "is_acceptable": True, "hard_failures": []})
    item = CommerceCharacterDesigner()._build_asset_info("demo", "settings", "set_a", "影棚", "空背景")
    assert item["selected"] == str(path)
    assert item["accepted_versions"] == [str(path)]


def test_final_generation_retries_but_never_accepts_wrong_product(tmp_path, monkeypatch):
    from scenarios.ecommerce_ad.agents import CommerceReferenceGenerator
    from types import SimpleNamespace
    monkeypatch.chdir(tmp_path)
    agent = CommerceReferenceGenerator()
    calls = []
    def generate(**kwargs):
        calls.append(kwargs)
        path = tmp_path / "generated.png"
        path.write_bytes(b"image")
        return [str(path)]
    wrong = {"score": 2, "is_acceptable": False, "hard_failures": ["杯子被替换为护肤品"]}
    with patch.object(agent, "evaluate_product_image", return_value=wrong):
        _, selected, review = agent._generate_one(SimpleNamespace(generate_image=generate), "demo", {"segment_id": "shot_1"}, "主图", ["cup.png", "studio.png"], "realistic", "i2i", "t2i", max_versions=2)
    assert selected is None
    assert len(calls) == 2
    assert all(call["image_paths"] == ["cup.png", "studio.png"] and call["model"] == "i2i" for call in calls)
    assert review["is_acceptable"] is False


@pytest.mark.parametrize("response", ['not json', '{"score": 9}', '{"score": 9, "is_acceptable": true, "hard_failures": ["其他商品"]}'])
def test_malformed_or_contradictory_judge_response_is_rejected(response):
    from scenarios.ecommerce_ad.quality import query_review
    with patch("models.vlm_client.VLM.query", return_value=response):
        assert query_review("验收", [], "vlm")["is_acceptable"] is False


def test_judge_access_denied_has_actionable_error():
    from scenarios.ecommerce_ad.quality import query_review
    with patch("models.vlm_client.VLM.query", side_effect=RuntimeError("Access denied; overdue-payment")):
        review = query_review("验收", [], "vlm")
    assert review["is_acceptable"] is False
    assert "账户状态" in review["issues"][0]


def test_regeneration_merge_drops_old_rejected_gallery():
    from core.orchestrator import WorkflowEngine
    previous = {"quality_control": True, "settings": [{"id": "a", "versions": ["bad1", "bad2"], "selected": "bad1"}]}
    current = {"quality_control": True, "settings": [{"id": "a", "versions": [], "selected": "", "status": "failed", "accepted_versions": []}]}
    result = WorkflowEngine._merge_item_regeneration_payload(previous, current, ["settings"], {"settings": {"a"}})
    assert result["settings"][0]["versions"] == []
    assert result["settings"][0]["selected"] == ""


@pytest.mark.parametrize("kind", ["background", "final"])
def test_default_is_one_retry_and_failed_files_are_removed(tmp_path, monkeypatch, kind):
    from scenarios.ecommerce_ad.agents import CommerceReferenceGenerator
    from types import SimpleNamespace
    monkeypatch.chdir(tmp_path)
    calls = []
    def generate(**kwargs):
        calls.append(kwargs)
        path = tmp_path / "generated.png"
        path.write_bytes(b"image")
        return [str(path)]
    bad = {"score": 2, "is_acceptable": False, "hard_failures": ["商品错误"]}
    agent = CommerceCharacterDesigner() if kind == "background" else CommerceReferenceGenerator()
    method = "_evaluate_with_vlm" if kind == "background" else "evaluate_product_image"
    with patch.object(agent, method, return_value=bad):
        if kind == "background":
            result = agent._generate_one(SimpleNamespace(generate_image=generate), "set_a", "影棚", "空背景", "settings", "realistic", "", "seedream", "vlm", "demo")
        else:
            result = agent._generate_one(SimpleNamespace(generate_image=generate), "demo", {"segment_id": "shot_1"}, "主图", ["cup.png"], "realistic", "i2i", "t2i")
    assert result[1] is None
    assert len(calls) == 2
    assert not list(Path("code/result").rglob("*.png"))


@pytest.mark.parametrize("kind", ["background", "final"])
def test_judge_service_failure_stops_without_regenerating(tmp_path, monkeypatch, kind):
    from scenarios.ecommerce_ad.agents import CommerceReferenceGenerator
    from types import SimpleNamespace
    monkeypatch.chdir(tmp_path)
    calls = []
    def generate(**kwargs):
        calls.append(kwargs)
        path = tmp_path / "generated.png"
        path.write_bytes(b"image")
        return [str(path)]
    bad = {"score": 0, "is_acceptable": False, "hard_failures": ["接口异常"], "service_error": True}
    agent = CommerceCharacterDesigner() if kind == "background" else CommerceReferenceGenerator()
    method = "_evaluate_with_vlm" if kind == "background" else "evaluate_product_image"
    with patch.object(agent, method, return_value=bad):
        if kind == "background":
            result = agent._generate_one(SimpleNamespace(generate_image=generate), "set_a", "影棚", "空背景", "settings", "realistic", "", "seedream", "vlm", "demo")
        else:
            result = agent._generate_one(SimpleNamespace(generate_image=generate), "demo", {"segment_id": "shot_1"}, "主图", ["cup.png"], "realistic", "i2i", "t2i")
    assert result[1] is None
    assert len(calls) == 1


def test_background_generation_uses_selected_size(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from scenarios.ecommerce_ad.quality import service_failure
    monkeypatch.chdir(tmp_path)
    agent = CommerceCharacterDesigner()
    agent._image_ratio, agent._image_resolution = "9:16", "720P"
    captured = {}
    def generate(**kwargs):
        captured.update(kwargs)
        p = tmp_path / "generated.png"
        p.write_bytes(b"image")
        return [str(p)]
    with patch.object(agent, "_evaluate_with_vlm", return_value=service_failure("offline")):
        agent._generate_one(SimpleNamespace(generate_image=generate), "set_a", "背景", "墙面", "settings", "realistic", "", "seedream", "vlm", "demo")
    assert captured["resolution"] == "720P"
    assert captured["video_ratio"] == "9:16"


def test_stage_settings_reach_background_and_final_generation():
    from core.agents.character_agent import CharacterDesignerAgent
    from core.agents.reference_agent import ReferenceGeneratorAgent
    from scenarios.ecommerce_ad.agents import CommerceReferenceGenerator
    data = {"session_id": "demo", "image_t2i_model": "doubao-seedream-4-0-20260415",
            "image_it2i_model": "doubao-seedream-4-0-20260415",
            "_session_meta": {"video_ratio": "9:16", "video_resolution": "720P"}}
    background = CommerceCharacterDesigner()
    with patch.object(CharacterDesignerAgent, "process", return_value={"payload": {}}):
        asyncio.run(background.process(data, {"regenerate_settings": ["set_a"]}))
    assert (background._image_ratio, background._image_resolution) == ("9:16", "720P")
    final = CommerceReferenceGenerator()
    with patch.object(ReferenceGeneratorAgent, "process", return_value={"payload": {}}) as process:
        asyncio.run(final.process(data))
    actual = process.call_args.args[0]
    assert actual["resolution"] == "720P"
    assert actual["video_ratio"] == "9:16"


def test_background_manual_download_retry_uses_original_generation(tmp_path, monkeypatch):
    import requests
    from types import SimpleNamespace
    from unittest.mock import Mock
    from tests.test_image_delivery import response
    monkeypatch.chdir(tmp_path)
    client = SimpleNamespace(generate_image=Mock(return_value=["https://provider.example/image"]))
    judge = Mock(return_value={"score": 9, "is_acceptable": True, "hard_failures": []})
    arguments = (client, "set_a", "背景", "墙面", "settings", "realistic", "", "seedream", "vlm", "demo")
    monkeypatch.setattr("requests.get", Mock(side_effect=requests.Timeout()))
    first = CommerceCharacterDesigner()
    with patch.object(first, "_evaluate_with_vlm", judge):
        assert first._generate_one(*arguments)[1] is None
    failed = first._build_asset_info("demo", "settings", "set_a", "背景", "墙面")
    assert failed["retry_action"] == "download"
    monkeypatch.setattr("requests.get", lambda *a, **kw: response())
    second = CommerceCharacterDesigner()
    with patch.object(second, "_evaluate_with_vlm", judge):
        assert second._generate_one(*arguments)[1] is not None
    done = second._build_asset_info("demo", "settings", "set_a", "背景", "墙面")
    assert done["status"] == "done"
    assert done["retry_action"] == ""
    assert client.generate_image.call_count == 1
    assert judge.call_count == 1
