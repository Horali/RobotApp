"""Offline tests for tools/nsf2_evidence.py (live attempt and per-search evidence auditor)."""

from __future__ import annotations

import json
import random
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import nsf2_evidence as ev  # noqa: E402
from tools.nsf2_metrics import score  # noqa: E402

WIB = timezone(timedelta(hours=7))
BASE = datetime(2026, 12, 15, 10, 0, tzinfo=WIB)
# Real seed-allowlist handles per app (robotapp.warmup.nichebench._allowed_seed_handles).
CREATORS = {"instagram": ("kureijiollie", "kobokanaeru", "moonahoshinova"),
            "tiktok": ("gawrgura", "kobokanaeru", "hololive_official"),
            "youtube": ("gawrgura", "usadapekora", "houshoumarine")}
HOLO = CREATORS["instagram"]


def _noise(seed: int) -> bytes:
    rnd = random.Random(seed)
    return bytes(rnd.randrange(256) for _ in range(48 * 48 * 3))


class Env:
    """Builds a fake worktree data dir: run dirs with real crop files plus a search ledger."""

    def __init__(self, tmp: Path):
        self.root = tmp / "nichebench"
        self.root.mkdir()
        self.ledger_path = tmp / "ledger.json"
        self.ledger: list[dict] = []
        self.seed = 0

    def add_run(self, app="instagram", minute=0, *, kind="seed", searches=(10,), creators=None, seed_s=30.0,
                off_s=0.0, seed_ok=True, label="p", reserve=True, drops=0, extra_events=(), organic=(5, 8),
                dup_first_watch=False, opened=True, events=None) -> Path:
        creators = creators or CREATORS[app][:2]
        start = BASE + timedelta(minutes=minute)
        run = self.root / f"{start:%Y%m%d-%H%M%S-%f}-{app}-{label}{minute}"
        run.mkdir()
        events, rows = [], []
        for i, n in enumerate(searches):
            ts = (start + timedelta(seconds=5 + i)).isoformat()
            events.append({"kind": "search", "phase": "seed"})
            if reserve:
                rows.append({"t": "search_reserved", "app": app, "search_index": i + 1, "phase": "seed",
                             "query": "hololive", "ts": ts})
                self.ledger.append({"ts": ts, "wib_date": ts[:10], "app": app, "query": "hololive",
                                    "mode": "attempt", "ok": True})
            for j in range(n):
                author = creators[(i + j) % len(creators)]
                vid, caption = f"{app}-{minute}-{i}-{j}", f"hololive clip {minute} {i} {j}"
                events.append({"kind": "watch", "phase": "seed", "video_id": vid, "verified_playback": True,
                               "full_watch": True, "eligible": True, "is_niche": True, "seconds": seed_s})
                rows.append(self._proof(run, vid, app, author, caption, seed_s))
                if dup_first_watch and (i, j) == (0, 0):
                    events.append(dict(events[-1]))
        if off_s:
            events.append({"kind": "watch", "phase": "feed", "video_id": "off-1", "verified_playback": True,
                           "full_watch": False, "eligible": True, "is_niche": False, "seconds": off_s})
        metrics = score(events)
        feed = {"hits": organic[0], "total": organic[1]} if organic else {"hits": 0, "total": 0}
        report = {"mode": "live", "vtubers_build_probe": True, "seed_ok": seed_ok, "vpn_drops": drops,
                  "feed_niche": feed, "nsf2_metrics": metrics,
                  "cases": [{"app": app, "kind": "seed", "feed_hits": feed["hits"], "feed_total": feed["total"]}]}
        evidence = {"app": app, "vtubers_build_probe": True, "feed_only": False, "metric_events": events,
                    "evidence": rows, "nsf2_metrics": metrics}
        if kind == "feed_only":
            report.update(feed_only=True, seed_ok=False)
            report["cases"][0]["kind"] = "feed"
        elif kind == "diagnostic":
            report["vtubers_build_probe"] = False
        elif kind == "simulated":
            report["mode"] = "offline"
        self._write(run, "report.json", report)
        if kind != "diagnostic":
            self._write(run, "playback_evidence.json", evidence)
        profiles = [{"t": "seed_profile", "ok": True, "expected": c, "actual": c} for c in creators] if opened else []
        self._write(run, "events.json", profiles + list(extra_events))
        self.write_ledger()
        return run

    def _proof(self, run: Path, vid: str, app: str, author: str, caption: str, spent: float) -> dict:
        from robotapp.warmup.playback_proof import analyze_crop_image
        from PIL import Image

        frames = []
        (run / "playback_crops").mkdir(exist_ok=True)
        n = len(list((run / "playback_crops").iterdir())) // 3 + 1
        for stage, ts in (("start", 0.0), ("middle", 5.0), ("end", 10.0)):
            self.seed += 1
            img = Image.frombytes("RGB", (48, 48), _noise(self.seed))
            rel = f"playback_crops/watch-{n:03d}-{stage}.png"
            img.save(run / rel)
            frames.append({"stage": stage, "ts": ts, "crop_path": rel,
                           "sha256": analyze_crop_image(img, stage=stage, ts=ts).sha256})
        ident = [author, caption]
        return {"t": "playback_proof", "video_id": vid, "app": app, "spent_s": spent, "niche_hit": True,
                "verified": True, "reason": "verified_motion_and_identity", "start_identity": ident,
                "middle_identity": ident, "end_identity": ident, "identity_stable": True,
                "pairs": [{"passed": True}, {"passed": True}], "frames": frames}

    @staticmethod
    def _write(run: Path, name: str, data) -> None:
        (run / name).write_text(json.dumps(data), encoding="utf-8")

    def write_ledger(self) -> None:
        self.ledger_path.write_text(json.dumps({"entries": self.ledger}), encoding="utf-8")

    def audit(self, **kw) -> dict:
        return ev.audit(self.root, self.ledger_path, **kw)["apps"]["instagram"]

    def good_three(self, **kw) -> list[Path]:
        return [self.add_run(minute=m * 30, **kw) for m in range(3)]


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def _sibling(env: Env, name: str) -> Env:
    path = env.root.parent / name
    path.mkdir()
    return Env(path)


