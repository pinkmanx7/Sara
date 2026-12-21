"""CLI runner for SARA Agent & Model Evaluation Harness (PR & Issue audit)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import settings
from app.db import Database
from app.llm import JarvisAgent
from app.services.boss_brain import BossBrainService
from app.services.harness import format_harness_markdown, run_sara_harness
from app.services.memory import MemoryService
from app.tools import ToolExecutor


def main() -> int:
    parser = argparse.ArgumentParser(description="Run SARA Agent & Model Evaluation Harness")
    parser.add_argument("--live", action="store_true", help="Run live Ollama model replying/generation/context checks")
    parser.add_argument("--models", nargs="*", default=None, help="Explicit Ollama model list (e.g. qwen2.5:7b sara-voice:latest)")
    parser.add_argument("--use-live-db", action="store_true", help="Check the real configured DB (data/sara.db) instead of an isolated temp DB")
    parser.add_argument("--markdown", action="store_true", help="Print Markdown PR summary")
    args = parser.parse_args()

    if args.use_live_db:
        db = Database(settings.db_path)
        boss = BossBrainService(settings.boss_db_path, main_db=db)
        mem = MemoryService(db)
        tools = ToolExecutor(db, mem, boss_brain=boss)
        agent = JarvisAgent(db, mem, tools, boss_brain=boss)
        report = run_sara_harness(db, mem, agent, tools, include_live_llm=args.live, models=args.models)
    else:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            db = Database(td_path / "harness.db")
            db.seed_defaults({"workspace_root": str(ROOT_DIR)})
            boss = BossBrainService(td_path / "harness_boss.db", main_db=db)
            mem = MemoryService(db)
            tools = ToolExecutor(db, mem, boss_brain=boss)
            agent = JarvisAgent(db, mem, tools, boss_brain=boss)
            report = run_sara_harness(db, mem, agent, tools, include_live_llm=args.live, models=args.models)

    if args.markdown:
        print(format_harness_markdown(report))
    else:
        print(json.dumps(report, indent=2, ensure_ascii=False))

    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
