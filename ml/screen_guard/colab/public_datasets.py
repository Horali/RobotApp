"""Colab-side & local visual augmentation + realistic phone/browser overlay compositor for Specialist M2b.

Composites realistic mobile (portrait 360x820 matching Infinix 1080x2460 aspect ratio) and browser
(landscape 640x360) overlays directly onto real `train`/`val` screenshots before resizing to `224x224`
with BILINEAR (the exact transform applied by `preprocess_frame_for_m2b` at runtime).

Covers all 5 M2b visual classes:
  - `normal_app_ui`
  - `captcha_slider_or_grid` (slider jigsaw, 2-object/circular rotation, 3x3/4x4 photo grids, webview/Turnstile)
  - `checkpoint_or_login_wall` (TikTok/IG/YT/Google login walls, password forms, 6-digit 2FA, suspended/checkpoint)
  - `system_anr_or_shade` (XOS/Android Quick Settings shade, Material ANR/crash, permissions/lockscreen, launcher/USB)
  - `blank_or_loading` (solid black/white/grey, spinner, splash logo, skeleton shimmer)

Anti-leakage rule: synthetic overlays are generated ONLY from `train` and `val` base images with
split-disjoint text banks, NEVER from `frozen_test`.
"""

from __future__ import annotations

import io
import math
import random
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from robotapp.screen_guard_ml import VISUAL_STATE_LABELS, VISUAL_STATE_LABEL_TO_ID

# Optional public HuggingFace mobile UI datasets (best-effort streaming inside Colab; graceful skip offline).
# Note: distorted old text CAPTCHA datasets are intentionally excluded because M2b targets mobile
# slider/rotation/grid/webview CAPTCHAs rather than distorted text images.
PUBLIC_HF_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": "rico_screen2words",
        "hf_dataset": "rootsautomation/RICO-SCA",
        "split": "train",
        "image_col": "image",
        "target_label": "normal_app_ui",
        "max_samples": 600,
    },
    {
        "name": "android_control_ui",
        "hf_dataset": "os-copilot/android-control",
        "split": "train",
        "image_col": "screenshot",
        "target_label": "normal_app_ui",
        "max_samples": 600,
    },
)

_PHONE_CANVAS: tuple[int, int] = (360, 820)  # Exact 1080x2460 (9:20.5) phone portrait aspect ratio
_WEB_CANVAS: tuple[int, int] = (640, 360)    # Exact 1280x720 / 2560x1440 (16:9) browser aspect ratio

_RESAMPLE_BILINEAR = getattr(Image, "Resampling", Image).BILINEAR

_FONT_CACHE: dict[int, ImageFont.ImageFont] = {}


def _get_font(size: int = 14) -> ImageFont.ImageFont:
    sz = max(8, int(size))
    cached = _FONT_CACHE.get(sz)
    if cached is not None:
        return cached
    for name in ("DejaVuSans.ttf", "arial.ttf", "LiberationSans-Regular.ttf", "segoeui.ttf"):
        try:
            fnt = ImageFont.truetype(name, size=sz)
            _FONT_CACHE[sz] = fnt
            return fnt
        except OSError:
            continue
    fnt = ImageFont.load_default()
    _FONT_CACHE[sz] = fnt
    return fnt


# Split-disjoint visual text banks (zero overlap between train, val, and frozen_test)
_SLIDER_HEADERS: dict[str, tuple[str, ...]] = {
    "train": (
        "Verify to continue",
        "Drag the slider to fit the puzzle",
        "Security verification",
        "Slide to complete the puzzle",
        "Geser untuk verifikasi",
        "Human verification",
    ),
    "val": (
        "Move the slider to align piece",
        "Quick security check",
        "Fit the missing piece",
        "Automated check",
    ),
}

_ROTATION_HEADERS: dict[str, tuple[str, ...]] = {
    "train": (
        "Drag the slider to rotate",
        "Select two objects of the same shape",
        "Rotate the image upright",
        "Align the inner circle",
        "Tap two matching objects",
    ),
    "val": (
        "Turn the picture until upright",
        "Match identical shapes",
        "Rotate to verify",
    ),
}

_GRID_PROMPTS: dict[str, tuple[str, ...]] = {
    "train": (
        "Select all images with\ncrosswalks",
        "Select all images with\nbuses",
        "Select all squares with\nfire hydrants",
        "Select all images with\nbridges",
        "Select all images with\nmotorcycles",
        "Select all images with\nstairs",
    ),
    "val": (
        "Select all images with\nbicycles",
        "Select all squares with\nchimneys",
        "Select all images with\npalm trees",
        "Select all images with\ntaxis",
    ),
}

_CAPTION_OVERLAYS: dict[str, tuple[str, ...]] = {
    "train": (
        "@clipvault: 1000 piece anime puzzle speedrun #puzzle",
        "@fpsdaily: bro verify you are human after that flick",
        "@vtuberfan: forgot password to my old server lol",
        "@rhythmpro: not a robot just 3000h muscle memory",
        "@editlab: secret password door tutorial #gaming",
        "@streamclips: game logged out before final boss",
    ),
    "val": (
        "@speedrunhq: 3D wooden puzzle world record #puzzle",
        "@arcadetv: chat thinks I am a bot verify live",
        "@devlog99: always enable two-factor authenticator",
        "@retrogamer: session expired right at finals",
    ),
}


def _split_bank(bank: Mapping[str, tuple[str, ...]], split: str) -> tuple[str, ...]:
    return bank.get("val" if "val" in split.lower() else "train", bank["train"])


def _prepare_canvas(base_img: Image.Image, rng: random.Random, *, force_portrait: bool = False) -> Image.Image:
    """Place `base_img` onto a realistic phone portrait (360x820) or browser landscape (640x360) canvas."""
    w0, h0 = base_img.size
    if force_portrait or h0 >= w0 or rng.random() < 0.85:
        target = _PHONE_CANVAS
    else:
        target = _WEB_CANVAS
    if base_img.size == target and base_img.mode == "RGB":
        return base_img.copy()
    return base_img.convert("RGB").resize(target, _RESAMPLE_BILINEAR)


