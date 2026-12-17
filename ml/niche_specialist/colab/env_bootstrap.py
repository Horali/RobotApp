"""Single-call Google Colab GPU runtime bootstrap, auto-tuner, checkpoint resume, and CU tracker for M1.

Strictly isolated to ``MyDrive/ClipMaker_ML/m1_niche/`` on ``horalixscripts11@gmail.com`` (``authuser=4``).
Explicitly supports ``NVIDIA RTX PRO 6000`` / ``Blackwell`` (``G4`` 96 GB) and ``H100`` as full
``bf16`` + ``tf32`` tiers, and imports cleanly on local Windows/Linux CPUs without ``torch`` or ``google.colab``.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from .. import COLAB_TARGET_ACCOUNT, COLAB_TARGET_AUTHUSER, DRIVE_ROOT_SUBPATH, FORBIDDEN_DRIVE_TOKENS, SPECIALIST_ID

DEFAULT_DRIVE_ROOT_SUBPATH: str = DRIVE_ROOT_SUBPATH  # "ClipMaker_ML/m1_niche"
DEFAULT_ACCOUNT_LABEL: str = f"{COLAB_TARGET_ACCOUNT} (authuser={COLAB_TARGET_AUTHUSER})"
DEFAULT_ACCOUNT_CU_BUDGET: float = 2360.0
DEFAULT_MAX_SESSION_HOURS: float = 11.2
_SHA_CHUNK_BYTES: int = 65536


@dataclass(frozen=True)
class GpuProfile:
    """Hardware capabilities and approximate Google Colab Compute Unit burn rate."""

    tier: str
    device_name: str
    vram_gb: float
    supports_bf16: bool
    supports_fp16: bool
    supports_tf32: bool
    supports_torch_compile: bool
    cu_per_hour: float
    recommended_for: tuple[str, ...]
    cuda_available: bool = True


GPU_PROFILES: dict[str, GpuProfile] = {
    "G4_96GB": GpuProfile(
        tier="G4_96GB",
        device_name="NVIDIA RTX PRO 6000 Blackwell (G4 96GB)",
        vram_gb=96.0,
        supports_bf16=True,
        supports_fp16=True,
        supports_tf32=True,
        supports_torch_compile=True,
        cu_per_hour=16.0,
        recommended_for=("m1a_text", "m1b_vision", "m1_teacher"),
        cuda_available=True,
    ),
    "H100_80GB": GpuProfile(
        tier="H100_80GB",
        device_name="NVIDIA H100 80GB HBM3",
        vram_gb=80.0,
        supports_bf16=True,
        supports_fp16=True,
        supports_tf32=True,
        supports_torch_compile=True,
        cu_per_hour=18.2,
        recommended_for=("m1a_text", "m1b_vision", "m1_teacher"),
        cuda_available=True,
    ),
    "A100_80GB": GpuProfile(
        tier="A100_80GB",
        device_name="NVIDIA A100-SXM4-80GB",
        vram_gb=80.0,
        supports_bf16=True,
        supports_fp16=True,
        supports_tf32=True,
        supports_torch_compile=True,
        cu_per_hour=14.5,
        recommended_for=("m1a_text", "m1b_vision", "m1_teacher"),
        cuda_available=True,
    ),
    "A100_40GB": GpuProfile(
        tier="A100_40GB",
        device_name="NVIDIA A100-SXM4-40GB",
        vram_gb=40.0,
        supports_bf16=True,
        supports_fp16=True,
        supports_tf32=True,
        supports_torch_compile=True,
        cu_per_hour=12.0,
        recommended_for=("m1a_text", "m1b_vision"),
        cuda_available=True,
    ),
    "L4": GpuProfile(
        tier="L4",
        device_name="NVIDIA L4",
        vram_gb=24.0,
        supports_bf16=True,
        supports_fp16=True,
        supports_tf32=True,
        supports_torch_compile=True,
        cu_per_hour=4.8,
        recommended_for=("m1a_text", "m1b_vision"),
        cuda_available=True,
    ),
    "T4": GpuProfile(
        tier="T4",
        device_name="Tesla T4",
        vram_gb=16.0,
        supports_bf16=False,
        supports_fp16=True,
        supports_tf32=False,
        supports_torch_compile=False,
        cu_per_hour=1.9,
        recommended_for=("m1a_text", "m1b_vision"),
        cuda_available=True,
    ),
    "CPU": GpuProfile(
        tier="CPU",
        device_name="CPU Runtime",
        vram_gb=0.0,
        supports_bf16=False,
        supports_fp16=False,
        supports_tf32=False,
        supports_torch_compile=False,
        cu_per_hour=0.15,
        recommended_for=(),
        cuda_available=False,
    ),
}


@dataclass(frozen=True)
class AutoTunedConfig:
    """Workload-specific batch size, precision, compile, and dataloader settings."""

    workload: str
    gpu_tier: str
    precision: str
    batch_size: int
    eval_batch_size: int
    grad_accum_steps: int
    effective_batch_size: int
    use_bf16: bool
    use_fp16: bool
    use_tf32: bool
    use_torch_compile: bool
    grad_checkpointing: bool
    num_workers: int
    pin_memory: bool
    max_seq_len: int


@dataclass(frozen=True)
class DriveLayout:
    """Canonical Google Drive workspace directory tree under ``MyDrive/ClipMaker_ML/m1_niche/``."""

    root: Path
    bundles_dir: Path
    datasets_dir: Path
    checkpoints_dir: Path
    exports_dir: Path
    logs_dir: Path
    mounted_drive: bool

    def ensure_dirs(self) -> None:
        for path in (
            self.root,
            self.bundles_dir,
            self.datasets_dir,
            self.checkpoints_dir,
            self.exports_dir,
            self.logs_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True)
class ColabRuntimeState:
    """Returned by ``bootstrap_colab_runtime`` with ready-to-use paths and trackers."""

    specialist: str
    account_label: str
    gpu: GpuProfile
    tuning: AutoTunedConfig
    layout: DriveLayout
    checkpoint_manager: CheckpointManager
    cu_tracker: ComputeUnitTracker
    in_colab: bool
    python_version: str
    torch_configured: bool

    def summary_dict(self) -> dict[str, Any]:
        return {
            "specialist": self.specialist,
            "account_label": self.account_label,
            "in_colab": self.in_colab,
            "python_version": self.python_version,
            "torch_configured": self.torch_configured,
            "gpu": asdict(self.gpu),
            "tuning": asdict(self.tuning),
            "workspace_root": str(self.layout.root),
            "checkpoints_dir": str(self.layout.checkpoints_dir),
            "exports_dir": str(self.layout.exports_dir),
        }


def assert_drive_path_isolated(path_str: str | Path) -> None:
    """Hard safety guard: refuse any path referencing forbidden Drive folders (e.g. friend's mlbb lab)."""
    low = str(path_str).replace("\\", "/").lower()
    for tok in FORBIDDEN_DRIVE_TOKENS:
        if tok.lower() in low:
            raise ValueError(f"Drive isolation violation: forbidden token {tok!r} in path {path_str!r}")


def _match_gpu_tier(raw_name: str, vram_gb: float) -> GpuProfile:
    low = (raw_name or "").strip().lower()
    # Mandatory Colab Python 3.13 / PyTorch 2.9 fix: detect RTX PRO 6000 / Blackwell (G4 96GB) as full bf16 + tf32 tier.
    if any(tok in low for tok in ("rtx pro 6000", "blackwell", "b200", "b100", "g4_96gb", "g4")):
        base = GPU_PROFILES["G4_96GB"]
        return GpuProfile(
            tier=base.tier,
            device_name=raw_name.strip() or base.device_name,
            vram_gb=round(vram_gb or base.vram_gb, 1),
            supports_bf16=True,
            supports_fp16=True,
            supports_tf32=True,
            supports_torch_compile=True,
            cu_per_hour=base.cu_per_hour,
            recommended_for=base.recommended_for,
            cuda_available=True,
        )
    if any(tok in low for tok in ("h100", "h200")):
        base = GPU_PROFILES["H100_80GB"]
        return GpuProfile(
            tier=base.tier,
            device_name=raw_name.strip() or base.device_name,
            vram_gb=round(vram_gb or base.vram_gb, 1),
            supports_bf16=True,
            supports_fp16=True,
            supports_tf32=True,
            supports_torch_compile=True,
            cu_per_hour=base.cu_per_hour,
            recommended_for=base.recommended_for,
            cuda_available=True,
        )
    if "a100" in low:
        key = "A100_80GB" if vram_gb >= 60.0 else "A100_40GB"
        base = GPU_PROFILES[key]
        return GpuProfile(
            tier=base.tier,
            device_name=raw_name.strip() or base.device_name,
            vram_gb=round(vram_gb or base.vram_gb, 1),
            supports_bf16=True,
            supports_fp16=True,
            supports_tf32=True,
            supports_torch_compile=True,
            cu_per_hour=base.cu_per_hour,
            recommended_for=base.recommended_for,
            cuda_available=True,
        )
    if re.search(r"\bl4\b", low) or "nvidia l4" in low:
        base = GPU_PROFILES["L4"]
        return GpuProfile(
            tier=base.tier,
            device_name=raw_name.strip() or base.device_name,
            vram_gb=round(vram_gb or base.vram_gb, 1),
            supports_bf16=True,
            supports_fp16=True,
            supports_tf32=True,
            supports_torch_compile=True,
            cu_per_hour=base.cu_per_hour,
            recommended_for=base.recommended_for,
            cuda_available=True,
        )
    if re.search(r"\bt4\b", low) or "tesla t4" in low:
        base = GPU_PROFILES["T4"]
        return GpuProfile(
            tier=base.tier,
            device_name=raw_name.strip() or base.device_name,
            vram_gb=round(vram_gb or base.vram_gb, 1),
            supports_bf16=False,
            supports_fp16=True,
            supports_tf32=False,
            supports_torch_compile=False,
            cu_per_hour=base.cu_per_hour,
            recommended_for=base.recommended_for,
            cuda_available=True,
        )
    if raw_name.strip():
        vram = round(max(0.0, vram_gb), 1)
        bf16_ok = any(tok in low for tok in ("rtx 30", "rtx 40", "rtx 50", "l40", "a10", "a6000"))
        return GpuProfile(
            tier="GPU_OTHER",
            device_name=raw_name.strip(),
            vram_gb=vram or 16.0,
            supports_bf16=bf16_ok,
            supports_fp16=True,
            supports_tf32=bf16_ok,
            supports_torch_compile=bf16_ok,
            cu_per_hour=4.8 if vram >= 20.0 else 1.9,
            recommended_for=("m1a_text", "m1b_vision"),
            cuda_available=True,
        )
    return GPU_PROFILES["CPU"]


def _probe_nvidia_smi() -> tuple[str, float] | None:
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    first = proc.stdout.strip().splitlines()[0]
    parts = [p.strip() for p in first.split(",")]
    if not parts:
        return None
    name = parts[0]
    vram_gb = 0.0
    if len(parts) >= 2:
        try:
            vram_gb = float(parts[1]) / 1024.0
        except ValueError:
            vram_gb = 0.0
    return name, vram_gb


def detect_gpu_profile(
    *,
    gpu_override: str | None = None,
    vram_override_gb: float | None = None,
) -> GpuProfile:
    """Detect active GPU tier (G4_96GB Blackwell, H100_80GB, A100, L4, T4, or CPU)."""
    if gpu_override is not None:
        key = gpu_override.strip().upper().replace(" ", "_")
        if key in GPU_PROFILES and vram_override_gb is None:
            return GPU_PROFILES[key]
        return _match_gpu_tier(gpu_override, float(vram_override_gb or 0.0))

    try:
        import torch  # type: ignore[import-not-found]

        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            name = str(getattr(props, "name", "") or torch.cuda.get_device_name(0))
            vram_gb = float(getattr(props, "total_memory", 0)) / float(1024**3)
            return _match_gpu_tier(name, vram_gb)
    except Exception:
        pass

    probed = _probe_nvidia_smi()
    if probed is not None:
        return _match_gpu_tier(probed[0], probed[1])

    return GPU_PROFILES["CPU"]


def autotune_training_config(
    gpu: GpuProfile,
    workload: str,
    *,
    max_seq_len: int | None = None,
    cpu_count: int | None = None,
    target_effective_batch: int | None = None,
) -> AutoTunedConfig:
    """Auto-tune batch size, bf16/fp16, TF32, and dataloader workers for M1a text / M1b vision."""
    wk = (workload or "m1a_text").strip().lower()
    cpus = max(1, int(cpu_count if cpu_count is not None else (os.cpu_count() or 2)))
    workers = 0 if not gpu.cuda_available else min(8, max(2, cpus - 1))

    precision = "bf16" if gpu.supports_bf16 else ("fp16" if gpu.supports_fp16 else "fp32")
    is_linux = platform.system().lower() == "linux"

    if wk == "m1b_vision":
        bs_by_tier = {
            "G4_96GB": 256,
            "H100_80GB": 256,
            "A100_80GB": 256,
            "A100_40GB": 128,
            "L4": 128,
            "T4": 64,
            "CPU": 16,
        }
        bs = bs_by_tier.get(gpu.tier, 64 if gpu.vram_gb >= 16.0 else 32)
        target_eff = int(target_effective_batch or 128)
        grad_accum = max(1, (target_eff + bs - 1) // bs)
        return AutoTunedConfig(
            workload=wk,
            gpu_tier=gpu.tier,
            precision=precision,
            batch_size=bs,
            eval_batch_size=min(512, bs * 2),
            grad_accum_steps=grad_accum,
            effective_batch_size=bs * grad_accum,
            use_bf16=(precision == "bf16"),
            use_fp16=(precision == "fp16"),
            use_tf32=gpu.supports_tf32,
            use_torch_compile=bool(gpu.supports_torch_compile and gpu.cuda_available and is_linux),
            grad_checkpointing=False,
            num_workers=workers,
            pin_memory=gpu.cuda_available,
            max_seq_len=0,
        )

    # M1a text cross-encoder (MiniLM-L6 / bge-small, seq~192)
    seq = int(max_seq_len or 192)
    bs_by_tier = {
        "G4_96GB": 128,
        "H100_80GB": 128,
        "A100_80GB": 128,
        "A100_40GB": 64,
        "L4": 64,
        "T4": 32,
        "CPU": 8,
    }
    bs = bs_by_tier.get(gpu.tier, 32 if gpu.vram_gb >= 16.0 else 16)
    target_eff = int(target_effective_batch or 128)
    grad_accum = max(1, (target_eff + bs - 1) // bs)
    return AutoTunedConfig(
        workload=wk,
        gpu_tier=gpu.tier,
        precision=precision,
        batch_size=bs,
        eval_batch_size=min(256, bs * 2),
        grad_accum_steps=grad_accum,
        effective_batch_size=bs * grad_accum,
        use_bf16=(precision == "bf16"),
        use_fp16=(precision == "fp16"),
        use_tf32=gpu.supports_tf32,
        use_torch_compile=bool(gpu.supports_torch_compile and gpu.cuda_available and is_linux),
        grad_checkpointing=False,
        num_workers=workers,
        pin_memory=gpu.cuda_available,
        max_seq_len=seq,
    )


def _apply_torch_backend_tuning(tuning: AutoTunedConfig) -> bool:
    """Apply TF32 and high-precision matmul flags when PyTorch+CUDA is available."""
    try:
        import torch  # type: ignore[import-not-found]

        if not torch.cuda.is_available():
            return False
        if tuning.use_tf32:
            torch.backends.cuda.matmul.allow_tf32 = True
            torch.backends.cudnn.allow_tf32 = True
            if hasattr(torch, "set_float32_matmul_precision"):
                torch.set_float32_matmul_precision("high")
        return True
    except Exception:
        return False


def is_running_in_colab() -> bool:
    if os.environ.get("COLAB_RELEASE_TAG") or os.environ.get("COLAB_GPU"):
        return True
    try:
        import google.colab  # type: ignore[import-not-found]  # noqa: F401

        return True
    except Exception:
        return False


def mount_google_drive(
    specialist: str = SPECIALIST_ID,
    *,
    drive_mount_point: str | Path = "/content/drive",
    drive_root_subpath: str = DEFAULT_DRIVE_ROOT_SUBPATH,
    workspace_root: str | Path | None = None,
    force_remount: bool = False,
) -> DriveLayout:
    """Mount Google Drive in Colab and create isolated workspace strictly under ``MyDrive/ClipMaker_ML/m1_niche/``."""
    assert_drive_path_isolated(drive_root_subpath)
    if workspace_root is not None:
        assert_drive_path_isolated(workspace_root)

    slug = re.sub(r"[^a-zA-Z0-9_\-]+", "_", (specialist or SPECIALIST_ID).strip().lower()).strip("_") or SPECIALIST_ID
    mounted = False

    if workspace_root is not None:
        root = Path(workspace_root).expanduser().resolve()
    elif is_running_in_colab():
        mount_p = Path(drive_mount_point)
        mydrive = mount_p / "MyDrive"
        if not mydrive.is_dir() or force_remount:
            try:
                from google.colab import drive  # type: ignore[import-not-found]

                drive.mount(str(mount_p), force_remount=force_remount)
                mounted = mydrive.is_dir()
            except Exception:
                mounted = False
        else:
            mounted = True
        root = (mydrive / drive_root_subpath) if mydrive.is_dir() else (Path("/content") / drive_root_subpath)
    else:
        root = (Path.cwd() / ".colab_workspace" / drive_root_subpath).resolve()

    assert_drive_path_isolated(root)
    layout = DriveLayout(
        root=root,
        bundles_dir=root / "bundles",
        datasets_dir=root / "datasets",
        checkpoints_dir=root / "checkpoints" / slug,
        exports_dir=root / "exports" / slug,
        logs_dir=root / "logs" / slug,
        mounted_drive=mounted,
    )
    layout.ensure_dirs()
    return layout


class CheckpointManager:
    """Atomic Drive-backed checkpoint manager supporting resume across Colab timeouts."""

    STATE_FILENAME: str = "checkpoint_state.json"

    def __init__(
        self,
        checkpoint_dir: str | Path,
        *,
        max_session_hours: float = DEFAULT_MAX_SESSION_HOURS,
        clock_fn: Any = None,
    ) -> None:
        self.checkpoint_dir = Path(checkpoint_dir)
        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.checkpoint_dir / self.STATE_FILENAME
        self.max_session_s = max(60.0, float(max_session_hours) * 3600.0)
        self._clock = clock_fn or time.monotonic
        self._session_start_t = float(self._clock())

    def load_state(self) -> dict[str, Any] | None:
        if not self.state_path.is_file():
            return None
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else None
        except (OSError, json.JSONDecodeError):
            return None

    def save_state(
        self,
        *,
        epoch: int,
        step: int,
        best_metric: float | None = None,
        metric_name: str = "val_macro_f1",
        best_checkpoint_path: str | Path | None = None,
        latest_checkpoint_path: str | Path | None = None,
        cu_spent_total: float = 0.0,
        extra: Mapping[str, Any] | None = None,
    ) -> Path:
        prev = self.load_state() or {}
        sessions = int(prev.get("session_count", 0))
        if not prev or prev.get("_session_marker") != id(self):
            sessions += 1
        payload: dict[str, Any] = {
            "schema_version": 1,
            "updated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "epoch": int(epoch),
            "step": int(step),
            "metric_name": str(metric_name),
            "best_metric": None if best_metric is None else float(best_metric),
            "best_checkpoint_path": str(best_checkpoint_path) if best_checkpoint_path else prev.get("best_checkpoint_path"),
            "latest_checkpoint_path": str(latest_checkpoint_path) if latest_checkpoint_path else prev.get("latest_checkpoint_path"),
            "cu_spent_total": round(float(cu_spent_total), 4),
            "session_count": sessions,
            "session_elapsed_s": round(self.session_elapsed_s(), 2),
            "_session_marker": id(self),
        }
        if extra:
            payload["extra"] = dict(extra)

        tmp_path = self.checkpoint_dir / f".{self.STATE_FILENAME}.tmp"
        data = json.dumps(payload, indent=2, sort_keys=True) + "\n"
        with tmp_path.open("w", encoding="utf-8") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, self.state_path)
        return self.state_path

    def session_elapsed_s(self) -> float:
        return max(0.0, float(self._clock()) - self._session_start_t)

    def time_remaining_s(self) -> float:
        return max(0.0, self.max_session_s - self.session_elapsed_s())

    def should_save_and_stop(self, *, safety_margin_s: float = 900.0) -> bool:
        return self.time_remaining_s() <= max(60.0, float(safety_margin_s))


class ComputeUnitTracker:
    """Live Google Colab Compute Unit burn-rate and ETA estimator."""

    def __init__(
        self,
        gpu: GpuProfile,
        *,
        account_label: str = DEFAULT_ACCOUNT_LABEL,
        account_cu_budget: float = DEFAULT_ACCOUNT_CU_BUDGET,
        prior_cu_spent: float = 0.0,
        clock_fn: Any = None,
    ) -> None:
        self.gpu = gpu
        self.account_label = str(account_label)
        self.account_cu_budget = max(0.0, float(account_cu_budget))
        self.prior_cu_spent = max(0.0, float(prior_cu_spent))
        self._clock = clock_fn or time.monotonic
        self._start_t = float(self._clock())

    def snapshot(self, *, completed_units: float = 0.0, total_units: float = 0.0) -> dict[str, Any]:
        elapsed_s = max(0.0, float(self._clock()) - self._start_t)
        session_cu = (elapsed_s / 3600.0) * self.gpu.cu_per_hour
        total_cu_spent = self.prior_cu_spent + session_cu
        cu_remaining = max(0.0, self.account_cu_budget - total_cu_spent)

        pct = 0.0
        eta_s: float | None = None
        projected_job_cu: float | None = None
        if total_units > 0.0 and completed_units > 0.0:
            frac = min(1.0, max(0.0, float(completed_units) / float(total_units)))
            pct = frac * 100.0
            if frac > 1e-6 and elapsed_s > 0.0:
                total_est_s = elapsed_s / frac
                eta_s = max(0.0, total_est_s - elapsed_s)
                projected_job_cu = self.prior_cu_spent + (total_est_s / 3600.0) * self.gpu.cu_per_hour

        return {
            "account": self.account_label,
            "gpu_tier": self.gpu.tier,
            "cu_per_hour": round(self.gpu.cu_per_hour, 2),
            "elapsed_s": round(elapsed_s, 2),
            "session_cu": round(session_cu, 4),
            "total_cu_spent": round(total_cu_spent, 4),
            "account_cu_budget": round(self.account_cu_budget, 2),
            "account_cu_remaining": round(cu_remaining, 2),
            "progress_pct": round(pct, 1),
            "eta_s": None if eta_s is None else round(eta_s, 1),
            "projected_job_cu": None if projected_job_cu is None else round(projected_job_cu, 3),
        }

    def format_status_line(self, *, completed_units: float = 0.0, total_units: float = 0.0) -> str:
        s = self.snapshot(completed_units=completed_units, total_units=total_units)
        eta_str = f"{s['eta_s'] / 60.0:.1f}m" if s["eta_s"] is not None else "n/a"
        proj_str = f"{s['projected_job_cu']:.2f} CU" if s["projected_job_cu"] is not None else "n/a"
        return (
            f"[{s['account']} | {s['gpu_tier']} @ {s['cu_per_hour']:.1f} CU/h] "
            f"progress={s['progress_pct']:.1f}% | elapsed={s['elapsed_s'] / 60.0:.1f}m | "
            f"ETA={eta_str} | spent={s['total_cu_spent']:.2f} CU | est_total={proj_str} | "
            f"budget_left={s['account_cu_remaining']:.1f}/{s['account_cu_budget']:.0f} CU"
        )


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while chunk := fh.read(_SHA_CHUNK_BYTES):
            h.update(chunk)
    return h.hexdigest()


def write_sha256_manifest(
    base_dir: str | Path,
    files: Sequence[str | Path],
    manifest_path: str | Path,
    *,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    root = Path(base_dir).resolve()
    entries: list[dict[str, Any]] = []
    for raw_f in sorted(Path(f).resolve() for f in files):
        if not raw_f.is_file():
            raise FileNotFoundError(f"Cannot hash missing file: {raw_f}")
        try:
            rel = raw_f.relative_to(root).as_posix()
        except ValueError:
            rel = raw_f.name
        entries.append(
            {
                "path": rel,
                "size_bytes": int(raw_f.stat().st_size),
                "sha256": sha256_file(raw_f),
            }
        )
    payload: dict[str, Any] = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "file_count": len(entries),
        "total_bytes": sum(e["size_bytes"] for e in entries),
        "metadata": dict(metadata or {}),
        "files": entries,
    }
    out = Path(manifest_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return payload


def verify_sha256_manifest(
    base_dir: str | Path,
    manifest_path: str | Path,
) -> tuple[bool, list[str]]:
    root = Path(base_dir).resolve()
    mpath = Path(manifest_path)
    if not mpath.is_file():
        return False, [f"Manifest file not found: {mpath}"]
    try:
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return False, [f"Malformed manifest JSON: {exc}"]

    files = manifest.get("files")
    if not isinstance(files, list):
        return False, ["Manifest missing 'files' list"]

    errors: list[str] = []
    for entry in files:
        if not isinstance(entry, Mapping):
            errors.append("Invalid manifest entry (expected object)")
            continue
        rel = str(entry.get("path") or "")
        if not rel or rel.startswith(("/", "\\")) or ".." in Path(rel).parts:
            errors.append(f"Unsafe manifest path rejected: {rel!r}")
            continue
        target = (root / rel).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            errors.append(f"Path traversal outside base_dir rejected: {rel!r}")
            continue
        if not target.is_file():
            errors.append(f"Missing file: {rel}")
            continue
        actual_size = int(target.stat().st_size)
        expected_size = entry.get("size_bytes")
        if expected_size is not None and actual_size != int(expected_size):
            errors.append(f"Size mismatch for {rel}: got {actual_size}, expected {expected_size}")
            continue
        expected_sha = str(entry.get("sha256") or "").lower()
        actual_sha = sha256_file(target)
        if actual_sha != expected_sha:
            errors.append(f"SHA-256 mismatch for {rel}: got {actual_sha[:12]}..., expected {expected_sha[:12]}...")

    return (len(errors) == 0), errors


def bootstrap_colab_runtime(
    specialist: str = SPECIALIST_ID,
    *,
    workload: str = "m1a_text",
    account_label: str = DEFAULT_ACCOUNT_LABEL,
    account_cu_budget: float = DEFAULT_ACCOUNT_CU_BUDGET,
    max_session_hours: float = DEFAULT_MAX_SESSION_HOURS,
    workspace_root: str | Path | None = None,
    drive_root_subpath: str = DEFAULT_DRIVE_ROOT_SUBPATH,
    max_seq_len: int | None = None,
    gpu_override: str | None = None,
    vram_override_gb: float | None = None,
    verbose: bool = True,
) -> ColabRuntimeState:
    """Single-call Colab runtime bootstrap: GPU detect (G4 Blackwell / H100), auto-tune, isolated Drive mount, CU tracker."""
    gpu = detect_gpu_profile(gpu_override=gpu_override, vram_override_gb=vram_override_gb)
    tuning = autotune_training_config(gpu, workload, max_seq_len=max_seq_len)
    torch_configured = _apply_torch_backend_tuning(tuning)
    layout = mount_google_drive(
        specialist,
        drive_root_subpath=drive_root_subpath,
        workspace_root=workspace_root,
    )
    ckpt_mgr = CheckpointManager(layout.checkpoints_dir, max_session_hours=max_session_hours)
    prior_state = ckpt_mgr.load_state() or {}
    prior_cu = float(prior_state.get("cu_spent_total", 0.0) or 0.0)
    cu_tracker = ComputeUnitTracker(
        gpu,
        account_label=account_label,
        account_cu_budget=account_cu_budget,
        prior_cu_spent=prior_cu,
    )
    state = ColabRuntimeState(
        specialist=specialist,
        account_label=account_label,
        gpu=gpu,
        tuning=tuning,
        layout=layout,
        checkpoint_manager=ckpt_mgr,
        cu_tracker=cu_tracker,
        in_colab=is_running_in_colab(),
        python_version=platform.python_version(),
        torch_configured=torch_configured,
    )
    if verbose:
        resumed = f"resuming epoch={prior_state.get('epoch')} step={prior_state.get('step')}" if prior_state else "fresh run"
        print(
            f"[M1 ColabBootstrap] specialist={specialist} workload={workload} account={account_label} | "
            f"GPU={gpu.tier} ({gpu.device_name}, {gpu.vram_gb:.1f}GB, bf16={tuning.use_bf16}, tf32={tuning.use_tf32}) | "
            f"bs={tuning.batch_size}x{tuning.grad_accum_steps}={tuning.effective_batch_size} "
            f"workers={tuning.num_workers} | drive_mounted={layout.mounted_drive} | root={layout.root} | {resumed}"
        )
        print(f"[M1 ColabBootstrap] {cu_tracker.format_status_line()}")
    return state
