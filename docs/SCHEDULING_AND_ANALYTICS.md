# Scheduled publishing, performance numbers and the publishing monitor (1.10)

## Scheduled publishing
* An approved export is scheduled in **Publish → Schedule for**. The time is entered in the browser's time zone and stored in UTC.
* A scheduled post is an ordinary publication in state `queued` whose job has `run_after` in the future (the job queue already honoured it). Nothing new is needed in the state list; the API adds `scheduled_at` and `scheduled` (true while it waits for its time).
* Limits: at least `AIRCAST_SCHEDULE_MIN_LEAD_S` (60) seconds ahead, at most `AIRCAST_SCHEDULE_MAX_DAYS` (90) days ahead.
* Controls (admin or approver): `POST /api/publications/{id}/reschedule`, `POST /api/publications/{id}/publish-now`, `POST /api/publications/{id}/cancel`.
* Safety rules
  * The checks of a normal publication (approval, platform switches, preflight) run again when the post is due.
  * Editing an approved clip cancels its scheduled posts at once (`error_class = review_reset`, audited as `publication.schedule_voided`).
  * Missed schedule: if the post is more than `AIRCAST_SCHEDULE_LATE_GRACE_MIN` (60) minutes late when AirCast first picks it up, it fails with `error_class = missed_schedule`. *Retry* ("Post now") sends it immediately. Stale news at the wrong hour is not posted silently.
  * A lapsed licence pauses scheduled posts (they resume when the licence is renewed).
  * The automatic clean-up of old exports skips a clip that still has a queued, running or waiting post.
* Calendar: `GET /api/publishing/calendar?start=&end=` (ISO times with zone, at most 62 days).

## Performance numbers
* The worker has a separate thread (`app/publishing/metrics.py`) that reads the numbers of published posts at 1, 6, 24, 72, 168, 336 and 720 hours after posting (`AIRCAST_METRICS_CHECKPOINTS_H`, or per platform in Admin → Publishing as `metrics_checkpoints_h`; `metrics_enabled=false` switches a platform off). Posts published before the upgrade get one reading straight away.
* It is **read-only**: a problem (permission missing, post deleted, rate limit) is stored as `metrics_status` / `metrics_detail` and shown on the pages; it never changes a publication's state. It does not run while publishing is switched off.
* Each reading is a row in `publication_metrics`; `publication_latest_metrics` is a view with the newest per post.
* "Views" are what each platform calls views: YouTube views, Instagram and Facebook reel plays, X impressions. Compare clips on the same platform.

| Platform | Call | Permission | Notes |
|---|---|---|---|
| YouTube | `videos.list?part=statistics` (50 videos per call, 1 quota unit) | `youtube.readonly` (already requested) | like count may be hidden by the owner |
| Instagram | `/{media}/insights` (views, reach, likes, comments, shares, saved) and `/{media}?fields=like_count,comments_count` | `instagram_manage_insights` for the insights; likes and comments work without it | views can take up to 48 h to appear |
| Facebook Reels | `/{video}/video_insights` (reel plays) and `/{video}?fields=likes.summary,comments.summary` | `read_insights` for plays; likes and comments need only `pages_read_engagement` | Meta renames metrics from time to time: the code tries `fb_reels_total_plays`, then `blue_reels_play_count` |
| X | `GET /2/tweets?ids=…&tweet.fields=public_metrics` (100 per call) | `tweet.read` (already requested) | billed per post read on pay-per-use plans |

To read Instagram/Facebook views set `AIRCAST_META_ANALYTICS=true`, restart, and **reconnect the Meta accounts** (the connect screen then asks for the two extra permissions; Meta may require app review for them when the app is in live mode).
Facts above were checked against the platform documentation on 2026-12-17 but **not against live accounts**; Meta changes these metrics often. Use `tools/publish_smoke_test.py`-style checks with a test account before relying on a platform's numbers.

## Dashboard (`GET /api/analytics/summary`)
Parameters: `days` (1–365), `platform`, `tz` (IANA name, for day and hour buckets), `mine`. Admins and approvers see everybody plus the editor and reviewer tables; everyone else is limited to the clips they made. Editor "productivity" is clips made, approved, published, views and average views per post, so it rewards results as well as volume.

## Monitor (`GET /api/publishing/monitor`, `/badge`)
Admins and approvers only. Alerts (bad / warn / info): worker not running while posts wait, licence lapsed, posts needing a person, scheduled posts more than 5 minutes late, account needs reconnecting or is expiring, publishing switched off while posts are scheduled, failures in 24 hours, paused posts, a platform at 80 % of its daily limit, and numbers that cannot be read.
The daily limits shown are the ones in the platform settings (`daily_upload_limit`, `daily_api_posts`); the platforms' real limits may differ.

## Database (migration 014)
`publications`: `scheduled_at`, `scheduled_by`, `metrics_next_at`, `metrics_checked_at`, `metrics_status`, `metrics_detail`. New table `publication_metrics`, view `publication_latest_metrics`.
