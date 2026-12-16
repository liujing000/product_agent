import json
from pathlib import Path

from PIL import Image

from scenarios.commerce_images.agents import ImagePlanAgent
from scenarios.commerce_images.render import render_card


def test_photo_fills_canvas_instead_of_remaining_a_small_thumbnail(tmp_path):
    source, target = tmp_path / "photo.png", tmp_path / "poster.png"
    Image.new("RGB", (240, 300), (20, 50, 220)).save(source)
    render_card(source, target, "1080*1080", "陶瓷马克杯", "350ml")
    with Image.open(target) as result:
        assert result.size == (1080, 1080)
        small = result.resize((100, 100))
        blue_pixels = sum(b > r + 60 and b > g + 60 for y in range(100) for x in range(100) for r, g, b in [small.getpixel((x, y))])
        assert blue_pixels > 4000  # 未定位主体时留出文字带，照片仍占主要面积。


def test_requested_anchor_and_readable_typography_are_recorded(tmp_path):
    source, target = tmp_path / "photo.png", tmp_path / "poster.png"
    Image.new("RGB", (720, 720), "#cdbca7").save(source)
    render_card(source, target, "1080*1080", "燕麦白陶瓷杯", "哑光釉面", design={"layout": "top_right", "font_style": "editorial"})
    report = json.loads(Path(str(target) + ".layout.json").read_text())
    assert report["layout"] == "top_right"
    assert report["title_font_size"] >= 54
    assert report["contrast_ratio"] >= 4.5
    assert report["text_overflow"] is False


def test_transparent_product_is_kept_out_of_text_area(tmp_path):
    source, target = tmp_path / "product.png", tmp_path / "poster.png"
    photo = Image.new("RGBA", (200, 200))
    photo.paste((30, 140, 60, 255), (40, 20, 160, 190))
    photo.save(source)
    render_card(source, target, "720*720", "陶瓷杯", "350ml", design={"layout": "top_left"})
    report = json.loads(Path(str(target) + ".layout.json").read_text())
    assert report["subject_text_overlap"] is False
    with Image.open(target) as result:
        x1, y1, x2, y2 = report["subject_box"]
        assert result.getpixel(((x1 + x2) // 2, (y1 + y2) // 2)) == (30, 140, 60)


def test_plan_keeps_internal_roles_out_of_consumer_headlines():
    agent = ImagePlanAgent()
    facts = {"product_name": "燕麦白陶瓷马克杯", "specifications": "350ml，陶瓷，哑光釉面", "selling_points": "哑光釉面", "audience": "居家下午茶"}
    result = agent.build_plan({}, {"brief_values": facts}, [
        {"composition": "商品居中偏下", "layout": "top_left", "font_style": "editorial"},
        {"composition": "商品偏左", "layout": "top_right", "font_style": "editorial"},
        {"composition": "商品右下，左上留白", "layout": "top_left", "font_style": "editorial"},
    ])
    segments = result["episodes"][0]["segments"]
    assert segments[1]["title"] == "哑光釉面"
    assert segments[2]["title"] not in {"使用场景图", "核心卖点图"}
    assert segments[1]["design"]["layout"] == "top_right"


def test_visual_review_receives_final_composite_and_product_reference():
    from unittest.mock import patch
    from scenarios.commerce_images.agents import CommerceImageGenerator
    review = {"score": 8, "is_acceptable": True, "hard_failures": []}
    with patch('scenarios.commerce_images.agents.query_review', return_value=review) as query:
        result = CommerceImageGenerator()._review_finished('finished.png', 'product.png', '陶瓷杯', '350ml', 'vision-model')
    assert result == review
    assert query.call_args.args[1] == ['finished.png', 'product.png']
    assert '已完成图文排版的最终图片' in query.call_args.args[0]


def test_opaque_product_and_scrim_avoid_subject_using_existing_review(tmp_path):
    from scenarios.ecommerce_ad.quality import save_review
    source, target = tmp_path / 'base.png', tmp_path / 'poster.png'
    photo = Image.new('RGB', (1280, 720), '#e7dccc')
    photo.paste('#593528', (190, 210, 790, 660))
    photo.save(source)
    save_review(str(source), {'score': 8, 'is_acceptable': True, 'hard_failures': [],
                             'subject_bbox': [190/1280, 210/720, 790/1280, 660/720]})
    render_card(source, target, '1280*720', '让喜欢融入日常', '居家下午茶', {'layout': 'bottom_left'})
    report = json.loads(Path(str(target) + '.layout.json').read_text())
    assert report['layout'] != 'bottom_left'
    assert report['subject_detection'] == 'visual_review'
    assert not report['subject_text_overlap']
    assert not report['subject_scrim_overlap']
    assert not report['photo_separated']
    with Image.open(target) as result:
        assert result.crop(tuple(report['subject_box'])).tobytes() == photo.crop(tuple(report['subject_box'])).tobytes()


def test_missing_or_invalid_subject_location_protects_entire_photo(tmp_path):
    from scenarios.ecommerce_ad.quality import save_review
    source = tmp_path / 'base.png'
    Image.new('RGB', (1280, 720), '#915530').save(source)
    for index, bbox in enumerate((None, [-1, 0, 1, 1], [0, 0, 1, 1], [True, 0, 1, 1])):
        save_review(str(source), {'score': 8, 'is_acceptable': True, 'hard_failures': [], 'subject_bbox': bbox})
        target = tmp_path / f'poster{index}.png'
        render_card(source, target, '1280*720', '陶瓷杯', '350ml', {'layout': 'bottom_left'})
        report = json.loads(Path(str(target) + '.layout.json').read_text())
        assert report['photo_separated']
        assert not report['subject_text_overlap']
        with Image.open(target) as result:
            assert result.getpixel((640, 200)) == (145, 85, 48)


def test_base_review_requests_subject_position_without_extra_model_call():
    from unittest.mock import patch
    from scenarios.commerce_images.agents import CommerceImageGenerator
    agent = CommerceImageGenerator()
    with patch.object(agent, '_prompt', return_value='{plot} {visual_prompt} {character_description} {setting_description}'), patch(
            'scenarios.commerce_images.agents.query_review', return_value={'subject_bbox': [.1, .2, .4, .8]}) as query:
        review = agent.evaluate_product_image('base.png', ['real.png'], '', '', '', '', 'vision')
    query.assert_called_once()
    assert 'subject_bbox' in query.call_args.args[0]
    assert review['subject_bbox'] == [.1, .2, .4, .8]
