# Image upload memory use (from the 2026-12-11 security audit)

`IMAGE_MAX_PIXELS = 40_000_000` (config/settings/base.py) and `apps/core/imaging.py`: a small PNG/GIF/WebP
of 40 MP decodes to about 120-160 MB (more with `exif_transpose` + `convert`). Needs a logged-in staff
account and Caddy caps the body at 16 MB, so it is a hardening item, not an exploit. Not measured.

Options: lower pixel cap for non-JPEG formats; per-user upload rate limit; measure peak memory first.
