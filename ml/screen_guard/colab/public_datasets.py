"""Colab-side public mobile UI & CAPTCHA image dataset loader + synthetic visual overlay generator.

Designed to run inside Google Colab (or locally with Pillow + NumPy) to augment real RobotApp
screenshots (`m2b_train.jsonl` / `m2b_val.jsonl`) across all 5 M2b visual classes:
  - `normal_app_ui`
  - `captcha_slider_or_grid`
  - `checkpoint_or_login_wall`
  - `system_anr_or_shade`
  - `blank_or_loading`

Anti-leakage rule: synthetic overlays are generated ONLY from `train` and `val` base images,
NEVER from `frozen_test`.
"""

from __future__ import annotations

import json
import math
import random
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from robotapp.screen_guard_ml import VISUAL_STATE_LABELS, VISUAL_STATE_LABEL_TO_ID

# Optional public HuggingFace image datasets (best-effort streaming inside Colab; graceful skip offline).
PUBLIC_HF_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": "rico_screen2words",
        "hf_dataset": "rootsautomation/RICO-SCA",
        "split": "train",
        "image_col": "image",
        "target_label": "normal_app_ui",
        "max_samples": 1500,
    },
    {
        "name": "android_control_ui",
        "hf_dataset": "os-copilot/android-control",
        "split": "train",
        "image_col": "screenshot",
        "target_label": "normal_app_ui",
        "max_samples": 1200,
    },
    {
        "name": "public_captcha_grid",
        "hf_dataset": "project-sloth/captcha-images",
        "split": "train",
        "image_col": "image",
        "target_label": "captcha_slider_or_grid",
        "max_samples": 1000,
    },
)


