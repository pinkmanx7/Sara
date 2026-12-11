"""Export SARA AGENT backend OpenAPI 3.1 JSON schema and SQLite schemas to schema/."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db import SCHEMA_SQL
from app.main import app
from app.services.boss_brain import BOSS_SCHEMA_SQL


def main() -> None:
    out_dir = ROOT / "schema"
    out_dir.mkdir(parents=True, exist_ok=True)

    openapi_schema = app.openapi()
    (out_dir / "openapi.json").write_text(
        json.dumps(openapi_schema, indent=2), encoding="utf-8"
    )
    (out_dir / "sara.sql").write_text(SCHEMA_SQL.strip() + "\n", encoding="utf-8")
    (out_dir / "boss_sara.sql").write_text(
        BOSS_SCHEMA_SQL.strip() + "\n", encoding="utf-8"
    )
    print(f"Exported schemas to {out_dir}")


if __name__ == "__main__":
    main()
