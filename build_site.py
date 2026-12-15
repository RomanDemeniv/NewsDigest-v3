"""Удобная точка входа: python v3/build_site.py (из корня проекта)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from newsdigest_public.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
