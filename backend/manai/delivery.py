"""Package the comparison page and build a delivery manifest."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import zipfile


REPO = Path(__file__).resolve().parents[2]
TEXT_SUFFIXES = {".html", ".htm", ".json", ".js", ".css"}
KNOWN_SUFFIXES = (".mp4", ".png", ".jpg", ".jpeg", ".webp", ".json", ".html", ".md", ".txt", ".cmd")
STATUSES = {"adopted", "rejected", "kept"}
CATEGORIES = {"创作择优", "技术不达标", "重复"}
STATUS_LABELS = {"adopted": "采用", "rejected": "退回", "kept": "备选"}
ATTR_RE = re.compile(r"""(?:src|href|poster)\s*=\s*["']([^"']+)["']""", re.I)
QUOTED_RE = re.compile(
    r""""([^"\\\n]{1,300}?\.(?:mp4|png|jpg|jpeg|webp|json|html|md|txt|cmd))"|'([^'\\\n]{1,300}?\.(?:mp4|png|jpg|jpeg|webp|json|html|md|txt|cmd))'""",
    re.I,
)
SECRET_RE = re.compile(r"//[^@/\s]+@")


class DeliveryError(ValueError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _candidates(text: str):
    seen = set()
    for match in ATTR_RE.finditer(text):
        seen.add(match.group(1))
    for match in QUOTED_RE.finditer(text):
        seen.add(match.group(1) or match.group(2))
    for value in seen:
        if value:
            yield value


def _usable(value: str) -> bool:
    if not value or value.startswith("/") or "://" in value or value.startswith("data:"):
        return False
    if any(ch in value for ch in "<>{}[]$*()|'\"`+"):
        return False
    return True


def validate_decisions(data) -> list[dict]:
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("decisions"), list):
        raise DeliveryError("decisions.json 必须是 {\"version\": 1, \"decisions\": [...]}")
    items, seen = [], set()
    for index, item in enumerate(data["decisions"], 1):
        if not isinstance(item, dict):
            raise DeliveryError(f"第 {index} 条候选记录不是对象")
        candidate = item.get("candidate")
        if not isinstance(candidate, str) or not candidate.strip():
            raise DeliveryError(f"第 {index} 条候选记录缺少 candidate")
        if candidate in seen:
            raise DeliveryError(f"候选重复：{candidate}")
        seen.add(candidate)
        status = item.get("status")
        if status not in STATUSES:
            raise DeliveryError(f"{candidate} 的 status 无效：{status!r}")
        category = item.get("category") or ""
        if category and category not in CATEGORIES:
            raise DeliveryError(f"{candidate} 的 category 无效：{category!r}")
        reason = item.get("reason") or ""
        if status in ("rejected", "kept"):
            if not category:
                raise DeliveryError(f"{candidate} 为 {status}，必须给出 category")
            if not isinstance(reason, str) or not reason.strip():
                raise DeliveryError(f"{candidate} 为 {status}，必须给出 reason")
        shot = item.get("shot")
        if not isinstance(shot, int) or isinstance(shot, bool) or shot < 1:
            raise DeliveryError(f"{candidate} 的 shot 必须为正整数")
        items.append({
            "candidate": candidate,
            "film": str(item.get("film") or ""),
            "shot": shot,
            "status": status,
            "category": category,
            "reason": reason.strip() if isinstance(reason, str) else "",
            "reviewer": str(item.get("reviewer") or ""),
            "date": str(item.get("date") or ""),
        })
    return items


def render_decisions_html(decisions: list[dict]) -> str:
    rows = []
    for item in decisions:
        cells = [
            item["candidate"], item["film"], str(item["shot"]),
            STATUS_LABELS[item["status"]], item["category"] or "—",
            item["reason"] or "—", item["reviewer"] or "—", item["date"] or "—",
        ]
        rows.append("<tr>" + "".join(f"<td>{html.escape(cell)}</td>" for cell in cells) + "</tr>")
    head = "".join(f"<th>{html.escape(name)}</th>" for name in
                   ("候选", "成片", "镜头", "状态", "类别", "原因", "评审", "日期"))
    return (
        '<section class="panel" id="decisions">'
        "<h2>候选取舍记录</h2>"
        '<p>记录每条候选的采用、备选与退回原因；原始评分与历史记录不改写。</p>'
        '<table style="width:100%;border-collapse:collapse;font-size:13px">'
        f"<thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table></section>"
    )


def _resolve_input(value: Path, root: Path) -> Path:
    if value.is_absolute():
        return value.resolve()
    if value.exists():
        return value.resolve()
    return (root / value).resolve()


