"""[NFP] Build one REAL sitting for vtubers (space 11) from the known-good template: one post per platform, own clip each.

    python tools/nfp_build_real.py out.json TAG clipYT clipIG clipTT [--finish-by 2026-12-13T22:20:00+00:00]

Clips are file names in ClipMaker/renderer/out (read only). ClipMaker's database is not touched. The sandwich
(pre-browse / post-stay) is switched off on purpose: this run tests posting, not warm-up behaviour.
"""
import json, subprocess, sys
from pathlib import Path

OUT_DIR = Path(r"C:\Users\child\PROJECTS\ClipMaker\renderer\out")
ROOT = Path(__file__).resolve().parents[1]


def length_s(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, timeout=60).stdout.strip()
    return round(float(out), 1)


def main() -> None:
    out, tag, *rest = sys.argv[1:]
    finish = "2026-12-13T22:20:00+00:00"
    if "--finish-by" in rest:
        i = rest.index("--finish-by"); finish = rest[i + 1]; rest = rest[:i] + rest[i + 2:]
    only = None
    if "--only" in rest:
        i = rest.index("--only"); only = rest[i + 1].split(","); rest = rest[:i] + rest[i + 2:]
    engage = None
    if "--engage" in rest:
        i = rest.index("--engage"); engage = float(rest[i + 1]); rest = rest[:i] + rest[i + 2:]
    clips = rest[:3]
    body = json.loads((ROOT / "docs/never-fail-posting/vtubers_template.json").read_text(encoding="utf-8"))
    body["job_id"] = f"nfp-real-{tag}"
    body["must_finish_by"] = finish
    body["upload_sandwich"] = False
    by_plat = {p["platform"]: p for p in body["posts"]}
    posts = []
    for plat, clip in zip(("youtube", "instagram", "tiktok"), clips):
        if only and plat not in only:
            continue
        path = OUT_DIR / clip
        assert path.exists(), path
        p = dict(by_plat[plat])
        p.update(upload_id=f"nfp-real-{tag}-{plat[:2]}", video=str(path), length_s=length_s(path),
                 caption="A great moment from the stream\n\n#clips #shorts #vtubers", title="A great moment from the stream")
        posts.append(p)
    body["posts"] = posts
    if engage is not None:
        body["engage_minutes"] = [engage, engage]
    Path(out).write_text(json.dumps(body, ensure_ascii=True, indent=1), encoding="utf-8")
    for p in posts:
        print(p["platform"], p["length_s"], p["upload_id"], Path(p["video"]).name)


main()
