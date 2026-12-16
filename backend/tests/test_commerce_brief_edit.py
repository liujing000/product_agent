import json
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from api.app import app
from config import settings
from core.orchestrator import WorkflowEngine


@pytest.fixture
def editing_project(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SESSION_DIR", str(tmp_path / "sessions"))
    monkeypatch.setattr(settings, "RESULT_DIR", str(tmp_path / "results"))
    monkeypatch.setattr(settings, "TEMP_DIR", str(tmp_path / "uploads"))
    source = Path(settings.RESULT_DIR) / "image/editme/source/reference.png"
    source.parent.mkdir(parents=True)
    Image.new("RGB", (20, 30), "white").save(source)
    engine = WorkflowEngine()
    scenario = engine.resolve_scenario("product_poster")
    idea = "【商品资料】\n商品名称：旧杯\n规格与外观：350ml\n\n【主图补充要求】\n奶油风\n\n" + scenario.ui["brief_intro"] + "\n\n附件：原始商家资料"
    engine.create_session("editme", {"scenario": "product_poster", "idea": idea, "reference_image": str(source),
        "brief_values": {"product_name": "旧杯", "specifications": "350ml", "production_mode": "mixed"}})
    state = engine.get_state("editme")
    state.current_stage = "script_generation"
    state.status["script_generation"] = "waiting"
    state.artifacts = {"script_generation": {"title": "旧杯", "brief_values": state.meta["brief_values"], "original_text": idea,
        "reference_image": str(source), "image_workflow": True}, "storyboard": {"episodes": [{"old": True}]},
        "reference_generation": {"scenes": [{"selected": "old-approved.png"}]}}
    return engine, source


def test_edit_brief_updates_persistent_inputs_and_invalidates_dependent_outputs(editing_project):
    engine, source = editing_project
    with patch("scenarios.commerce_images.router.workflow_engine", engine):
        client = TestClient(app)
        response = client.patch("/api/project/editme/brief", json={"brief_values": {
            "product_name": "新杯", "specifications": "500ml", "selling_points": "", "production_mode": "original"}, "requirements": "纯白背景"})
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["meta"]["brief_values"]["specifications"] == "500ml"
    assert "350ml" not in saved["meta"]["idea"]
    assert "附件：原始商家资料" in saved["meta"]["idea"]
    assert "纯白背景" in saved["meta"]["idea"]
    assert saved["status"] == {"script_generation": "waiting", "storyboard": "pending", "reference_generation": "pending"}
    assert "storyboard" not in saved["artifacts"]
    assert source.is_file()
    restored = WorkflowEngine().get_state("editme")
    assert restored.meta["brief_values"]["product_name"] == "新杯"
    _, next_input = engine.prepare_stage_execution("editme", "storyboard", {})
    assert next_input["brief_values"]["specifications"] == "500ml"


def test_brief_editor_schema_recovers_existing_requirements(editing_project):
    engine, _ = editing_project
    with patch("scenarios.commerce_images.router.workflow_engine", engine):
        response = TestClient(app).get("/api/project/editme/brief")
    assert response.status_code == 200
    data = response.json()
    assert data["requirements"] == "奶油风"
    assert any(field["id"] == "production_mode" for field in data["ui"]["brief_fields"])


def test_replacing_product_photo_preserves_original_file(editing_project):
    engine, source = editing_project
    replacement = Path(settings.TEMP_DIR) / "new.png"
    replacement.parent.mkdir()
    Image.new("RGB", (30, 40), "black").save(replacement)
    before = source.read_bytes()
    with patch("scenarios.commerce_images.router.workflow_engine", engine):
        response = TestClient(app).patch("/api/project/editme/brief", json={"brief_values": {
            "product_name": "新商品", "production_mode": "mixed"}, "requirements": "", "reference_image": str(replacement)})
    assert response.status_code == 200, response.text
    new_source = Path(response.json()["meta"]["reference_image"])
    assert new_source != source
    assert new_source.read_bytes() == replacement.read_bytes()
    assert source.read_bytes() == before


@pytest.mark.parametrize("bad", [{"production_mode": "unknown"}, {"api_key": "cannot-edit"}])
def test_editor_rejects_invalid_or_undeclared_fields(editing_project, bad):
    engine, _ = editing_project
    before = json.dumps(engine.get_state("editme").meta, sort_keys=True)
    with patch("scenarios.commerce_images.router.workflow_engine", engine):
        response = TestClient(app).patch("/api/project/editme/brief", json={"brief_values": bad, "requirements": ""})
    assert response.status_code == 400
    assert json.dumps(engine.get_state("editme").meta, sort_keys=True) == before


def test_running_job_blocks_brief_changes(editing_project):
    engine, _ = editing_project
    engine.get_state("editme").status["reference_generation"] = "running"
    with patch("scenarios.commerce_images.router.workflow_engine", engine):
        response = TestClient(app).patch("/api/project/editme/brief", json={"brief_values": {"product_name": "新杯"}, "requirements": ""})
    assert response.status_code == 409


def test_input_transaction_rolls_back_if_saving_fails(editing_project):
    engine, _ = editing_project
    state = engine.get_state("editme")
    before = json.dumps({"meta": state.meta, "artifacts": state.artifacts, "status": state.status}, sort_keys=True)
    with patch.object(engine, "save_session_to_disk", side_effect=OSError("disk failure")):
        with pytest.raises(OSError):
            engine.replace_stage_inputs("editme", "script_generation", {"idea": "new input"}, {"title": "new"})
    assert json.dumps({"meta": state.meta, "artifacts": state.artifacts, "status": state.status}, sort_keys=True) == before


def test_invalid_replacement_leaves_current_product_unchanged(editing_project, tmp_path):
    engine, source = editing_project
    outside = tmp_path / "not-uploaded.png"
    Image.new("RGB", (10, 10)).save(outside)
    before = source.read_bytes()
    with patch("scenarios.commerce_images.router.workflow_engine", engine):
        response = TestClient(app).patch("/api/project/editme/brief", json={"brief_values": {"product_name": "another"}, "reference_image": str(outside)})
    assert response.status_code == 400
    assert engine.get_state("editme").meta["reference_image"] == str(source)
    assert source.read_bytes() == before
