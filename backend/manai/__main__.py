"""命令行入口。python -m manai --help"""
import argparse
import json
from pathlib import Path
import secrets
import sys

from .comfy import Comfy, resolve_models
from .graphs import STAGES, STYLES, settings
from .media import check_encoder, ffmpeg
from .metrics import read_mib
from .pipeline import execute, new_run, plan


class CommandParser(argparse.ArgumentParser):
    def error(self, message):
        if sys.argv[1:2] == ["backup"]:
            message = f"备份参数错误，请用 python -m manai backup --help 核对子命令和必填参数：{message}"
        super().error(message)


def cli():
    parser = CommandParser(description="漫AI · 本地单镜生成验证")
    commands = parser.add_subparsers(dest="command", required=True)
    offline = commands.add_parser("plan", help="离线导出提示词和三份 API 工作流")
    check = commands.add_parser("check", help="检查编码器、显存采样、节点和模型")
    run = commands.add_parser("run", help="新建任务并生成三份产物")
    redo = commands.add_parser("redo", help="重做指定阶段与其下游")
    video = commands.add_parser("video", help="从工作台的横版分镜生成 5 秒本地视频")
    video.add_argument("source", type=Path, help="已完成的分镜任务目录，内含 job.json 和 result.png")
    video.add_argument("--model", choices=("h3", "wan"), default="h3",
                       help="默认用 MiniMax H3，指定 wan 可用 Wan 2.2 快速预览")
    video.add_argument("--comfy", type=Path, help="ComfyUI 目录，缺省读取 MANAI_COMFYUI")
    video.add_argument("--check", action="store_true", help="仅检查输入与推理环境，不采样")
    backup = commands.add_parser("backup", help="完整备份")
    backup_sub = backup.add_subparsers(dest="backup_command", required=True)
    create = backup_sub.add_parser("create", help="创建并演练恢复完整备份")
    create.add_argument("--library", type=Path, required=True, help="工作台导出的项目库 ZIP")
    create.add_argument("--delivery", type=Path, required=True, help="交付包目录")
    create.add_argument("--storage", type=Path, required=True, help="仓库外的独立存储目录")
    verify = backup_sub.add_parser("verify", help="校验完整备份")
    verify.add_argument("version", type=Path, help="成功版本目录")
    restore = backup_sub.add_parser("restore", help="隔离恢复完整备份")
    restore.add_argument("version", type=Path, help="要恢复的成功版本目录")
    restore.add_argument("--out", type=Path, required=True, help="新目录或已有的空目录")
    listing = backup_sub.add_parser("list", help="列出成功版本")
    listing.add_argument("--storage", type=Path, required=True, help="仓库外的独立存储目录")
    delivery = commands.add_parser("delivery", help="打包对照页、评分与引用素材，生成交付清单")
    delivery_sub = delivery.add_subparsers(dest="delivery_command", required=True)
    pack = delivery_sub.add_parser("package", help="生成可离线迁移的交付包")
    pack.add_argument("--source", type=Path, required=True, help="对照页目录，如 backend/runs/story-polish")
    pack.add_argument("--reviews", type=Path, required=True, help="评分目录，如 backend/runs/p22-reviews")
    pack.add_argument("--pm", type=Path, help="初次验收页目录，默认取 source 同级的 p22-pm")
    pack.add_argument("--out", type=Path, required=True, help="输出目录，必须不存在或为空")
    pack.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2], help="仓库根目录")
    pack.add_argument("--zip", action="store_true", help="同时生成同名 zip 并记录 SHA-256")
    deliver = delivery_sub.add_parser("manifest", help="生成代码、模型与运行库清单")
    deliver.add_argument("--out", type=Path, required=True, help="清单输出目录")
    deliver.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2], help="仓库根目录")
    for p in (offline, run):
        source = p.add_mutually_exclusive_group(required=True)
        source.add_argument("--story", help="一段单镜剧情")
        source.add_argument("--file", type=Path, help="UTF-8 剧情文件")
        p.add_argument("--style", choices=STYLES, default="film")
        p.add_argument("--character", default="", help="主角定妆描述")
        p.add_argument("--motion", default="", help="动作及镜头调度")
        p.add_argument("--width", type=int, default=640)
        p.add_argument("--height", type=int, default=352)
        p.add_argument("--steps", type=int, default=20, help="视频采样步数")
        p.add_argument("--seed", type=int, default=None)
        p.add_argument("--output", type=Path, default=Path("plan" if p is offline else "runs"))
    for p in (run, redo, check):
        p.add_argument("--port", type=int, default=8188, help="本机 ComfyUI 端口")
        p.add_argument("--gpu", type=int, default=0, help="nvidia-smi 采样卡号")
    for p in (run, redo):
        p.add_argument("--retries", type=int, choices=range(4), default=0,
                       help="每阶段自动重试次数，默认 0")
        p.add_argument("--timeout", type=int, default=7200, help="单阶段轮询超时秒数")
    redo.add_argument("directory", type=Path, help="含 report.json 的任务目录")
    redo.add_argument("--from", dest="stage", choices=STAGES, required=True)
    args = parser.parse_args()
    if not 1 <= getattr(args, "port", 8188) <= 65535 or getattr(args, "gpu", 0) < 0:
        parser.error("请检查端口或显卡编号")
    if getattr(args, "timeout", 1) < 1:
        parser.error("超时秒数必须为正数")
    return args


