from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .config import load_environment, resolve_config
from .doctor import (
    Check,
    check_endpoint,
    check_font,
    check_input,
    check_notes,
    check_online,
    check_output_dir,
    check_packages,
    check_python,
    probe_models,
    render_checks,
)
from .runner import RunError, RunResult, redraft_run, revise_run, run_pipeline, stats_line


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="patentclaw",
        description="从 LaTeX 论文一键生成、审查并改稿中国发明专利技术交底书",
    )
    parser.add_argument("--version", action="version", version=f"patentclaw {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="生成初稿 → 审查 → 改稿，一条命令完成")
    run.add_argument("input", type=Path, help=".tex 文件、LaTeX 工程目录、.zip 或带文字层的 .pdf 论文")
    run.add_argument("--out", type=Path, default=Path("patentclaw_runs"), help="输出根目录（默认 ./patentclaw_runs）")
    run.add_argument("--offline", action="store_true", help="离线模式：不调用模型，只验证流程和结构")
    run.add_argument("--rounds", type=int, choices=range(1, 11), metavar="1-10", help="最多改稿轮数（默认 3）")
    run.add_argument("--inventor-notes", type=Path, help="发明人补充材料文件（可选，首次运行通常不需要）")
    run.add_argument("--no-draft", action="store_true", help="只生成技术交底书，不起草专利申请文件")
    run.add_argument("--no-probe", action="store_true", help="在线模式默认先用几次极小的调用探测端点，加此参数跳过")

    revise = sub.add_parser("revise", help="补充材料后只重跑审查与改稿（不重新生成初稿）")
    revise.add_argument("run_dir", type=Path, help="patentclaw run 产生的运行目录")
    revise.add_argument("--inventor-notes", type=Path, required=True, help="填写后的发明人补充材料文件")
    revise.add_argument("--rounds", type=int, choices=range(1, 11), metavar="1-10", help="最多改稿轮数")
    revise.add_argument("--fresh", action="store_true", help="从 Generator 初稿而不是上一轮最终稿开始")
    revise.add_argument("--source", type=Path, help="原始论文已移动时，指定新位置")
    revise.add_argument("--no-draft", action="store_true", help="不重新起草专利申请文件")

    draft = sub.add_parser("draft", help="只重跑专利申请文件的起草（不重跑生成和审查）；用于迭代起草提示词或补救")
    draft.add_argument("run_dir", type=Path, help="patentclaw run 产生的运行目录")

    doctor = sub.add_parser("doctor", help="检查安装、配置和输入是否就绪")
    doctor.add_argument("input", nargs="?", type=Path, help="可选：顺便检查论文输入")
    doctor.add_argument("--offline", action="store_true", help="只检查离线模式所需条件")
    doctor.add_argument("--ping", action="store_true", help="探测接口是否可达（GET <base_url>/models，不调用模型）")
    doctor.add_argument("--probe", action="store_true", help="对每个模型调用点做一次极小的真实结构化调用（在线测试，费用可忽略）")
    doctor.add_argument("--inventor-notes", type=Path, help="可选：检查补充材料文件")
    return parser


def _preflight(
    *, offline: bool, input_path: Path | None, out: Path | None, notes: Path | None,
    ping: bool = False, probe: bool = False,
) -> list[Check]:
    config = resolve_config()
    checks = [check_python(), *check_packages()]
    if not offline:
        checks.extend(check_online(config))
        if ping and config.api_key:
            checks.append(check_endpoint(config))
        if probe and config.api_key and all(item.ok for item in checks if item.name.endswith("已安装")):
            checks.extend(probe_models())
    if input_path is not None:
        checks.extend(check_input(input_path))
    if notes is not None and all(item.ok for item in checks if item.name.endswith("已安装")):
        checks.append(check_notes(notes))
    if out is not None:
        checks.append(check_output_dir(out))
    checks.append(check_font())
    return checks


def _print_result(result: RunResult) -> None:
    print()
    print(f"完成：{result.run_dir}")
    if result.review_error:
        print(f"注意：交底书审查改稿失败，已改用生成阶段的初稿继续（{result.review_error}）")
    else:
        verdict = "通过固定检查表基线" if result.passed else "仍有待处理问题"
        print(f"交底书固定检查表得分：初审 {result.initial_score} → 终审 {result.final_score}（{verdict}）")
    if not result.online:
        print("注意：离线模式只做结构验证，不能作为正式交底书；请配置 API 后以在线模式运行。")
    docx = result.deliverables.get("final_disclosure_docx")
    if docx:
        print(f"最终交底书：{docx}")
    if result.online and result.review_stats:
        print(stats_line(result.review_stats))
    if result.generator_fallbacks:
        print(f"⚠ 生成阶段有 {len(result.generator_fallbacks)} 个环节的模型调用失败，已改用离线规则完成（该部分质量较低）：")
        for item in result.generator_fallbacks:
            print(f"    {item[:160]}")
    if result.review_stats.get("model_errors"):
        print(f"⚠ 审查改稿阶段有 {result.review_stats['model_errors']} 次模型调用失败（详见 review/ 下的 revision_attempts.json），在线结果可能不完整")
    if result.draft_fallbacks:
        print(f"⚠ 起草阶段有 {len(result.draft_fallbacks)} 处模型调用失败，已回退为规则生成（这部分文字只是结构验证级别）：")
        for item in result.draft_fallbacks:
            print(f"    {item[:160]}")
    if result.draft_dir:
        status = "未发现严重或重要问题" if result.draft_passed else f"仍有 {len(result.draft_severe)} 项严重/重要问题"
        print(f"专利申请文件：{result.draft_dir}（检查得分 {result.draft_score}，{status}）")
    elif result.draft_error:
        print(f"专利申请文件：未生成（{result.draft_error}）")
    print(f"请先阅读：{result.deliverables['summary']}")
    if result.unresolved:
        shown = "、".join(item["check_id"] for item in result.unresolved[:8])
        print(f"仍有 {len(result.unresolved)} 项需要处理：{shown}{' …' if len(result.unresolved) > 8 else ''}")
        if result.requests_file:
            print("补充材料后继续：")
            print(f"  patentclaw revise {result.run_dir} --inventor-notes {result.requests_file}")


def _cmd_run(args: argparse.Namespace) -> int:
    checks = _preflight(
        offline=args.offline, input_path=args.input, out=args.out, notes=args.inventor_notes,
        probe=not args.offline and not args.no_probe,
    )
    print(render_checks(checks))
    if not all(item.ok for item in checks):
        print("\n启动前检查未通过，已停止。", file=sys.stderr)
        return 2
    print()
    result = run_pipeline(
        args.input, args.out,
        online=not args.offline, rounds=args.rounds, inventor_notes=args.inventor_notes, draft=not args.no_draft,
        emit=lambda message: print(message, flush=True),
    )
    _print_result(result)
    return 0


def _cmd_revise(args: argparse.Namespace) -> int:
    from .runner import _read_manifest

    manifest = _read_manifest(args.run_dir.resolve())
    checks = _preflight(
        offline=not manifest["online"], input_path=None, out=args.run_dir, notes=args.inventor_notes
    )
    print(render_checks(checks))
    if not all(item.ok for item in checks):
        print("\n启动前检查未通过，已停止。", file=sys.stderr)
        return 2
    print()
    result = revise_run(
        args.run_dir,
        inventor_notes=args.inventor_notes, rounds=args.rounds, fresh=args.fresh, source=args.source,
        draft=not args.no_draft,
        emit=lambda message: print(message, flush=True),
    )
    _print_result(result)
    return 0


def _cmd_draft(args: argparse.Namespace) -> int:
    from .runner import _read_manifest

    manifest = _read_manifest(args.run_dir.resolve())
    checks = _preflight(offline=not manifest["online"], input_path=None, out=args.run_dir, notes=None)
    print(render_checks(checks))
    if not all(item.ok for item in checks):
        print("\n启动前检查未通过，已停止。", file=sys.stderr)
        return 2
    print()
    _print_result(redraft_run(args.run_dir, emit=lambda message: print(message, flush=True)))
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    checks = _preflight(
        offline=args.offline, input_path=args.input, out=None, notes=args.inventor_notes,
        ping=args.ping, probe=args.probe,
    )
    print(render_checks(checks))
    failed = [item for item in checks if not item.ok]
    print("\n" + ("全部就绪。" if not failed else f"有 {len(failed)} 项需要处理。"))
    return 0 if not failed else 2


def main(argv: list[str] | None = None) -> None:
    load_environment()
    args = build_parser().parse_args(argv)
    handlers = {"run": _cmd_run, "revise": _cmd_revise, "draft": _cmd_draft, "doctor": _cmd_doctor}
    try:
        code = handlers[args.command](args)
    except RunError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        code = 1
    except FileNotFoundError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        code = 1
    raise SystemExit(code)


if __name__ == "__main__":
    main()
