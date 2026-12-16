"""电商场景扩展：优先使用商家上传的实物图，保留通用设定阶段的产物结构。"""

import re
import shutil
import os
import json
from pathlib import Path

from config import settings
from core.agents.character_agent import CharacterDesignerAgent
from core.agents.reference_agent import ReferenceGeneratorAgent
from path_security import resolve_allowed_local_file
from .delivery import deliver_image
from .quality import acceptable, apply_quality, discard_generated, finish_quality, query_review, read_review, rejected, save_review, service_failure


class CommerceCharacterDesigner(CharacterDesignerAgent):
    def __init__(self):
        super().__init__()
        self._last_reviews = {}

    def _evaluate_with_vlm(self, image_path, description, asset_type, vlm_model="qwen3.5-plus"):
        category = "setting" if asset_type == "settings" else "character"
        field = "setting_description" if asset_type == "settings" else "character_description"
        prompt = self._prompt(category, "eval_" + category, "zh").format(**{field: description})
        review = query_review(prompt, [image_path], vlm_model)
        return review

    def _select_best_with_vlm(self, image_paths, *args, **kwargs):
        # 选优只允许在已经通过验收的版本中进行。
        passed = [path for path in image_paths if acceptable(read_review(path))]
        return (passed[-1], read_review(passed[-1])) if passed else (None, rejected("所有候选图均未通过验收"))

    def _generate_one(self, img_client, asset_id, name, desc, asset_type, style, species,
                      t2i_model, vlm_model, sid, max_iterations=2):
        style_prompt = self._get_style_prompt(style)
        base = (self._char_prompt(name, desc, style_prompt, species) if asset_type == "characters"
                else self._setting_prompt(name, desc, style_prompt))
        current = base
        review = rejected("未成功生成图片")
        # 首次生成 + 最多一次自动重试，调用方也不能把上限调大。
        for attempt in range(min(max_iterations, 2)):
            self._check_cancel()
            path = self._next_version_path(sid, asset_type, asset_id)
            try:
                signature = json.dumps([base, t2i_model, getattr(self, "_image_ratio", "16:9"), getattr(self, "_image_resolution", "720P")], ensure_ascii=False)
                from models.config_model import resolve_provider
                delivered, review = deliver_image(
                    f"{sid}:{asset_type}:{asset_id}", signature, path,
                    lambda: img_client.generate_image(prompt=current, model=t2i_model, session_id=str(sid),
                        save_dir=os.path.dirname(path), video_ratio=getattr(self, "_image_ratio", "16:9"),
                        resolution=getattr(self, "_image_resolution", "720P"), download=False),
                    lambda image: self._evaluate_with_vlm(image, desc, asset_type, vlm_model),
                    provider=resolve_provider(t2i_model) or "ark",
                    progress=lambda message, preview: self._report_progress("图片处理", f"{name}：{message}", 50,
                        data={"asset_complete": {"type": asset_type, "id": asset_id, "status": "running",
                                                 "transfer_phase": message, "preview_url": preview}}),
                )
                if delivered and acceptable(review):
                    save_review(path, review)
                    return asset_id, path, review
                discard_generated(path)
                if review.get("service_error"):
                    break
                if attempt == 0:
                    current = self._apply_eval_feedback_to_prompt(base, review, attempt)
                    self._report_progress("素材验收", f"{name}未通过，重试 1/1", 0)
            except Exception:
                discard_generated(path)
                review = service_failure("图片生成或验收执行异常，请检查服务后重试")
                break
        self._last_reviews[(sid, asset_type, asset_id)] = review
        return asset_id, None, review

    def _build_asset_info(self, *args, **kwargs):
        item = super()._build_asset_info(*args, **kwargs)
        latest = self._last_reviews.get(tuple(args[:3]), rejected("尚无合格图片"))
        item["evaluation"] = latest
        item = apply_quality(item)
        item.update(retry_action=latest.get("retry_action", ""),
                    delivery_error="；".join(latest.get("issues", [])) if latest.get("retry_action") else "")
        return item

    def _build_payload(self, *args, **kwargs):
        return finish_quality(super()._build_payload(*args, **kwargs), ("characters", "settings"))

    def seed_reference_image(self, input_data):
        source = input_data.get("reference_image")
        if not source:
            return
        source = resolve_allowed_local_file(source, [settings.RESULT_DIR])
        characters = self._read_script_data(input_data)["characters"]
        products = [(key, item) for key, item in characters.items() if item.get("species") == "商品"]
        if not products:
            raise ValueError("未识别到商品，请在文案阶段将主体设为商品后重试")
        # 首版一次处理一个商品；模特等其他主体仍走原有生成流程。
        asset_id, _ = products[0]
        sid = str(input_data["session_id"])
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", sid) or not re.fullmatch(r"[a-zA-Z0-9_-]+", asset_id):
            raise ValueError("商品素材 ID 格式无效")
        if self._list_versions(sid, "characters", asset_id):
            return
        target = Path(self._asset_base(sid)) / "characters" / (asset_id + "_upload_v1" + Path(source).suffix.lower())
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)

    async def process(self, input_data, intervention=None):
        from models.image_client import ImageClient
        from models.image_seedream import validate_seedream_size
        from models.config_model import resolve_provider
        input_data = self._merge_session_params(input_data)
        self._image_ratio = input_data.get("video_ratio") or "16:9"
        self._image_resolution = input_data.get("video_resolution") or settings.CONFIG["generation"]["video_resolution"]
        needs_generation = bool(intervention and (intervention.get("regenerate_characters") or intervention.get("regenerate_settings")))
        if not intervention:
            definitions = self._read_script_data(input_data)
            needs_generation = bool(definitions["settings"] or not input_data.get("reference_image"))
        model = input_data.get("image_t2i_model", "")
        if needs_generation and (resolve_provider(model) == "ark" or "seedream" in model):
            validate_seedream_size(model, ImageClient.resolve_size(self._image_ratio, self._image_resolution))
        if not intervention:
            self.seed_reference_image(input_data)
            # 通用阶段会跳过已有文件；电商阶段须重试已有但未合格的图片。
            definitions = self._read_script_data(input_data)
            retry = {}
            for key in ("characters", "settings"):
                bad = [aid for aid in definitions[key]
                       if not any(acceptable(read_review(p)) for p in self._list_versions(input_data["session_id"], key, aid))]
                if bad:
                    retry["regenerate_" + key] = bad
            if retry:
                input_data = {**input_data, **definitions}
                intervention = retry
        return await super().process(input_data, intervention)