def check_environment(api: Comfy, gpu: int):
    ok = True
    try:
        check_encoder()
        print("FFmpeg 已验证 libx264", ffmpeg())
    except Exception as exc:
        print("编码器异常", exc)
        ok = False
    mib = read_mib(gpu)
    if mib is None:
        print("无法取得整卡显存，请检查 nvidia-smi 及 --gpu 参数")
        ok = False
    else:
        print(f"GPU {gpu} 当前占用 {mib} MiB")
    try:
        models = resolve_models(settings("预检", "film", 0), api.get("/object_info"))
        print("节点和 6 个模型名称均已找到")
        for name in models.values():
            print(" ", name)
    except Exception as exc:
        print("ComfyUI 预检失败", exc)
        ok = False
    return 0 if ok else 1


def main() -> int:
    args = cli()
    if args.command == "backup":
        from . import backup
        if args.backup_command == "create":
            print("完整备份已验证", backup.create(args.library, args.delivery, args.storage))
        elif args.backup_command == "verify":
            print("校验通过", backup.verify(args.version)["version"])
        elif args.backup_command == "restore":
            print("已隔离恢复", backup.restore(args.version, args.out))
        else:
            print(backup.list_versions(args.storage))
        return 0
    if args.command == "delivery":
        from .delivery import run as delivery_run
        return delivery_run(args)
    if args.command == "video":
        if not (args.source / "job.json").is_file():
            raise ValueError("请选择包含 job.json 的工作台分镜任务目录")
        from . import embedded_probe, h3_probe
        runner, flag = (h3_probe, "--source") if args.model == "h3" else (embedded_probe, "--quality-from")
        options = [flag, str(args.source.resolve())]
        if args.comfy:
            options.extend(["--comfy", str(args.comfy)])
        if args.check:
            options.append("--check")
        print("本地视频模型", args.model, flush=True)
        runner.main(options)
        return 0
    if args.command in ("plan", "run"):
        story = args.file.read_text("utf-8-sig") if args.file else args.story
        spec = settings(story, args.style, secrets.randbits(32) if args.seed is None else args.seed,
                        width=args.width, height=args.height, steps=args.steps,
                        character=args.character, motion=args.motion)
        if args.command == "plan":
            plan(spec, args.output)
            print("已导出离线工作流，未提交推理", args.output.resolve())
            return 0
        root, start = new_run(spec, args.output), STAGES[0]
    elif args.command == "check":
        return check_environment(Comfy(args.port), args.gpu)
    else:
        root, start = args.directory, args.stage
    print("任务目录", root.resolve(), flush=True)
    if read_mib(args.gpu) is None:
        print("提示：显存采样不可用，本次缺失值将记为 null", file=sys.stderr)
    report = execute(root, start, Comfy(args.port), args.gpu, args.retries, args.timeout)
    print("成片", (root / report["selected"]["video"]).resolve())
    print(json.dumps(report["summary"], indent=2))
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("已停止本地等待，请检查 ComfyUI 队列")
    except Exception as error:
        sys.exit(f"未完成 · {error}")
