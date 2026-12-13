import json, sqlite3, sys
from pathlib import Path
R = Path(r"C:\Users\child\PROJECTS\ClipMaker")
sys.path.insert(0, str(R)); sys.path.insert(0, str(R / "tools"))
import phone_robot as pr
conn = sqlite3.connect(f"file:{R / 'data' / 'warmup.db'}?mode=ro", uri=True)
clip = str(R / "renderer" / "out" / "twitch_2889984350_17.mp4")
cap = "Jynxzi puts Vegemite on chocolate 😭\n\nFrom Jynxzi's stream.\n\n#jynxzi #shorts"
prof = {"youtube": "9e2426be-b12f-4926-8c00-eb63f9ddb402", "tiktok": "6e1be5de-9641-45ad-be1d-6d0eb779b4a4",
        "instagram": "499b269e-a0d8-4ce6-8f1a-eb3de59fa8aa"}
rows = [{"id": f"perf-check-20261213-{p[:2]}3", "platform": p, "clip_path": clip, "caption": cap,
         "title": "Jynxzi puts Vegemite on chocolate 😭", "profile_id": prof[p]} for p in ("youtube", "instagram", "tiktok")]
body = pr._sitting_json(conn, rows, "vtubers Clips", user=11, brand_id="a3fbbea9b9fb493bb1473577aa94ad95")
out = Path(sys.argv[1]); out.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps({k: v for k, v in body.items() if k != "posts"}, ensure_ascii=False))
for p in body["posts"]: print(p["platform"], p.get("account_handle"), p.get("length_s"), p["upload_id"])