class CommerceReferenceGenerator(ReferenceGeneratorAgent):
    """商品图优先输入，成图与商品参考图共同送入 VLM 对照验收。"""

    def __init__(self):
        super().__init__()
        self._last_reviews = {}

    def _build_asset_map(self, character_design):
        result = super()._build_asset_map(character_design)
        for item in character_design.get("settings", []):
            path = item.get("selected")
            if not path or not acceptable(read_review(path)):
                raise ValueError("背景素材尚未通过验收，请返回商品设定重新生成背景")
        source = getattr(self, "_product_source", None)
        products = [source] if source else [p for p in result["characters"].values() if "_upload" in Path(p).stem]
        result["product_refs"] = products or list(result["characters"].values())[:1]
        return result

    def _collect_refs(self, segment, asset_map, char_id_map, setting_id_map):
        refs = super()._collect_refs(segment, asset_map, char_id_map, setting_id_map)
        products = [os.path.abspath(p) for p in asset_map.get("product_refs", [])]
        if not products:
            raise ValueError("缺少商品参考图，请先上传实物图或确认商品素材")
        return list(dict.fromkeys(products + refs))[:10]

    def evaluate_product_image(self, image_path, product_refs, description, plot, visual_prompt, setting_description, vlm_model):
        prompt = self._prompt("reference", "eval_first_frame", "zh").format(
            plot=plot, visual_prompt=visual_prompt, character_description=description, setting_description=setting_description)
        prompt += "\n图片顺序：第1张是待验收成图，第2张起是商品外观参考。必须实际对照两者的品类、轮廓、结构、颜色、材质、标识；明显不一致列入硬性失败项。背景风格相似不能代替商品一致。无法确认时不通过。"
        review = query_review(prompt, [image_path] + product_refs, vlm_model)
        return review

    def _generate_one(self, img_client, sid, segment, first_frame_prompt, refs, style, it2i_model, t2i_model,
                      video_ratio="16:9", resolution="1080P", vlm_model="qwen3.5-plus",
                      character_description="", setting_description="", max_versions=2):
        segment_id = segment.get("segment_id", "")
        if not refs:
            return segment_id, None, rejected("缺少商品参考图，不能保证商品一致性")
        plot = segment.get("shots", [{}])[0].get("content", "") if segment.get("shots") else ""
        constraint = ("\n参考图1是商品外观依据，只参考其中的商品；后续图片仅参考环境和布光。"
                      "保留商品品类、轮廓、结构、颜色、材质、标识，不得替换成其他商品、包装或品牌。"
                      "只生成策划明确要求的文字，不添加其他文字。")
        current = first_frame_prompt
        review = rejected("未成功生成图片")
        for version in range(min(max_versions, 2)):
            self._check_cancel()
            path = self._next_version_path(sid, segment_id)
            signature = json.dumps([first_frame_prompt, refs, style, it2i_model, video_ratio, resolution], ensure_ascii=False)
            from models.config_model import resolve_provider
            delivered, review = deliver_image(
                f"{sid}:scenes:{segment_id}", signature, path,
                lambda: img_client.generate_image(
                    prompt=f"{self._get_style_prompt(style)}, {current}{constraint}", image_paths=refs,
                    model=it2i_model, session_id=str(sid), save_dir=os.path.dirname(path),
                    video_ratio=video_ratio, resolution=resolution, download=False),
                lambda image: self.evaluate_product_image(image, refs[:1], character_description, plot, current,
                                                         setting_description, vlm_model),
                provider=resolve_provider(it2i_model) or "ark",
                progress=lambda message, preview: self._report_progress("图片处理", f"{segment_id}：{message}", 50,
                    data={"asset_complete": {"type": "scenes", "id": segment_id, "status": "running",
                                             "transfer_phase": message, "preview_url": preview}}),
            )
            review["final_visual_prompt"] = first_frame_prompt if review.get("service_error") else current
            if delivered and acceptable(review):
                save_review(path, review)
                return segment_id, path, review
            discard_generated(path)
            if review.get("service_error"):
                break
            if version == 0:
                current = self._apply_eval_feedback_to_visual_prompt(current, review, version)
                self._report_progress("主图验收", "商品或画面不合格，重试 1/1", 0)
        self._last_reviews[segment_id] = review
        return segment_id, None, review

    def _build_payload(self, *args, **kwargs):
        result = super()._build_payload(*args, **kwargs)
        for item in result["payload"].get("scenes", []):
            latest = self._last_reviews.get(item["id"], rejected("尚无合格图片"))
            item["evaluation"] = latest
            item.update(retry_action=latest.get("retry_action", ""),
                        delivery_error="；".join(latest.get("issues", [])) if latest.get("retry_action") else "")
        return finish_quality(result, ("scenes",))

    async def process(self, input_data, intervention=None):
        from models.image_client import ImageClient
        from models.image_seedream import validate_seedream_size
        from models.config_model import resolve_provider
        input_data = self._merge_session_params(input_data)
        input_data["resolution"] = input_data.get("video_resolution") or settings.CONFIG["generation"]["video_resolution"]
        model = input_data.get("image_it2i_model", "")
        if resolve_provider(model) == "ark" or "seedream" in model:
            validate_seedream_size(model, ImageClient.resolve_size(input_data.get("video_ratio") or "16:9", input_data["resolution"]))
        source = input_data.get("reference_image") or self._session_meta(input_data).get("reference_image")
        self._product_source = str(resolve_allowed_local_file(source, [settings.RESULT_DIR])) if source else None
        return await super().process(input_data, intervention)
