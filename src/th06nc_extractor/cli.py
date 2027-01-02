"""Command line interface for th06nc-extractor."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__
from .config import (
    APP_NAME,
    AppConfig,
    default_config_path,
    load_config,
    save_config,
    update_config_values,
)
from .diff import compare_games, format_diff_summary
from .discovery import KNOWN_NEW_CLASSIC_BUILDS, discover_game, sha256_file
from .ecl import resolve_thecl
from .errors import Th06Error
from .pipeline import ProgressEvent, run_pipeline
from .textures import resolve_ffmpeg

CONFIG_HELP = "TOML 配置文件路径（默认使用用户配置目录）"


def _add_config_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        type=Path,
        default=argparse.SUPPRESS,
        metavar="FILE",
        help=CONFIG_HELP,
    )


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _format_summary(summary: dict[str, Any]) -> str:
    if summary.get("status") == "dry-run":
        game = summary.get("game", {})
        lines = [
            "预演模式（未写入任何文件）",
            f"游戏目录：{game.get('game_dir', '')}",
            f"版本：{game.get('edition_label', '未知')}",
            f"可执行文件：{game.get('executable') or '未找到'}",
            f"资源包：{', '.join(game.get('packages', [])) or '无'}",
            f"输出目录：{summary.get('output_dir', '')}",
            f"将执行步骤：{' -> '.join(summary.get('steps', []))}",
        ]
        for warning in game.get("warnings", []):
            lines.append(f"提示：{warning}")
        return "\n".join(lines)

    steps: dict[str, Any] = summary.get("steps", {})
    status_text = "正常" if summary.get("status") == "ok" else "存在问题"
    packages = steps.get("packages", [])
    written_packages = sum(int(item.get("written", 0)) for item in packages)
    selected_packages = sum(
        int(item.get("selected_count", item.get("record_count", 0)))
        for item in packages
    )
    exe = steps.get("exe", {})
    msgpack = steps.get("msgpack", {})
    localization = steps.get("localization", {})
    ecl = steps.get("ecl", {})
    audio = steps.get("audio", {})
    textures = steps.get("textures", {})
    handoff = steps.get("handoff", {})
    audit = steps.get("audit", {})
    lines = [
        f"处理完成（{status_text}），用时 {summary.get('duration_seconds', 0)} 秒",
        f"游戏目录：{summary.get('game', {}).get('game_dir', '')}",
        f"版本：{summary.get('game', {}).get('edition_label', '未知')}",
        f"输出目录：{summary.get('output_dir', '')}",
        f"资源包：{len(packages)} 个，写入 {written_packages}/{selected_packages} 个选中资源",
        (
            f"EXE 清单：{exe.get('resource_count', 0)} 条资源路径"
            if exe.get("collected")
            else "EXE 清单：未启用"
        ),
        f"MessagePack：成功 {msgpack.get('decoded', 0)}，失败 {msgpack.get('failed', 0)}",
        (
            f"本地化：{len(localization.get('languages', {}))} 种语言，"
            f"对照表 {localization.get('table_rows', 0)} 行"
        ),
        (
            f"ECL 解析：成功 {ecl.get('parsed', 0)}，失败 {ecl.get('failed', 0)}"
            + (
                f"，thecl.exe 参考输出 {ecl.get('thecl_used', 0)}"
                if ecl.get("thecl_path")
                else ""
            )
        ),
        (
            f"BGM 音频：成功 {audio.get('converted', 0)}，"
            f"跳过 {audio.get('skipped', 0)}，失败 {audio.get('failed', 0)}"
        ),
        (
            f"PNG 贴图：成功 {textures.get('converted', 0)}，"
            f"跳过 {textures.get('skipped', 0)}，失败 {textures.get('failed', 0)}"
        ),
        f"完整性校验：{'通过' if audit.get('status') == 'ok' else '发现问题'}",
        f"报告：{summary.get('reports', {}).get('run', '')}",
    ]
    if handoff.get("enabled"):
        lines.insert(
            -2,
            f"handoff：{handoff.get('unique_files', 0)} 个文件 → "
            f"{handoff.get('directory', '')}",
        )
    for issue in summary.get("issues", []):
        lines.append(f"  ! {issue}")
    for warning in summary.get("warnings", []):
        lines.append(f"  提示：{warning}")
    return "\n".join(lines)


def _apply_run_overrides(config: AppConfig, args: argparse.Namespace) -> AppConfig:
    config = AppConfig.from_dict(config.to_dict())
    string_fields = {
        "game_dir": "game_dir",
        "output_dir": "output_dir",
        "handoff_dir": "handoff_dir",
        "executable": "executable",
        "data_dir": "data_dir",
        "layout": "layout",
        "ffmpeg_path": "ffmpeg_path",
        "thecl_path": "thecl_path",
        "thecl_map_path": "thecl_map_path",
    }
    for argument, field_name in string_fields.items():
        value = getattr(args, argument, None)
        if value is not None:
            setattr(config, field_name, value)
    boolean_fields = (
        "extract_packages",
        "collect_exe_resources",
        "decode_msgpack",
        "localization_tables",
        "parse_ecl",
        "use_thecl",
        "convert_bgm",
        "embed_bgm_loop_points",
        "convert_textures",
        "skip_existing_textures",
        "clean_output",
    )
    for field_name in boolean_fields:
        value = getattr(args, field_name, None)
        if value is not None:
            setattr(config, field_name, value)
    if getattr(args, "texture_workers", None) is not None:
        config.texture_workers = args.texture_workers
    if getattr(args, "packages", None) is not None:
        config.packages = [
            item.strip()
            for item in args.packages.replace(";", ",").split(",")
            if item.strip()
        ]
    if getattr(args, "include_patterns", None) is not None:
        config.include_patterns = [
            item.strip()
            for item in args.include_patterns.split(",")
            if item.strip()
        ]
    return config.validate()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=APP_NAME,
        description="TH06 New Classic 资源提取、转换与校验工具",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    _add_config_option(parser)
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    gui = subparsers.add_parser("gui", help="打开图形界面（不带命令时默认启动）")
    _add_config_option(gui)
    gui.add_argument("--game", type=Path, help="启动时预填游戏目录")
    gui.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    gui.set_defaults(handler=_handle_gui)

    run = subparsers.add_parser(
        "run", help="一键执行解包、解码、贴图转换与完整性校验"
    )
    _add_config_option(run)
    run.add_argument("--game", "--game-dir", dest="game_dir", metavar="DIR", help="游戏目录（也可填 th06nc.exe 或 data 目录）")
    run.add_argument("--output", "--output-dir", dest="output_dir", metavar="DIR", help="输出目录；留空=游戏目录旁的 <目录名>-extracted")
    run.add_argument("--handoff-dir", dest="handoff_dir", metavar="DIR", help="可选：另导出平铺原始目录供 thunpack 直接读取（原典会自动附带 th06c.exe）")
    run.add_argument("--executable", metavar="NAME", help="可执行文件名，默认 th06nc.exe")
    run.add_argument("--data-dir", metavar="NAME", help="DAT 所在子目录，默认 data")
    run.add_argument("--packages", metavar="A,B", help="只处理指定资源包，逗号分隔；留空=全部")
    run.add_argument(
        "--include",
        dest="include_patterns",
        metavar="GLOB[,GLOB]",
        help="按需筛选资源，逗号分隔；支持 !排除，例如 '*.ecl,ecldata1.ecl,!bad*'；留空=全部",
    )
    run.add_argument("--layout", choices=("category", "package"), help="资源目录布局：按类型(category)或按资源包(package)")
    run.add_argument("--ffmpeg", dest="ffmpeg_path", metavar="FILE", help="FFmpeg 路径；留空自动检测（仅非 BC 系贴图需要）")
    run.add_argument("--thecl", dest="thecl_path", metavar="FILE", help="thecl.exe 路径；留空自动检测 PATH / THECL_PATH")
    run.add_argument("--thecl-map", dest="thecl_map_path", metavar="FILE", help="thecl 使用的 eclmap；留空生成内置 TH06 名称表")
    run.add_argument("--extract-packages", action=argparse.BooleanOptionalAction, default=None, help="启用/禁用 DAT 解包")
    run.add_argument("--exe-resources", dest="collect_exe_resources", action=argparse.BooleanOptionalAction, default=None, help="启用/禁用 EXE 资源清单")
    run.add_argument("--decode-msgpack", action=argparse.BooleanOptionalAction, default=None, help="启用/禁用 MessagePack 解码")
    run.add_argument("--localization-tables", action=argparse.BooleanOptionalAction, default=None, help="启用/禁用本地化分语言与对照表")
    run.add_argument("--parse-ecl", dest="parse_ecl", action=argparse.BooleanOptionalAction, default=None, help="启用/禁用 ECL 解析")
    run.add_argument("--use-thecl", dest="use_thecl", action=argparse.BooleanOptionalAction, default=None, help="启用/禁用外部 thecl.exe 参考输出")
    run.add_argument("--bgm", dest="convert_bgm", action=argparse.BooleanOptionalAction, default=None, help="启用/禁用 BGM .opus 解密为可播放 .ogg")
    run.add_argument("--embed-bgm-loop-points", dest="embed_bgm_loop_points", action=argparse.BooleanOptionalAction, default=None, help="可选：把 .pos 循环点写入输出 Ogg Opus（LOOPSTART/LOOPEND，换算为 48 kHz 采样点）")
    run.add_argument("--textures", dest="convert_textures", action=argparse.BooleanOptionalAction, default=None, help="启用/禁用 DDS 转 PNG")
    run.add_argument("--skip-existing-textures", action=argparse.BooleanOptionalAction, default=None, help="启用/禁用跳过已有 PNG")
    run.add_argument("--texture-workers", dest="texture_workers", type=int, metavar="N", help="贴图转换线程数：0=自动（默认，最多 3），1=串行关闭多线程")
    run.add_argument("--clean-output", action=argparse.BooleanOptionalAction, default=None, help="运行前清空输出目录（仅限本工具创建的目录）")
    run.add_argument("--dry-run", action="store_true", help="只检查路径和计划，不写文件")
    run.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    run.set_defaults(handler=_handle_run)

    config_parser = subparsers.add_parser("config", help="查看或修改配置文件")
    _add_config_option(config_parser)
    config_sub = config_parser.add_subparsers(dest="config_command", metavar="ACTION")
    config_sub.required = True

    show = config_sub.add_parser("show", help="显示当前生效的配置")
    _add_config_option(show)
    show.add_argument("--json", action="store_true")
    show.set_defaults(handler=_handle_config_show)

    init = config_sub.add_parser("init", help="写入默认配置文件")
    _add_config_option(init)
    init.add_argument("--force", action="store_true", help="覆盖已有配置文件")
    init.set_defaults(handler=_handle_config_init)

    config_path_parser = config_sub.add_parser("path", help="显示配置文件路径")
    _add_config_option(config_path_parser)
    config_path_parser.set_defaults(handler=_handle_config_path)

    set_parser = config_sub.add_parser("set", help="设置配置项：KEY VALUE [KEY VALUE ...]")
    _add_config_option(set_parser)
    set_parser.add_argument("pairs", nargs="+", metavar="KEY VALUE")
    set_parser.set_defaults(handler=_handle_config_set)

    check = subparsers.add_parser("check", help="检查游戏目录、依赖与外部工具")
    _add_config_option(check)
    check.add_argument("--game", "--game-dir", dest="game_dir", type=Path, metavar="DIR", help="要检查的游戏目录")
    check.add_argument("--json", action="store_true")
    check.set_defaults(handler=_handle_check)

    diff = subparsers.add_parser(
        "diff",
        help="不落盘比较两个游戏版本的资源差异（内存中解压与哈希）",
    )
    diff.add_argument("--old", required=True, type=Path, metavar="DIR", help="旧版本游戏目录")
    diff.add_argument("--new", required=True, type=Path, metavar="DIR", help="新版本游戏目录")
    diff.add_argument("--include", dest="include_patterns", metavar="GLOB[,GLOB]", help="只比较匹配的资源 / 外部文件名")
    diff.add_argument("--packages", metavar="A,B", help="只比较指定资源包，逗号分隔")
    diff.add_argument("--metadata-only", action="store_true", help="只比较名称与大小，不解压内容（最快）")
    diff.add_argument("--extract-changed", dest="extract_changed", type=Path, metavar="DIR", help="只把新版本中新增 / 变化的文件提取到该目录")
    diff.add_argument("--png", dest="convert_png", action="store_true", help="提取 DDS 时额外生成 PNG（便于直接查看）")
    diff.add_argument("--report", type=Path, metavar="FILE", help="将完整 JSON 报告写入文件")
    diff.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    diff.set_defaults(handler=_handle_diff)

    return parser


def _handle_gui(args: argparse.Namespace) -> int:
    try:
        from .gui import launch_gui
    except ImportError as error:
        print(f"错误：当前环境缺少 Tkinter，无法启动图形界面（{error}）", file=sys.stderr)
        return 1
    return launch_gui(
        config_path=getattr(args, "config", None),
        game_dir=getattr(args, "game", None),
        smoke_test=getattr(args, "smoke_test", False),
    )


def _handle_run(args: argparse.Namespace) -> int:
    config = load_config(getattr(args, "config", None))
    config = _apply_run_overrides(config, args)
    progress_callback: Callable[[ProgressEvent], None] | None = None
    if not args.json:

        def _print_event(event: ProgressEvent) -> None:
            if event.log:
                print(event.message, flush=True)

        progress_callback = _print_event
    summary = run_pipeline(
        config, progress=progress_callback, dry_run=args.dry_run
    )
    if args.json:
        _print_json(summary)
    else:
        print(_format_summary(summary))
    if summary.get("status") == "issues":
        return 1
    return 0


def _handle_config_show(args: argparse.Namespace) -> int:
    path = getattr(args, "config", None)
    config_path = Path(path).expanduser() if path else default_config_path()
    config = load_config(path)
    if args.json:
        _print_json(config.to_dict())
        return 0
    state = "" if config_path.exists() else "（尚未创建，以下为默认配置）"
    print(f"# 配置文件: {config_path}{state}")
    print(config.to_toml(), end="")
    return 0


def _handle_config_init(args: argparse.Namespace) -> int:
    config_path = default_config_path() if getattr(args, "config", None) is None else Path(args.config).expanduser()
    if config_path.exists() and not args.force:
        print(f"配置文件已存在：{config_path}（使用 --force 覆盖）", file=sys.stderr)
        return 1
    config = load_config(getattr(args, "config", None)) if config_path.exists() else AppConfig().validate()
    save_config(config, config_path)
    print(f"已写入配置文件：{config_path}")
    return 0


def _handle_config_path(args: argparse.Namespace) -> int:
    path = getattr(args, "config", None)
    print(Path(path).expanduser() if path else default_config_path())
    return 0


def _handle_config_set(args: argparse.Namespace) -> int:
    path = getattr(args, "config", None)
    config_path = Path(path).expanduser() if path else default_config_path()
    pairs = args.pairs
    if len(pairs) % 2 != 0:
        raise Th06Error("config set 需要成对的 KEY VALUE，例如: config set game_dir D:/Games/TH06")
    config = load_config(path)
    updated = update_config_values(
        config, [(pairs[index], pairs[index + 1]) for index in range(0, len(pairs), 2)]
    )
    save_config(updated, config_path)
    print(f"已更新配置文件：{config_path}")
    return 0


def _handle_check(args: argparse.Namespace) -> int:
    config = load_config(getattr(args, "config", None))
    if args.game_dir is not None:
        config.game_dir = str(args.game_dir)
    if not config.game_dir.strip():
        raise Th06Error("请提供 --game 或先在配置中设置 game_dir")
    files = discover_game(
        config.game_dir,
        executable=config.executable,
        data_subdir=config.data_dir,
        package_filter=config.packages,
    )
    ffmpeg = resolve_ffmpeg(config.ffmpeg_path)
    thecl = resolve_thecl(config.thecl_path)
    exe_sha256: str | None = None
    exe_size: int | None = None
    known_build: dict[str, str] | None = None
    if files.exe_path is not None and files.exe_path.is_file():
        exe_size = files.exe_path.stat().st_size
        exe_sha256 = sha256_file(files.exe_path)
        known_build = KNOWN_NEW_CLASSIC_BUILDS.get(exe_sha256)
    result = files.to_dict()
    result["ffmpeg"] = str(ffmpeg) if ffmpeg else None
    result["thecl"] = str(thecl) if thecl else None
    result["exe_sha256"] = exe_sha256
    result["exe_size"] = exe_size
    result["known_build"] = dict(known_build) if known_build is not None else None
    result["ready"] = bool(files.ok and files.exe_path is not None)
    if args.json:
        _print_json(result)
    else:
        print(f"游戏目录：{result['game_dir']}")
        print(f"版本：{result.get('edition_label', '未知')}")
        print(f"可执行文件：{result['executable'] or '未找到'}")
        if exe_sha256:
            print(f"EXE SHA-256：{exe_sha256}（{exe_size} 字节）")
            if known_build:
                build_text = (
                    f"Steam build {known_build['build']}"
                    if known_build.get("build")
                    else "无公开 build 号"
                )
                details: list[str] = []
                if known_build.get("notice_date"):
                    details.append(f"公告 {known_build['notice_date']}")
                detail_text = f"（{'，'.join(details)}）" if details else ""
                print(
                    f"已知构建：{build_text} · {known_build['version']}{detail_text}"
                )
            else:
                print("已知构建：未登记（仅记录哈希，可用于版本对比）")
        else:
            print("EXE SHA-256：未找到可执行文件")
        print(f"数据目录：{result['data_dir'] or '未找到'}")
        print(f"PKGL 资源包（{len(result['packages'])}）：{', '.join(result['packages']) or '无'}")
        print(f"FFmpeg：{result['ffmpeg'] or '未找到（仅影响非原生支持的 DDS 格式）'}")
        print(f"thecl.exe：{result['thecl'] or '未找到（仍可用内置 ECL 解析器）'}")
        for warning in result["warnings"]:
            print(f"提示：{warning}")
        print("结论：可以开始处理" if result["ready"] else "结论：尚不能运行完整流程，请按提示修正")
    return 0 if result["ready"] else 1


def _handle_diff(args: argparse.Namespace) -> int:
    packages = [
        item.strip()
        for item in (args.packages or "").replace(";", ",").split(",")
        if item.strip()
    ]
    include_patterns = [
        item.strip()
        for item in (args.include_patterns or "").split(",")
        if item.strip()
    ]
    progress: Callable[[str], None] | None = None
    if not args.json:
        progress = lambda message: print(message, file=sys.stderr, flush=True)
    report = compare_games(
        args.old,
        args.new,
        include_patterns=include_patterns,
        packages=packages,
        metadata_only=args.metadata_only,
        extract_dir=args.extract_changed,
        convert_png=args.convert_png,
        progress=progress,
    )
    if args.report is not None:
        report_path = args.report.expanduser()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        if not args.json:
            print(f"报告已写入：{report_path}", flush=True)
    if args.json:
        _print_json(report)
    else:
        print(format_diff_summary(report))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        if getattr(args, "smoke_test", False):
            args.game = None
            return _handle_gui(args)
        args.command = "gui"
        args.game = None
        args.smoke_test = False
        if not hasattr(args, "config"):
            args.config = None
    elif args.command == "gui" and not hasattr(args, "game"):
        args.game = None
    try:
        handler = args.handler
        return int(handler(args))
    except (Th06Error, OSError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n已中断。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