def _rec(app: dict, i: int = -1) -> dict:
    return [r for r in app["timeline"] if r["type"] == "attempt"][i]


def _edit(path: Path, fn) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    fn(data)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_three_clean_seed_runs_confirm(env):
    env.good_three()
    env.add_run("tiktok", 5, searches=(1,), creators=HOLO[:1])  # another app never leaks in
    app = env.audit()
    assert (app["eligible_in_window"], app["creators"], app["bucket_floor"]) == (3, 2, 10)
    assert app["niche_watch_share_ge_90_all"] is True and app["orphans"] == 0
    assert app["confirmed"] is True and app["blockers"] == []
    assert all(r["eligible"] and r["problems"] == [] for r in app["timeline"])


def test_one_failed_of_last_three_blocks(env):
    env.add_run(minute=0)
    env.add_run(minute=30)
    env.add_run(minute=60, searches=(2,), seed_ok=False)
    app = env.audit()
    assert app["eligible_in_window"] == 2 and app["confirmed"] is False
    last = _rec(app)
    assert last["eligible"] is False and {"report_seed_failed", "fewer_than_3_seed_ids"} <= set(last["problems"])
    assert app["bucket_floor"] == 2  # the weak search bounds the floor


def test_older_failed_attempt_is_listed_but_outside_window(env):
    env.add_run(minute=0, searches=(1,), seed_ok=False)
    for m in range(3):
        env.add_run(minute=30 + m * 30)
    app = env.audit()
    assert app["attempts"] == 4 and len(app["window"]) == 3 and app["confirmed"] is True
    assert _rec(app, 0)["eligible"] is False  # never hidden
    # a newer failure pushes a good run out of the window instead
    env.add_run(minute=200, searches=(1,), seed_ok=False)
    app = env.audit()
    assert app["eligible_in_window"] == 2 and app["confirmed"] is False


def test_two_creators_required(env):
    env.good_three(creators=HOLO[:1])
    app = env.audit()
    assert app["creators"] == 1 and app["confirmed"] is False
    assert any("distinct verified creators" in b for b in app["blockers"])


