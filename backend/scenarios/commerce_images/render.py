"""全画幅电商图文排版；商品不重绘，文字在照片留白内形成视觉层级。"""
import json
import math
import os
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageFilter, ImageStat
from .design import normalize_design, RENDER_REVISION, LAYOUTS
from scenarios.ecommerce_ad.quality import read_review, acceptable


def _intersects(a, b):
    return bool(b and a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1])


def _review_subject(source, photo, width, height):
    """复用底图验收的定位；无可靠定位时不在照片上叠字。"""
    review = read_review(str(source))
    box = review.get('subject_bbox') if acceptable(review) else None
    if not (isinstance(box, list) and len(box) == 4
            and all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 1 for v in box)
            and box[0] < box[2] and box[1] < box[3]):
        return None
    full = ImageOps.contain(photo, (width, height), Image.Resampling.LANCZOS)
    x, y = (width - full.width) // 2, (height - full.height) // 2
    margin = round(min(width, height) * .025)
    return (max(0, math.floor(x + box[0] * full.width) - margin),
            max(0, math.floor(y + box[1] * full.height) - margin),
            min(width, math.ceil(x + box[2] * full.width) + margin),
            min(height, math.ceil(y + box[3] * full.height) + margin))


def font(size, style="modern", heading=False):
    serif = [('/System/Library/Fonts/Supplemental/Songti.ttc', 0 if heading else 6),
             ('/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc', 0), ('C:/Windows/Fonts/simsun.ttc', 0)]
    sans = [('/System/Library/Fonts/STHeiti Medium.ttc' if heading else '/System/Library/Fonts/STHeiti Light.ttc', 0),
            ('/System/Library/Fonts/PingFang.ttc', 0),
            ('/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc' if heading else '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', 0),
            ('C:/Windows/Fonts/msyh.ttc', 0)]
    for path, index in (serif + sans if style == "editorial" else sans):
        if Path(path).is_file():
            return ImageFont.truetype(path, size, index=index)
    raise ValueError("缺少中文排版字体，请安装 Noto Sans CJK 字体后重试；无需重新生图")


def wrapped(draw, text, face, width):
    lines, current = [], ""
    for char in str(text):
        if char == "\n":
            lines.append(current)
            current = ""
        elif current and draw.textlength(current + char, font=face) > width:
            lines.append(current)
            current = char
        else:
            current += char
    return lines + ([current] if current else [])


def luminance(color):
    values = [c / 255 for c in color[:3]]
    values = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in values]
    return .2126 * values[0] + .7152 * values[1] + .0722 * values[2]


