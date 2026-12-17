"""Local PC packaging CLI for Specialist M1 Colab training bundles and model exports.

Usage:
    python -m ml.niche_specialist.colab.package_bundle pack --output-dir dist/colab_bundles
    python -m ml.niche_specialist.colab.package_bundle verify dist/colab_bundles/m1_niche_bundle_*.zip
    python -m ml.niche_specialist.colab.package_bundle unpack m1_niche_export_*.zip --specialist m1_niche

Hard anti-leakage & safety guarantees:
- Strictly excludes ``frozen_test/``, ``frozen_test_*.jsonl``, ``frozen_manifest.json``, secrets, tokens,
  ``.env*``, phone screenshots (``.png``/``.jpg``/``.mp4``), and forbidden Drive paths (``mlbb-bbai-lab``).
- Ignores runtime Python bytecode (``__pycache__/*.pyc``, ``*.pyo``) when verifying unpacked bundle dirs
  (mandatory Colab Python 3.13 fix).
- ``unpack`` validates SHA-256 ``export_manifest.json`` and smoke-loads every ``.onnx`` artifact on
  ``onnxruntime`` ``CPUExecutionProvider``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tarfile
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from .. import FORBIDDEN_DRIVE_TOKENS, FROZEN_TEST_SUBDIR, SPECIALIST_ID
from .env_bootstrap import sha256_file, verify_sha256_manifest

DEFAULT_CODE_PATHS: tuple[str, ...] = (
    "ml/niche_specialist",
    "robotapp/warmup/niche_core.py",
    "robotapp/warmup/niche_ml.py",
    "presets/brands",
)

ALLOWED_MODEL_EXTENSIONS: frozenset[str] = frozenset(
    {".onnx", ".json", ".txt", ".npz", ".yaml", ".yml", ".vocab", ".model", ".gz"}
)

_BLOCKED_DIR_PARTS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "__pycache__",
        "node_modules",
        ".pytest_cache",
        ".mypy_cache",
        FROZEN_TEST_SUBDIR,
        "shots",
        "incidents",
        "nfp",
        "nfp-tmp",
        "chrome-prof",
    }
)
_BLOCKED_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\.env(?:\..+)?$", re.I),
    re.compile(r"frozen_test", re.I),
    re.compile(r"frozen_manifest\.json$", re.I),
    re.compile(r"baseline_eval\.json$", re.I),
    re.compile(r"(?:^|[_\-/])(?:secret|secrets|oauth|credential|credentials|api[_\-]?key|service[_\-]?account)(?:[_\-.]|$)", re.I),
    re.compile(r"\.(?:key|pem|p12|pfx|crt|pyc|pyo|png|jpg|jpeg|webp|mp4|mkv|db|db-wal|db-shm|sqlite)$", re.I),
    re.compile(r"token\.json$", re.I),
)
_SAFE_ENV_TEMPLATES: frozenset[str] = frozenset({".env.example", ".env.template"})
_SHA_CHUNK_BYTES: int = 65536


@dataclass(frozen=True)
class BundlePackResult:
    bundle_path: Path
    manifest_path: Path
    bundle_version: str
    git_sha: str
    file_count: int
    total_bytes: int
    code_files: int
    dataset_files: int
    skipped_blocked: tuple[str, ...]


@dataclass(frozen=True)
class UnpackResult:
    specialist: str
    target_dir: Path
    models_manifest_path: Path
    unpacked_files: tuple[str, ...]
    onnx_verified: tuple[str, ...]
    manifest_verified: bool


def _is_runtime_pycache_artifact(rel_path: str) -> bool:
    """True for runtime-generated Python bytecode (__pycache__/* or *.pyc / *.pyo)."""
    norm = rel_path.replace("\\", "/")
    parts = [p.lower() for p in norm.split("/") if p]
    if "__pycache__" in parts:
        return True
    return Path(norm).suffix.lower() in (".pyc", ".pyo")


def is_blocked_path(rel_path: str) -> tuple[bool, str]:
    """Return (True, reason) if ``rel_path`` matches secret, frozen-test leakage, media, or cache blocklists."""
    norm = rel_path.replace("\\", "/")
    if not norm or norm.startswith("/") or re.match(r"^[a-zA-Z]:/", norm):
        return True, "unsafe_relative_path"
    if ".." in Path(norm).parts:
        return True, "unsafe_relative_path"
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm or norm.startswith("/") or ".." in Path(norm).parts:
        return True, "unsafe_relative_path"

    low_norm = norm.lower()
    for ftok in FORBIDDEN_DRIVE_TOKENS:
        if ftok.lower() in low_norm:
            return True, f"forbidden_drive_token:{ftok}"

    parts = [p for p in norm.split("/") if p]
    name = parts[-1]
    name_low = name.lower()
    if name_low in _SAFE_ENV_TEMPLATES:
        return False, ""

    for part in parts[:-1]:
        if part.lower() in _BLOCKED_DIR_PARTS:
            return True, f"blocked_dir:{part}"
    if name_low in _BLOCKED_DIR_PARTS:
        return True, f"blocked_dir:{name}"
    if "frozen_test" in low_norm or "frozen_manifest" in low_norm:
        return True, "frozen_test_leak_guard"
    for pat in _BLOCKED_NAME_PATTERNS:
        if pat.search(name):
            return True, f"blocked_pattern:{pat.pattern}"
    return False, ""


def _get_git_short_sha(repo_root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short=8", "HEAD"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return re.sub(r"[^0-9a-fA-F]", "", proc.stdout.strip())[:8] or "nogit"
    except (OSError, subprocess.SubprocessError):
        pass
    return "nogit"


def _collect_files_under(
    base_dir: Path,
    *,
    arc_prefix: str,
    category: str,
    collected: dict[str, tuple[Path, str]],
    skipped_blocked: list[str],
) -> None:
    if base_dir.is_file():
        rel = arc_prefix.replace("\\", "/").strip("/")
        blocked, reason = is_blocked_path(rel)
        if blocked:
            skipped_blocked.append(f"{rel} ({reason})")
            return
        collected[rel] = (base_dir.resolve(), category)
        return

    if not base_dir.is_dir():
        return

    for fpath in sorted(base_dir.rglob("*")):
        if not fpath.is_file():
            continue
        sub = fpath.relative_to(base_dir).as_posix()
        rel = f"{arc_prefix.rstrip('/')}/{sub}" if arc_prefix else sub
        blocked, reason = is_blocked_path(rel)
        if blocked:
            skipped_blocked.append(f"{rel} ({reason})")
            continue
        collected[rel] = (fpath.resolve(), category)


def pack_training_bundle(
    repo_root: str | Path,
    output_dir: str | Path,
    *,
    dataset_dir: str | Path | None = None,
    archive_format: str = "zip",
    version_tag: str | None = None,
    code_paths: Sequence[str] = DEFAULT_CODE_PATHS,
) -> BundlePackResult:
    """Pack M1 code + gitignored ``data/ml/niche_specialist/`` (EXCLUDING ``frozen_test/``) into a verified zip."""
    root = Path(repo_root).resolve()
    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    fmt = archive_format.strip().lower()
    if fmt not in ("zip", "tar.gz"):
        raise ValueError(f"Unsupported archive_format: {archive_format!r}. Use 'zip' or 'tar.gz'.")

    collected: dict[str, tuple[Path, str]] = {}
    skipped_blocked: list[str] = []

    for rel_item in code_paths:
        src = root / rel_item
        if not src.exists():
            continue
        _collect_files_under(
            src,
            arc_prefix=rel_item.replace("\\", "/").strip("/"),
            category="code",
            collected=collected,
            skipped_blocked=skipped_blocked,
        )

    ds_dir = Path(dataset_dir).resolve() if dataset_dir is not None else (root / "data" / "ml" / "niche_specialist")
    if ds_dir.is_dir():
        _collect_files_under(
            ds_dir,
            arc_prefix="data/ml/niche_specialist",
            category="dataset",
            collected=collected,
            skipped_blocked=skipped_blocked,
        )

    git_sha = _get_git_short_sha(root)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    ver = version_tag or f"v{ts}_{git_sha}"
    safe_ver = re.sub(r"[^a-zA-Z0-9_.\-]+", "_", ver)

    entries: list[dict[str, Any]] = []
    counts = {"code": 0, "dataset": 0}
    for rel in sorted(collected):
        fpath, cat = collected[rel]
        entries.append(
            {
                "path": rel,
                "category": cat,
                "size_bytes": int(fpath.stat().st_size),
                "sha256": sha256_file(fpath),
            }
        )
        counts[cat] = counts.get(cat, 0) + 1

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "specialist": SPECIALIST_ID,
        "drive_target": "MyDrive/ClipMaker_ML/m1_niche/bundles",
        "bundle_version": safe_ver,
        "git_sha": git_sha,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "file_count": len(entries),
        "total_bytes": sum(e["size_bytes"] for e in entries),
        "counts_by_category": counts,
        "frozen_test_excluded": True,
        "files": entries,
    }
    manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")

    ext = ".zip" if fmt == "zip" else ".tar.gz"
    bundle_path = out_dir / f"m1_niche_bundle_{safe_ver}{ext}"
    sidecar_manifest = out_dir / f"m1_niche_bundle_{safe_ver}.manifest.json"

    if fmt == "zip":
        with zipfile.ZipFile(bundle_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for rel in sorted(collected):
                fpath, _ = collected[rel]
                zf.write(fpath, arcname=rel)
            zf.writestr("bundle_manifest.json", manifest_bytes)
    else:
        with tarfile.open(bundle_path, mode="w:gz") as tf:
            for rel in sorted(collected):
                fpath, _ = collected[rel]
                tf.add(fpath, arcname=rel, recursive=False)
            tmp_m = out_dir / ".bundle_manifest.tmp.json"
            tmp_m.write_bytes(manifest_bytes)
            try:
                tf.add(tmp_m, arcname="bundle_manifest.json", recursive=False)
            finally:
                tmp_m.unlink(missing_ok=True)

    manifest["bundle_filename"] = bundle_path.name
    manifest["bundle_sha256"] = sha256_file(bundle_path)
    manifest["bundle_archive_bytes"] = int(bundle_path.stat().st_size)
    sidecar_manifest.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return BundlePackResult(
        bundle_path=bundle_path,
        manifest_path=sidecar_manifest,
        bundle_version=safe_ver,
        git_sha=git_sha,
        file_count=len(entries),
        total_bytes=int(manifest["total_bytes"]),
        code_files=counts["code"],
        dataset_files=counts["dataset"],
        skipped_blocked=tuple(skipped_blocked),
    )


def _sha256_bytes_stream(stream: Any) -> tuple[str, int]:
    h = hashlib.sha256()
    total = 0
    while chunk := stream.read(_SHA_CHUNK_BYTES):
        h.update(chunk)
        total += len(chunk)
    return h.hexdigest(), total


def verify_bundle(bundle_path: str | Path) -> tuple[bool, list[str], dict[str, Any] | None]:
    """Verify integrity and anti-leakage rules of a packed archive or extracted folder (ignores ``__pycache__/*.pyc``)."""
    path = Path(bundle_path).resolve()
    if not path.exists():
        return False, [f"Bundle not found: {path}"], None

    if path.is_dir():
        mpath = path / "bundle_manifest.json"
        ok, errs = verify_sha256_manifest(path, mpath)
        manifest = json.loads(mpath.read_text(encoding="utf-8")) if mpath.is_file() else None
        for fpath in path.rglob("*"):
            if not fpath.is_file():
                continue
            rel = fpath.relative_to(path).as_posix()
            # Mandatory Colab Python 3.13 fix: ignore runtime __pycache__/*.pyc when verifying unpacked bundle dirs!
            if _is_runtime_pycache_artifact(rel):
                continue
            blocked, reason = is_blocked_path(rel)
            if blocked:
                errs.append(f"Blocked file present in bundle dir: {rel} ({reason})")
        return (len(errs) == 0 and ok), errs, manifest

    errors: list[str] = []
    manifest: dict[str, Any] | None = None

    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path, mode="r") as zf:
            names = zf.namelist()
            if "bundle_manifest.json" not in names:
                return False, ["Missing bundle_manifest.json inside zip archive"], None
            manifest = json.loads(zf.read("bundle_manifest.json").decode("utf-8"))
            for name in names:
                if name == "bundle_manifest.json" or name.endswith("/"):
                    continue
                blocked, reason = is_blocked_path(name)
                if blocked:
                    errors.append(f"Blocked entry in zip: {name} ({reason})")
            for entry in manifest.get("files") or []:
                rel = str(entry.get("path") or "")
                if rel not in names:
                    errors.append(f"Missing file in zip: {rel}")
                    continue
                with zf.open(rel, "r") as fh:
                    actual_sha, actual_sz = _sha256_bytes_stream(fh)
                if actual_sz != int(entry.get("size_bytes", -1)):
                    errors.append(f"Size mismatch for {rel}: got {actual_sz}, expected {entry.get('size_bytes')}")
                elif actual_sha != str(entry.get("sha256") or "").lower():
                    errors.append(f"SHA-256 mismatch for {rel}")
        return (len(errors) == 0), errors, manifest

    if path.name.lower().endswith((".tar.gz", ".tgz")):
        with tarfile.open(path, mode="r:gz") as tf:
            members = {
                (m.name[2:] if m.name.startswith("./") else m.name): m
                for m in tf.getmembers()
                if m.isfile()
            }
            if "bundle_manifest.json" not in members:
                return False, ["Missing bundle_manifest.json inside tar.gz archive"], None
            mf_fh = tf.extractfile(members["bundle_manifest.json"])
            assert mf_fh is not None
            manifest = json.loads(mf_fh.read().decode("utf-8"))
            for name in members:
                if name == "bundle_manifest.json":
                    continue
                blocked, reason = is_blocked_path(name)
                if blocked:
                    errors.append(f"Blocked entry in tar.gz: {name} ({reason})")
            for entry in manifest.get("files") or []:
                rel = str(entry.get("path") or "")
                if rel not in members:
                    errors.append(f"Missing file in tar.gz: {rel}")
                    continue
                ef = tf.extractfile(members[rel])
                assert ef is not None
                actual_sha, actual_sz = _sha256_bytes_stream(ef)
                if actual_sz != int(entry.get("size_bytes", -1)):
                    errors.append(f"Size mismatch for {rel}: got {actual_sz}, expected {entry.get('size_bytes')}")
                elif actual_sha != str(entry.get("sha256") or "").lower():
                    errors.append(f"SHA-256 mismatch for {rel}")
        return (len(errors) == 0), errors, manifest

    return False, [f"Unsupported bundle archive format: {path.name}"], None


def _verify_onnx_file(path: Path) -> bool:
    """Smoke-load an ONNX artifact with onnxruntime CPUExecutionProvider."""
    try:
        import onnxruntime as ort  # type: ignore[import-not-found]
    except Exception:
        return False
    sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    if not sess.get_inputs() or not sess.get_outputs():
        raise ValueError(f"ONNX model {path.name} has empty inputs or outputs")
    return True


def _validate_safe_artifact_relpath(rel_name: str) -> str:
    norm = rel_name.replace("\\", "/")
    if not norm or norm.startswith("/") or re.match(r"^[a-zA-Z]:/", norm) or ".." in Path(norm).parts:
        raise ValueError(f"Unsafe archive member path rejected: {rel_name!r}")
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm or norm.startswith("/") or ".." in Path(norm).parts:
        raise ValueError(f"Unsafe archive member path rejected: {rel_name!r}")
    ext = Path(norm).suffix.lower()
    if ext not in ALLOWED_MODEL_EXTENSIONS:
        raise ValueError(
            f"Disallowed model artifact extension {ext!r} for {norm!r}. "
            f"Allowed: {sorted(ALLOWED_MODEL_EXTENSIONS)}"
        )
    return norm


def unpack_trained_artifacts(
    source_path: str | Path,
    models_dir: str | Path,
    *,
    specialist: str = SPECIALIST_ID,
    require_manifest: bool = True,
    verify_onnx: bool = True,
) -> UnpackResult:
    """Unpack trained Colab exports (.onnx/.json/.npz) into ``models/<specialist>/`` with SHA-256 & ONNXRuntime smoke check."""
    src = Path(source_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Export source not found: {src}")

    spec_slug = re.sub(r"[^a-zA-Z0-9_\-]+", "_", specialist.strip().lower()).strip("_")
    if not spec_slug:
        raise ValueError("specialist name must be non-empty")

    mroot = Path(models_dir).resolve()
    target_dir = (mroot / spec_slug).resolve()
    target_dir.relative_to(mroot)
    target_dir.mkdir(parents=True, exist_ok=True)

    extracted: list[Path] = []
    if src.is_dir():
        for fpath in sorted(src.rglob("*")):
            if not fpath.is_file():
                continue
            rel_raw = fpath.relative_to(src).as_posix()
            if _is_runtime_pycache_artifact(rel_raw):
                continue
            rel = _validate_safe_artifact_relpath(rel_raw)
            dest = (target_dir / rel).resolve()
            dest.relative_to(target_dir)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fpath, dest)
            extracted.append(dest)
    elif src.suffix.lower() == ".zip":
        with zipfile.ZipFile(src, mode="r") as zf:
            for info in zf.infolist():
                if info.is_dir() or _is_runtime_pycache_artifact(info.filename):
                    continue
                rel = _validate_safe_artifact_relpath(info.filename)
                dest = (target_dir / rel).resolve()
                dest.relative_to(target_dir)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as rfh, dest.open("wb") as wfh:
                    shutil.copyfileobj(rfh, wfh)
                extracted.append(dest)
    elif src.name.lower().endswith((".tar.gz", ".tgz")):
        with tarfile.open(src, mode="r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile() or _is_runtime_pycache_artifact(member.name):
                    continue
                rel = _validate_safe_artifact_relpath(member.name)
                dest = (target_dir / rel).resolve()
                dest.relative_to(target_dir)
                dest.parent.mkdir(parents=True, exist_ok=True)
                rfh = tf.extractfile(member)
                assert rfh is not None
                with dest.open("wb") as wfh:
                    shutil.copyfileobj(rfh, wfh)
                extracted.append(dest)
    else:
        raise ValueError(f"Unsupported export source format: {src.name}")

    manifest_file = next(
        (p for p in (target_dir / "export_manifest.json", target_dir / "manifest.json") if p.is_file()),
        None,
    )
    manifest_verified = False
    if manifest_file is not None:
        ok, errs = verify_sha256_manifest(target_dir, manifest_file)
        if not ok:
            raise ValueError(f"Export SHA-256 verification FAILED for {spec_slug}: {errs}")
        manifest_verified = True
    elif require_manifest:
        raise FileNotFoundError(
            f"Missing export_manifest.json in {src.name}. Pass --allow-missing-manifest to bypass."
        )

    onnx_verified: list[str] = []
    if verify_onnx:
        for fpath in extracted:
            if fpath.suffix.lower() == ".onnx":
                if _verify_onnx_file(fpath):
                    onnx_verified.append(fpath.relative_to(target_dir).as_posix())

    models_manifest_path = mroot / "MODELS_MANIFEST.json"
    existing: dict[str, Any] = {"schema_version": 1, "specialists": {}}
    if models_manifest_path.is_file():
        try:
            loaded = json.loads(models_manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("specialists"), dict):
                existing = loaded
        except json.JSONDecodeError:
            pass

    existing["updated_at_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    existing["specialists"][spec_slug] = {
        "installed_at_utc": existing["updated_at_utc"],
        "source": src.name,
        "manifest_verified": manifest_verified,
        "onnx_verified": onnx_verified,
        "files": [
            {
                "path": f.relative_to(target_dir).as_posix(),
                "size_bytes": int(f.stat().st_size),
                "sha256": sha256_file(f),
            }
            for f in sorted(extracted)
        ],
    }
    models_manifest_path.write_text(json.dumps(existing, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return UnpackResult(
        specialist=spec_slug,
        target_dir=target_dir,
        models_manifest_path=models_manifest_path,
        unpacked_files=tuple(sorted(f.relative_to(target_dir).as_posix() for f in extracted)),
        onnx_verified=tuple(sorted(onnx_verified)),
        manifest_verified=manifest_verified,
    )


def build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m ml.niche_specialist.colab.package_bundle",
        description="Pack M1 Colab training bundles and unpack verified trained specialist artifacts.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_pack = sub.add_parser("pack", help="Create a versioned code + dataset bundle (strictly excluding frozen_test).")
    p_pack.add_argument("--repo-root", default=".", help="Repository root path")
    p_pack.add_argument("--output-dir", default="dist/colab_bundles", help="Output directory for packed archive")
    p_pack.add_argument("--dataset-dir", default=None, help="Override data/ml/niche_specialist directory path")
    p_pack.add_argument("--format", choices=("zip", "tar.gz"), default="zip", help="Archive format")
    p_pack.add_argument("--version-tag", default=None, help="Optional explicit bundle version tag")

    p_verify = sub.add_parser("verify", help="Verify SHA-256 digests and anti-leakage rules of a bundle.")
    p_verify.add_argument("bundle_path", help="Path to .zip, .tar.gz, or unpacked bundle directory")

    p_unpack = sub.add_parser("unpack", help="Unpack trained Colab artifacts into models/<specialist>/.")
    p_unpack.add_argument("source_path", help="Path to Colab export .zip, .tar.gz, or downloaded directory")
    p_unpack.add_argument("--specialist", default=SPECIALIST_ID, help="Target specialist name (default: m1_niche)")
    p_unpack.add_argument("--models-dir", default="models", help="Destination models root directory")
    p_unpack.add_argument("--allow-missing-manifest", action="store_true", help="Allow unpack without export_manifest.json")
    p_unpack.add_argument("--skip-onnx-check", action="store_true", help="Skip ONNXRuntime CPU smoke load")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_cli_parser()
    args = parser.parse_args(argv)

    if args.command == "pack":
        res = pack_training_bundle(
            args.repo_root,
            args.output_dir,
            dataset_dir=args.dataset_dir,
            archive_format=args.format,
            version_tag=args.version_tag,
        )
        print(json.dumps({**asdict(res), "bundle_path": str(res.bundle_path), "manifest_path": str(res.manifest_path)}, indent=2))
        return 0

    if args.command == "verify":
        ok, errs, manifest = verify_bundle(args.bundle_path)
        print(json.dumps({"ok": ok, "errors": errs, "bundle_version": (manifest or {}).get("bundle_version")}, indent=2))
        return 0 if ok else 2

    if args.command == "unpack":
        res = unpack_trained_artifacts(
            args.source_path,
            args.models_dir,
            specialist=args.specialist,
            require_manifest=not args.allow_missing_manifest,
            verify_onnx=not args.skip_onnx_check,
        )
        print(
            json.dumps(
                {
                    **asdict(res),
                    "target_dir": str(res.target_dir),
                    "models_manifest_path": str(res.models_manifest_path),
                },
                indent=2,
            )
        )
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