def test_average_above_ten_cannot_hide_a_low_bucket(env):
    env.add_run(minute=0, searches=(14, 6))  # average 10, one bucket below
    env.add_run(minute=30, searches=(20, 0))  # average 10, zero-yield search
    env.add_run(minute=60)
    app = env.audit()
    assert _rec(app, 0)["avg_per_search"] == 10.0 and _rec(app, 1)["avg_per_search"] == 10.0
    assert _rec(app, 0)["bucket_floor"] == 6 and _rec(app, 1)["bucket_floor"] == 0
    assert app["bucket_floor"] == 0 and app["confirmed"] is False
    assert any("bucket floor 0" in b for b in app["blockers"])


def test_repeated_ledger_entries_are_not_collapsed(env):
    run = env.add_run(searches=(10, 10))
    first, second = env.ledger[-2:]
    second.update(ts=first["ts"])  # two identical reservations in the ledger...
    _edit(run / "playback_evidence.json", lambda d: [r.update(ts=first["ts"]) for r in d["evidence"] if r.get("t") == "search_reserved"])
    env.write_ledger()
    assert env.audit()["orphans"] == 0
    env.ledger.append(dict(first))  # ...and a third identical entry nobody explains
    env.write_ledger()
    app = env.audit()
    assert app["orphans"] == 1 and app["orphans_in_window"] == 1 and app["bucket_floor"] == 0
    assert [r["type"] for r in app["timeline"]].count("orphan_reservation") == 1


def test_orphan_reservation_with_no_attempt_is_surfaced(env):
    env.ledger += [{"ts": "2026-12-15T14:00:00+07:00", "app": "instagram", "query": "hololive", "mode": "attempt", "ok": False}] * 2
    env.write_ledger()
    app = env.audit()
    assert app["orphans"] == 2 and app["attempts"] == 0 and app["confirmed"] is False
    assert app["bucket_floor"] is None and app["creators"] is None  # unavailable, not invented
    assert "unavailable" in ev.format_report({"root": "r", "ledger": {"status": "ok", "entries": 2, "bad_entries": 0},
                                              "unparsed": [], "apps": {"instagram": app}})


def test_missing_and_corrupt_reports_count_as_failed(env):
    runs = env.good_three()
    (runs[0] / "report.json").unlink()
    (runs[1] / "report.json").write_text("{not json", encoding="utf-8")
    app = env.audit()
    assert "missing_report" in _rec(app, 0)["problems"] and "corrupt_report" in _rec(app, 1)["problems"]
    assert app["eligible_in_window"] == 1 and app["confirmed"] is False
    assert _rec(app, 0)["bucket_floor"] == 0  # an unreported run proves nothing


def test_empty_partial_and_unparsed_entries(env, tmp_path):
    empty = env.audit()
    assert empty["attempts"] == 0 and empty["window"] == [] and empty["bucket_floor"] is None
    assert ev.audit(tmp_path / "absent", tmp_path / "absent.json")["ledger"]["status"] == "missing"
    (env.root / "random.log").write_text("x", encoding="utf-8")
    partial = env.root / f"{BASE:%Y%m%d-%H%M%S-%f}-instagram-half"
    partial.mkdir()
    (partial / "events.json").write_text("[]", encoding="utf-8")
    report = ev.audit(env.root, env.ledger_path)
    assert report["unparsed"] == ["random.log"]
    app = report["apps"]["instagram"]
    assert {"missing_report", "missing_evidence"} <= set(_rec(app)["problems"]) and _rec(app)["eligible"] is False
    assert app["bucket_floor"] == 0 and app["confirmed"] is False


def test_feed_only_diagnostic_and_simulated_are_never_counted(env):
    env.good_three()
    env.add_run(minute=100, kind="feed_only", searches=(), organic=(7, 20))
    env.add_run(minute=110, kind="diagnostic", reserve=False)
    env.add_run(minute=120, kind="simulated")
    app = env.audit()
    kinds = [r["kind"] for r in app["timeline"]]
    assert kinds == ["seed"] * 3 + ["feed_only", "diagnostic", "simulated"]
    assert app["window"] == [r["name"] for r in app["timeline"][:3]] and app["confirmed"] is True
    assert not any(r["eligible"] for r in app["timeline"][3:])
    assert app["timeline"][3]["organic_sample"]["hits"] == 7
    # with only non-seed runs nothing is claimed
    only = _sibling(env, "b")
    only.add_run(minute=0, kind="feed_only", searches=())
    only.add_run(minute=5, kind="diagnostic")
    only_app = only.audit()
    assert only_app["window"] == [] and only_app["confirmed"] is False and only_app["bucket_floor"] is None


