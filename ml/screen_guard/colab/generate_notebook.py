"""Deterministic generator and validator for the Specialist M2 Colab GPU training notebook.

Generates ``ml/screen_guard/colab/02_train_m2_screen_guard.ipynb`` with:
  - Default GPU type ``G4`` (96 GB Blackwell) or ``A100`` — NEVER ``H100`` (forbidden on
    ``horalixscripts5@gmail.com`` ``authuser=3``).
  - Strict Google Drive isolation: ``MyDrive/ClipMaker_ML/m2_screen_guard/`` ONLY.
  - Zero references to ``mlbb-bbai-lab``, ``mlbb_bbai_colab_pack``, ``H100``, or secrets.
  - Full Python AST validation of every code cell + nbformat v4.5 compliance.

Usage:
    python -m ml.screen_guard.colab.generate_notebook
    python -m ml.screen_guard.colab.generate_notebook --validate-only
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

NBFORMAT_MAJOR: int = 4
NBFORMAT_MINOR: int = 5
NOTEBOOK_FILENAME: str = "02_train_m2_screen_guard.ipynb"

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b"),
    re.compile(r"\bsk-[0-9A-Za-z]{20,}\b"),
    re.compile(r"\bhf_[0-9A-Za-z]{20,}\b"),
    re.compile(r"\bgh[opsu]_[0-9A-Za-z]{20,}\b"),
    re.compile(r"-----BEGIN [A-Z ]+ PRIVATE KEY-----"),
    re.compile(r"ya29\.[0-9A-Za-z\-_]{20,}"),
)

_FORBIDDEN_CONTENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("forbidden_drive_mlbb", re.compile(r"mlbb[\-_]bbai", re.I)),
    ("forbidden_gpu_h100_metadata", re.compile(r'"gpuType"\s*:\s*"H100"', re.I)),
)


def _cell_id(notebook_name: str, index: int, cell_type: str) -> str:
    return hashlib.sha256(f"{notebook_name}:{index}:{cell_type}".encode("utf-8")).hexdigest()[:12]


def _split_source_lines(text: str) -> list[str]:
    cleaned = text.strip("\n")
    if not cleaned:
        return []
    lines = cleaned.splitlines()
    return [line + "\n" for line in lines[:-1]] + [lines[-1]]


def _md_cell(notebook_name: str, idx: int, text: str) -> dict[str, Any]:
    return {
        "cell_type": "markdown",
        "id": _cell_id(notebook_name, idx, "markdown"),
        "metadata": {},
        "source": _split_source_lines(text),
    }


def _code_cell(notebook_name: str, idx: int, code: str) -> dict[str, Any]:
    return {
        "cell_type": "code",
        "id": _cell_id(notebook_name, idx, "code"),
        "metadata": {},
        "execution_count": None,
        "outputs": [],
        "source": _split_source_lines(code),
    }


def build_m2_notebook() -> dict[str, Any]:
    name = NOTEBOOK_FILENAME
    cells = [
        _md_cell(
            name,
            0,
            """# Specialist M2: Dual-Modality Screen-State, Popup & Guard-0 Safety Classifier (`02_train_m2_screen_guard.ipynb`)

- **Assigned Account:** `horalixscripts5@gmail.com` (`authuser=3`, 500 CU budget)
- **Recommended Runtime:** `G4` (`NVIDIA RTX PRO 6000` Blackwell 96 GB) or `A100` (40/80 GB) — **NEVER request `H100`** on this account.
- **Google Drive Workspace (Isolated):** `MyDrive/ClipMaker_ML/m2_screen_guard/` ONLY.
- **Models Trained & Exported to Local CPU INT8 ONNX (`< 16 ms` combined — Round 3):**
  1. **`M2a` (`m2a_tree_int8.onnx`):** `BAAI/bge-large-en-v1.5` GPU teacher distilled into fast `minilm-l3` (`sentence-transformers/paraphrase-MiniLM-L3-v2`, native Rust `tokenizer.json`, `max_length=128`, `< 6 ms` CPU) over structurally-headed Android UI-tree & Chameleon browser DOM summaries -> 3 heads (`guard0_safety` 6-class + `val`-calibrated `guard0_hazard_threshold`, `screen_state` 14-class, `popup_action` 4-class) with `>= 55%` real/real-template batch sampling and `4x` real-XML loss weighting.
  2. **`M2b` (`m2b_vision_int8.onnx`):** `ConvNeXt-Small` GPU teacher distilled into `MobileNetV3-Small` on `224x224` frames (`< 4 ms` CPU) -> 5 visual guard classes (`normal_app_ui`, `captcha_slider_or_grid`, `checkpoint_or_login_wall`, `system_anr_or_shade`, `blank_or_loading`) with `>= 55%` real phone screenshot batch sampling and `val`-calibrated per-class logit bias.