def _batch_dir(path: Path, runs: Path) -> Path | None:
    for parent in path.parents:
        if parent.name.startswith("p22-studio-") and parent.parent == runs:
            return parent
        if parent in (runs, runs.parent):
            break
    return None


def _collect(source: Path, reviews: Path, pm: Path, root: Path) -> tuple[list[Path], list[str]]:
    selected: dict[Path, None] = {}
    runs = (root / "backend/runs").resolve()

    def add(path: Path):
        if path.is_file():
            selected[path.resolve()] = None

    for name in ("index.html", "evidence.json", "projects.json", "decisions.json"):
        add(source / name)
    for folder in (source / "ui", source / "studio"):
        if folder.is_dir():
            for path in sorted(folder.rglob("*")):
                add(path)
    for name in ("technical-summary.json",):
        add(reviews / name)
    if reviews.is_dir():
        for path in sorted(reviews.glob("*.html")):
            add(path)
    if pm:
        for name in ("index.html", "ratings.json"):
            add(pm / name)
        frames = pm / "frames"
        if frames.is_dir():
            for path in sorted(frames.rglob("*")):
                add(path)

    missing: list[str] = []
    scanned: set[Path] = set()

    def resolve_target(path: Path, cleaned: str) -> Path | None:
        bases = [path.parent, source, reviews, root / "backend/runs", root]
        for parent in path.parents:
            if parent.name.startswith("p22-studio-") and parent.parent in (runs, reviews):
                bases.insert(0, runs / parent.name)
                break
            if parent in (runs, reviews, root):
                break
        for base in bases:
            target = (base / cleaned).resolve()
            if target.is_file() and target.is_relative_to(root):
                return target
        return None

    changed = True
    while changed:
        changed = False
        for path in sorted(selected):
            if path in scanned or path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            scanned.add(path)
            try:
                text = path.read_text(encoding="utf-8-sig", errors="ignore")
            except OSError:
                continue
            for candidate in _candidates(text):
                if not _usable(candidate):
                    continue
                cleaned = candidate.split("#")[0].split("?")[0].strip()
                if not cleaned:
                    continue
                target = resolve_target(path, cleaned)
                if target is not None:
                    if target not in selected:
                        selected[target] = None
                        changed = True
                    batch = _batch_dir(target, runs)
                    if batch:
                        for extra in batch.iterdir():
                            if extra.is_file() and extra.suffix.lower() in {".json", ".png", ".txt"}:
                                if extra.resolve() not in selected:
                                    selected[extra.resolve()] = None
                                    changed = True
                        task = target.parent
                        if task != batch and task.parent == batch:
                            for name in ("job.json", "report.json", "result.png", "performance.json"):
                                extra = task / name
                                if extra.is_file() and extra.resolve() not in selected:
                                    selected[extra.resolve()] = None
                                    changed = True
                elif cleaned.lower().endswith(KNOWN_SUFFIXES) and "/" in cleaned:
                    rel = path.relative_to(root).as_posix()
                    entry = f"{rel} -> {cleaned}"
                    if entry not in missing:
                        missing.append(entry)
            if path.name == "technical-summary.json":
                try:
                    summary = read_json(path)
                except (OSError, ValueError):
                    continue
                for batch in (summary.get("batches") or {}).values():
                    serial = batch.get("serial") if isinstance(batch, dict) else None
                    if not serial:
                        continue
                    for key in ("file", "production", "media"):
                        name = batch.get(key)
                        if name:
                            target = (runs / serial / name).resolve()
                            if target.is_file() and target not in selected:
                                selected[target] = None
                                changed = True
    return sorted(selected), missing


