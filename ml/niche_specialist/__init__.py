"""Specialist M1 — Universal Multi-Niche Feed Content Classifier (Text M1a + Fast Visual M1b).

Shared constants, class taxonomies, promotion gates, and Google Drive isolation paths.
All Colab bundles, checkpoints, datasets, and exports MUST stay strictly under
``MyDrive/ClipMaker_ML/m1_niche/`` (never touching any unrelated Drive folders).
"""

from __future__ import annotations

from typing import Final

SPECIALIST_ID: Final[str] = "m1_niche"
DRIVE_ROOT_SUBPATH: Final[str] = "ClipMaker_ML/m1_niche"
COLAB_TARGET_ACCOUNT: Final[str] = "horalixscripts11@gmail.com"
COLAB_TARGET_AUTHUSER: Final[int] = 4

# Privacy-safe central video canvas crop (matches robotapp.warmup.niche_image.SHORT_CROP_BOX).
SHORT_CROP_BOX: Final[tuple[float, float, float, float]] = (0.14, 0.18, 0.78, 0.64)

# M1a Text Cross-Encoder heads (3 calibrated sigmoid probabilities).
TEXT_HEAD_NAMES: Final[tuple[str, ...]] = (
    "niche_prob",
    "ad_sponsor_prob",
    "quality_prob",
)

# Native Rust tokenizer.json backbones ONLY for M1a CPU ONNX students
# (never SentencePiece-only deberta-v3 with use_fast=True under Colab PyTorch 2.9 / Python 3.13).
M1A_DEFAULT_BACKBONE: Final[str] = "minilm-l6"
M1A_DEFAULT_MAX_LENGTH: Final[int] = 160

M1A_STUDENT_BACKBONES: Final[dict[str, dict[str, object]]] = {
    "minilm-l6": {
        "hf_id": "sentence-transformers/all-MiniLM-L6-v2",
        "max_length": 160,
        "uses_token_type_ids": True,
        "expected_int8_mb": 23.0,
    },
    "msmarco-minilm-l6": {
        "hf_id": "cross-encoder/ms-marco-MiniLM-L-6-v2",
        "max_length": 160,
        "uses_token_type_ids": True,
        "expected_int8_mb": 23.0,
    },
    "msmarco-minilm-l4": {
        "hf_id": "cross-encoder/ms-marco-MiniLM-L-4-v2",
        "max_length": 112,
        "uses_token_type_ids": True,
        "expected_int8_mb": 20.0,
    },
    "minilm-l3": {
        "hf_id": "sentence-transformers/paraphrase-MiniLM-L3-v2",
        "max_length": 128,
        "uses_token_type_ids": True,
        "expected_int8_mb": 18.0,
    },
    "msmarco-minilm-l2": {
        "hf_id": "cross-encoder/ms-marco-MiniLM-L-2-v2",
        "max_length": 128,
        "uses_token_type_ids": True,
        "expected_int8_mb": 16.0,
    },
    "bge-small": {
        "hf_id": "BAAI/bge-small-en-v1.5",
        "max_length": 160,
        "uses_token_type_ids": True,
        "expected_int8_mb": 34.0,
    },
}

# M1b Fast Visual Classifier: 12 canonical niche + precision-veto visual classes.
VISUAL_CLASSES: Final[tuple[str, ...]] = (
    "vtuber_avatar",                  # 0: Live2D/3D VTuber avatar / stream
    "fps_shooter_gameplay",           # 1: Valorant, R6 Siege, Tarkov, Apex, CS2, Warzone, extraction FPS
    "open_world_sandbox_gaming",      # 2: Open-world / sandbox / RPG gameplay (Minecraft, Roblox, GTA V RP, etc.)
    "mobile_fighting_moba_gaming",    # 3: Mobile fighting / MOBA / BR (MCOC, MLBB, PUBG Mobile, Free Fire, Tekken)
    "streamer_facecam_gaming",        # 4: Streamer facecam + game/reaction/desktop overlay
    "sports_debate_highlights",       # 5: NBA, NFL, boxing, college football, sports debate/watch party
    "irl_travel_vlog",                # 6: IRL creator stream / travel / outdoors vlog
    "non_vtuber_anime_art",           # 7: Non-VTuber anime/gacha/manga fanart (Genshin, Fate, Blue Archive, etc.)
    "cosplay_live_action",            # 8: Live-action human cosplay (hard veto for VTubers & gaming)
    "tiktok_shop_product_ad",         # 9: TikTok Shop / product showcase / sponsored ad / promo CTA (global veto)
    "off_niche_lifestyle_pets_food",  # 10: Cooking, pets, animals, fitness, beauty/nails, daily lifestyle (veto)
    "blank_text_screen_or_ui",        # 11: Blank/black/loading frame, plain quote text, or non-video app UI (veto)
)
VISUAL_CLASS_TO_ID: Final[dict[str, int]] = {name: idx for idx, name in enumerate(VISUAL_CLASSES)}

GLOBAL_VISUAL_VETO_CLASSES: Final[frozenset[str]] = frozenset(
    {
        "tiktok_shop_product_ad",
        "blank_text_screen_or_ui",
    }
)

VISUAL_EMBED_DIM: Final[int] = 128

# Hard promotion gates from ClipMaker/docs/ml-specialist-master-plan.md (Section M1).
PROMOTION_GATES: Final[dict[str, float]] = {
    "min_macro_f1_delta_sparse_unseen": 0.10,   # +0.10 Macro-F1 over niche_core.py on caption-sparse / unseen brands
    "max_off_niche_ad_cosplay_fp_rate": 0.005,  # <= 0.5% FP on off-niche / cosplay / ads
    "max_text_cpu_p50_ms": 10.0,                # < 10 ms text CPU latency
    "max_vision_cpu_p50_ms": 40.0,              # < 40 ms image CPU latency (target < 35 ms vs 839 ms wd-vit-tagger)
}

# Frozen holdout paths (strictly excluded from Colab bundles).
FROZEN_TEST_SUBDIR: Final[str] = "frozen_test"
FORBIDDEN_DRIVE_TOKENS: Final[tuple[str, ...]] = (
    "mlbb-bbai-lab",
    "mlbb_bbai_colab_pack.zip",
    "mlbb_bbai_colab_pack",
)
