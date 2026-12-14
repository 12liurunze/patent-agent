from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from .config import get_settings
from .exporter import write_application
from .inputs import load_draft_input
from .pipeline import draft_application


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="patent-drafter", description="由技术交底书起草发明专利申请文件")
    parser.add_argument("--disclosure", required=True, help="PatentReviewer 的 final_disclosure.json")
    parser.add_argument("--generator-job", default=None, help="PatentGenerator 的 job.json（提供证据、步骤和附图）")
    parser.add_argument("--output", default=None, help="输出目录；默认 <PD_OUTPUT_ROOT>/application")
    parser.add_argument("--online", action="store_true", help="调用模型撰写；不加则生成离线结构草稿")
    args = parser.parse_args(argv)
    settings = get_settings()
    draft_input = load_draft_input(args.disclosure, args.generator_job)
    draft = asyncio.run(draft_application(
        draft_input, online=args.online, settings=settings,
        on_event=lambda message: print(message, file=sys.stderr, flush=True),
    ))
    out = Path(args.output) if args.output else settings.output_root / "application"
    artifacts = write_application(draft, out)
    print(f"完成：{out.resolve()}\n检查得分 {draft.initial_report.score} → {draft.final_report.score}，"
          f"{'通过' if draft.final_report.passed else '仍有严重问题'}")
    for key in ("combined", "claims", "specification", "abstract", "drawings", "report"):
        print(f"  {artifacts[key]}")


if __name__ == "__main__":
    main()