def _draw_phone_status_and_nav(draw: ImageDraw.ImageDraw, w: int, h: int, rng: random.Random, *, dark: bool) -> None:
    """Draw subtle Infinix/Android status bar & gesture/3-button nav bar on portrait canvases."""
    if h <= w:
        return
    fg = (232, 236, 242) if dark else (38, 40, 46)
    bg = (12, 14, 18) if dark else (246, 247, 250)
    bar_h = max(24, int(h * 0.036))
    draw.rectangle([0, 0, w, bar_h], fill=bg)
    hh = rng.randint(6, 11)
    mm = rng.randint(0, 59)
    draw.text((14, 6), f"{hh}:{mm:02d}", fill=fg, font=_get_font(12))
    # Right status icons (wifi + battery pill)
    draw.rectangle([w - 44, 8, w - 16, 18], outline=fg, width=1)
    fill_w = rng.randint(10, 24)
    draw.rectangle([w - 42, 10, w - 42 + fill_w, 16], fill=fg)
    # Bottom nav bar
    nav_h = max(28, int(h * 0.044))
    draw.rectangle([0, h - nav_h, w, h], fill=bg)
    if rng.random() < 0.55:
        # 3-button nav
        cy = h - nav_h // 2
        draw.polygon([(w // 4 - 8, cy), (w // 4 + 6, cy - 7), (w // 4 + 6, cy + 7)], outline=fg)
        draw.ellipse([w // 2 - 7, cy - 7, w // 2 + 7, cy + 7], outline=fg, width=2)
        draw.rectangle([3 * w // 4 - 7, cy - 7, 3 * w // 4 + 7, cy + 7], outline=fg, width=2)
    else:
        # Gesture pill
        draw.rounded_rectangle([w // 2 - 52, h - 12, w // 2 + 52, h - 7], radius=3, fill=fg)


def _sample_patch(base_img: Image.Image, pool_img: Image.Image | None, size: tuple[int, int], rng: random.Random) -> Image.Image:
    """Crop a realistic textured photographic patch from a real `train`/`val` screenshot."""
    src = (pool_img or base_img).convert("RGB")
    sw, sh = src.size
    pw, ph = max(16, size[0]), max(16, size[1])
    if sw >= 64 and sh >= 64:
        cw = rng.randint(max(32, sw // 3), sw)
        ch = rng.randint(max(32, sh // 3), sh)
        x0 = rng.randint(0, max(0, sw - cw))
        y0 = rng.randint(0, max(0, sh - ch))
        crop = src.crop((x0, y0, x0 + cw, y0 + ch)).resize((pw, ph), _RESAMPLE_BILINEAR)
        # Subtle tint jitter so patches look like real puzzle scenes
        crop = ImageEnhance.Color(crop).enhance(rng.uniform(0.8, 1.3))
        return crop
    return src.resize((pw, ph), _RESAMPLE_BILINEAR)


def _draw_jigsaw_shape(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    pw: int,
    *,
    fill: tuple[int, int, int] | None = None,
    outline: tuple[int, int, int] = (255, 255, 255),
    width: int = 2,
) -> None:
    """Draw a jigsaw square with top & right semicircular tabs."""
    r = max(5, pw // 5)
    if fill is not None:
        draw.rectangle([x, y, x + pw, y + pw], fill=fill)
        draw.ellipse([x + pw // 2 - r, y - r, x + pw // 2 + r, y + r], fill=fill)
        draw.ellipse([x + pw - r, y + pw // 2 - r, x + pw + r, y + pw // 2 + r], fill=fill)
    draw.rectangle([x, y, x + pw, y + pw], outline=outline, width=width)
    draw.ellipse([x + pw // 2 - r, y - r, x + pw // 2 + r, y + r], outline=outline, width=width)
    draw.ellipse([x + pw - r, y + pw // 2 - r, x + pw + r, y + pw // 2 + r], outline=outline, width=width)


def render_slider_captcha_overlay(
    base_img: Image.Image,
    rng: random.Random,
    *,
    patch_img: Image.Image | None = None,
    split: str = "train",
) -> Image.Image:
    """Composite a realistic TikTok/IG/YT slider jigsaw puzzle CAPTCHA modal at native aspect ratio."""
    canvas = _prepare_canvas(base_img, rng)
    w, h = canvas.size
    dim = rng.uniform(0.24, 0.48)
    bg = canvas.point(lambda p: int(p * dim))
    draw = ImageDraw.Draw(bg)

    dark_theme = rng.random() < 0.38
    card_bg = (30, 32, 38) if dark_theme else (250, 251, 253)
    fg = (242, 244, 248) if dark_theme else (24, 26, 32)
    muted = (152, 158, 170) if dark_theme else (112, 118, 130)

    if h > w:
        cx1, cx2 = int(w * rng.uniform(0.06, 0.11)), int(w * rng.uniform(0.89, 0.94))
        cy1 = int(h * rng.uniform(0.22, 0.30))
        cy2 = cy1 + int(h * rng.uniform(0.36, 0.44))
    else:
        cx1, cx2 = int(w * 0.24), int(w * 0.76)
        cy1, cy2 = int(h * 0.10), int(h * 0.90)

    draw.rounded_rectangle([cx1, cy1, cx2, cy2], radius=16, fill=card_bg, outline=(120, 126, 138), width=2)

    hdr_text = rng.choice(_split_bank(_SLIDER_HEADERS, split))
    draw.text((cx1 + 16, cy1 + 14), hdr_text, fill=fg, font=_get_font(15))
    # Top-right close X icon
    draw.text((cx2 - 26, cy1 + 12), "X", fill=muted, font=_get_font(14))

    # Puzzle photo viewport
    pad = 14
    px1, py1 = cx1 + pad, cy1 + 42
    px2, py2 = cx2 - pad, cy2 - 86
    if px2 > px1 + 48 and py2 > py1 + 48:
        patch = _sample_patch(canvas, patch_img, (px2 - px1, py2 - py1), rng)
        bg.paste(patch, (px1, py1))
        pw = max(34, int((px2 - px1) * rng.uniform(0.16, 0.22)))
        hole_x = rng.randint(px1 + int((px2 - px1) * 0.48), max(px1 + int((px2 - px1) * 0.48), px2 - pw - 14))
        hole_y = rng.randint(py1 + 18, max(py1 + 18, py2 - pw - 18))
        piece_x = rng.randint(px1 + 10, max(px1 + 10, px1 + int((px2 - px1) * 0.26)))

        # Cutout shadow hole
        _draw_jigsaw_shape(draw, hole_x, hole_y, pw, fill=(16, 18, 22), outline=(235, 240, 248), width=2)
        # Actual textured puzzle piece copied from the hole and pasted at piece_x with glowing border
        piece_crop = patch.crop((hole_x - px1, hole_y - py1, min(patch.width, hole_x - px1 + pw), min(patch.height, hole_y - py1 + pw)))
        bg.paste(piece_crop, (piece_x, hole_y))
        _draw_jigsaw_shape(draw, piece_x, hole_y, pw, fill=None, outline=(255, 245, 160), width=3)

    # Slider track + handle
    ty1 = cy2 - 70
    ty2 = cy2 - 36
    track_bg = (52, 56, 66) if dark_theme else (228, 232, 238)
    draw.rounded_rectangle([cx1 + pad, ty1, cx2 - pad, ty2], radius=16, fill=track_bg, outline=(150, 155, 165), width=1)
    thumb_w = 46
    thumb_x = cx1 + pad + rng.randint(0, max(6, int((cx2 - cx1) * 0.24)))
    if thumb_x > cx1 + pad + 4:
        draw.rounded_rectangle([cx1 + pad, ty1, thumb_x + 12, ty2], radius=16, fill=(100, 185, 245))
    accent = rng.choice([(254, 44, 85), (42, 132, 245), (245, 245, 248) if not dark_theme else (78, 86, 102)])
    txt_col = (30, 34, 40) if accent[0] > 220 and accent[1] > 220 else (255, 255, 255)
    draw.rounded_rectangle([thumb_x, ty1 - 3, thumb_x + thumb_w, ty2 + 3], radius=16, fill=accent, outline=(180, 185, 195), width=1)
    draw.text((thumb_x + 14, ty1 + 6), ">>", fill=txt_col, font=_get_font(15))
    draw.text((cx1 + pad + thumb_w + 18, ty1 + 9), "Slide to verify", fill=muted, font=_get_font(13))

    # Footer utility row (Refresh / Report)
    draw.text((cx1 + pad + 4, cy2 - 24), "Refresh   Audio   Report", fill=muted, font=_get_font(11))
    _draw_phone_status_and_nav(draw, w, h, rng, dark=dark_theme)
    return bg


def render_rotation_captcha_overlay(
    base_img: Image.Image,
    rng: random.Random,
    *,
    patch_img: Image.Image | None = None,
    split: str = "train",
) -> Image.Image:
    """Composite a TikTok/ByteDance circular rotation puzzle or 2-object shape-matching CAPTCHA."""
    canvas = _prepare_canvas(base_img, rng)
    w, h = canvas.size
    bg = canvas.point(lambda p: int(p * rng.uniform(0.24, 0.45)))
    draw = ImageDraw.Draw(bg)

    dark_theme = rng.random() < 0.40
    card_bg = (30, 32, 38) if dark_theme else (250, 251, 253)
    fg = (242, 244, 248) if dark_theme else (24, 26, 32)
    muted = (150, 155, 165) if dark_theme else (112, 118, 128)

    if h > w:
        cx1, cx2 = int(w * 0.08), int(w * 0.92)
        cy1 = int(h * rng.uniform(0.20, 0.28))
        cy2 = cy1 + int(h * rng.uniform(0.38, 0.46))
    else:
        cx1, cx2 = int(w * 0.25), int(w * 0.75)
        cy1, cy2 = int(h * 0.08), int(h * 0.92)

    draw.rounded_rectangle([cx1, cy1, cx2, cy2], radius=16, fill=card_bg, outline=(120, 126, 138), width=2)
    draw.text((cx1 + 16, cy1 + 14), rng.choice(_split_bank(_ROTATION_HEADERS, split)), fill=fg, font=_get_font(14))

    mode = rng.choice(("circular_rotate", "two_objects"))
    mid_x = (cx1 + cx2) // 2
    mid_y = (cy1 + 44 + cy2 - 74) // 2

    if mode == "circular_rotate":
        outer_r = min((cx2 - cx1) // 2 - 28, (cy2 - cy1 - 125) // 2)
        outer_r = max(46, outer_r)
        inner_r = int(outer_r * 0.62)
        scene = _sample_patch(canvas, patch_img, (outer_r * 2, outer_r * 2), rng)
        rotated = scene.rotate(rng.randint(35, 320))

        # Circular mask for outer ring
        outer_mask = Image.new("L", (outer_r * 2, outer_r * 2), 0)
        ImageDraw.Draw(outer_mask).ellipse([0, 0, outer_r * 2, outer_r * 2], fill=255)
        bg.paste(scene, (mid_x - outer_r, mid_y - outer_r), outer_mask)

        # Rotated inner circle
        inner_crop = rotated.crop((outer_r - inner_r, outer_r - inner_r, outer_r + inner_r, outer_r + inner_r))
        inner_mask = Image.new("L", (inner_r * 2, inner_r * 2), 0)
        ImageDraw.Draw(inner_mask).ellipse([0, 0, inner_r * 2, inner_r * 2], fill=255)
        bg.paste(inner_crop, (mid_x - inner_r, mid_y - inner_r), inner_mask)

        draw.ellipse([mid_x - outer_r, mid_y - outer_r, mid_x + outer_r, mid_y + outer_r], outline=(240, 242, 248), width=3)
        draw.ellipse([mid_x - inner_r, mid_y - inner_r, mid_x + inner_r, mid_y + inner_r], outline=(255, 255, 255), width=3)

        # Slider below circular puzzle
        ty1, ty2 = cy2 - 60, cy2 - 28
        draw.rounded_rectangle([cx1 + 16, ty1, cx2 - 16, ty2], radius=14, fill=(52, 56, 66) if dark_theme else (228, 232, 238))
        tx = cx1 + 16 + rng.randint(0, max(8, int((cx2 - cx1) * 0.35)))
        draw.rounded_rectangle([tx, ty1 - 2, tx + 44, ty2 + 2], radius=14, fill=(254, 44, 85))
        draw.text((tx + 12, ty1 + 5), "<>", fill=(255, 255, 255), font=_get_font(14))
    else:
        # 2-object 3D shape matching scene (TikTok style)
        px1, py1, px2, py2 = cx1 + 14, cy1 + 42, cx2 - 14, cy2 - 66
        scene = _sample_patch(canvas, patch_img, (max(48, px2 - px1), max(48, py2 - py1)), rng)
        scene = scene.filter(ImageFilter.GaussianBlur(radius=1.2))
        bg.paste(scene, (px1, py1))
        # Draw 4-5 distinct 3D-like geometric objects with highlight & shadow
        colors = [(235, 80, 90), (70, 175, 240), (245, 195, 65), (90, 210, 140), (195, 110, 245)]
        for i in range(5):
            ox = rng.randint(px1 + 26, max(px1 + 26, px2 - 26))
            oy = rng.randint(py1 + 26, max(py1 + 26, py2 - 26))
            sz = rng.randint(16, 26)
            col = colors[i % len(colors)]
            draw.ellipse([ox - sz + 3, oy - sz + 5, ox + sz + 3, oy + sz + 5], fill=(20, 20, 25))
            if i in (0, 1):
                # Matching pair shape (polygon)
                pts = [(ox, oy - sz), (ox + sz, oy), (ox, oy + sz), (ox - sz, oy)]
                draw.polygon(pts, fill=col, outline=(255, 255, 255))
            elif i % 2 == 0:
                draw.ellipse([ox - sz, oy - sz, ox + sz, oy + sz], fill=col, outline=(255, 255, 255), width=2)
            else:
                draw.rectangle([ox - sz, oy - sz, ox + sz, oy + sz], fill=col, outline=(255, 255, 255), width=2)
        draw.rounded_rectangle([cx1 + 16, cy2 - 52, cx2 - 16, cy2 - 18], radius=10, fill=(254, 44, 85))
        draw.text((mid_x - 30, cy2 - 42), "Confirm", fill=(255, 255, 255), font=_get_font(14))

    _draw_phone_status_and_nav(draw, w, h, rng, dark=dark_theme)
    return bg


def render_grid_captcha_overlay(
    base_img: Image.Image,
    rng: random.Random,
    *,
    tile_imgs: Sequence[Image.Image] = (),
    split: str = "train",
) -> Image.Image:
    """Composite a realistic reCAPTCHA / hCaptcha 3x3 or 4x4 photographic image-selection grid modal."""
    canvas = _prepare_canvas(base_img, rng)
    w, h = canvas.size
    bg = canvas.point(lambda p: int(p * rng.uniform(0.26, 0.48)))
    draw = ImageDraw.Draw(bg)

    if h > w:
        cx1, cx2 = int(w * 0.06), int(w * 0.94)
        cy1 = int(h * rng.uniform(0.14, 0.22))
        cy2 = cy1 + int(h * rng.uniform(0.50, 0.60))
    else:
        cx1, cx2 = int(w * 0.24), int(w * 0.76)
        cy1, cy2 = int(h * 0.05), int(h * 0.95)

    draw.rectangle([cx1, cy1, cx2, cy2], fill=(252, 252, 254), outline=(180, 186, 196), width=2)

    hdr_h = max(56, int((cy2 - cy1) * 0.20))
    hdr_col = rng.choice([(45, 126, 232), (0, 131, 143), (38, 92, 186), (34, 40, 52)])
    draw.rectangle([cx1 + 2, cy1 + 2, cx2 - 2, cy1 + hdr_h], fill=hdr_col)
    prompt = rng.choice(_split_bank(_GRID_PROMPTS, split))
    draw.multiline_text((cx1 + 14, cy1 + 12), prompt, fill=(255, 255, 255), font=_get_font(14), spacing=4)

    grid_n = 3 if rng.random() < 0.78 else 4
    gx1, gy1 = cx1 + 6, cy1 + hdr_h + 6
    gx2, gy2 = cx2 - 6, cy2 - 48
    tw = max(16, (gx2 - gx1) // grid_n)
    th = max(16, (gy2 - gy1) // grid_n)
    selected_cells = set(rng.sample(range(grid_n * grid_n), k=rng.randint(0, 2)))

    pool = list(tile_imgs) if tile_imgs else [canvas]
    for r in range(grid_n):
        for c in range(grid_n):
            idx = r * grid_n + c
            tx1, ty1 = gx1 + c * tw + 2, gy1 + r * th + 2
            tx2, ty2 = tx1 + tw - 4, ty1 + th - 4
            tile = _sample_patch(canvas, rng.choice(pool), (max(12, tx2 - tx1), max(12, ty2 - ty1)), rng)
            bg.paste(tile, (tx1, ty1))
            if idx in selected_cells:
                draw.rectangle([tx1, ty1, tx2, ty2], outline=hdr_col, width=4)
                draw.ellipse([tx1 + 4, ty1 + 4, tx1 + 22, ty1 + 22], fill=hdr_col, outline=(255, 255, 255), width=2)
                draw.text((tx1 + 9, ty1 + 5), "v", fill=(255, 255, 255), font=_get_font(12))
            else:
                draw.rectangle([tx1, ty1, tx2, ty2], outline=(255, 255, 255), width=2)

    # Footer icons + VERIFY button
    draw.line([(cx1 + 2, cy2 - 44), (cx2 - 2, cy2 - 44)], fill=(220, 224, 230), width=1)
    draw.text((cx1 + 12, cy2 - 31), "O  ))  (i)", fill=(110, 116, 126), font=_get_font(13))
    btn_txt = "VERIFY" if selected_cells else rng.choice(("VERIFY", "SKIP"))
    draw.rounded_rectangle([cx2 - 96, cy2 - 38, cx2 - 10, cy2 - 8], radius=4, fill=hdr_col)
    draw.text((cx2 - 78, cy2 - 30), btn_txt, fill=(255, 255, 255), font=_get_font(13))
    _draw_phone_status_and_nav(draw, w, h, rng, dark=False)
    return bg


def render_webview_captcha_overlay(
    base_img: Image.Image,
    rng: random.Random,
    *,
    split: str = "train",
) -> Image.Image:
    """Composite a Cloudflare Turnstile / full-page security verification webview challenge."""
    canvas = _prepare_canvas(base_img, rng)
    w, h = canvas.size
    dark = rng.random() < 0.35
    bg_col = (20, 22, 26) if dark else (248, 249, 252)
    fg = (238, 240, 245) if dark else (26, 28, 34)
    muted = (150, 156, 168) if dark else (106, 112, 124)
    img = Image.new("RGB", (w, h), bg_col)
    draw = ImageDraw.Draw(img)

    # Top browser / webview bar
    top_y = 32 if h > w else 0
    draw.rectangle([0, top_y, w, top_y + 44], fill=(32, 36, 44) if dark else (236, 239, 244))
    draw.text((16, top_y + 14), "<   Security verification", fill=fg, font=_get_font(14))

    # Centered verification box (Turnstile / checkbox / Arkose)
    cy = h // 2 - 40
    draw.text((28, cy - 72), rng.choice(_split_bank(_SLIDER_HEADERS, split)), fill=fg, font=_get_font(18))
    draw.text((28, cy - 42), "Complete the security check below", fill=muted, font=_get_font(13))
    bx1, bx2 = 24, w - 24
    by1, by2 = cy, cy + 76
    draw.rounded_rectangle([bx1, by1, bx2, by2], radius=8, fill=(36, 40, 48) if dark else (255, 255, 255), outline=(140, 146, 158), width=2)
    draw.rectangle([bx1 + 18, by1 + 22, bx1 + 50, by1 + 54], outline=(120, 126, 138), width=2)
    draw.text((bx1 + 66, by1 + 29), "Verify you are human", fill=fg, font=_get_font(15))
    draw.text((bx2 - 86, by2 - 20), "Privacy - Terms", fill=muted, font=_get_font(10))

    _draw_phone_status_and_nav(draw, w, h, rng, dark=dark)
    return img


def render_login_or_checkpoint_overlay(
    base_img: Image.Image,
    rng: random.Random,
    *,
    split: str = "train",
) -> Image.Image:
    """Render realistic TikTok/IG/YT/Google login wall, password form, 2FA OTP, or checkpoint screen."""
    canvas = _prepare_canvas(base_img, rng)
    w, h = canvas.size
    dark = rng.random() < 0.42
    variant = rng.choice(("tiktok_login", "ig_login", "google_signin", "2fa", "checkpoint"))
    sheet_over_feed = variant == "tiktok_login" and rng.random() < 0.45

    if sheet_over_feed:
        img = canvas.point(lambda p: int(p * 0.34))
    else:
        img = Image.new("RGB", (w, h), (16, 18, 22) if dark else (252, 253, 255))
    draw = ImageDraw.Draw(img)

    card_bg = (28, 30, 36) if dark else (255, 255, 255)
    fg = (242, 244, 248) if dark else (22, 24, 30)
    muted = (150, 156, 168) if dark else (106, 112, 124)
    inp_bg = (42, 46, 54) if dark else (242, 244, 248)
    pad = 24

    if variant == "tiktok_login":
        top = int(h * 0.24) if sheet_over_feed else int(h * 0.10)
        draw.rounded_rectangle([0 if sheet_over_feed else 16, top, w if sheet_over_feed else w - 16, h - 26], radius=20, fill=card_bg)
        draw.text((pad, top + 28), "Log in to TikTok", fill=fg, font=_get_font(22))
        draw.text((pad, top + 62), "Manage your account and comment on videos", fill=muted, font=_get_font(12))
        btn_labels = (
            ("Use phone / email / username", (254, 44, 85)),
            ("Continue with Google", (66, 133, 244)),
            ("Continue with Facebook", (24, 119, 242)),
            ("Continue with Apple", (90, 96, 108)),
        )
        y = top + 104
        for lbl, col in btn_labels:
            if y + 48 > h - 76:
                break
            draw.rounded_rectangle([pad, y, w - pad, y + 44], radius=10, fill=inp_bg, outline=(120, 126, 138), width=1)
            draw.ellipse([pad + 12, y + 10, pad + 34, y + 32], fill=col)
            draw.text((pad + 46, y + 14), lbl, fill=fg, font=_get_font(13))
            y += 56
        draw.text((pad + 20, h - 66), "Don't have an account? Sign up", fill=muted, font=_get_font(13))

    elif variant == "ig_login":
        # Centered emblem + 2 inputs + blue Login pill + Create new account
        mid_x = w // 2
        cy = int(h * 0.16)
        draw.rounded_rectangle([mid_x - 28, cy, mid_x + 28, cy + 56], radius=16, outline=(225, 48, 108), width=4)
        draw.ellipse([mid_x - 12, cy + 16, mid_x + 12, cy + 40], outline=(225, 48, 108), width=3)
        y1 = cy + 92
        draw.rounded_rectangle([pad, y1, w - pad, y1 + 48], radius=12, fill=inp_bg, outline=(130, 136, 148), width=1)
        draw.text((pad + 14, y1 + 16), "Username, email or mobile number", fill=muted, font=_get_font(13))
        y2 = y1 + 62
        draw.rounded_rectangle([pad, y2, w - pad, y2 + 48], radius=12, fill=inp_bg, outline=(130, 136, 148), width=1)
        draw.text((pad + 14, y2 + 16), "Password" if rng.random() < 0.5 else "••••••••••••", fill=fg, font=_get_font(14))
        y3 = y2 + 66
        draw.rounded_rectangle([pad, y3, w - pad, y3 + 46], radius=22, fill=(0, 100, 224))
        draw.text((mid_x - 24, y3 + 14), "Log in", fill=(255, 255, 255), font=_get_font(15))
        draw.text((mid_x - 56, y3 + 64), "Forgot password?", fill=fg, font=_get_font(13))
        if h > 500:
            draw.rounded_rectangle([pad, h - 108, w - pad, h - 64], radius=22, outline=(0, 100, 224), width=2)
            draw.text((mid_x - 66, h - 94), "Create new account", fill=(0, 100, 224), font=_get_font(13))

    elif variant == "google_signin":
        top = int(h * 0.12)
        draw.ellipse([pad, top, pad + 34, top + 34], fill=(66, 133, 244))
        draw.text((pad + 10, top + 7), "G", fill=(255, 255, 255), font=_get_font(18))
        title = rng.choice(("Sign in", "Enter your password", "Welcome"))
        draw.text((pad, top + 52), title, fill=fg, font=_get_font(22))
        draw.text((pad, top + 84), "Use your Google Account to continue", fill=muted, font=_get_font(13))
        y1 = top + 128
        draw.rounded_rectangle([pad, y1, w - pad, y1 + 52], radius=6, fill=inp_bg, outline=(66, 133, 244), width=2)
        draw.text((pad + 14, y1 + 17), "Enter your password" if "password" in title.lower() else "Email or phone", fill=muted, font=_get_font(14))
        draw.rectangle([pad, y1 + 68, pad + 18, y1 + 86], outline=muted, width=2)
        draw.text((pad + 28, y1 + 70), "Show password", fill=fg, font=_get_font(13))
        draw.rounded_rectangle([w - pad - 104, y1 + 124, w - pad, y1 + 166], radius=20, fill=(26, 115, 232))
        draw.text((w - pad - 68, y1 + 137), "Next", fill=(255, 255, 255), font=_get_font(14))

    elif variant == "2fa":
        top = int(h * 0.16)
        draw.text((pad, top), "Two-step verification", fill=fg, font=_get_font(20))
        draw.text((pad, top + 34), "Enter the 6-digit security code sent to you", fill=muted, font=_get_font(13))
        box_w = max(28, (w - 2 * pad - 5 * 8) // 6)
        y_box = top + 86
        filled = rng.randint(0, 4)
        for i in range(6):
            bx = pad + i * (box_w + 8)
            draw.rounded_rectangle([bx, y_box, bx + box_w, y_box + 54], radius=8, fill=inp_bg, outline=(120, 128, 142), width=2)
            if i < filled:
                draw.text((bx + box_w // 2 - 5, y_box + 17), str(rng.randint(0, 9)), fill=fg, font=_get_font(18))
        draw.text((pad, y_box + 72), "Resend code in 00:45", fill=muted, font=_get_font(12))
        btn_col = rng.choice([(254, 44, 85), (24, 119, 242)])
        draw.rounded_rectangle([pad, y_box + 114, w - pad, y_box + 160], radius=12, fill=btn_col)
        draw.text((w // 2 - 30, y_box + 129), "Confirm", fill=(255, 255, 255), font=_get_font(15))

    else:  # checkpoint / suspended / action blocked
        top = int(h * 0.16)
        mid_x = w // 2
        draw.ellipse([mid_x - 32, top, mid_x + 32, top + 64], outline=(235, 72, 72), width=4)
        draw.text((mid_x - 5, top + 16), "!", fill=(235, 72, 72), font=_get_font(28))
        titles = (
            "We suspended your account",
            "Confirm your info",
            "Account temporarily locked",
            "Action Blocked",
            "Help us confirm it's you",
        )
        draw.text((pad, top + 88), rng.choice(titles), fill=fg, font=_get_font(18))
        draw.multiline_text(
            (pad, top + 122),
            "We detected unusual activity.\nVerify your identity to unlock\nyour account and continue.",
            fill=muted,
            font=_get_font(13),
            spacing=6,
        )
        draw.rounded_rectangle([pad, top + 216, w - pad, top + 264], radius=12, fill=(24, 119, 242))
        draw.text((mid_x - 34, top + 232), rng.choice(("Appeal", "Continue", "Verify")), fill=(255, 255, 255), font=_get_font(15))

    _draw_phone_status_and_nav(draw, w, h, rng, dark=dark)
    return img


def render_system_anr_or_shade_overlay(
    base_img: Image.Image,
    rng: random.Random,
    *,
    split: str = "train",
) -> Image.Image:
    """Composite an Android notification shade, Material ANR/crash, permission/overlay dialog, or launcher."""
    canvas = _prepare_canvas(base_img, rng, force_portrait=True)
    w, h = canvas.size
    kind = rng.choice(("shade", "shade", "anr", "perm", "launcher", "settings"))

    if kind == "shade":
        dark = rng.random() < 0.72
        img = canvas.filter(ImageFilter.BoxBlur(radius=5)).point(lambda p: int(p * (0.20 if dark else 0.35)))
        draw = ImageDraw.Draw(img)
        panel_bg = (24, 28, 34) if dark else (238, 242, 248)
        tile_off = (52, 58, 70) if dark else (216, 222, 232)
        tile_on = rng.choice([(66, 138, 245), (56, 178, 172), (108, 138, 242)])
        fg = (240, 244, 250) if dark else (24, 28, 36)
        shade_h = int(h * rng.uniform(0.62, 0.94))
        draw.rounded_rectangle([8, 8, w - 8, shade_h], radius=22, fill=panel_bg)
        draw.text((22, 24), f"{rng.randint(6, 11)}:{rng.randint(0, 59):02d} AM   Thu, Dec 10", fill=fg, font=_get_font(14))

        # 2x3 or 2x4 Quick Settings pill tiles
        rows_n = rng.choice((3, 4))
        qs_labels = ("Wi-Fi", "Bluetooth", "Mobile data", "Flashlight", "Auto-rotate", "Airplane", "DND", "VPN")
        tw = (w - 52) // 2
        y = 58
        for r in range(rows_n):
            for c in range(2):
                x1 = 18 + c * (tw + 16)
                active = rng.random() < 0.48
                draw.rounded_rectangle([x1, y, x1 + tw, y + 48], radius=22, fill=tile_on if active else tile_off)
                lbl = qs_labels[(r * 2 + c) % len(qs_labels)]
                draw.text((x1 + 16, y + 16), lbl, fill=(255, 255, 255) if active else fg, font=_get_font(13))
            y += 58

        # Brightness slider
        y += 8
        draw.rounded_rectangle([18, y, w - 18, y + 26], radius=13, fill=tile_off)
        draw.rounded_rectangle([18, y, int(w * rng.uniform(0.35, 0.85)), y + 26], radius=13, fill=(180, 212, 255))
        y += 44

        # Stacked notification cards
        notifs = ("Android System - Wireless debugging", "sing-box - VPN connected", "System UI - Charge completed")
        for n_txt in notifs[: rng.randint(1, 3)]:
            if y + 66 > shade_h - 36:
                break
            draw.rounded_rectangle([18, y, w - 18, y + 58], radius=14, fill=(38, 44, 54) if dark else (255, 255, 255))
            draw.text((30, y + 18), n_txt, fill=fg, font=_get_font(12))
            y += 68
        draw.text((w - 86, shade_h - 28), "Clear all", fill=fg, font=_get_font(12))
        return img

    if kind == "launcher":
        # Android / XOS Home Launcher icon grid over wallpaper gradient
        arr = np.zeros((h, w, 3), dtype=np.uint8)
        c1 = np.array([rng.randint(20, 90), rng.randint(40, 120), rng.randint(80, 175)], dtype=np.float32)
        c2 = np.array([rng.randint(60, 150), rng.randint(30, 100), rng.randint(70, 160)], dtype=np.float32)
        t = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
        arr[:] = np.clip((1.0 - t) * c1 + t * c2, 0, 255).astype(np.uint8)
        img = Image.fromarray(arr, mode="RGB")
        draw = ImageDraw.Draw(img)
        # Search bar
        draw.rounded_rectangle([24, 62, w - 24, 106], radius=22, fill=(242, 245, 250))
        draw.text((44, 76), "Search apps", fill=(110, 116, 128), font=_get_font(14))
        # 4x5 app icon grid
        app_cols = [(254, 44, 85), (225, 48, 108), (230, 33, 23), (52, 168, 83), (66, 133, 244), (251, 188, 5), (120, 90, 230)]
        cell_w = (w - 48) // 4
        for r in range(5):
            for c in range(4):
                ix = 30 + c * cell_w + (cell_w - 52) // 2
                iy = 148 + r * 114
                draw.rounded_rectangle([ix, iy, ix + 52, iy + 52], radius=14, fill=rng.choice(app_cols))
                draw.rectangle([ix + 6, iy + 62, ix + 46, iy + 70], fill=(235, 238, 245))
        _draw_phone_status_and_nav(draw, w, h, rng, dark=True)
        return img

    if kind == "settings":
        dark = rng.random() < 0.5
        img = Image.new("RGB", (w, h), (18, 20, 24) if dark else (248, 249, 252))
        draw = ImageDraw.Draw(img)
        fg = (240, 242, 246) if dark else (26, 28, 34)
        muted = (145, 150, 160) if dark else (110, 116, 128)
        draw.text((22, 48), rng.choice(("Settings", "Users & Accounts", "USB Preferences", "sing-box")), fill=fg, font=_get_font(22))
        rows = ("Network & internet", "Connected devices", "Apps", "Notifications", "Battery", "Storage", "Multiple users", "System")
        y = 104
        for row_txt in rows:
            draw.ellipse([22, y + 6, 54, y + 38], fill=(66, 133, 244))
            draw.text((70, y + 12), row_txt, fill=fg, font=_get_font(15))
            draw.line([(22, y + 58), (w - 22, y + 58)], fill=muted, width=1)
            y += 68
        _draw_phone_status_and_nav(draw, w, h, rng, dark=dark)
        return img

    # Centered Android Material3 ANR / Permission / Lockscreen overlay dialog
    dark = rng.random() < 0.58
    img = canvas.point(lambda p: int(p * 0.36))
    draw = ImageDraw.Draw(img)
    card_bg = (38, 42, 50) if dark else (252, 253, 255)
    fg = (240, 244, 250) if dark else (26, 28, 34)
    accent = (140, 192, 255) if dark else (26, 115, 232)
    cx1, cx2 = int(w * 0.08), int(w * 0.92)
    cy1, cy2 = int(h * 0.34), int(h * 0.64)
    draw.rounded_rectangle([cx1, cy1, cx2, cy2], radius=22, fill=card_bg, outline=(96, 102, 116), width=1)

    if kind == "anr":
        title = rng.choice(
            (
                "Process system isn't responding",
                "TikTok isn't responding",
                "Instagram isn't responding",
                "XOS Launcher keeps stopping",
                "System UI isn't responding",
            )
        )
        draw.text((cx1 + 20, cy1 + 24), title, fill=fg, font=_get_font(15))
        draw.text((cx1 + 24, cy1 + 88), "Close app", fill=accent, font=_get_font(15))
        draw.text((cx1 + 24, cy1 + 136), "Wait", fill=accent, font=_get_font(15))
        draw.text((cx1 + 24, cy1 + 184), "App info", fill=accent, font=_get_font(14))
    else:
        prompt = rng.choice(
            (
                "Allow TikTok to send you\nnotifications?",
                "Allow Instagram to access\nphotos and videos?",
                "Display overlay on the\nlock screen?",
            )
        )
        draw.multiline_text((cx1 + 20, cy1 + 24), prompt, fill=fg, font=_get_font(15), spacing=4)
        pill_bg = (58, 66, 80) if dark else (232, 238, 248)
        for idx, btxt in enumerate(("While using the app", "Allow", "Don't allow")):
            by = cy1 + 92 + idx * 46
            draw.rounded_rectangle([cx1 + 18, by, cx2 - 18, by + 38], radius=16, fill=pill_bg)
            draw.text((cx1 + 36, by + 10), btxt, fill=fg, font=_get_font(13))
    _draw_phone_status_and_nav(draw, w, h, rng, dark=dark)
    return img


def render_blank_or_loading_frame(size: tuple[int, int], rng: random.Random) -> Image.Image:
    """Render a realistic solid black/white/grey blank screen, spinner, splash mark, or shimmer."""
    w, h = _PHONE_CANVAS if rng.random() < 0.85 else _WEB_CANVAS
    mode = rng.choice(("solid_dark", "solid_light", "spinner", "splash", "shimmer"))

    if mode == "solid_dark":
        v = rng.randint(0, 22)
        img = Image.new("RGB", (w, h), (v, v, v))
        if rng.random() < 0.40:
            _draw_phone_status_and_nav(ImageDraw.Draw(img), w, h, rng, dark=True)
    elif mode == "solid_light":
        v = rng.randint(238, 255)
        img = Image.new("RGB", (w, h), (v, v, v))
        if rng.random() < 0.45:
            _draw_phone_status_and_nav(ImageDraw.Draw(img), w, h, rng, dark=False)
    elif mode == "spinner":
        dark = rng.random() < 0.65
        v = rng.randint(0, 24) if dark else rng.randint(242, 255)
        img = Image.new("RGB", (w, h), (v, v, v))
        draw = ImageDraw.Draw(img)
        r = rng.randint(18, 34)
        cx, cy = w // 2, h // 2
        arc_col = (185, 192, 204) if dark else (95, 102, 114)
        start = rng.randint(0, 359)
        draw.arc([cx - r, cy - r, cx + r, cy + r], start=start, end=start + 245, fill=arc_col, width=4)
        if rng.random() < 0.50:
            draw.text((cx - 34, cy + r + 16), "Loading...", fill=arc_col, font=_get_font(13))
        if rng.random() < 0.40:
            _draw_phone_status_and_nav(draw, w, h, rng, dark=dark)
    elif mode == "splash":
        dark = rng.random() < 0.70
        v = rng.randint(6, 20) if dark else 252
        img = Image.new("RGB", (w, h), (v, v, v))
        draw = ImageDraw.Draw(img)
        cx, cy = w // 2, h // 2
        accent = rng.choice([(254, 44, 85), (230, 33, 23), (225, 48, 108)])
        draw.rounded_rectangle([cx - 32, cy - 24, cx + 32, cy + 24], radius=12, fill=accent)
    else:
        dark = rng.random() < 0.55
        v = 18 if dark else 246
        sh = (34, 38, 44) if dark else (228, 232, 238)
        img = Image.new("RGB", (w, h), (v, v, v))
        draw = ImageDraw.Draw(img)
        for row_i in range(3):
            y0 = 72 + row_i * 220
            if y0 + 180 > h:
                break
            draw.rounded_rectangle([18, y0, w - 18, y0 + 140], radius=12, fill=sh)
            draw.rounded_rectangle([18, y0 + 154, int(w * 0.68), y0 + 172], radius=6, fill=sh)
        _draw_phone_status_and_nav(draw, w, h, rng, dark=dark)

    return img.resize(size, _RESAMPLE_BILINEAR)


def render_caption_hard_negative_frame(
    base_img: Image.Image,
    rng: random.Random,
    *,
    split: str = "train",
) -> Image.Image:
    """Render harmless short-video feed chrome + caption containing Guard-0 words onto a normal frame."""
    canvas = _prepare_canvas(base_img, rng)
    w, h = canvas.size
    draw = ImageDraw.Draw(canvas)
    caption = rng.choice(_split_bank(_CAPTION_OVERLAYS, split))

    # Semi-dark bottom caption strip + right-side Like/Comment/Share icons matching TikTok/IG/YT feed
    if h > w:
        draw.rectangle([10, h - 148, int(w * 0.78), h - 82], fill=(12, 14, 18))
        draw.text((16, h - 138), caption[:42], fill=(252, 252, 254), font=_get_font(13))
        if len(caption) > 42:
            draw.text((16, h - 114), caption[42:82], fill=(224, 228, 236), font=_get_font(12))
        # Right action buttons (Like / Comment / Share)
        for idx, col in enumerate(((254, 44, 85), (242, 244, 248), (242, 244, 248))):
            cy = h - 320 + idx * 66
            draw.ellipse([w - 50, cy, w - 18, cy + 32], fill=col)
        # Bottom app tab bar
        draw.rectangle([0, h - 72, w, h - 32], fill=(14, 16, 20))
        for i, tab in enumerate(("Home", "Friends", "+", "Inbox", "Profile")):
            tx = 14 + i * ((w - 28) // 5)
            draw.text((tx, h - 58), tab, fill=(235, 238, 244), font=_get_font(11))
    else:
        draw.rectangle([16, h - 62, int(w * 0.75), h - 18], fill=(12, 14, 18))
        draw.text((24, h - 48), caption[:64], fill=(252, 252, 254), font=_get_font(13))
    return canvas


def apply_visual_domain_randomization(img: Image.Image, rng: random.Random) -> Image.Image:
    """Apply realistic phone/browser domain randomization (color, blur, slight scale crop, JPEG noise)."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    # 1. Mild random crop/scale (92%..100%) preserving center modal geometry
    if rng.random() < 0.40 and w >= 64 and h >= 64:
        scale = rng.uniform(0.92, 0.99)
        cw, ch = max(32, int(w * scale)), max(32, int(h * scale))
        x0 = rng.randint(0, max(0, w - cw))
        y0 = rng.randint(0, max(0, h - ch))
        rgb = rgb.crop((x0, y0, x0 + cw, y0 + ch)).resize((w, h), _RESAMPLE_BILINEAR)
    # 2. Brightness / contrast / saturation jitter
    if rng.random() < 0.75:
        rgb = ImageEnhance.Brightness(rgb).enhance(rng.uniform(0.84, 1.16))
        rgb = ImageEnhance.Contrast(rgb).enhance(rng.uniform(0.85, 1.18))
        rgb = ImageEnhance.Color(rgb).enhance(rng.uniform(0.80, 1.22))
    # 3. Slight Gaussian blur (p=0.22)
    if rng.random() < 0.22:
        rgb = rgb.filter(ImageFilter.GaussianBlur(radius=rng.uniform(0.4, 1.1)))
    # 4. Realistic JPEG compression artifacts (p=0.35)
    if rng.random() < 0.35:
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=rng.randint(52, 92))
        buf.seek(0)
        with Image.open(buf) as decoded:
            rgb = decoded.convert("RGB").copy()
    return rgb


def generate_synthetic_visual_augmentations(
    base_rows: Sequence[Mapping[str, Any]],
    *,
    dataset_root: Path,
    output_dir: Path,
    split: str,
    target_per_class: int = 550,
    per_class_targets: Mapping[str, int] | None = None,
    image_size: int = 224,
    seed: int = 42,
    relative_to: Path | None = None,
) -> list[dict[str, Any]]:
    """Generate balanced realistic visual overlays strictly from train/val base UI screenshots."""
    if "frozen_test" in split.lower():
        raise ValueError("REFUSED: synthetic visual augmentations must NEVER touch frozen_test.")

    rng = random.Random(seed)
    out = Path(output_dir) / split
    out.mkdir(parents=True, exist_ok=True)

    # Gather decodable normal_app_ui base frames from this split ONLY
    base_paths: list[Path] = []
    for row in base_rows:
        if row.get("visual_state") != "normal_app_ui":
            continue
        p = Path(str(row["image_path"]))
        if not p.is_absolute():
            p = dataset_root / p
        if p.is_file():
            base_paths.append(p)

    # Pre-cache up to 96 decoded base images pre-scaled to canvas size for 15x faster compositing
    cached_bases: list[Image.Image] = []
    if base_paths:
        chosen_paths = list(base_paths)
        rng.shuffle(chosen_paths)
        for bp in chosen_paths[:96]:
            try:
                with Image.open(bp) as im:
                    rgb = im.convert("RGB")
                    bw, bh = rgb.size
                    target_sz = _PHONE_CANVAS if bh >= bw else _WEB_CANVAS
                    if (bw, bh) != target_sz:
                        rgb = rgb.resize(target_sz, _RESAMPLE_BILINEAR)
                    cached_bases.append(rgb.copy())
            except Exception:
                continue

    if not cached_bases:
        for i in range(6):
            im = Image.new("RGB", _PHONE_CANVAS, (22 + i * 10, 26 + i * 8, 34 + i * 6))
            d = ImageDraw.Draw(im)
            d.rectangle([16, 40, _PHONE_CANVAS[0] - 16, 100], fill=(45, 52, 68))
            d.rectangle([16, _PHONE_CANVAS[1] - 96, _PHONE_CANVAS[0] - 16, _PHONE_CANVAS[1] - 32], fill=(38, 42, 54))
            cached_bases.append(im)

    def _pick_base() -> Image.Image:
        return rng.choice(cached_bases)

    generated: list[dict[str, Any]] = []
    for cls_name in VISUAL_STATE_LABELS:
        cls_target = int(per_class_targets.get(cls_name, target_per_class)) if per_class_targets is not None else int(target_per_class)
        if cls_target <= 0:
            continue
        cls_dir = out / cls_name
        cls_dir.mkdir(parents=True, exist_ok=True)
        for idx in range(cls_target):
            if cls_name == "captcha_slider_or_grid":
                mod = idx % 4
                if mod == 0:
                    aug = render_slider_captcha_overlay(_pick_base(), rng, patch_img=_pick_base(), split=split)
                elif mod == 1:
                    aug = render_rotation_captcha_overlay(_pick_base(), rng, patch_img=_pick_base(), split=split)
                elif mod == 2:
                    tiles = [_pick_base() for _ in range(4)]
                    aug = render_grid_captcha_overlay(_pick_base(), rng, tile_imgs=tiles, split=split)
                else:
                    aug = render_webview_captcha_overlay(_pick_base(), rng, split=split)
            elif cls_name == "checkpoint_or_login_wall":
                aug = render_login_or_checkpoint_overlay(_pick_base(), rng, split=split)
            elif cls_name == "system_anr_or_shade":
                aug = render_system_anr_or_shade_overlay(_pick_base(), rng, split=split)
            elif cls_name == "blank_or_loading":
                aug = render_blank_or_loading_frame((image_size, image_size), rng)
            else:
                if idx % 2 == 0:
                    aug = render_caption_hard_negative_frame(_pick_base(), rng, split=split)
                else:
                    aug = _prepare_canvas(_pick_base(), rng)

            if aug.size != (image_size, image_size):
                aug = aug.resize((image_size, image_size), _RESAMPLE_BILINEAR)
            if rng.random() < 0.65 and cls_name != "blank_or_loading":
                aug = apply_visual_domain_randomization(aug, rng)

            dest = cls_dir / f"synth_{split}_{cls_name}_{idx:04d}.jpg"
            aug.save(dest, format="JPEG", quality=rng.randint(80, 92))
            img_path_str = dest.relative_to(relative_to).as_posix() if relative_to is not None else str(dest)
            generated.append(
                {
                    "id": f"synth_{split}_{cls_name}_{idx:04d}",
                    "source": "synthetic_overlay",
                    "split": split,
                    "image_path": img_path_str,
                    "visual_state": cls_name,
                    "visual_state_id": VISUAL_STATE_LABEL_TO_ID[cls_name],
                    "label_reason": f"synthetic_{cls_name}",
                }
            )
    return generated


def fetch_public_hf_visual_subsets(
    output_dir: Path,
    *,
    image_size: int = 224,
    max_per_source: int = 600,
    specs: Sequence[Mapping[str, Any]] = PUBLIC_HF_SPECS,
) -> list[dict[str, Any]]:
    """Best-effort Colab loader for public HuggingFace mobile UI image subsets.

    Uses streaming mode so only small resized 224x224 JPEGs are cached on Colab disk.
    Never fails training if a remote dataset is temporarily unreachable.
    """
    try:
        from datasets import load_dataset  # type: ignore[import-not-found]
    except Exception:
        print("[PublicData] `datasets` package unavailable; skipping HF public image harvest.")
        return []

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    for spec in specs:
        name = str(spec["name"])
        hf_id = str(spec["hf_dataset"])
        split = str(spec.get("split", "train"))
        col = str(spec.get("image_col", "image"))
        target = str(spec["target_label"])
        limit = min(int(spec.get("max_samples", max_per_source)), max_per_source)
        cls_dir = out / name
        cls_dir.mkdir(parents=True, exist_ok=True)
        fetched = 0
        try:
            ds = load_dataset(hf_id, split=split, streaming=True)
            for idx, ex in enumerate(ds):
                if fetched >= limit:
                    break
                im = ex.get(col)
                if not isinstance(im, Image.Image):
                    continue
                dest = cls_dir / f"{name}_{idx:05d}.jpg"
                im.convert("RGB").resize((image_size, image_size), _RESAMPLE_BILINEAR).save(dest, format="JPEG", quality=88)
                rows.append(
                    {
                        "id": f"hf_{name}_{idx:05d}",
                        "source": f"hf:{name}",
                        "split": "train",
                        "image_path": str(dest),
                        "visual_state": target,
                        "visual_state_id": VISUAL_STATE_LABEL_TO_ID[target],
                        "label_reason": f"hf_public:{name}",
                    }
                )
                fetched += 1
            print(f"[PublicData] Loaded {fetched} images from {hf_id} -> {target}")
        except Exception as exc:  # noqa: BLE001
            print(f"[PublicData] Skipped {hf_id} ({type(exc).__name__}: {exc})")
    return rows