@pytest.mark.parametrize("tamper", ["delete_crop", "bad_hash", "drop_proofs", "swap_identity"])
def test_unbacked_seed_ok_is_rejected(env, tamper):
    runs = env.good_three()
    path = runs[2] / "playback_evidence.json"
    if tamper == "delete_crop":
        next((runs[2] / "playback_crops").iterdir()).unlink()
    elif tamper == "bad_hash":
        _edit(path, lambda d: d["evidence"][1]["frames"][0].update(sha256="0" * 16))
    elif tamper == "drop_proofs":
        _edit(path, lambda d: d.update(evidence=[r for r in d["evidence"] if r.get("t") != "playback_proof"]))
    else:
        _edit(path, lambda d: d["evidence"][1].update(middle_identity=["someoneelse", "x"]))
    app = env.audit()
    bad = _rec(app)
    assert bad["seed_ok_reported"] is True and bad["eligible"] is False
    assert "unbacked_credit" in bad["problems"] and bad["bucket_floor"] == 0
    assert bad["credited_niche_watches"] < bad["claimed_niche_watches"]
    assert app["confirmed"] is False and app["eligible_in_window"] == 2


def test_duplicate_evidence_and_mismatched_metrics_are_flagged(env):
    runs = env.good_three()
    shutil.copytree(runs[0] / "playback_crops", runs[2] / "playback_crops", dirs_exist_ok=True)
    shutil.copy(runs[0] / "playback_evidence.json", runs[2] / "playback_evidence.json")
    _edit(runs[1] / "report.json", lambda d: d["nsf2_metrics"].update(niche_watches=99))
    app = env.audit()
    assert "duplicate_crop_evidence" in _rec(app, 0)["problems"] and "duplicate_crop_evidence" in _rec(app, 2)["problems"]
    assert "metrics_mismatch" in _rec(app, 1)["problems"]
    assert app["eligible_in_window"] == 0 and app["confirmed"] is False


def test_duplicate_watch_events_are_surfaced_not_double_credited(env):
    env.add_run(minute=0, dup_first_watch=True)
    rec = _rec(env.audit())
    assert rec["duplicate_watches_ignored"] == 1 and rec["credited_niche_watches"] == 10 and rec["eligible"] is True


def test_reservation_missing_from_ledger_or_unreserved_search(env):
    env.add_run(minute=0)
    env.ledger.clear()
    env.write_ledger()
    assert "reservation_not_in_ledger" in _rec(env.audit())["problems"]
    env2 = _sibling(env, "c")
    env2.add_run(minute=0, reserve=False)
    problems = set(_rec(env2.audit())["problems"])
    assert "search_count_mismatch" in problems and _rec(env2.audit())["eligible"] is False


def test_share_89_999_percent_fails_while_90_passes(env):
    env.add_run(minute=0, searches=(10,), seed_s=8.9999, off_s=10.001)  # 89.999 of 100.000 s
    env.add_run(minute=30, searches=(10,), seed_s=9.0, off_s=10.0)  # exactly 90 of 100 s
    app = env.audit()
    assert _rec(app, 0)["niche_watch_share_ge_90"] is False and _rec(app, 1)["niche_watch_share_ge_90"] is True
    assert _rec(app, 0)["eligible"] is True  # share is a separate claim, never hidden


def test_drops_cleanup_and_stop_are_reported(env):
    run = env.add_run(minute=0, drops=1, extra_events=[{"t": "vpn_dropped"}, {"t": "cleanup_error", "action": "x"},
                                                       {"t": "probe_stopped", "reason": "thermal_pause"}])
    rec = _rec(env.audit())
    assert (rec["vpn_drops"], rec["cleanup_errors"], rec["stop_reason"]) == (1, 1, "thermal_pause")
    assert {"stopped", "cleanup_error"} <= set(rec["problems"]) and rec["eligible"] is False
    (run / "events.json").unlink()
    rec = _rec(env.audit())
    assert rec["stop_reason"] == "unavailable" and rec["cleanup_errors"] is None and "events_unavailable" in rec["problems"]


