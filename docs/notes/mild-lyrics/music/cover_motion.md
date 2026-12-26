# `mild-lyrics/music/cover_motion.py`

## 2026-12-24 — a kept file that has been trimmed

`KEEP` files stay on disk, the newest fetched. A cover fetched early in a long session could be trimmed while the
session still had its path, and its album then showed the still until a restart. Its path is checked when the album
comes up again, and it is fetched again if gone.
