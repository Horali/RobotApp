"""Deterministic generator and validator for Specialist M1's Google Colab GPU training notebook.

Usage:
    python -m ml.niche_specialist.colab.generate_notebook
    python -m ml.niche_specialist.colab.generate_notebook --validate-only

Target:
- Account: ``horalixscripts11@gmail.com`` (``authuser=4``, ``G4`` 96GB Blackwell / ``H100``, ``bf16`` + ``tf32``)
- Google Drive isolation: ``MyDrive/ClipMaker_ML/m1_niche/`` ONLY (strictly asserts zero forbidden Drive tokens).
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

from .. import COLAB_TARGET_ACCOUNT, COLAB_TARGET_AUTHUSER, DRIVE_ROOT_SUBPATH, FORBIDDEN_DRIVE_TOKENS

NBFORMAT_MAJOR: int = 4
NBFORMAT_MINOR: int = 5
NOTEBOOK_FILENAME: str = "01_train_m1_niche_specialist.ipynb"

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b"),
    re.compile(r"\bsk-[0-9A-Za-z]{20,}\b"),
    re.compile(r"\bhf_[0-9A-Za-z]{20,}\b"),
    re.compile(r"\bgh[opsu]_[0-9A-Za-z]{20,}\b"),
    re.compile(r"-----BEGIN [A-Z ]+ PRIVATE KEY-----"),
    re.compile(r"ya29\.[0-9A-Za-z\-_]{20,}"),
)


def _cell_id(notebook_name: str, index: int, cell_type: str) -> str:
    return hashlib.sha256(f"{notebook_name}:{index}:{cell_type}".encode("utf-8")).hexdigest()[:12]


def _split_source_lines(text: str) -> list[str]:
    cleaned = text.strip("\n")
    if not cleaned:
        return []
    lines = cleaned.splitlines()
    return [line + "\n" for line in lines[:-1]] + [lines[-1]]


def _md_cell(name: str, idx: int, text: str) -> dict[str, Any]:
    return {
        "cell_type": "markdown",
        "id": _cell_id(name, idx, "markdown"),
        "metadata": {},
        "source": _split_source_lines(text),
    }


def _code_cell(name: str, idx: int, code: str) -> dict[str, Any]:
    return {
        "cell_type": "code",
        "id": _cell_id(name, idx, "code"),
        "metadata": {},
        "execution_count": None,
        "outputs": [],
        "source": _split_source_lines(code),
    }


def build_m1_notebook() -> dict[str, Any]:
    name = NOTEBOOK_FILENAME
    cells = [
        _md_cell(
            name,
            0,
            f"""# Specialist M1 — Universal Multi-Niche Feed Content Classifier (Round 2, `01_train_m1_niche_specialist.ipynb`)

- **Assigned Account:** `{COLAB_TARGET_ACCOUNT}` (`authuser={COLAB_TARGET_AUTHUSER}`)
- **Recommended Runtime:** `G4` (NVIDIA RTX PRO 6000 96 GB Blackwell) or `H100` (80 GB) — full `bf16` + `tf32` auto-tuned!
- **Strict Drive Isolation:** Uses `MyDrive/{DRIVE_ROOT_SUBPATH}/` ONLY. Never touches any other Drive folder.
- **Round-2 Upgrades (Goal: 4/4 Hard Promotion Gates PASS on Locked Frozen Holdout):**
  - `M1a` Text Student: 6-layer `sentence-transformers/all-MiniLM-L6-v2` (`minilm-l6`, native Rust `tokenizer.json`, `max_length=160`, `< 5.5 ms` solo CPU INT8) distilled from `BAAI/bge-large-en-v1.5` GPU cross-encoder teacher, asymmetric FP focal loss (`4.0x` ad/cosplay/off-niche, `2.5x` cross-brand), hard-negative mining epochs, topic-shortcut removed, and brand-grouped holdout calibration (`min_threshold >= 0.55`, `val_veto_fpr <= 0.002`, `val_cross_brand_fpr <= 0.04`).
  - `M1b` Vision Student: `MobileNetV3-Large` INT8 ONNX (`< 5 ms` solo CPU) distilled from `ConvNeXt-Base` GPU teacher (`20` epochs, RandAugment + RandomErasing, square-root class-balanced sampler, EMA weights, trained `128-d` L2 visual prototype head, calibrated thresholds).