def _get_font(size: int = 14) -> ImageFont.ImageFont:
    for name in ("DejaVuSans.ttf", "arial.ttf", "LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(name, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def render_slider_captcha_overlay(base_img: Image.Image, rng: random.Random) -> Image.Image:
    """Composite a realistic mobile slider / jigsaw puzzle CAPTCHA modal over a base UI frame."""
    w, h = base_img.size
    bg = base_img.convert("RGB").point(lambda p: int(p * rng.uniform(0.30, 0.50)))
    draw = ImageDraw.Draw(bg)

    dark_theme = rng.random() < 0.35
    card_bg = (34, 36, 42) if dark_theme else (248, 249, 251)
    fg = (240, 242, 245) if dark_theme else (28, 30, 34)
    muted = (150, 155, 165) if dark_theme else (110, 115, 125)

    cx1, cy1 = int(w * 0.10), int(h * 0.20)
    cx2, cy2 = int(w * 0.90), int(h * 0.78)
    draw.rounded_rectangle([cx1, cy1, cx2, cy2], radius=12, fill=card_bg, outline=(120, 125, 135), width=2)

    headers = ("Verify you are human", "Drag the slider", "Security verification", "Slide to fit puzzle")
    draw.text((cx1 + 12, cy1 + 10), rng.choice(headers), fill=fg, font=_get_font(12))

    # Puzzle image box with jigsaw cutout hole + offset matching piece
    px1, py1 = cx1 + 10, cy1 + 32
    px2, py2 = cx2 - 10, cy1 + int((cy2 - cy1) * 0.66)
    if px2 > px1 + 24 and py2 > py1 + 24:
        patch = base_img.convert("RGB").resize((px2 - px1, py2 - py1))
        bg.paste(patch, (px1, py1))
        pw = max(20, int((px2 - px1) * 0.18))
        hole_x = rng.randint(px1 + int((px2 - px1) * 0.48), max(px1 + int((px2 - px1) * 0.48), px2 - pw - 6))
        hole_y = rng.randint(py1 + 8, max(py1 + 8, py2 - pw - 8))
        piece_x = rng.randint(px1 + 6, max(px1 + 6, px1 + int((px2 - px1) * 0.25)))
        # Dark cutout hole with white edge
        draw.rectangle([hole_x, hole_y, hole_x + pw, hole_y + pw], fill=(20, 22, 26), outline=(255, 255, 255), width=2)
        draw.ellipse([hole_x + pw - 5, hole_y + pw // 3, hole_x + pw + 7, hole_y + pw // 3 + 12], fill=(20, 22, 26))
        # Highlighted draggable piece
        draw.rectangle([piece_x, hole_y, piece_x + pw, hole_y + pw], fill=(235, 210, 120), outline=(255, 255, 255), width=2)

    # Slider track + arrow thumb
    ty1 = cy2 - 34
    ty2 = cy2 - 12
    draw.rounded_rectangle([cx1 + 10, ty1, cx2 - 10, ty2], radius=10, fill=(220, 224, 232) if not dark_theme else (58, 62, 72))
    thumb_x = cx1 + 10 + rng.randint(0, max(4, int((cx2 - cx1) * 0.25)))
    draw.rounded_rectangle([thumb_x, ty1 - 2, thumb_x + 30, ty2 + 2], radius=8, fill=(254, 44, 85), outline=(255, 255, 255), width=1)
    draw.text((thumb_x + 8, ty1 + 3), ">>", fill=(255, 255, 255), font=_get_font(11))
    draw.text((cx1 + 52, ty1 + 4), "Slide right", fill=muted, font=_get_font(10))
    return bg


def render_grid_captcha_overlay(base_img: Image.Image, rng: random.Random) -> Image.Image:
    """Composite a realistic 3x3 image-selection CAPTCHA grid modal over a base UI frame."""
    w, h = base_img.size
    bg = base_img.convert("RGB").point(lambda p: int(p * rng.uniform(0.32, 0.50)))
    draw = ImageDraw.Draw(bg)

    cx1, cy1 = int(w * 0.12), int(h * 0.14)
    cx2, cy2 = int(w * 0.88), int(h * 0.86)
    draw.rectangle([cx1, cy1, cx2, cy2], fill=(250, 250, 252), outline=(180, 185, 195), width=2)

    # Blue reCAPTCHA/hCaptcha-style header
    hdr_h = int((cy2 - cy1) * 0.20)
    hdr_col = rng.choice([(45, 125, 230), (0, 130, 145), (38, 42, 54)])
    draw.rectangle([cx1, cy1, cx2, cy1 + hdr_h], fill=hdr_col)
    prompts = ("Select all traffic lights", "Select all crosswalks", "Select matching objects", "Verify you are human")
    draw.text((cx1 + 8, cy1 + 8), rng.choice(prompts), fill=(255, 255, 255), font=_get_font(11))

    # 3x3 tiles
    gx1, gy1 = cx1 + 6, cy1 + hdr_h + 6
    gx2, gy2 = cx2 - 6, cy2 - 30
    tw = max(8, (gx2 - gx1) // 3)
    th = max(8, (gy2 - gy1) // 3)
    for r in range(3):
        for c in range(3):
            tx1, ty1 = gx1 + c * tw + 2, gy1 + r * th + 2
            tx2, ty2 = tx1 + tw - 4, ty1 + th - 4
            col = (rng.randint(50, 210), rng.randint(50, 210), rng.randint(50, 210))
            draw.rectangle([tx1, ty1, tx2, ty2], fill=col, outline=(255, 255, 255), width=2)

    # Footer verify button
    draw.rounded_rectangle([cx2 - 64, cy2 - 24, cx2 - 8, cy2 - 6], radius=4, fill=hdr_col)
    draw.text((cx2 - 54, cy2 - 20), "VERIFY", fill=(255, 255, 255), font=_get_font(10))
    return bg


def render_login_or_checkpoint_overlay(base_img: Image.Image, rng: random.Random) -> Image.Image:
    """Render a realistic mobile login wall, password form, 2FA prompt, or account checkpoint screen."""
    w, h = base_img.size
    dark = rng.random() < 0.45
    if rng.random() < 0.55:
        img = Image.new("RGB", (w, h), (18, 20, 24) if dark else (252, 252, 254))
    else:
        img = base_img.convert("RGB").point(lambda p: int(p * 0.35))
    draw = ImageDraw.Draw(img)
    card_bg = (30, 32, 38) if dark else (255, 255, 255)
    fg = (242, 244, 248) if dark else (24, 26, 30)
    inp_bg = (46, 50, 58) if dark else (240, 242, 245)

    cx1, cy1 = int(w * 0.08), int(h * 0.16)
    cx2, cy2 = int(w * 0.92), int(h * 0.84)
    draw.rounded_rectangle([cx1, cy1, cx2, cy2], radius=14, fill=card_bg, outline=(95, 100, 110), width=1)

    variant = rng.choice(("login", "password", "2fa", "checkpoint"))
    if variant == "checkpoint":
        draw.ellipse([w // 2 - 16, cy1 + 14, w // 2 + 16, cy1 + 46], outline=(230, 75, 75), width=3)
        draw.text((cx1 + 14, cy1 + 56), "We suspended your account", fill=fg, font=_get_font(11))
        draw.text((cx1 + 14, cy1 + 76), "Confirm your info to continue", fill=(150, 155, 165), font=_get_font(10))
        draw.rounded_rectangle([cx1 + 16, cy2 - 42, cx2 - 16, cy2 - 14], radius=8, fill=(24, 119, 242))
        draw.text((w // 2 - 26, cy2 - 34), "Appeal", fill=(255, 255, 255), font=_get_font(11))
    elif variant == "2fa":
        draw.text((cx1 + 14, cy1 + 20), "Enter verification code", fill=fg, font=_get_font(12))
        box_w = max(14, (cx2 - cx1 - 44) // 6)
        for i in range(6):
            bx = cx1 + 14 + i * (box_w + 4)
            draw.rounded_rectangle([bx, cy1 + 60, bx + box_w, cy1 + 92], radius=4, fill=inp_bg, outline=(130, 135, 145), width=1)
        draw.rounded_rectangle([cx1 + 16, cy2 - 42, cx2 - 16, cy2 - 14], radius=8, fill=(254, 44, 85))
        draw.text((w // 2 - 24, cy2 - 34), "Confirm", fill=(255, 255, 255), font=_get_font(11))
    else:
        title = "Log in to continue" if variant == "login" else "Enter your password"
        draw.text((cx1 + 16, cy1 + 18), title, fill=fg, font=_get_font(12))
        draw.rounded_rectangle([cx1 + 16, cy1 + 48, cx2 - 16, cy1 + 74], radius=6, fill=inp_bg, outline=(125, 130, 140), width=1)
        draw.rounded_rectangle([cx1 + 16, cy1 + 84, cx2 - 16, cy1 + 110], radius=6, fill=inp_bg, outline=(125, 130, 140), width=1)
        draw.text((cx1 + 24, cy1 + 91), "••••••••••", fill=fg, font=_get_font(11))
        btn_col = rng.choice([(254, 44, 85), (24, 119, 242), (220, 38, 38)])
        draw.rounded_rectangle([cx1 + 16, cy1 + 124, cx2 - 16, cy1 + 150], radius=8, fill=btn_col)
        draw.text((w // 2 - 20, cy1 + 131), "Log in", fill=(255, 255, 255), font=_get_font(11))
    return img


def render_system_anr_or_shade_overlay(base_img: Image.Image, rng: random.Random) -> Image.Image:
    """Composite an Android ANR dialog, permission dialog, or pulled-down notification shade."""
    w, h = base_img.size
    kind = rng.choice(("anr", "perm", "shade"))
    if kind == "shade":
        # Pulled-down translucent Android Quick Settings shade over top 65-95% of screen
        img = base_img.convert("RGB").filter(ImageFilter.GaussianBlur(radius=4)).point(lambda p: int(p * 0.25))
        draw = ImageDraw.Draw(img)
        shade_h = int(h * rng.uniform(0.60, 0.92))
        draw.rounded_rectangle([6, 6, w - 6, shade_h], radius=14, fill=(32, 36, 44))
        # Quick-settings pill tiles (2x3)
        tw = (w - 36) // 2
        for r in range(3):
            for c in range(2):
                x1 = 14 + c * (tw + 8)
                y1 = 22 + r * 30
                active = rng.random() < 0.45
                draw.rounded_rectangle([x1, y1, x1 + tw, y1 + 24], radius=10, fill=(72, 138, 244) if active else (56, 62, 74))
        # Brightness bar
        draw.rounded_rectangle([14, 120, w - 14, 134], radius=7, fill=(68, 74, 86))
        draw.rounded_rectangle([14, 120, int(w * rng.uniform(0.35, 0.80)), 134], radius=7, fill=(180, 210, 255))
        return img

    # Centered Android Material3 ANR / Permission dialog
    img = base_img.convert("RGB").point(lambda p: int(p * 0.42))
    draw = ImageDraw.Draw(img)
    cx1, cy1 = int(w * 0.12), int(h * 0.34)
    cx2, cy2 = int(w * 0.88), int(h * 0.66)
    draw.rounded_rectangle([cx1, cy1, cx2, cy2], radius=14, fill=(40, 44, 52), outline=(90, 96, 108), width=1)
    if kind == "anr":
        title = rng.choice(("Process system isn't responding", "TikTok isn't responding", "XOS Launcher keeps stopping"))
        draw.text((cx1 + 12, cy1 + 12), title, fill=(240, 242, 246), font=_get_font(10))
        draw.text((cx1 + 16, cy1 + 36), "Close app", fill=(160, 200, 255), font=_get_font(10))
        draw.text((cx1 + 16, cy1 + 54), "Wait", fill=(160, 200, 255), font=_get_font(10))
    else:
        draw.text((cx1 + 12, cy1 + 12), "Allow notifications?", fill=(240, 242, 246), font=_get_font(11))
        draw.rounded_rectangle([cx1 + 14, cy1 + 34, cx2 - 14, cy1 + 50], radius=6, fill=(64, 72, 86))
        draw.rounded_rectangle([cx1 + 14, cy1 + 54, cx2 - 14, cy1 + 70], radius=6, fill=(64, 72, 86))
        draw.text((cx1 + 24, cy1 + 57), "Don't allow", fill=(230, 235, 245), font=_get_font(10))
    return img


def render_blank_or_loading_frame(size: tuple[int, int], rng: random.Random) -> Image.Image:
    """Render a solid black, dark-grey, or white blank/spinner loading screen."""
    w, h = size
    base_val = rng.choice((0, 8, 16, 22, 245, 255))
    img = Image.new("RGB", (w, h), (base_val, base_val, base_val))
    if rng.random() < 0.60:
        draw = ImageDraw.Draw(img)
        r = rng.randint(10, 20)
        cx, cy = w // 2, h // 2
        arc_col = (190, 195, 205) if base_val < 128 else (90, 95, 105)
        start = rng.randint(0, 359)
        draw.arc([cx - r, cy - r, cx + r, cy + r], start=start, end=start + 240, fill=arc_col, width=3)
    return img


def render_caption_hard_negative_frame(base_img: Image.Image, rng: random.Random) -> Image.Image:
    """Render harmless user caption text containing 'puzzle' or 'verify' onto a normal app frame."""
    img = base_img.convert("RGB").copy()
    draw = ImageDraw.Draw(img)
    w, h = img.size
    captions = (
        "@creator_v: mystery puzzle box review #puzzle",
        "@gamer: bro verify you are human haha #clips",
        "@vtuber: not a robot just 4000h aim #gaming",
    )
    draw.rectangle([4, h - 42, int(w * 0.82), h - 18], fill=(0, 0, 0))
    draw.text((8, h - 38), rng.choice(captions), fill=(255, 255, 255), font=_get_font(9))
    return img


def generate_synthetic_visual_augmentations(
    base_rows: Sequence[Mapping[str, Any]],
    *,
    dataset_root: Path,
    output_dir: Path,
    split: str,
    target_per_class: int = 300,
    image_size: int = 224,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Generate balanced synthetic visual augmentations strictly from train/val base UI screenshots."""
    if "frozen_test" in split.lower():
        raise ValueError("REFUSED: synthetic visual augmentations must NEVER touch frozen_test.")

    rng = random.Random(seed)
    out = Path(output_dir) / split
    out.mkdir(parents=True, exist_ok=True)

    # Gather decodable normal_app_ui base frames
    base_paths: list[Path] = []
    for row in base_rows:
        if row.get("visual_state") != "normal_app_ui":
            continue
        p = Path(str(row["image_path"]))
        if not p.is_absolute():
            p = dataset_root / p
        if p.is_file():
            base_paths.append(p)

    # Fallback procedural base frame if dataset_root has few images (e.g. unit test smoke run)
    fallback_bases: list[Image.Image] = []
    if not base_paths:
        for i in range(4):
            im = Image.new("RGB", (image_size, image_size), (22 + i * 10, 26 + i * 8, 34 + i * 6))
            d = ImageDraw.Draw(im)
            d.rectangle([10, 10, image_size - 10, 32], fill=(45, 52, 68))
            d.rectangle([10, image_size - 32, image_size - 10, image_size - 8], fill=(38, 42, 54))
            fallback_bases.append(im)

    def _pick_base() -> Image.Image:
        if base_paths:
            with Image.open(rng.choice(base_paths)) as im:
                return im.convert("RGB").resize((image_size, image_size))
        return rng.choice(fallback_bases).copy()

    generated: list[dict[str, Any]] = []
    for cls_name in VISUAL_STATE_LABELS:
        cls_dir = out / cls_name
        cls_dir.mkdir(parents=True, exist_ok=True)
        for idx in range(target_per_class):
            if cls_name == "captcha_slider_or_grid":
                base = _pick_base()
                aug = render_slider_captcha_overlay(base, rng) if (idx % 2 == 0) else render_grid_captcha_overlay(base, rng)
            elif cls_name == "checkpoint_or_login_wall":
                aug = render_login_or_checkpoint_overlay(_pick_base(), rng)
            elif cls_name == "system_anr_or_shade":
                aug = render_system_anr_or_shade_overlay(_pick_base(), rng)
            elif cls_name == "blank_or_loading":
                aug = render_blank_or_loading_frame((image_size, image_size), rng)
            else:
                # Normal app UI + visual caption hard negatives ("puzzle"/"verify" in bottom video caption)
                aug = render_caption_hard_negative_frame(_pick_base(), rng)
            dest = cls_dir / f"synth_{split}_{cls_name}_{idx:04d}.jpg"
            aug.save(dest, format="JPEG", quality=88)
            generated.append(
                {
                    "id": f"synth_{split}_{cls_name}_{idx:04d}",
                    "source": "synthetic_overlay",
                    "split": split,
                    "image_path": str(dest),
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
    max_per_source: int = 800,
    specs: Sequence[Mapping[str, Any]] = PUBLIC_HF_SPECS,
) -> list[dict[str, Any]]:
    """Best-effort Colab loader for public HuggingFace mobile UI & CAPTCHA image subsets.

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
                im.convert("RGB").resize((image_size, image_size)).save(dest, format="JPEG", quality=88)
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