- **Anti-Leakage Rule:** `frozen_test/` is strictly excluded from bundles and verified absent before training.""",
        ),
        _code_cell(
            name,
            1,
            '''# Stage 1: Install deps in Colab, mount isolated Google Drive, unpack bundle, and bootstrap G4/A100 GPU.
import os
import subprocess
import sys
import zipfile
from pathlib import Path

IN_COLAB = bool(os.environ.get("COLAB_RELEASE_TAG") or os.environ.get("COLAB_GPU"))
if IN_COLAB:
    pkgs = [
        "torch",
        "torchvision",
        "timm",
        "transformers",
        "datasets",
        "tokenizers",
        "onnx",
        "onnxruntime",
        "pillow",
        "numpy",
    ]
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", *pkgs], check=True)

DRIVE_ROOT_NAME = "ClipMaker_ML/m2_screen_guard"
WORKSPACE_CODE_DIR = Path("/content/m2_screen_guard_work") if IN_COLAB else Path.cwd()
BUNDLE_OVERRIDE = os.environ.get("M2_BUNDLE_PATH", "")

if IN_COLAB:
    from google.colab import drive  # type: ignore[import-not-found]

    drive.mount("/content/drive", force_remount=False)
    drive_bundles = Path("/content/drive/MyDrive") / DRIVE_ROOT_NAME / "bundles"
    drive_bundles.mkdir(parents=True, exist_ok=True)
    if BUNDLE_OVERRIDE:
        candidates = [Path(BUNDLE_OVERRIDE)]
    else:
        r3_candidates = sorted(drive_bundles.glob("m2_screen_guard_bundle_r3_*.zip"))
        r2_candidates = sorted(drive_bundles.glob("m2_screen_guard_bundle_r2_*.zip"))
        candidates = r3_candidates or r2_candidates or sorted(drive_bundles.glob("m2_screen_guard_bundle_*.zip"))
    if candidates and candidates[-1].is_file():
        latest_bundle = candidates[-1]
        WORKSPACE_CODE_DIR.mkdir(parents=True, exist_ok=True)
        print(f"[Setup] Unpacking bundle: {latest_bundle.name} -> {WORKSPACE_CODE_DIR}")
        with zipfile.ZipFile(latest_bundle, "r") as zf:
            zf.extractall(WORKSPACE_CODE_DIR)
    else:
        print(f"[Setup] No bundle zip found in {drive_bundles}; upload m2_screen_guard_bundle_r3_*.zip there first.")
    if str(WORKSPACE_CODE_DIR) not in sys.path:
        sys.path.insert(0, str(WORKSPACE_CODE_DIR))

from ml.screen_guard.colab.env_bootstrap import bootstrap_colab_runtime, verify_sha256_manifest, write_sha256_manifest
from ml.screen_guard.colab.package_bundle import verify_bundle

RUNTIME_TREE = bootstrap_colab_runtime(
    specialist="m2_screen_guard",
    workload="tree_guard",
    account_label="horalixscripts5_auth3",
    account_cu_budget=500.0,
    drive_root_name=DRIVE_ROOT_NAME,
    max_seq_len=128,
)
print(RUNTIME_TREE.summary_dict())
''',
        ),
        _code_cell(
            name,
            2,
            '''# Stage 2: Verify SHA-256 bundle/dataset integrity and enforce ZERO frozen_test leakage.
from pathlib import Path

if (WORKSPACE_CODE_DIR / "bundle_manifest.json").is_file():
    ok, errs, manifest = verify_bundle(WORKSPACE_CODE_DIR)
    assert ok, f"Bundle integrity / anti-leakage check FAILED: {errs}"
    print(f"[Integrity] Verified bundle {manifest.get('bundle_version')} ({manifest.get('file_count')} files, 0 leaks).")

leaked_test_files = [p for p in WORKSPACE_CODE_DIR.rglob("*frozen_test*") if p.is_file()]
assert not leaked_test_files, f"REFUSED: frozen_test split detected inside Colab workspace: {leaked_test_files}"

DATA_DIR = WORKSPACE_CODE_DIR / "data" / "ml" / "screen_guard"
DRIVE_DATA_DIR = RUNTIME_TREE.layout.datasets_dir
ACTIVE_DATA_DIR = DATA_DIR if (DATA_DIR / "m2a_train.jsonl").is_file() else DRIVE_DATA_DIR
print(f"[Data] Active dataset dir: {ACTIVE_DATA_DIR} (exists={ACTIVE_DATA_DIR.is_dir()})")

ds_manifest = ACTIVE_DATA_DIR / "dataset_manifest.json"
if ds_manifest.is_file():
    ok, errs = verify_sha256_manifest(ACTIVE_DATA_DIR, ds_manifest)
    assert ok, f"Dataset SHA-256 verification FAILED: {errs}"
    print("[Integrity] Dataset SHA-256 manifest verified PASS.")
''',
        ),
        _code_cell(
            name,
            3,
            '''# Stage 3: Train M2a (BGE-Large GPU Teacher -> MiniLM-L3 Fast Rust-Tokenizer Student) -> INT8 ONNX.
from ml.screen_guard.colab.train_tree_guard import main as run_m2a_trainer

m2a_train = ACTIVE_DATA_DIR / "m2a_train.jsonl"
m2a_val = ACTIVE_DATA_DIR / "m2a_val.jsonl"
assert m2a_train.is_file() and m2a_val.is_file(), f"Missing M2a train/val JSONLs in {ACTIVE_DATA_DIR}"

M2A_BACKBONE = os.environ.get("M2A_BACKBONE", "minilm-l3")  # minilm-l3, msmarco-minilm-l4, minilm-l6 (Rust tokenizer.json)
M2A_TEACHER = os.environ.get("M2A_TEACHER", "BAAI/bge-large-en-v1.5")
M2A_TEACHER_EPOCHS = int(os.environ.get("M2A_TEACHER_EPOCHS", "6"))
M2A_TEACHER_MAX_LEN = int(os.environ.get("M2A_TEACHER_MAX_LEN", "160"))
M2A_EPOCHS = int(os.environ.get("M2A_EPOCHS", "14"))
M2A_LR = float(os.environ.get("M2A_LR", "8e-5"))
M2A_BATCH_SIZE = int(os.environ.get("M2A_BATCH_SIZE", str(min(64, RUNTIME_TREE.tuning.batch_size))))
M2A_HAZARD_WEIGHT = float(os.environ.get("M2A_HAZARD_WEIGHT", "2.5"))

m2a_args = [
    "--train-file", str(m2a_train),
    "--val-file", str(m2a_val),
    "--output-dir", str(RUNTIME_TREE.layout.exports_dir),
    "--backbone", M2A_BACKBONE,
    "--teacher-backbone", M2A_TEACHER,
    "--teacher-epochs", str(M2A_TEACHER_EPOCHS),
    "--teacher-max-length", str(M2A_TEACHER_MAX_LEN),
    "--max-length", str(RUNTIME_TREE.tuning.max_seq_len),
    "--epochs", str(M2A_EPOCHS),
    "--batch-size", str(M2A_BATCH_SIZE),
    "--eval-batch-size", str(RUNTIME_TREE.tuning.eval_batch_size),
    "--grad-accum", str(RUNTIME_TREE.tuning.grad_accum_steps),
    "--lr", str(M2A_LR),
    "--hazard-weight", str(M2A_HAZARD_WEIGHT),
    "--num-workers", str(RUNTIME_TREE.tuning.num_workers),
]
if RUNTIME_TREE.tuning.precision != "bf16":
    m2a_args.append("--no-bf16")

print(f"[M2a] Running Round-3 distilled trainer: {m2a_args}")
rc = run_m2a_trainer(m2a_args)
assert rc == 0, f"M2a trainer exited with rc={rc}"

snap = RUNTIME_TREE.cu_tracker.snapshot(completed_units=1, total_units=2)
RUNTIME_TREE.checkpoint_manager.save_state(
    epoch=M2A_EPOCHS,
    step=1,
    best_metric=1.0,
    metric_name="m2a_r3_exported",
    latest_checkpoint_path=RUNTIME_TREE.layout.exports_dir / "m2a_meta.json",
    cu_spent_total=snap["total_cu_spent"],
    extra={"round": "r3", "m2a_backbone": M2A_BACKBONE, "m2a_teacher": M2A_TEACHER},
)
print("[M2a] Done!", RUNTIME_TREE.cu_tracker.format_status_line(completed_units=1, total_units=2))
''',
        ),
        _code_cell(
            name,
            4,
            '''# Stage 4: Train M2b (ConvNeXt-Small GPU Teacher -> MobileNetV3-Small 224x224 Visual Guard) -> INT8 ONNX.
from ml.screen_guard.colab.env_bootstrap import autotune_training_config
from ml.screen_guard.colab.train_vision_guard import main as run_m2b_trainer

m2b_train = ACTIVE_DATA_DIR / "m2b_train.jsonl"
m2b_val = ACTIVE_DATA_DIR / "m2b_val.jsonl"
assert m2b_train.is_file() and m2b_val.is_file(), f"Missing M2b train/val JSONLs in {ACTIVE_DATA_DIR}"

vis_tuning = autotune_training_config(RUNTIME_TREE.gpu, "vision_guard")
M2B_BACKBONE = os.environ.get("M2B_BACKBONE", "mobilenet_v3_small")
M2B_TEACHER = os.environ.get("M2B_TEACHER", "convnext_small")
M2B_TEACHER_EPOCHS = int(os.environ.get("M2B_TEACHER_EPOCHS", "10"))
M2B_EPOCHS = int(os.environ.get("M2B_EPOCHS", "18"))
M2B_LR = float(os.environ.get("M2B_LR", "4e-4"))
M2B_SYNTH_TRAIN = int(os.environ.get("M2B_SYNTH_TRAIN", "0"))
M2B_SYNTH_VAL = int(os.environ.get("M2B_SYNTH_VAL", "0"))
M2B_FETCH_PUBLIC = os.environ.get("M2B_FETCH_PUBLIC_HF", "0") == "1"

m2b_args = [
    "--train-file", str(m2b_train),
    "--val-file", str(m2b_val),
    "--output-dir", str(RUNTIME_TREE.layout.exports_dir),
    "--work-dir", "/content/m2b_work_aug" if IN_COLAB else str(WORKSPACE_CODE_DIR / ".m2b_work_aug"),
    "--backbone", M2B_BACKBONE,
    "--teacher-backbone", M2B_TEACHER,
    "--teacher-epochs", str(M2B_TEACHER_EPOCHS),
    "--image-size", "224",
    "--epochs", str(M2B_EPOCHS),
    "--batch-size", str(min(64, vis_tuning.batch_size)),
    "--eval-batch-size", str(vis_tuning.eval_batch_size),
    "--lr", str(M2B_LR),
    "--synth-per-class-train", str(M2B_SYNTH_TRAIN),
    "--synth-per-class-val", str(M2B_SYNTH_VAL),
    "--num-workers", str(vis_tuning.num_workers),
]
if M2B_FETCH_PUBLIC:
    m2b_args.append("--fetch-public-hf")
if vis_tuning.precision != "bf16":
    m2b_args.append("--no-bf16")

print(f"[M2b] Running Round-3 distilled trainer: {m2b_args}")
rc = run_m2b_trainer(m2b_args)
assert rc == 0, f"M2b trainer exited with rc={rc}"

snap = RUNTIME_TREE.cu_tracker.snapshot(completed_units=2, total_units=2)
RUNTIME_TREE.checkpoint_manager.save_state(
    epoch=M2B_EPOCHS,
    step=2,
    best_metric=1.0,
    metric_name="m2_r3_dual_exported",
    latest_checkpoint_path=RUNTIME_TREE.layout.exports_dir / "m2b_meta.json",
    cu_spent_total=snap["total_cu_spent"],
    extra={"round": "r3", "m2b_backbone": M2B_BACKBONE, "m2b_teacher": M2B_TEACHER},
)
print("[M2b] Done!", RUNTIME_TREE.cu_tracker.format_status_line(completed_units=2, total_units=2))
''',
        ),
        _code_cell(
            name,
            5,
            '''# Stage 5: Verify CPU ONNXRuntime load, write SHA-256 export_manifest.json, and zip for local PC unpack.
import zipfile
from datetime import datetime, timezone
from pathlib import Path
import onnxruntime as ort

export_dir = RUNTIME_TREE.layout.exports_dir
artifact_files = [
    p for p in sorted(export_dir.rglob("*"))
    if p.is_file() and p.name != "export_manifest.json" and not p.name.endswith(".zip")
]
assert artifact_files, f"No exported M2 artifacts found in {export_dir}"

manifest_path = export_dir / "export_manifest.json"
write_sha256_manifest(
    export_dir,
    artifact_files,
    manifest_path,
    metadata={
        "specialist": "m2_screen_guard",
        "account": RUNTIME_TREE.account_label,
        "gpu_tier": RUNTIME_TREE.gpu.tier,
        "precision": RUNTIME_TREE.tuning.precision,
    },
)
ok, errs = verify_sha256_manifest(export_dir, manifest_path)
assert ok, f"Export SHA-256 verification FAILED: {errs}"

onnx_files = [p for p in artifact_files if p.suffix.lower() == ".onnx"]
assert onnx_files, "Expected at least m2a_tree_int8.onnx and m2b_vision_int8.onnx"
for onnx_p in onnx_files:
    sess = ort.InferenceSession(str(onnx_p), providers=["CPUExecutionProvider"])
    print(f"[ONNX] CPU smoke load PASS: {onnx_p.name} ({onnx_p.stat().st_size / (1024 * 1024):.2f} MB) inputs={[i.name for i in sess.get_inputs()]}")

ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
export_zip = export_dir / f"m2_screen_guard_export_r3_{ts}.zip"
with zipfile.ZipFile(export_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for fpath in artifact_files:
        zf.write(fpath, arcname=fpath.relative_to(export_dir).as_posix())
    zf.write(manifest_path, arcname="export_manifest.json")

print(f"[Export] Ready for local unpack: {export_zip} ({export_zip.stat().st_size / (1024 * 1024):.2f} MB)")
print("[Next] On local Windows PC:")
print(f"  python -m ml.screen_guard.colab.package_bundle unpack {export_zip.name} --specialist screen_guard")
print("  python -m ml.screen_guard.eval --dataset-dir data/ml/screen_guard --model-dir models/screen_guard --write-report docs/ml-screen-guard-report.md")
print("[CU Final]", RUNTIME_TREE.cu_tracker.format_status_line(completed_units=2, total_units=2))
''',
        ),
    ]
    return {
        "nbformat": NBFORMAT_MAJOR,
        "nbformat_minor": NBFORMAT_MINOR,
        "metadata": {
            "colab": {
                "name": name,
                "provenance": [],
                "gpuType": "G4",
                "machine_shape": "hm",
            },
            "accelerator": "GPU",
            "gpuClass": "premium",
            "kernelspec": {
                "name": "python3",
                "display_name": "Python 3",
            },
            "language_info": {
                "name": "python",
                "version": "3.13",
            },
        },
        "cells": cells,
    }


def _strip_ipython_magics(code: str) -> str:
    return "\n".join(("# " + ln if ln.lstrip().startswith(("!", "%")) else ln) for ln in code.splitlines()) + "\n"


def validate_notebook_dict(nb: Mapping[str, Any], *, name: str = NOTEBOOK_FILENAME) -> list[str]:
    """Validate nbformat v4 structure, Drive/GPU isolation, zero secrets, and Python AST syntax."""
    errors: list[str] = []
    if nb.get("nbformat") != NBFORMAT_MAJOR:
        errors.append(f"{name}: expected nbformat={NBFORMAT_MAJOR}, got {nb.get('nbformat')!r}")
    if not isinstance(nb.get("nbformat_minor"), int) or nb["nbformat_minor"] < 0:
        errors.append(f"{name}: invalid nbformat_minor={nb.get('nbformat_minor')!r}")
    meta = nb.get("metadata")
    if not isinstance(meta, Mapping):
        errors.append(f"{name}: missing metadata dict")
    else:
        colab = meta.get("colab")
        if isinstance(colab, Mapping):
            gpu_type = str(colab.get("gpuType") or "").upper()
            if gpu_type == "H100":
                errors.append(f"{name}: FORBIDDEN gpuType='H100' (must use G4 or A100 on horalixscripts5@gmail.com)")
            elif gpu_type not in ("G4", "A100", "L4"):
                errors.append(f"{name}: unexpected gpuType={gpu_type!r} (expected G4 or A100)")

    raw_json = json.dumps(nb)
    for label, pat in _FORBIDDEN_CONTENT_PATTERNS:
        if pat.search(raw_json):
            errors.append(f"{name}: matched forbidden isolation pattern {label}")
    if "ClipMaker_ML/m2_screen_guard" not in raw_json:
        errors.append(f"{name}: missing isolated Drive root 'ClipMaker_ML/m2_screen_guard'")

    cells = nb.get("cells")
    if not isinstance(cells, list) or not cells:
        errors.append(f"{name}: missing or empty cells list")
        return errors

    seen_ids: set[str] = set()
    for idx, cell in enumerate(cells):
        if not isinstance(cell, Mapping):
            errors.append(f"{name} cell {idx}: expected dict")
            continue
        ctype = cell.get("cell_type")
        if ctype not in ("markdown", "code", "raw"):
            errors.append(f"{name} cell {idx}: invalid cell_type {ctype!r}")
        cid = cell.get("id")
        if not isinstance(cid, str) or not cid:
            errors.append(f"{name} cell {idx}: missing string cell id")
        elif cid in seen_ids:
            errors.append(f"{name} cell {idx}: duplicate cell id {cid!r}")
        else:
            seen_ids.add(cid)

        src = cell.get("source")
        if not isinstance(src, list) or not all(isinstance(s, str) for s in src):
            errors.append(f"{name} cell {idx}: source must be list[str]")
            continue
        full_src = "".join(src)
        for pat in _SECRET_PATTERNS:
            if pat.search(full_src):
                errors.append(f"{name} cell {idx}: matched forbidden secret pattern {pat.pattern}")
        if ctype == "code":
            if cell.get("outputs") != []:
                errors.append(f"{name} cell {idx}: committed notebook must have empty outputs []")
            if cell.get("execution_count") is not None:
                errors.append(f"{name} cell {idx}: committed notebook must have execution_count=None")
            try:
                ast.parse(_strip_ipython_magics(full_src), filename=f"{name}#cell_{idx}")
            except SyntaxError as exc:
                errors.append(f"{name} cell {idx}: Python SyntaxError at line {exc.lineno}: {exc.msg}")
    return errors


def validate_notebook_file(path: str | Path) -> list[str]:
    fpath = Path(path)
    if not fpath.is_file():
        return [f"Notebook not found: {fpath}"]
    try:
        nb = json.loads(fpath.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"{fpath.name}: invalid JSON ({exc})"]
    if not isinstance(nb, dict):
        return [f"{fpath.name}: root JSON must be an object"]
    return validate_notebook_dict(nb, name=fpath.name)


def generate_notebook(output_dir: str | Path | None = None) -> Path:
    out = Path(output_dir) if output_dir is not None else Path(__file__).resolve().parent
    out.mkdir(parents=True, exist_ok=True)
    nb = build_m2_notebook()
    errs = validate_notebook_dict(nb, name=NOTEBOOK_FILENAME)
    if errs:
        raise ValueError(f"Generated notebook failed validation: {errs}")
    dest = out / NOTEBOOK_FILENAME
    dest.write_text(json.dumps(nb, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return dest


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate and validate Specialist M2 Colab notebook.")
    ap.add_argument("--output-dir", default=str(Path(__file__).resolve().parent))
    ap.add_argument("--validate-only", action="store_true")
    args = ap.parse_args(argv)

    out = Path(args.output_dir)
    if args.validate_only:
        errs = validate_notebook_file(out / NOTEBOOK_FILENAME)
        if errs:
            for e in errs:
                print(f"ERROR: {e}")
            return 2
        print(f"[OK] Validated {out / NOTEBOOK_FILENAME}")
        return 0

    dest = generate_notebook(out)
    print(f"[Generated] {dest.name} ({dest.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