- **Colab Python 3.13 + PyTorch 2.9 Fixes Applied:**
  1. `torch.onnx.export(..., opset_version=17, dynamo=False)` with `except TypeError:` fallback.
  2. `NVIDIA RTX PRO 6000` / `Blackwell` (`G4`) detected as full `bf16` + `tf32`.
  3. Native Rust `tokenizer.json` student backbones ONLY (never SentencePiece-only `deberta-v3` with `use_fast=True`).
  4. Runtime `__pycache__/*.pyc` ignored during unpacked bundle directory verification.""",
        ),
        _code_cell(
            name,
            1,
            f'''# Stage 1: Install deps, mount Google Drive strictly at MyDrive/{DRIVE_ROOT_SUBPATH}/, unpack latest Round-2 bundle, and bootstrap GPU.
import os
import subprocess
import sys
import zipfile
from pathlib import Path

IN_COLAB = bool(os.environ.get("COLAB_RELEASE_TAG") or os.environ.get("COLAB_GPU"))
if IN_COLAB:
    subprocess.run(
        [
            sys.executable, "-m", "pip", "install", "-q",
            "torch", "torchvision", "transformers", "tokenizers", "accelerate",
            "onnx", "onnxruntime", "pillow", "requests", "numpy",
        ],
        check=True,
    )

DRIVE_ROOT_SUBPATH = os.environ.get("M1_DRIVE_ROOT_SUBPATH", {DRIVE_ROOT_SUBPATH!r})
WORKSPACE_CODE_DIR = Path("/content/m1_niche_work") if IN_COLAB else Path.cwd()
BUNDLE_OVERRIDE = os.environ.get("M1_BUNDLE_PATH", "")

if IN_COLAB:
    from google.colab import drive  # type: ignore[import-not-found]
    drive.mount("/content/drive", force_remount=False)
    drive_bundles = Path("/content/drive/MyDrive") / DRIVE_ROOT_SUBPATH / "bundles"
    drive_bundles.mkdir(parents=True, exist_ok=True)
    if BUNDLE_OVERRIDE:
        candidates = [Path(BUNDLE_OVERRIDE)]
    else:
        r2_candidates = sorted(drive_bundles.glob("m1_niche_bundle_r2_*.zip"))
        candidates = r2_candidates if r2_candidates else sorted(drive_bundles.glob("m1_niche_bundle_*.zip"))
    if candidates and candidates[-1].is_file():
        latest_bundle = candidates[-1]
        WORKSPACE_CODE_DIR.mkdir(parents=True, exist_ok=True)
        print(f"[Setup] Unpacking bundle: {{latest_bundle.name}} -> {{WORKSPACE_CODE_DIR}}")
        with zipfile.ZipFile(latest_bundle, "r") as zf:
            zf.extractall(WORKSPACE_CODE_DIR)
    else:
        print(f"[Setup] No bundle found in {{drive_bundles}}; expecting code+data already synced at {{WORKSPACE_CODE_DIR}}.")
    if str(WORKSPACE_CODE_DIR) not in sys.path:
        sys.path.insert(0, str(WORKSPACE_CODE_DIR))

from ml.niche_specialist.colab.env_bootstrap import bootstrap_colab_runtime, verify_sha256_manifest, write_sha256_manifest
from ml.niche_specialist.colab.package_bundle import verify_bundle

RUNTIME = bootstrap_colab_runtime(
    specialist="m1_niche",
    workload="m1a_text",
    drive_root_subpath=DRIVE_ROOT_SUBPATH,
    max_seq_len=160,
)
print(RUNTIME.summary_dict())
''',
        ),
        _code_cell(
            name,
            2,
            '''# Stage 2: Verify SHA-256 bundle/dataset integrity (ignores runtime __pycache__/*.pyc) & zero frozen_test leakage.
from pathlib import Path

if (WORKSPACE_CODE_DIR / "bundle_manifest.json").is_file():
    ok, errs, manifest = verify_bundle(WORKSPACE_CODE_DIR)
    assert ok, f"Bundle integrity / anti-leakage check FAILED: {errs}"
    print(f"[Integrity] Verified bundle {manifest.get('bundle_version')} ({manifest.get('file_count')} files, 0 leaks).")

# Hard anti-leakage guard: frozen_test MUST NEVER exist in Colab training workspace.
leaked_frozen = [p for p in WORKSPACE_CODE_DIR.rglob("*frozen_test*") if p.is_file()]
assert not leaked_frozen, f"REFUSED: frozen_test files found in Colab workspace: {leaked_frozen}"

DATA_DIR = WORKSPACE_CODE_DIR / "data" / "ml" / "niche_specialist"
DRIVE_DATA_DIR = RUNTIME.layout.datasets_dir
ACTIVE_DATA_DIR = DATA_DIR if (DATA_DIR / "train_text.jsonl").is_file() else DRIVE_DATA_DIR
print(f"[Data] Active dataset directory: {ACTIVE_DATA_DIR}")

ds_manifest = ACTIVE_DATA_DIR / "dataset_manifest.json"
if ds_manifest.is_file():
    ok, errs = verify_sha256_manifest(ACTIVE_DATA_DIR, ds_manifest)
    assert ok, f"Dataset SHA-256 verification FAILED: {errs}"
    print("[Integrity] Dataset SHA-256 manifest verified PASS.")

for fname in ("train_text.jsonl", "val_text.jsonl", "val_brand_holdout_text.jsonl", "train_vision.jsonl", "val_vision.jsonl"):
    fp = ACTIVE_DATA_DIR / fname
    if fp.is_file():
        n_lines = sum(1 for _ in fp.open("r", encoding="utf-8"))
        print(f"  {fname}: {n_lines:,} rows")
''',
        ),
        _code_cell(
            name,
            3,
            '''# Stage 3: Train & Export Round-2 M1a Text Cross-Encoder (minilm-l6 max_len=160 + bge-large distillation + HNM + brand-holdout calibration).
import json
from ml.niche_specialist.colab.train_niche_text import main as run_m1a_trainer

M1A_BACKBONE = os.environ.get("M1A_BACKBONE", "minilm-l6")  # minilm-l6 | msmarco-minilm-l6 | bge-small
M1A_MAX_LENGTH = int(os.environ.get("M1A_MAX_LENGTH", "160"))
M1A_EPOCHS = int(os.environ.get("M1A_EPOCHS", "5"))
M1A_HNM_EPOCHS = int(os.environ.get("M1A_HNM_EPOCHS", "2"))
M1A_LR = float(os.environ.get("M1A_LR", "4e-5"))
M1A_CE_TEACHER = os.environ.get("M1A_CE_TEACHER", "BAAI/bge-large-en-v1.5")  # GPU cross-encoder teacher ("" to skip)
M1A_TEACHER = os.environ.get("M1A_TEACHER_MODEL", "")  # Optional: "Qwen/Qwen2.5-32B-Instruct"

m1a_out = RUNTIME.layout.checkpoints_dir / "m1a_run_r2"
m1a_args = [
    "--train-file", str(ACTIVE_DATA_DIR / "train_text.jsonl"),
    "--val-file", str(ACTIVE_DATA_DIR / "val_text.jsonl"),
    "--output-dir", str(m1a_out),
    "--backbone", M1A_BACKBONE,
    "--max-length", str(M1A_MAX_LENGTH),
    "--epochs", str(M1A_EPOCHS),
    "--hnm-epochs", str(M1A_HNM_EPOCHS),
    "--batch-size", str(RUNTIME.tuning.batch_size),
    "--eval-batch-size", str(RUNTIME.tuning.eval_batch_size),
    "--grad-accum", str(RUNTIME.tuning.grad_accum_steps),
    "--lr", str(M1A_LR),
    "--veto-fp-weight", "4.0",
    "--cross-brand-fp-weight", "2.5",
    "--focal-gamma", "1.5",
    "--min-threshold", "0.55",
    "--target-veto-fpr", "0.002",
    "--max-cross-brand-fpr", "0.04",
    "--num-workers", str(RUNTIME.tuning.num_workers),
]
bh_val_file = ACTIVE_DATA_DIR / "val_brand_holdout_text.jsonl"
if bh_val_file.is_file():
    m1a_args.extend(["--brand-holdout-val-file", str(bh_val_file)])
if M1A_CE_TEACHER:
    m1a_args.extend(["--cross-encoder-teacher", M1A_CE_TEACHER, "--teacher-epochs", "3"])
elif M1A_TEACHER:
    m1a_args.extend(["--teacher-model", M1A_TEACHER])
if RUNTIME.tuning.precision != "bf16":
    m1a_args.append("--no-bf16")

print(f"[M1a R2] Launching trainer: {m1a_args}")
rc = run_m1a_trainer(m1a_args)
assert rc == 0, f"train_niche_text exited with rc={rc}"

m1a_meta = json.loads((m1a_out / "export" / "m1a_meta.json").read_text(encoding="utf-8"))
print(
    f"[M1a R2 Meta] thr={m1a_meta['niche_threshold']} | "
    f"val={m1a_meta['val_metrics']} | "
    f"brand_holdout={m1a_meta.get('brand_holdout_metrics')} | "
    f"onnx={m1a_meta['onnx_stats']}"
)
for row in (m1a_meta.get("threshold_sweep") or [])[::2]:
    print("  sweep:", row)

snap = RUNTIME.cu_tracker.snapshot(completed_units=1, total_units=2)
RUNTIME.checkpoint_manager.save_state(
    epoch=M1A_EPOCHS + M1A_HNM_EPOCHS,
    step=1,
    best_metric=float(m1a_meta["val_metrics"].get("objective_macro_f1", 0.0)),
    metric_name="m1a_r2_objective_macro_f1",
    latest_checkpoint_path=m1a_out / "export" / "m1a_meta.json",
    cu_spent_total=snap["total_cu_spent"],
    extra={"backbone": M1A_BACKBONE, "max_length": M1A_MAX_LENGTH, "round": 2},
)
print(f"[M1a R2] Complete! {RUNTIME.cu_tracker.format_status_line(completed_units=1, total_units=2)}")
''',
        ),
        _code_cell(
            name,
            4,
            '''# Stage 4: Download Public Visual Cache + Train & Export Round-2 M1b Fast Visual Classifier (MobileNetV3-Large + ConvNeXt-Base Distillation).
import json
from ml.niche_specialist.colab.env_bootstrap import autotune_training_config
from ml.niche_specialist.colab.train_niche_vision import main as run_m1b_trainer

vis_tuning = autotune_training_config(RUNTIME.gpu, "m1b_vision")
M1B_EPOCHS = int(os.environ.get("M1B_EPOCHS", "20"))
M1B_LR = float(os.environ.get("M1B_LR", "6e-4"))
M1B_VISION_TEACHER = os.environ.get("M1B_VISION_TEACHER", "convnext_base")  # convnext_base | convnext_large | google/siglip-base-patch16-224 | ""
M1B_TEACHER_EPOCHS = int(os.environ.get("M1B_TEACHER_EPOCHS", "10"))
VISION_CACHE_DIR = RUNTIME.layout.datasets_dir / "vision_cache"

m1b_out = RUNTIME.layout.checkpoints_dir / "m1b_run_r2"
m1b_args = [
    "--train-file", str(ACTIVE_DATA_DIR / "train_vision.jsonl"),
    "--val-file", str(ACTIVE_DATA_DIR / "val_vision.jsonl"),
    "--cache-dir", str(VISION_CACHE_DIR),
    "--output-dir", str(m1b_out),
    "--epochs", str(M1B_EPOCHS),
    "--batch-size", str(vis_tuning.batch_size),
    "--eval-batch-size", str(vis_tuning.eval_batch_size),
    "--lr", str(M1B_LR),
    "--class-balanced-sampler",
    "--num-workers", str(vis_tuning.num_workers),
]
if M1B_VISION_TEACHER:
    m1b_args.extend(["--vision-teacher", M1B_VISION_TEACHER, "--teacher-epochs", str(M1B_TEACHER_EPOCHS)])
if vis_tuning.precision != "bf16":
    m1b_args.append("--no-bf16")

print(f"[M1b R2] Launching trainer: {m1b_args}")
rc = run_m1b_trainer(m1b_args)
assert rc == 0, f"train_niche_vision exited with rc={rc}"

m1b_meta = json.loads((m1b_out / "export" / "m1b_meta.json").read_text(encoding="utf-8"))
print(
    f"[M1b R2 Meta] val_acc={m1b_meta['val_accuracy']} (real={m1b_meta.get('val_accuracy_real_only')}) "
    f"val_mf1={m1b_meta.get('val_macro_f1')} | teacher={m1b_meta.get('teacher_summary')} | "
    f"onnx={m1b_meta['onnx_stats']}"
)

snap = RUNTIME.cu_tracker.snapshot(completed_units=2, total_units=2)
RUNTIME.checkpoint_manager.save_state(
    epoch=M1B_EPOCHS,
    step=2,
    best_metric=float(m1b_meta.get("val_accuracy", 0.0)),
    metric_name="m1b_r2_val_accuracy",
    latest_checkpoint_path=m1b_out / "export" / "m1b_meta.json",
    cu_spent_total=snap["total_cu_spent"],
    extra={"round": 2, "vision_teacher": M1B_VISION_TEACHER},
)
print(f"[M1b R2] Complete! {RUNTIME.cu_tracker.format_status_line(completed_units=2, total_units=2)}")
''',
        ),
        _code_cell(
            name,
            5,
            '''# Stage 5: Collect Round-2 M1a + M1b exports, run CPU ONNXRuntime smoke verification, write SHA-256 manifest, and zip for local unpack.
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
import onnxruntime as ort

export_dir = RUNTIME.layout.exports_dir
export_dir.mkdir(parents=True, exist_ok=True)

for src_dir in (
    RUNTIME.layout.checkpoints_dir / "m1a_run_r2" / "export",
    RUNTIME.layout.checkpoints_dir / "m1b_run_r2" / "export",
):
    if src_dir.is_dir():
        for fpath in sorted(src_dir.iterdir()):
            if fpath.is_file() and fpath.suffix.lower() in (".onnx", ".json", ".npz", ".txt"):
                shutil.copy2(fpath, export_dir / fpath.name)

artifact_files = [
    p for p in sorted(export_dir.rglob("*"))
    if p.is_file() and p.name != "export_manifest.json" and not p.name.endswith(".zip")
]
assert artifact_files, f"No exported artifacts found in {export_dir}"

for onnx_p in [p for p in artifact_files if p.suffix.lower() == ".onnx"]:
    sess = ort.InferenceSession(str(onnx_p), providers=["CPUExecutionProvider"])
    print(f"[ONNX] Verified CPU load: {onnx_p.name} ({onnx_p.stat().st_size / (1024 * 1024):.2f} MB) inputs={[i.name for i in sess.get_inputs()]}")

manifest_path = export_dir / "export_manifest.json"
write_sha256_manifest(
    export_dir,
    artifact_files,
    manifest_path,
    metadata={
        "specialist": "m1_niche",
        "round": 2,
        "account": RUNTIME.account_label,
        "gpu_tier": RUNTIME.gpu.tier,
        "precision": RUNTIME.tuning.precision,
    },
)
ok, errs = verify_sha256_manifest(export_dir, manifest_path)
assert ok, f"Export SHA-256 verification FAILED: {errs}"

ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
export_zip = export_dir / f"m1_niche_export_r2_{ts}.zip"
with zipfile.ZipFile(export_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for fpath in artifact_files:
        zf.write(fpath, arcname=fpath.relative_to(export_dir).as_posix())
    zf.write(manifest_path, arcname="export_manifest.json")

print(f"[Export R2] Ready for download: {export_zip} ({export_zip.stat().st_size / (1024 * 1024):.2f} MB)")
print("[Next] On local PC, run:")
print(f"  python -m ml.niche_specialist.colab.package_bundle unpack {export_zip.name} --specialist m1_niche")
print("  python -m ml.niche_specialist.eval --model-dir models/m1_niche")
print("[CU Final]", RUNTIME.cu_tracker.format_status_line(completed_units=2, total_units=2))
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
                "gpuType": "H100",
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
    """Validate nbformat v4.5 schema, AST syntax, zero secrets, zero forbidden Drive tokens, and Drive isolation."""
    errors: list[str] = []
    if nb.get("nbformat") != NBFORMAT_MAJOR:
        errors.append(f"{name}: expected nbformat={NBFORMAT_MAJOR}, got {nb.get('nbformat')!r}")
    if not isinstance(nb.get("nbformat_minor"), int) or nb["nbformat_minor"] < 0:
        errors.append(f"{name}: invalid nbformat_minor={nb.get('nbformat_minor')!r}")
    cells = nb.get("cells")
    if not isinstance(cells, list) or not cells:
        errors.append(f"{name}: missing or empty cells list")
        return errors

    all_text_parts: list[str] = []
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
        all_text_parts.append(full_src)
        for pat in _SECRET_PATTERNS:
            if pat.search(full_src):
                errors.append(f"{name} cell {idx}: matched forbidden secret pattern {pat.pattern}")
        for ftok in FORBIDDEN_DRIVE_TOKENS:
            if ftok.lower() in full_src.lower():
                errors.append(f"{name} cell {idx}: matched forbidden Drive token {ftok!r}")

        if ctype == "code":
            if cell.get("outputs") != []:
                errors.append(f"{name} cell {idx}: committed notebook must have empty outputs []")
            if cell.get("execution_count") is not None:
                errors.append(f"{name} cell {idx}: committed notebook must have execution_count=None")
            try:
                ast.parse(_strip_ipython_magics(full_src), filename=f"{name}#cell_{idx}")
            except SyntaxError as exc:
                errors.append(f"{name} cell {idx}: Python SyntaxError at line {exc.lineno}: {exc.msg}")

    joined = "\n".join(all_text_parts)
    if DRIVE_ROOT_SUBPATH not in joined:
        errors.append(f"{name}: missing isolated Drive root subpath {DRIVE_ROOT_SUBPATH!r}")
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
    nb = build_m1_notebook()
    errs = validate_notebook_dict(nb, name=NOTEBOOK_FILENAME)
    if errs:
        raise ValueError(f"Generated notebook failed validation: {errs}")
    dest = out / NOTEBOOK_FILENAME
    dest.write_text(json.dumps(nb, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return dest


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate and validate Specialist M1 Colab notebook.")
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
