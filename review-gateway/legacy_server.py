"""Flask compatibility entry point for the existing dashboard."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for import_path in (ROOT / "agent-core" / "src", ROOT / "review-gateway"):
    if str(import_path) not in sys.path:
        sys.path.insert(0, str(import_path))

from app.service import create_app


app = create_app()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True, use_reloader=False)