def test_organic_sample_hits_total_and_date(env):
    run = env.add_run(minute=0, organic=(3, 9))
    env.add_run(minute=30, organic=None)
    _edit(run / "report.json", lambda d: d["feed_niche"].update(observed_wib_date="2026-12-14", source="instagram_reels_organic"))
    app = env.audit()
    assert _rec(app, 0)["organic_sample"] == {"hits": 3, "total": 9, "date": "2026-12-14", "date_source": "report",
                                              "source": "instagram_reels_organic"}
    assert _rec(app, 1)["organic_sample"] is None  # unavailable, not 0/0


def test_cli_plain_json_and_strict(env, capsys):
    env.good_three()
    base = ["--root", str(env.root), "--ledger", str(env.ledger_path)]
    assert ev.main(base + ["--app", "ig", "--strict"]) == 0
    plain = capsys.readouterr().out
    assert "instagram: confirmed=YES" in plain and "ELIGIBLE" in plain and "tiktok" not in plain
    assert ev.main(base + ["--strict"]) == 1  # tiktok and youtube have nothing: not confirmed
    capsys.readouterr()
    assert ev.main(base + ["--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["all_confirmed"] is False and data["apps"]["instagram"]["confirmed"] is True
    assert data["apps"]["tiktok"]["bucket_floor"] is None
    text = json.dumps(data) + plain
    for private in ("gawrgura", "usadapekora", "hololive", "playback_crops"):
        assert private not in text  # no creators, captions, queries or frame paths leak


def test_cli_default_paths_are_the_worktree_data(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ev, "ROOT", tmp_path)
    assert ev.main(["--root", str(tmp_path / "none"), "--ledger", str(tmp_path / "none.json")]) == 0
    assert "ledger missing" in capsys.readouterr().out


def test_tampered_crop_path_blank_crop_and_inflated_dwell_rejected(env):
    from PIL import Image
    from robotapp.warmup.playback_proof import analyze_crop_image

    runs = env.good_three()
    # 1. Path traversal in crop_path
    _edit(runs[0] / "playback_evidence.json",
          lambda d: d["evidence"][1]["frames"][0].update(crop_path="../other/watch-001-start.png"))
    # 2. Blank solid-color crop
    blank_rel = "playback_crops/watch-001-start.png"
    blank_img = Image.new("RGB", (48, 48), (128, 128, 128))
    blank_img.save(runs[1] / blank_rel)
    blank_sha = analyze_crop_image(blank_img, stage="start", ts=0.0).sha256
    _edit(runs[1] / "playback_evidence.json",
          lambda d: d["evidence"][1]["frames"][0].update(sha256=blank_sha))
    # 3. Inflated watch seconds beyond proof spent_s
    _edit(runs[2] / "playback_evidence.json", lambda d: d["evidence"][1].update(spent_s=5.0))
    app = env.audit()
    for idx in (0, 1, 2):
        rec = _rec(app, idx)
        assert "unbacked_credit" in rec["problems"] and rec["eligible"] is False
    assert app["confirmed"] is False and app["wasted_searches_window"] == 3


def test_unopened_or_wrong_seed_profile_rejected(env):
    env.add_run(minute=0, opened=False)
    run2 = env.add_run(minute=30)
    _edit(run2 / "events.json", lambda d: [e.update(wrong_profile=True) for e in d if e.get("t") == "seed_profile"])
    app = env.audit()
    for idx in (0, 1):
        rec = _rec(app, idx)
        assert "unbacked_credit" in rec["problems"] and rec["eligible"] is False
    assert app["confirmed"] is False


def test_reservation_out_of_run_and_app_mismatch_rejected(env):
    run0 = env.add_run(minute=0)
    run1 = env.add_run(minute=30)
    # Move run0's reservation timestamp into run1's time window -> out of run0
    bad_ts = (BASE + timedelta(minutes=35)).isoformat()
    _edit(run0 / "playback_evidence.json",
          lambda d: [r.update(ts=bad_ts) for r in d["evidence"] if r.get("t") == "search_reserved"])
    _edit(run1 / "playback_evidence.json",
          lambda d: [r.update(app="tiktok") for r in d["evidence"] if r.get("t") == "search_reserved"])
    app = env.audit()
    assert "reservation_out_of_run" in _rec(app, 0)["problems"]
    assert "reservation_mismatch" in _rec(app, 1)["problems"]
    assert app["orphans"] >= 1 and app["confirmed"] is False


def test_wasted_searches_and_vpn_drop_block_confirmation(env):
    env.add_run(minute=0, searches=(14, 6), drops=1)
    env.add_run(minute=30, searches=(10,))
    env.add_run(minute=60, searches=(10,))
    app = env.audit()
    assert _rec(app, 0)["wasted_searches"] == 1
    assert app["wasted_searches_all"] == 1 and app["wasted_searches_window"] == 1
    assert app["searches_all_attempts"] == 4 and app["vpn_drops_window"] == 1
    assert app["confirmed"] is False


def test_real_nichebench_report_schema_compatibility(env):
    from dataclasses import asdict
    from PIL import Image
    from robotapp.warmup.nichebench import CaseResult, score_session_metrics, summarize
    from robotapp.warmup.playback_proof import PlaybackProofVerdict, analyze_crop_image

    app_name = "tiktok"
    creators = CREATORS[app_name][:2]
    for m_idx, minute in enumerate((0, 30, 60)):
        start = BASE + timedelta(minutes=minute)
        run = env.root / f"{start:%Y%m%d-%H%M%S-%f}-{app_name}-real{m_idx}"
        run.mkdir()
        (run / "playback_crops").mkdir()
        ts = (start + timedelta(seconds=5)).isoformat()
        env.ledger.append({"ts": ts, "wib_date": ts[:10], "app": app_name, "query": "hololive",
                           "mode": "build_probe", "ok": True})
        metric_events = [{"kind": "search", "phase": "seed"}]
        evidence_rows = [{"t": "search_reserved", "app": app_name, "search_index": 1,
                          "phase": "seed", "query": "hololive", "ts": ts}]
        for j in range(10):
            author = creators[j % 2]
            vid, caption = f"tt-{m_idx}-{j}", f"hololive live clip {m_idx} {j}"
            frames = []
            for st_idx, (stage, fts) in enumerate((("start", 0.0), ("middle", 12.0), ("end", 25.0))):
                env.seed += 1
                img = Image.frombytes("RGB", (48, 48), _noise(env.seed))
                rel = f"playback_crops/watch-{j + 1:03d}-{stage}.png"
                img.save(run / rel)
                frames.append(analyze_crop_image(img, stage=stage, ts=fts, crop_path=rel).summary())
            verdict = PlaybackProofVerdict(
                verified=True, reason="verified_motion_and_identity", app=app_name, long_form=False,
                start_identity=(author, caption), middle_identity=(author, caption),
                end_identity=(author, caption), identity_stable=True, frames_captured=3,
                pairs=[{"from": "start", "to": "middle", "passed": True},
                       {"from": "middle", "to": "end", "passed": True}],
                frame_summaries=frames,
            )
            evidence_rows.append({"t": "playback_proof", "video_id": vid, "requested_s": 25.0,
                                  "spent_s": 25.0, "niche_hit": True, **verdict.to_dict()})
            metric_events.append({"kind": "watch", "phase": "seed", "video_id": vid,
                                  "verified_playback": True, "full_watch": True,
                                  "eligible": True, "is_niche": True, "seconds": 25.0})
        nsf2_metrics = score_session_metrics(metric_events)
        result = CaseResult(
            name=f"live_real{m_idx}", app=app_name, kind="seed", passed=True,
            reason="three distinct verified seed watches", seeded_handles=list(creators),
            verified_handles=list(creators), verified_seeds=10, niche_watch_s=250.0,
            all_watch_s=250.0, feed_hits=4, feed_total=10, vpn_drops=0,
        )
        report = {
            "mode": "live", "vtubers_build_probe": True, "seed_ok": True, "vpn_drops": 0,
            "feed_niche": {"hits": 4, "total": 10}, "nsf2_metrics": nsf2_metrics,
            "apps": summarize([result], [app_name]), "cases": [asdict(result)],
        }
        evidence_payload = {
            "app": app_name, "vtubers_build_probe": True, "feed_only": False,
            "metric_events": metric_events, "evidence": evidence_rows, "nsf2_metrics": nsf2_metrics,
        }
        events_log = [{"t": "seed_profile", "app": app_name, "expected": c, "actual": c, "ok": True}
                      for c in creators]
        env._write(run, "report.json", report)
        env._write(run, "playback_evidence.json", evidence_payload)
        env._write(run, "events.json", events_log)
    env.write_ledger()
    tt = ev.audit(env.root, env.ledger_path, ("tiktok",))["apps"]["tiktok"]
    assert tt["confirmed"] is True and tt["eligible_in_window"] == 3 and tt["bucket_floor"] == 10
    assert tt["creators"] == 2 and tt["vpn_drops_window"] == 0


def _tiktok_audit(env: Env) -> dict:
    return ev.audit(env.root, env.ledger_path, ("tiktok",))["apps"]["tiktok"]


def _make_display_run(env: Env, minute=0, *, handle="hololive_official", display="hololive production",
                      profile="verified") -> Path:
    run = env.add_run("tiktok", minute, creators=(handle,))

    def ev_fn(rows):
        rows[:] = [e for e in rows if e.get("t") != "seed_profile"]
        if profile != "missing":
            rows.append({"t": "seed_profile", "app": "tiktok", "expected": handle,
                         "actual": "@" + handle, "ok": profile != "ok_false",
                         "wrong_profile": profile == "wrong", "display_name": display})

    _edit(run / "events.json", ev_fn)

    def proof_fn(data):
        for r in data["evidence"]:
            if r.get("t") == "playback_proof":
                ident = [display, r["start_identity"][1]]
                r.update(start_identity=ident, middle_identity=ident, end_identity=ident)

    _edit(run / "playback_evidence.json", proof_fn)
    return run


def test_verified_tiktok_display_name_seed_watch_is_backed(env):
    _make_display_run(env, 0)
    app = _tiktok_audit(env)
    rec = _rec(app)
    assert "unbacked_credit" not in rec["problems"]
    assert rec["eligible"] is True
    assert rec["credited_niche_watches"] == rec["claimed_niche_watches"] == 10
    assert rec["creators"] == 1 and app["creators"] == 1


@pytest.mark.parametrize("profile", ["missing", "wrong", "ok_false"])
def test_display_name_without_verified_seed_profile_is_rejected(env, profile):
    _make_display_run(env, 0, profile=profile)
    rec = _rec(_tiktok_audit(env))
    assert "unbacked_credit" in rec["problems"] and rec["eligible"] is False


def test_display_name_different_from_verified_profile_is_rejected(env):
    run = _make_display_run(env, 0)

    def proof_fn(data):
        for r in data["evidence"]:
            if r.get("t") == "playback_proof":
                ident = ["hololive different", r["start_identity"][1]]
                r.update(start_identity=ident, middle_identity=ident, end_identity=ident)

    _edit(run / "playback_evidence.json", proof_fn)
    rec = _rec(_tiktok_audit(env))
    assert "unbacked_credit" in rec["problems"] and rec["eligible"] is False


def test_ambiguous_display_name_across_handles_is_rejected(env):
    run = env.add_run("tiktok", 0, creators=("hololive_official",))

    def ev_fn(rows):
        rows[:] = [e for e in rows if e.get("t") != "seed_profile"]
        for handle in ("hololive_official", "gawrgura"):
            rows.append({"t": "seed_profile", "app": "tiktok", "expected": handle,
                         "actual": "@" + handle, "ok": True, "wrong_profile": False,
                         "display_name": "hololive production"})

    _edit(run / "events.json", ev_fn)

    def proof_fn(data):
        for r in data["evidence"]:
            if r.get("t") == "playback_proof":
                ident = ["hololive production", r["start_identity"][1]]
                r.update(start_identity=ident, middle_identity=ident, end_identity=ident)

    _edit(run / "playback_evidence.json", proof_fn)
    rec = _rec(_tiktok_audit(env))
    assert "unbacked_credit" in rec["problems"] and rec["eligible"] is False


def test_handle_and_display_name_count_as_one_canonical_creator(env):
    env.add_run("tiktok", 0, creators=("hololive_official",))
    _make_display_run(env, 30)
    app = _tiktok_audit(env)
    recs = [r for r in app["timeline"] if r["type"] == "attempt"]
    assert all("unbacked_credit" not in r["problems"] for r in recs)
    assert [r["creators"] for r in recs] == [1, 1]
    assert app["creators"] == 1
