"""Per-platform defaults and limits. These are DEFAULTS: administrators can override any value per platform in
Admin -> Publishing without a code change, because platform rules change often.

Sources and the date they were checked are recorded in docs/PUBLISHING.md. Entries marked (verify) came from
secondary sources or past documentation and must be confirmed against the platform's current docs before go-live.
"""
DEFAULTS = {
    "youtube": {
        "metrics_enabled": True,              # read views/likes back from the platform
        "metrics_checkpoints_h": "",          # hours after posting when numbers are read, e.g. "1,24,168"; empty = the global default
        "privacy": "private",                 # ALWAYS sent explicitly: YouTube's own default is now public (Nov 2026)
        "category_id": "25",                  # News & Politics
        "made_for_kids": False,               # must be declared explicitly
        "contains_synthetic_media": False,
        "has_paid_product_placement": False,  # no longer defaults to false server-side (Nov 2026): send explicitly
        "notify_subscribers": False,
        "default_language": "",
        "title_max": 100,
        "description_max_bytes": 5000,
        "max_file_gb": 256,
        "shorts_max_seconds": 180,            # (verify) vertical videos up to 3 min are treated as Shorts
        "daily_upload_limit": 100,            # default bucket for videos.insert since June 2026 (verify in Cloud console)
    },
    "facebook": {
        "metrics_enabled": True,              # read views/likes back from the platform
        "metrics_checkpoints_h": "",          # hours after posting when numbers are read, e.g. "1,24,168"; empty = the global default
        "title_max": 255,
        "description_max": 5000,
        "reel_max_seconds": 90,               # (verify) Reels length limits have changed several times
        "reel_min_seconds": 3,
        "min_width": 540, "min_height": 960,  # documented minimum 540x960
        "daily_api_posts": 30,                # documented: 30 API-published Reels per 24 h
    },
    "instagram": {
        "metrics_enabled": True,              # read views/likes back from the platform
        "metrics_checkpoints_h": "",          # hours after posting when numbers are read, e.g. "1,24,168"; empty = the global default
        "caption_max": 2200,
        "reel_max_seconds": 90,               # (verify) up to 3 minutes is rolled out for some accounts
        "reel_min_seconds": 3,
        "share_to_feed": True,
        "daily_api_posts": 50,                # (verify) content_publishing_limit endpoint reports the live value
    },
    "x": {
        "metrics_enabled": True,              # read views/likes back from the platform
        "metrics_checkpoints_h": "",          # hours after posting when numbers are read, e.g. "1,24,168"; empty = the global default
        "text_max": 280,                      # longer posts need Premium
        "video_max_seconds": 140,             # (verify) conservative; upload limit is higher, posting rules differ
        "video_max_gb": 8,
        "media_category": "tweet_video",
        "include_description": False,
    },
}


def effective(platform, platform_cfg, account_cfg):
    out = dict(DEFAULTS[platform])
    out.update(platform_cfg or {})
    out.update(account_cfg or {})
    return out
