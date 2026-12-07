# VisionScreen OpenCV Templates

Place grayscale/color PNG icon crops under platform subfolders:

- `common/` — shared Android/system icons
- `tiktok/` — TikTok icon crops (Create `+`, Heart, Comment, Share, Profile)
- `instagram/` — Instagram Reels icon crops
- `youtube/` — YouTube Shorts icon crops

Optional `templates.json` in each folder overrides label metadata, confidence threshold, and normalized ROI `[x1, y1, x2, y2]`:

```json
{
  "create_plus.png": {
    "text": "",
    "desc": "Create",
    "threshold": 0.86,
    "roi": [0.35, 0.86, 0.65, 1.0],
    "ref_width": 1080,
    "ref_height": 2460
  }
}
```