def package(source: Path, reviews: Path, out: Path, *, root: Path = REPO,
            pm: Path | None = None, archive: bool = False) -> dict:
    root = root.resolve()
    source = _resolve_input(source, root)
    reviews = _resolve_input(reviews, root)
    pm = _resolve_input(pm, root) if pm else (source.parent / "p22-pm")
    out = out.resolve()
    for path, label in ((source, "源目录"), (reviews, "评分目录"), (pm, "初次验收目录")):
        if not path.is_relative_to(root):
            raise DeliveryError(f"{label}必须位于仓库根目录内：{path}")
    if not (source / "index.html").is_file():
        raise DeliveryError(f"找不到对照页：{source / 'index.html'}")
    if out.exists() and any(out.iterdir()):
        raise DeliveryError(f"输出目录已存在且非空：{out}")
    if out.is_relative_to(source):
        raise DeliveryError("输出目录不能位于源目录内")

    source_rel = source.relative_to(root).as_posix()
    entry = f"{source_rel}/index.html"
    files, missing = _collect(source, reviews, pm if pm.is_dir() else None, root)
    if missing:
        raise DeliveryError("缺少被引用的文件：\n" + "\n".join(missing))

    decisions = []
    decisions_file = source / "decisions.json"
    if decisions_file.is_file():
        decisions = validate_decisions(read_json(decisions_file))

    out.mkdir(parents=True, exist_ok=True)
    for path in files:
        rel = path.relative_to(root)
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)

    page = out / entry
    if decisions and page.is_file():
        text = page.read_text(encoding="utf8")
        section = render_decisions_html(decisions)
        if "</main>" in text:
            text = text.replace("</main>", section + "\n</main>", 1)
        else:
            text += section
        page.write_text(text, encoding="utf8")

    launcher = out / "打开对照页.cmd"
    launcher_entry = entry.replace("/", "\\")
    launcher.write_text(
        f'@echo off\r\nstart "" "%~dp0{launcher_entry}"\r\n',
        encoding="utf-8",
    )

    records = []
    for path in sorted(p for p in out.rglob("*") if p.is_file() and p.name != "manifest.json"):
        records.append({
            "path": path.relative_to(out).as_posix(),
            "size": path.stat().st_size,
            "sha256": sha256(path),
        })
    manifest = {
        "version": 1,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "entry": entry,
        "launcher": "打开对照页.cmd",
        "files": records,
        "counts": {
            "files": len(records),
            "bytes": sum(item["size"] for item in records),
            "videos": sum(1 for item in records if item["path"].endswith(".mp4")),
            "images": sum(1 for item in records if item["path"].lower().endswith((".png", ".jpg", ".jpeg", ".webp"))),
            "projects": len((read_json(source / "projects.json").get("list") or []))
            if (source / "projects.json").is_file() else 0,
            "films": len(read_json(source / "evidence.json").get("films") or [])
            if (source / "evidence.json").is_file() else 0,
            "decisions": len(decisions),
        },
        "decisions": {"file": f"{source_rel}/decisions.json" if decisions else None, "count": len(decisions)},
        "missing": [],
        "zip": None,
    }
    manifest_path = out / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")
    if archive:
        archive_path = out.with_name(out.name + ".zip")
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(p for p in out.rglob("*") if p.is_file()):
                zf.write(path, path.relative_to(out).as_posix())
        manifest["zip"] = {
            "path": archive_path.name,
            "size": archive_path.stat().st_size,
            "sha256": sha256(archive_path),
        }
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")
    return manifest


def _run(command: list[str], cwd: Path | None = None) -> str | None:
    try:
        result = subprocess.run(command, cwd=cwd, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode:
        return None
    return (result.stdout or result.stderr).strip() or None


def _first_line(text: str | None) -> str | None:
    return text.splitlines()[0].strip() if text else None


def _chrome() -> dict:
    candidates = [
        os.environ.get("CHROME_PATH"),
        shutil.which("chrome"),
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for value in candidates:
        if value and Path(value).is_file():
            version = _first_line(_run([str(value), "--version"]))
            return {"path": str(value), "version": version}
    return {"path": None, "version": None}


def _ffmpeg() -> dict:
    binary = os.environ.get("MANAI_FFMPEG") or shutil.which("ffmpeg")
    if not binary:
        try:
            from .media import ffmpeg as resolve
            binary = resolve()
        except Exception:
            binary = None
    if not binary:
        return {"path": None, "version": None}
    return {"path": str(binary), "version": _first_line(_run([str(binary), "-version"]))}


def _package_version(name: str) -> str | None:
    try:
        from importlib import metadata
        return metadata.version(name)
    except Exception:
        return None


def _commit_info(root: Path) -> dict:
    head = _run(["git", "rev-parse", "HEAD"], root)
    branch = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], root)
    remote = _run(["git", "remote", "get-url", "origin"], root)
    if remote:
        remote = SECRET_RE.sub("//", remote)
    try:
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=root, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        dirty = None
    else:
        dirty = bool(status.stdout.strip()) if status.returncode == 0 else None
    return {
        "head": head,
        "branch": branch,
        "remote": remote,
        "dirty": dirty,
    }


