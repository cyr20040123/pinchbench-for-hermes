#!/usr/bin/env python3
"""
批量运行 Pinchbench 任务：从 Markdown 的「## Prompt」章节提取提示词，调用 hermes_chat。

用法：
  python hermes_pinchbench.py <任务.md 或 任务目录> <输出根目录>

每个任务在 <输出根目录>/<文件名去 .md>_<MMdd_HHmm>/ 下执行（agent cwd 与日志目录相同）。
若任务 YAML 中含 ``workspace_files``，会在该目录下按 ``path+content`` 或 ``source+dest`` 预置文件（资源默认从当前目录 ``asset`` 或 ``assets`` 读取）。
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from hermes_chat import hermes_chat


def extract_yaml_frontmatter_raw(text: str) -> str | None:
    """返回首个 YAML frontmatter 的正文（不含两侧 ``---``），若无则返回 None。"""
    t = text.lstrip("\ufeff").replace("\r\n", "\n")
    if not t.startswith("---"):
        return None
    m = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", t, flags=re.DOTALL)
    return m.group(1) if m else None


def parse_task_frontmatter(text: str) -> dict[str, Any]:
    """解析任务 Markdown 顶部的 YAML frontmatter 为字典；无 frontmatter 或解析失败时返回空字典。"""
    raw = extract_yaml_frontmatter_raw(text)
    if raw is None:
        return {}
    try:
        import yaml
    except ImportError as e:  # pragma: no cover
        raise ImportError("需要安装 PyYAML：python3 -m pip install PyYAML") from e
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as e:
        raise ValueError("任务文件 YAML frontmatter 无法解析") from e
    return data if isinstance(data, dict) else {}


def _assert_safe_rel_path(p: str, field: str) -> Path:
    rel = Path(p)
    if rel.is_absolute():
        raise ValueError(f"{field} 不得为绝对路径: {p!r}")
    if ".." in rel.parts:
        raise ValueError(f"{field} 不得包含 '..': {p!r}")
    return rel


def resolve_asset_root(cwd: Path | None = None) -> Path:
    """
    资源根目录：优先当前工作目录下的 ``asset``，若不存在则尝试 ``assets``（与本仓库目录名一致）。
    """
    base = (cwd or Path.cwd()).resolve()
    assets = base / "assets"
    if assets.is_dir():
        return assets.resolve()
    assets = base / "asset"
    if not assets.is_dir():
        raise FileNotFoundError(f"资源根目录不存在: {assets}")
    return assets.resolve()


def apply_workspace_files_from_task_markdown(
    workspace: Path,
    task_md_raw: str,
    *,
    asset_root: Path | None = None,
    cwd_for_assets: Path | None = None,
) -> None:
    """
    解析任务文件头部 YAML 的 ``workspace_files``，在已创建的 ``workspace`` 下生成初始文件：

    1. ``path`` + ``content``：将 ``content`` 写入 ``workspace / path``（按需创建父目录）。
    2. ``source`` + ``dest``：将 ``(asset_root 或 resolve_asset_root(cwd_for_assets)) / source``
       文件或目录拷贝到 ``workspace / dest``。

    每条记录须为 ``path+content`` 或 ``source+dest`` 之一，不可混用或缺字段。
    """
    data = parse_task_frontmatter(task_md_raw)
    spec = data.get("workspace_files")
    if spec is None:
        return
    if not isinstance(spec, list):
        raise ValueError("workspace_files 必须是 YAML 列表")

    root = workspace.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    assets = (asset_root or resolve_asset_root(cwd_for_assets)).resolve()

    for idx, item in enumerate(spec):
        if not isinstance(item, dict):
            raise ValueError(f"workspace_files[{idx}] 必须是映射（字典）")
        has_path = "path" in item and item.get("path") is not None
        has_content = "content" in item and item.get("content") is not None
        has_source = "source" in item and item.get("source") is not None
        has_dest = "dest" in item and item.get("dest") is not None

        if has_path and has_content and not (has_source or has_dest):
            rel = _assert_safe_rel_path(str(item["path"]), "path")
            out = root / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            body = item["content"]
            if not isinstance(body, str):
                body = str(body)
            out.write_text(body, encoding="utf-8")
            continue

        if has_source and has_dest and not (has_path or has_content):
            src_rel = _assert_safe_rel_path(str(item["source"]), "source")
            dst_rel = _assert_safe_rel_path(str(item["dest"]), "dest")
            src = (assets / src_rel).resolve()
            dst = (root / dst_rel).resolve()
            try:
                src.relative_to(assets)
            except ValueError as e:
                raise ValueError(f"source 解析后必须位于资源根目录内: {item['source']!r}") from e
            try:
                dst.relative_to(root)
            except ValueError as e:
                raise ValueError(f"dest 解析后必须位于 workspace 内: {item['dest']!r}") from e
            if not src.exists():
                raise FileNotFoundError(f"资源不存在: {src}（workspace_files[{idx}]）")
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
            continue

        raise ValueError(
            f"workspace_files[{idx}] 须为 path+content 或 source+dest，当前键: {sorted(item.keys())}"
        )


def strip_yaml_frontmatter(text: str) -> str:
    """
    剥离开头的 YAML frontmatter（--- ... ---），避免被 Markdown 解析器当成标题/段落。
    """
    t = text.lstrip("\ufeff").replace("\r\n", "\n")
    if not t.startswith("---"):
        return t
    m = re.match(r"^---\s*\n.*?\n---\s*(?:\n|$)", t, flags=re.DOTALL)
    return t[m.end() :] if m else t


def _strip_trailing_newline_then_yaml_rule(text: str) -> str:
    """若正文以换行 + 单独一行的 ``---`` 结尾（常见于误收入 md 分隔线），则反复去掉该后缀。"""
    body = text
    while True:
        if body.endswith("\r\n---"):
            body = body[: -len("\r\n---")]
        elif body.endswith("\n---"):
            body = body[: -len("\n---")]
        else:
            break
        body = body.rstrip("\r\n")
    return body


def extract_prompt_from_markdown(text: str) -> str:
    """
    用 markdown-it-py 解析，取第一个二级标题「Prompt」与下一个二级标题之间的正文。
    代码围栏内的 ``##`` 不会被视为新章节边界。
    """
    try:
        from markdown_it import MarkdownIt
    except ImportError as e:  # pragma: no cover
        raise ImportError(
            "需要安装 markdown-it-py：python3 -m pip install markdown-it-py"
        ) from e

    stripped = strip_yaml_frontmatter(text)
    lines = stripped.splitlines(keepends=True)
    md = MarkdownIt()
    tokens = md.parse(stripped)

    prompt_open_idx = None
    for i, tok in enumerate(tokens):
        if tok.type != "heading_open" or tok.tag != "h2":
            continue
        if i + 1 >= len(tokens) or tokens[i + 1].type != "inline":
            continue
        if tokens[i + 1].content.strip() != "Prompt":
            continue
        prompt_open_idx = i
        break

    if prompt_open_idx is None:
        raise ValueError("未找到「## Prompt」章节（二级标题）")

    inline = tokens[prompt_open_idx + 1]
    if not inline.map:
        raise ValueError("无法定位 Prompt 标题范围")
    start_line = inline.map[1]

    next_h2_line = None
    for j in range(prompt_open_idx + 3, len(tokens)):
        t = tokens[j]
        if t.type == "heading_open" and t.tag == "h2" and t.map:
            next_h2_line = t.map[0]
            break

    end_line = next_h2_line if next_h2_line is not None else len(lines)
    body = "".join(lines[start_line:end_line]).strip()
    body = _strip_trailing_newline_then_yaml_rule(body)
    if not body:
        raise ValueError("「## Prompt」章节为空")
    return body


def collect_task_md_files(path: Path) -> list[Path]:
    p = path.expanduser().resolve()
    if p.is_file():
        if p.suffix.lower() != ".md":
            raise ValueError(f"不是 Markdown 文件: {p}")
        return [p]
    if p.is_dir():
        files = sorted(p.glob("*.md"))
        if not files:
            raise ValueError(f"目录中没有任何 .md 文件: {p}")
        return files
    raise ValueError(f"路径不存在: {p}")


def run_dir_name(stem: str, when: datetime, *, with_seconds: bool = False) -> str:
    fmt = "%m%d_%H%M%S" if with_seconds else "%m%d_%H%M"
    return f"{stem}_{when.strftime(fmt)}"


def allocate_run_dir(out_root: Path, stem: str, when: datetime) -> Path:
    """优先使用 MMdd_HHmm；若目录已存在则改用 MMdd_HHmmss，避免同分钟重复运行覆盖。"""
    name = run_dir_name(stem, when, with_seconds=False)
    sub = out_root / name
    if sub.exists():
        name = run_dir_name(stem, when, with_seconds=True)
        sub = out_root / name
    return sub


def main() -> int:
    parser = argparse.ArgumentParser(
        description="从任务描述 .md 提取 ## Prompt，逐个调用 hermes_chat；工作目录与日志均在子目录下。"
    )
    parser.add_argument(
        "task",
        type=Path,
        help="单个任务描述 .md 文件，或包含多个 .md 的目录",
    )
    parser.add_argument(
        "output_dir",
        type=Path,
        help="输出根目录（其下为每个任务的运行子目录）",
    )
    parser.add_argument(
        "-t",
        "--timeout",
        type=float,
        default=600.0,
        help="单次 hermes 子进程超时秒数（默认 600）",
    )
    parser.add_argument(
        "--tee",
        action="store_true",
        help="hermes 输出同时打印终端并写入临时日志（传给 hermes_chat）",
    )
    parser.add_argument(
        "--asset-root",
        type=Path,
        default=None,
        help="source→dest 拷贝时的资源根目录（默认：当前目录下 asset，若无则 assets）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅打印提示词，不运行 hermes_chat",
    )
    args = parser.parse_args()

    out_root = args.output_dir.expanduser().resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    try:
        md_files = collect_task_md_files(args.task)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2

    exit_code = 0
    i = 0
    for md_path in md_files:
        stem = md_path.stem
        when = datetime.now()
        sub = allocate_run_dir(out_root, stem, when)
        sub.mkdir(parents=True, exist_ok=True)

        try:
            raw = md_path.read_text(encoding="utf-8")
            apply_workspace_files_from_task_markdown(
                sub,
                raw,
                asset_root=args.asset_root,
                cwd_for_assets=Path.cwd(),
            )
            prompt = extract_prompt_from_markdown(raw)
        except (
            OSError,
            UnicodeError,
            ValueError,
            FileNotFoundError,
            ImportError,
        ) as e:
            print(f"[跳过] {md_path}: {e}", file=sys.stderr)
            exit_code = 1
            continue

        i += 1
        print(f"\n[任务 {i}]: {md_path}")
        print(f"[运行目录] {sub}")

        if (args.dry_run):
            print(f"[提示词] {prompt}")
            continue

        try:
            r = hermes_chat(
                prompt=prompt,
                timeout=args.timeout,
                cwd=sub,
                base_dir=sub,
                tee_output=args.tee,
            )
        except Exception as e:
            print(f"[失败] {md_path}: {e}", file=sys.stderr)
            exit_code = 1
            continue

        print(f"chat_id={r.chat_id} returncode={r.returncode}")
        print(f"temp={r.temp_output_path}")
        print(f"output={r.output_path}")
        if r.returncode != 0:
            exit_code = 1
            if r.returncode == 124:
                print("注意：子进程已超时，输出可能不完整", file=sys.stderr)

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

# sample usage:
# python3 hermes_pinchbench.py selected_tasks/task_polymarket_briefing.md ./pinchbench_runs
# python3 hermes_pinchbench.py selected_tasks ./pinchbench_runs --tee

