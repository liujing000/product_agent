"""图片专用工作流：资料确认 → 一次整组策划 → 原图排版 / 直接图生图。"""

import asyncio
import hashlib
import json
import re
import time
from pathlib import Path

from config import settings
from core.agents.base_agent import AgentInterface
from models.llm_client import LLM
from models.image_client import ImageClient
from models.config_model import get_max_concurrency, resolve_provider
from models.image_seedream import validate_seedream_size
from path_security import resolve_allowed_local_file
from scenarios.ecommerce_ad.agents import CommerceReferenceGenerator
from scenarios.ecommerce_ad.quality import acceptable, read_review, save_review, service_failure, query_review, discard_generated
from .render import render_card
from .design import consumer_copy, normalize_design, INTERNAL_TITLES, RENDER_REVISION, SUBJECT_TEXT_CONSTRAINT


POSTER_ROLES = ["商品主图", "核心卖点图", "使用场景图"]
DETAIL_ROLES = ["商品概览", "已确认卖点", "外观细节", "规格参数", "使用场景"]


class ProductBriefAgent(AgentInterface):
    async def process(self, input_data, intervention=None):
        data = self._merge_session_params(input_data)
        source = data.get("reference_image") or self._session_meta(data).get("reference_image")
        if not source:
            raise ValueError("请先上传商品实图，再制作电商图片")
        source = str(resolve_allowed_local_file(source, [settings.RESULT_DIR]))
        facts = dict(data.get("brief_values") or {})
        # 修改资料后由用户重新执行后续策划，禁止沿用旧成图。
        if intervention and isinstance(intervention.get("brief_values"), dict):
            facts.update(intervention["brief_values"])
        return {"payload": {"title": facts.get("product_name") or "商品图片制作",
                    "brief_values": facts, "original_text": data.get("idea", ""),
                    "reference_image": source, "image_workflow": True,
                    "note": "原图排版完整保留照片和原背景；AI 场景图会对照商品实图验收。未提供的参数、功效、价格和优惠不补写。"},
                "stage_completed": True, "requires_intervention": True}


class ImagePlanAgent(AgentInterface):
    """一次 LLM 调用只设计构图，张数/用途/商品事实由程序约束。"""

    def build_plan(self, data, brief, layouts):
        facts = brief.get("brief_values") or data.get("brief_values") or {}
        roles = DETAIL_ROLES if self.stage_options.get("detail") else POSTER_ROLES
        mode = facts.get("production_mode", "mixed")
        if mode not in ("mixed", "original", "ai"):
            raise ValueError("不支持的图片制作方式")
        groups = max(1, min(10, int(data.get("episodes") or 1)))
        episodes = []
        for group in range(1, groups + 1):
            segments = []
            for index, role in enumerate(roles, 1):
                layout = layouts[(group - 1) * len(roles) + index - 1]
                render_mode = "ai" if mode == "ai" or (mode == "mixed" and index == len(roles)) else "original"
                name = facts.get("product_name") or "商品"
                title, body = consumer_copy(role, facts, layout.get("headline"))
                design = normalize_design(layout, index - 1)
                composition = layout["composition"]
                visual = (f"电商{role}，只展示参考图中的同一商品。{composition}。"
                          "保持商品形状、结构、颜色、材质和标识；不添加包装或其他商品。"
                          "不生成文字、水印、虚构标识，文字由系统在后续排版。")
                visual += f"标题预留在画面{'上方' if design['layout'].startswith('top') else '下方'}{'左侧' if design['layout'].endswith('left') else '右侧'}，该区域保持简洁留白，商品放在其对侧，避免占用文字区域。"
                visual += SUBJECT_TEXT_CONSTRAINT
                segments.append({"segment_id": f"seg_{group:02d}_{index:02d}", "segment_number": index,
                    "episode_number": group, "role": role, "title": title, "body": body,
                    "render_mode": render_mode, "design": design, "location": role, "characters": [name],
                    "visual_prompt": visual, "shots": [{"shot_number": 1, "shot_type": "商品展示",
                        "content": composition, "visual_prompt": visual, "duration": 0}]})
            episodes.append({"episode_number": group, "episode_title": facts.get("product_name") or "商品图片",
                             "segments": segments})
        return {"episodes": episodes, "image_workflow": True, "brief_values": facts,
                "reference_image": brief.get("reference_image"), "plan_version": 3}

    async def process(self, input_data, intervention=None):
        data = self._merge_session_params(input_data)
        brief = self._session_artifact(input_data, "script_generation")
        roles = DETAIL_ROLES if self.stage_options.get("detail") else POSTER_ROLES
        existing = self._session_artifact(input_data, "storyboard")
        if intervention and intervention.get("modified_storyboard"):
            # 仅接受现有槽位的构图/标题/文案修改，不能注入路径或改变图片数量。
            updated = json.loads(json.dumps(existing))
            incoming = {s.get("segment_id"): s for e in intervention["modified_storyboard"] for s in e.get("segments", [])}
            for episode in updated.get("episodes", []):
                for segment in episode["segments"]:
                    edit = incoming.get(segment["segment_id"], {})
                    for key in ("title", "body", "visual_prompt"):
                        if isinstance(edit.get(key), str):
                            segment[key] = edit[key][:4000]
                    if edit.get("shots"):
                        segment["shots"][0]["content"] = str(edit["shots"][0].get("content", ""))[:4000]
                    if "design" in edit:
                        segment["design"] = normalize_design(edit["design"], segment["segment_number"] - 1)
            return {"payload": updated, "stage_completed": True, "requires_intervention": True,
                    "invalidate_stages": ["reference_generation"]}
        self._report_progress("整组策划", f"一次规划 {len(roles)} 张图片的用途与构图", 15)
        groups = max(1, min(10, int(data.get("episodes") or 1)))
        facts_text = brief.get("original_text") or data.get("idea", "")
        prompt = self._prompt("commerce", "image_plan").format(
            facts=facts_text, roles=json.dumps(roles * groups, ensure_ascii=False))
        prompt += "\n同一组用途固定，多组时做不同构图方案。可在 JSON 中额外返回 facts 对象，只从资料逐字摘录 product_name/specifications/selling_points/audience/detail_features/specifications_table；不推断、不改写、不补充。"
        response = await asyncio.to_thread(self._cancellable_query, LLM(), prompt, [], self._require_input(data, "llm_model"))
        text = str(getattr(response, "content", response))
        try:
            result = json.loads(text[text.index("{"):text.rindex("}") + 1])
            layouts = result["images"]
            if len(layouts) != len(roles) * groups or any(not isinstance(item.get("composition"), str) or not item["composition"].strip() for item in layouts):
                raise ValueError()
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ValueError("图片策划返回格式不完整，请重新策划；尚未调用生图") from None
        facts = dict(brief.get("brief_values") or {})
        extracted = result.get("facts") or {}
        if isinstance(extracted, dict):
            for key in ("product_name", "specifications", "selling_points", "audience", "detail_features", "specifications_table"):
                value = extracted.get(key)
                if not facts.get(key) and isinstance(value, str) and value.strip() and value.strip() in facts_text:
                    facts[key] = value.strip()
        brief = {**brief, "brief_values": facts}
        return {"payload": self.build_plan(data, brief, layouts), "stage_completed": True, "requires_intervention": True}