def build_manifest(out: Path, *, root: Path = REPO) -> dict:
    root = root.resolve()
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    images = []
    for name in ("anime", "cards", "film", "keyart"):
        path = root / "frontend/src/studio/art" / f"{name}.png"
        images.append({
            "name": name,
            "path": path.relative_to(root).as_posix(),
            "exists": path.is_file(),
            "size": path.stat().st_size if path.is_file() else None,
            "sha256": sha256(path) if path.is_file() else None,
        })
    weights_path = root / "backend/models/weights.json"
    weights = []
    if weights_path.is_file():
        for name, meta in read_json(weights_path).items():
            weights.append({
                "name": name,
                "size": meta.get("size"),
                "sha256": meta.get("sha256"),
                "parts": len(meta.get("parts") or []),
            })
    model_dir = Path(os.environ.get("MANAI_MODELS") or (root / "backend/models"))
    for item in weights:
        local = model_dir / "diffusion_models" / item["name"]
        item["local_path"] = str(local)
        item["local_exists"] = local.is_file()
        item["local_size_matches"] = local.is_file() and local.stat().st_size == item["size"]
    frontend_pkg = read_json(root / "frontend/package.json")
    manifest = {
        "version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": _commit_info(root),
        "images": images,
        "models": {"manifest": "backend/models/weights.json", "weights": weights, "model_dir": str(model_dir)},
        "runtime": {
            "python": platform.python_version(),
            "node": _first_line(_run(["node", "--version"])),
            "npm": _first_line(_run([shutil.which("npm") or shutil.which("npm.cmd") or "npm", "--version"])),
            "ffmpeg": _ffmpeg(),
            "chrome": _chrome(),
            "packages": {
                "playwright": _package_version("playwright"),
                "av": _package_version("av"),
                "pillow": _package_version("pillow"),
            },
            "node_dependencies": {
                **(frontend_pkg.get("dependencies") or {}),
                **(frontend_pkg.get("devDependencies") or {}),
            },
        },
        "paths": {
            "MANAI_MODELS": os.environ.get("MANAI_MODELS"),
            "MANAI_COMFYUI": os.environ.get("MANAI_COMFYUI"),
            "MANAI_FFMPEG": os.environ.get("MANAI_FFMPEG"),
            "MANAI_MOTION_MODEL": os.environ.get("MANAI_MOTION_MODEL"),
            "MANAI_FONT": os.environ.get("MANAI_FONT"),
        },
    }
    (out / "delivery-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")
    lines = [
        "# 交付清单",
        "",
        f"- 生成时间：{manifest['generated_at']}",
        f"- 提交：`{manifest['commit']['head']}`（{manifest['commit']['branch']}，工作树{'有改动' if manifest['commit']['dirty'] else '干净'}）",
        f"- 远端：{manifest['commit']['remote'] or '未配置'}",
        "",
        "## 前端四张图",
        "",
        "| 文件 | 大小 | SHA-256 |",
        "| --- | ---: | --- |",
    ]
    for item in images:
        lines.append(f"| `{item['path']}` | {item['size']} | `{item['sha256']}` |")
    lines += ["", "## 模型权重", "", "| 模型 | 大小 | SHA-256 | 本机存在 |", "| --- | ---: | --- | --- |"]
    for item in weights:
        lines.append(f"| `{item['name']}` | {item['size']} | `{item['sha256']}` | {'是' if item['local_exists'] else '否'} |")
    runtime = manifest["runtime"]
    lines += [
        "", "## 运行库", "",
        f"- Python：{runtime['python']}",
        f"- Node：{runtime['node']}",
        f"- npm：{runtime['npm']}",
        f"- FFmpeg：{runtime['ffmpeg']['version']}",
        f"- Chrome：{runtime['chrome']['version']}",
        f"- playwright：{runtime['packages']['playwright']}，av：{runtime['packages']['av']}，pillow：{runtime['packages']['pillow']}",
        "", "## 路径配置", "",
    ]
    for key, value in manifest["paths"].items():
        lines.append(f"- {key}：{value or '未设置'}")
    (out / "DELIVERY.md").write_text("\n".join(lines) + "\n", encoding="utf8")
    return manifest


def run(args) -> int:
    if args.delivery_command == "package":
        manifest = package(
            source=args.source, reviews=args.reviews, out=args.out,
            root=args.root, pm=args.pm, archive=args.zip,
        )
        counts = manifest["counts"]
        print(f"交付包：{args.out.resolve()}（{counts['files']} 个文件，{counts['bytes']} 字节）")
        if manifest.get("zip"):
            print(f"压缩包：{manifest['zip']['path']} SHA-256 {manifest['zip']['sha256']}")
        return 0
    if args.delivery_command == "manifest":
        manifest = build_manifest(args.out, root=args.root)
        print(f"交付清单：{args.out.resolve()}（commit {manifest['commit']['head']}）")
        return 0
    raise DeliveryError("未知的 delivery 子命令")