def _background(photo, width, height, layout):
    transparent = photo.getchannel('A').getextrema()[0] < 250
    if transparent:
        canvas = Image.new('RGB', (width, height), '#eeebe5')
        box = photo.getchannel('A').getbbox()
        if not box:
            raise ValueError("商品实图完全透明，无法制作商品图片")
        subject = ImageOps.contain(photo.crop(box), (int(width * .44), int(height * .78)), Image.Resampling.LANCZOS)
        x = int(width * .96) - subject.width if layout.endswith('left') else int(width * .04)
        y = (height - subject.height) // 2
        canvas.paste(subject, (x, y), subject)
        return canvas, (x, y, x + subject.width, y + subject.height), True
    rgb = photo.convert('RGB')
    canvas = ImageOps.fit(rgb, (width, height), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(max(8, width // 38)))
    full_photo = ImageOps.contain(rgb, (width, height), Image.Resampling.LANCZOS)
    x, y = (width - full_photo.width) // 2, (height - full_photo.height) // 2
    canvas.paste(full_photo, (x, y))
    return canvas, None, False


def render_card(source, target, size, title, body="", design=None):
    design = normalize_design(design)
    width, height = (int(v) for v in size.replace('x', '*').split('*'))
    if min(width, height) < 240:
        raise ValueError("排版尺寸过小，请至少使用240像素")
    with Image.open(source) as opened:
        photo = ImageOps.exif_transpose(opened).convert('RGBA')
    canvas, subject_box, transparent = _background(photo, width, height, design['layout'])
    if not transparent:
        subject_box = _review_subject(source, photo, width, height)
    detection = 'alpha' if transparent else ('visual_review' if subject_box else 'photo_protected')
    draw = ImageDraw.Draw(canvas)
    pad = round(min(width, height) * .065)
    text_width = round(width * (.42 if transparent else .59))
    title, body = str(title or '').strip(), str(body or '').strip()
    if not title and not body:
        raise ValueError("请至少填写主标题或已确认文案")
    max_height = height * (.75 if transparent else .38)
    for scale in (1, .9, .8, .7, .6):
        heading = font(max(24, round(min(width, height) * .078 * scale)), design['font_style'], True)
        detail = font(max(16, round(min(width, height) * .029 * scale)), "modern")
        natural = draw.textlength(title.replace('\n', ''), font=heading)
        line_count = max(1, math.ceil(natural / text_width))
        balanced_width = min(text_width, max(heading.size * 3, natural / line_count * 1.06))
        title_lines = wrapped(draw, title, heading, balanced_width)
        body_lines = wrapped(draw, body, detail, text_width)
        line_h, small_h = round(heading.size * 1.24), round(detail.size * 1.65)
        block_h = len(title_lines) * line_h + (round(detail.size * .8) if title_lines and body_lines else 0) + len(body_lines) * small_h + pad // 2
        if block_h <= max_height:
            break
    if block_h > max_height:
        raise ValueError("文案过长，无法在留白中保持可读性，请缩短后重新排版；无需重新生图")
    layout = design['layout']
    # 用实际文字宽度选择空位，不让宽而空的文本框误占商品区域。
    text_width = math.ceil(max([draw.textlength(line, font=heading) for line in title_lines]
                              + [draw.textlength(line, font=detail) for line in body_lines] + [width * .055])) + 2
    def position(anchor):
        left = pad if anchor.endswith('left') else width - pad - text_width
        top = pad if anchor.startswith('top') else height - pad - block_h
        return (left, top, left + text_width, top + block_h)
    safe = next(((anchor, position(anchor)) for anchor in (layout,) + tuple(a for a in LAYOUTS if a != layout)
                 if subject_box and not _intersects(position(anchor), subject_box)), None)
    separated = safe is None
    if safe:
        layout, text_box = safe
    else:
        # 未定位主体或四角均被占用：完整照片与文字区分开，绝不靠重新生图碰运气。
        band = block_h + 2 * pad
        if height - band < height * .45:
            raise ValueError("文案过长，无法同时保留完整商品和文字安全区，请缩短后重新排版；无需重新生图")
        sample_color = tuple(round(v) for v in ImageStat.Stat(canvas.resize((1, 1))).mean)
        canvas = Image.new('RGB', (width, height), sample_color)
        full = ImageOps.contain(photo, (width, height - band), Image.Resampling.LANCZOS)
        px = (width - full.width) // 2
        py = band + (height - band - full.height) // 2 if layout.startswith('top') else (height - band - full.height) // 2
        canvas.paste(full.convert('RGB'), (px, py))
        # 整张照片作为保护区，含无法准确定位的商品。
        subject_box = (px, py, px + full.width, py + full.height)
        text_box = position(layout)
    x, y = text_box[:2]
    sample = ImageStat.Stat(canvas.crop(text_box)).mean
    dark_text = luminance(sample) > .25
    ink = (35, 32, 28) if dark_text else (255, 255, 250)
    scrim_color = (255, 253, 248) if dark_text else (12, 15, 18)
    overlay = Image.new('RGB', canvas.size, scrim_color)
    mask_small = Image.new('L', (64, 64))
    cx, cy = (x + text_width / 2) / width, (y + block_h / 2) / height
    for my in range(64):
        for mx in range(64):
            dx = max(0, abs(mx / 63 - cx) - text_width / width * .5)
            dy = max(0, abs(my / 63 - cy) - block_h / height * .5)
            strength = max(0, 1 - max(dx / .19, dy / .16))
            mask_small.putpixel((mx, my), round(255 * strength))
    mask = mask_small.resize(canvas.size, Image.Resampling.BILINEAR)
    base = canvas
    minimum_contrast = 0
    for opacity in (.12, .24, .36, .48, .6, .72, .84):
        scaled_mask = mask.point(lambda value: int(value * opacity))
        candidate = Image.composite(overlay, base, scaled_mask)
        patch = candidate.crop(text_box).resize((5, 5))
        ratios = [(max(luminance(pixel), luminance(ink)) + .05) / (min(luminance(pixel), luminance(ink)) + .05)
                  for py in range(5) for px in range(5) for pixel in [patch.getpixel((px, py))]]
        minimum_contrast = min(ratios)
        canvas = candidate
        if minimum_contrast >= 4.5:
            break
    if subject_box:
        canvas.paste(base.crop(subject_box), subject_box[:2])
    draw = ImageDraw.Draw(canvas)
    accent = tuple(max(45, min(155, round(v * .6))) for v in sample)
    draw.line((x, y, x + round(width * .055), y), fill=accent if dark_text else ink, width=max(2, width // 500))
    baseline = y + pad // 3
    for line in title_lines:
        draw.text((x, baseline), line, font=heading, fill=ink, anchor='lt')
        baseline += line_h
    if title_lines and body_lines:
        baseline += round(detail.size * .8)
    for line in body_lines:
        draw.text((x, baseline), line, font=detail, fill=ink, anchor='lt')
        baseline += small_h
    overlap = _intersects(text_box, subject_box)
    if overlap or baseline > height - pad + 1 or minimum_contrast < 4.5:
        raise ValueError("版式存在遮挡、溢出或对比度不足，请调整版式后重新排版；无需重新生图")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + '.rendering')
    canvas.save(temporary, format='PNG')
    os.replace(temporary, target)
    report = {"revision": RENDER_REVISION, "layout": layout, "font_style": design['font_style'],
        "title_font_size": heading.size, "body_font_size": detail.size, "text_box": text_box,
        "subject_box": subject_box, "subject_text_overlap": overlap, "text_overflow": False,
        "contrast_ratio": round(minimum_contrast, 2), "subject_detection": detection,
        "requested_layout": design['layout'], "photo_separated": separated, "subject_scrim_overlap": False}
    Path(str(target) + '.layout.json').write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')
    return str(target)