class CommerceImageGenerator(CommerceReferenceGenerator):
    """复用下载/严格验收机制，完全跳过背景预生成和逐图首帧提示词 LLM。"""

    def evaluate_product_image(self, image_path, product_refs, description, plot, visual_prompt, setting_description, vlm_model):
        prompt = self._prompt("reference", "eval_first_frame", "zh").format(
            plot=plot, visual_prompt=visual_prompt, character_description=description, setting_description=setting_description)
        prompt += ("\n第1张是待验收底图，第2张起是商品外观参考。对照品类、轮廓、结构、颜色、材质和标识，不一致或无法确认时不通过。"
                   "在验收JSON中额外返回subject_bbox：[left,top,right,bottom]，坐标相对第1张图片宽高归一化至0到1，"
                   "包围所有商品主体的完整轮廓（包括把手、盖子、边缘和标识），不要包含无关道具。无法可靠定位则返回null，禁止猜测。")
        return query_review(prompt, [image_path] + product_refs, vlm_model)

    def _review_finished(self, path, source, title, body, model):
        prompt = ("你是电商图片成品验收员。第1张是已完成图文排版的最终图片，第2张是商品实图。"
            "必须对照商品的形状、结构、颜色、材质与标识；检查最终文字可读性、商品是否被文字遮挡、画面是否有明显拼接割裂。"
            f"允许的主标题：{title}\n允许的正文：{body}\n"
            "无授权的价格、功效、Logo和促销信息必须判定失败。字体不能明显乱码，标题与主体不能相互遮挡。" + SUBJECT_TEXT_CONSTRAINT +
            "只输出JSON，包含score(1-10)、is_acceptable(boolean)、hard_failures(array)、issues(array)。"
            "硬性失败、明显遮挡、文字错误或低于7分均不通过，不要因为图片已生成就默认合格。")
        return query_review(prompt, [str(path), str(source)], model)

    async def process(self, input_data, intervention=None):
        started = time.monotonic()
        data = self._merge_session_params(input_data)
        sid = str(data["session_id"])
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", sid):
            raise ValueError("项目 ID 无效")
        plan = self._session_artifact(data, "storyboard")
        source = plan.get("reference_image") or self._session_artifact(data, "script_generation").get("reference_image")
        source = str(resolve_allowed_local_file(source, [settings.RESULT_DIR]))
        segments = [s for e in plan.get("episodes", []) for s in e.get("segments", [])]
        if not segments:
            raise ValueError("请先完成整组图片策划")
        for segment in segments:
            if not re.fullmatch(r"seg_\d{2}_\d{2}", segment.get("segment_id", "")):
                raise ValueError("图片 ID 无效")
        ratio, resolution = data.get("video_ratio") or "1:1", data.get("video_resolution") or "1080P"
        size = ImageClient.resolve_size(ratio, resolution)
        model = data.get("image_it2i_model") or ""
        forced = set((intervention or {}).get("regenerate_scenes") or [])
        current = self._session_artifact(data, "reference_generation")
        previous = {s["id"]: s for s in current.get("scenes", [])}
        pending, signatures, prompts, selected, render_sources, image_signatures = [], {}, {}, {}, {}, {}
        for segment in segments:
            key = segment["segment_id"]
            # 前端逐图编辑的描述优先，确保“编辑→重新生成”真实生效。
            old = previous.get(key, {})
            if plan.get("plan_version", 0) < 3 and old.get("render_revision", 0) >= RENDER_REVISION:
                segment["title"], segment["body"] = old.get("title", segment["title"]), old.get("body", segment["body"])
            elif segment.get("title") in INTERNAL_TITLES:
                segment["title"], segment["body"] = consumer_copy(segment.get("role"), plan.get("brief_values") or data.get("brief_values") or {})
            segment["design"] = normalize_design(old.get("design") if old.get("layout_override") else segment.get("design"), segment.get("segment_number", 1) - 1)
            if old.get("layout_override"):
                segment["title"], segment["body"] = old.get("title", segment["title"]), old.get("body", segment["body"])
            prompt = old.get("description") if key in forced else None
            prompts[key] = prompt or segment["visual_prompt"]
            if SUBJECT_TEXT_CONSTRAINT not in prompts[key]:
                prompts[key] += SUBJECT_TEXT_CONSTRAINT
            signature = hashlib.sha256(json.dumps([segment, prompts[key], source, ratio, resolution, model, data.get("style"), RENDER_REVISION], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            signatures[key] = signature
            image_signatures[key] = hashlib.sha256(json.dumps([prompts[key], source, ratio, resolution, model, data.get("style")], ensure_ascii=False).encode()).hexdigest()
            path = old.get("selected")
            if key not in forced and path and Path(path).is_file() and acceptable(read_review(path)) and old.get("plan_signature") == signature:
                selected[key] = path
                render_sources[key] = old.get("render_source", source)
            elif not forced or key in forced:
                pending.append(segment)
        if any(s["render_mode"] == "ai" for s in pending) and (resolve_provider(model) == "ark" or "seedream" in model):
            validate_seedream_size(model, size)
        if any(s["render_mode"] == "ai" for s in pending):
            self._require_input(data, "image_it2i_model")
            self._require_input(data, "vlm_model")
        # 字体可用性校验先于付费生图。
        from .render import font
        font(20)
        client = ImageClient(dashscope_api_key=settings.DASHSCOPE_API_KEY, dashscope_base_url=settings.DASHSCOPE_BASE_URL,
            gpt_api_key=settings.OPENAI_API_KEY, gpt_base_url=settings.OPENAI_BASE_URL, proxy=settings.provider_proxy("openai"),
            ark_api_key=settings.ARK_API_KEY, ark_base_url=settings.ARK_BASE_URL)
        semaphore = asyncio.Semaphore(min(3, get_max_concurrency(model, data.get("enable_concurrency", True))))
        completed = 0
        first_ready = None
        item_times = {}
        failures = {}
        if not intervention:
            self._report_progress("成图", "准备整组图片，合格后逐张展示", 5, data={"assets_preview": {
                "quality_control": True, "image_workflow": True, "scenes": [
                    {"id": s["segment_id"], "name": s["role"], "index": i, "episode": s["episode_number"],
                     "render_mode": s["render_mode"], "description": prompts[s["segment_id"]],
                     "selected": selected.get(s["segment_id"], ""),
                     "versions": [selected[s["segment_id"]]] if s["segment_id"] in selected else [],
                     "accepted_versions": [selected[s["segment_id"]]] if s["segment_id"] in selected else [],
                     "status": "done" if s["segment_id"] in selected else "pending"} for i, s in enumerate(segments, 1)]}})

        async def make(segment):
            nonlocal completed, first_ready
            key = segment["segment_id"]
            async with semaphore:
                item_started = time.monotonic()
                self._check_cancel()
                self._report_progress("成图", f"{segment['role']}：处理中", 10,
                    data={"asset_complete": {"type": "scenes", "id": key, "status": "running"}})
                try:
                    layout_started = False
                    target = self._next_version_path(sid, key)
                    if segment["render_mode"] == "original":
                        await asyncio.to_thread(render_card, source, target, size, segment["title"], segment["body"], segment["design"])
                        review = {"score": 8, "is_acceptable": True, "hard_failures": [],
                                  "source": "original_photo_layout", "note": "原图未重绘；程序检查文字溢出、对比度及主体避让；无法定位主体时使用照片外留白，不声称完成主观审美评估"}
                        render_sources[key] = source
                    else:
                        # AI 原始合格图留作排版恢复，排版失败不再次请求模型。
                        base = str(Path(target).with_name(key + "_base.png"))
                        review = read_review(base)
                        resume_layout = previous.get(key, {}).get("evaluation", {}).get("failure_stage") == "layout"
                        if not (Path(base).is_file() and acceptable(review) and review.get("image_signature") == image_signatures[key] and (key not in forced or resume_layout)):
                            _, image, review = await asyncio.to_thread(self._generate_one, client, sid, segment,
                                prompts[key], [source], data.get("style", "realistic"), model, data.get("image_t2i_model", ""),
                                ratio, resolution, self._require_input(data, "vlm_model"),
                                str(plan.get("brief_values", {}).get("specifications", "")), "")
                            if not image:
                                failures[key] = review
                                return
                            Path(image).replace(base)
                            Path(image + ".quality.json").unlink(missing_ok=True)
                            review["plan_signature"] = signatures[key]
                            review["image_signature"] = image_signatures[key]
                            save_review(base, review)
                        layout_started = True
                        await asyncio.to_thread(render_card, base, target, size, segment["title"], segment["body"], segment["design"])
                        render_sources[key] = base
                    review["layout_validation"] = json.loads(Path(target + ".layout.json").read_text(encoding="utf-8"))
                    if segment["render_mode"] == "ai":
                        finished_review = await asyncio.to_thread(self._review_finished, target, source, segment["title"], segment["body"], data["vlm_model"])
                        if not acceptable(finished_review):
                            discard_generated(target)
                            Path(target + ".layout.json").unlink(missing_ok=True)
                            failures[key] = {**finished_review, "failure_stage": "layout", "retry_action": "review"}
                            return
                        review = {**finished_review, "base_review": review,
                                  "layout_validation": review["layout_validation"], "review_stage": "finished_image"}
                    save_review(target, review)
                    selected[key] = target
                    if first_ready is None:
                        first_ready = round(time.monotonic() - started, 2)
                except Exception as exc:
                    self._check_cancel()
                    failures[key] = {**service_failure(str(exc)), "failure_stage": "layout" if layout_started or segment["render_mode"] == "original" else "generation"}
                finally:
                    completed += 1
                    item_times[key] = round(time.monotonic() - item_started, 2)
                    path = selected.get(key)
                    self._report_progress("成图", f"已完成 {len(selected)}/{len(segments)} 张", min(95, 10 + completed * 85 / max(1, len(pending))),
                        data={"asset_complete": {"type": "scenes", "id": key, "status": "done" if path else "failed",
                            "selected": path or "", "versions": [path] if path else [], "accepted_versions": [path] if path else [],
                            "evaluation": read_review(path) if path else failures.get(key, {}), "transfer_phase": "", "preview_url": ""}})
        await asyncio.gather(*(make(segment) for segment in pending))
        scenes = []
        for index, segment in enumerate(segments, 1):
            key, path = segment["segment_id"], selected.get(segment["segment_id"])
            review = read_review(path) if path else failures.get(key, service_failure("尚无合格图片"))
            scenes.append({"id": key, "name": segment["role"], "index": index, "episode": segment["episode_number"],
                "description": prompts[key], "visual_prompt": prompts[key], "title": segment["title"], "body": segment["body"],
                "render_mode": segment["render_mode"], "plan_signature": signatures[key],
                "design": segment["design"], "render_revision": RENDER_REVISION,
                "render_source": render_sources.get(key, ""),
                "layout_override": bool(previous.get(key, {}).get("layout_override")),
                "selected": path or "", "versions": [path] if path else [], "accepted_versions": [path] if path else [],
                "status": "done" if path else "failed", "evaluation": review,
                "retry_action": review.get("retry_action", ""), "delivery_error": "；".join(review.get("issues", []))})
        ready = all(s["selected"] for s in scenes)
        return {"payload": {"scenes": scenes, "quality_control": True, "image_workflow": True,
                    "metrics": {"elapsed_seconds": round(time.monotonic() - started, 2),
                                "first_ready_seconds": first_ready, "item_seconds": item_times,
                                "original_layouts": sum(s["render_mode"] == "original" for s in pending),
                                "ai_images_requested": sum(s["render_mode"] == "ai" for s in pending)}},
                "stage_completed": ready, "requires_intervention": not ready}
