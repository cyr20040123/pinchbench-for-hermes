#!/usr/bin/env python3
"""
批量运行 Pinchbench 任务：从 Markdown 的「## Prompt」章节提取提示词，调用 hermes_chat；
每个任务结束后通过 opencode_chat 做评分（cwd 为运行本脚本时的当前工作目录）。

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
        body = body.rstrip("\r\n")
        if body.endswith("\r\n---"):
            body = body[: -len("\r\n---")]
        elif body.endswith("\n---"):
            body = body[: -len("\n---")]
        else:
            break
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


_SCORE_LINE_RE = re.compile(
    r"TASK_SCORE\s*=\s*(-?[\d.]+)\s*,\s*FULL_SCORE\s*=\s*(-?[\d.]+)",
    re.IGNORECASE,
)


def parse_task_score_from_opencode_output(text: str) -> tuple[float | None, float | None]:
    """从 opencode 输出中自末行向上查找 ``TASK_SCORE=..., FULL_SCORE=...``。"""
    for line in reversed(text.strip().splitlines()):
        line_st = line.strip()
        if not line_st:
            continue
        m = _SCORE_LINE_RE.search(line_st)
        if m:
            try:
                return float(m.group(1)), float(m.group(2))
            except ValueError:
                return None, None
    return None, None


def opencode_evaluation(
    task_description_file: Path | str,
    task_output_dir: Path | str,
    *,
    hermes_chat_id: str,
    timeout: float | None = 600.0,
    tee: bool = False,
) -> tuple[float | None, float | None, Any]:
    """
    使用 ``opencode_chat`` 调用 opencode 评分；``cwd`` 为当前进程工作目录（运行 ``hermes_pinchbench.py`` 时的目录）。
    ``task_description_file``、``task_output_dir`` 以绝对路径写入评判提示词。
    评判输出写入 ``task_output_dir / f"{hermes_chat_id}_opencode_eval.txt"``。
    """
    from opencode_chat import opencode_chat

    desc_abs = str(Path(task_description_file).expanduser().resolve())
    out_abs = str(Path(task_output_dir).expanduser().resolve())
    judge_prompt_cn = (
        "请参考位于 \"<task_description_file>\" 的AI Agent任务描述以及评分标准。"
        "AI Agent的运行结果位于目录 \"<task_output_dir>\" 中。"
        "请根据评分标准，准确评价AI Agent的运行输出结果。"
        "如果任务描述及评分标准 md 文件中包含带有代码段的 \"Automated Checks\" 章节，"
        "请从中提取评价代码并运行获得结果。"
        "请谨记在输出的最后一行加上 \"TASK_SCORE=score, FULL_SCORE=full_score\"。"
    )
    judge_prompt = (
        judge_prompt_cn.replace("<task_description_file>", desc_abs).replace(
            "<task_output_dir>", out_abs
        )
    )
    eval_out = Path(task_output_dir).expanduser().resolve() / f"{hermes_chat_id}_opencode_eval.txt"
    result = opencode_chat(
        prompt=judge_prompt,
        cwd=Path.cwd().resolve(),
        output=str(eval_out),
        timeout=timeout,
        tee=tee,
    )
    task_score, full_score = parse_task_score_from_opencode_output(result.complete_response)
    return task_score, full_score, result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="从任务描述 .md 提取 ## Prompt，逐个调用 hermes_chat；"
        "每任务完成后用 opencode_chat 评分（cwd 为运行本脚本时的当前工作目录）。"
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
        help="hermes 与 opencode 评分输出同时打印终端并写入对应日志文件",
    )
    parser.add_argument(
        "--asset-root",
        type=Path,
        default=None,
        help="source→dest 拷贝时的资源根目录（默认：当前目录下 assets，若无则 asset）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅打印提示词，不运行 hermes_chat",
    )
    parser.add_argument(
        "--skip-eval",
        action="store_true",
        help="跳过 opencode 评分环节",
    )
    parser.add_argument(
        "--opencode-timeout",
        type=float,
        default=600.0,
        metavar="SEC",
        help="单次 opencode 评分子进程超时秒数（默认 600）",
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
    score_rows: list[tuple[float, float]] = []
    hermes_runs = 0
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

        hermes_runs += 1
        if not args.skip_eval:
            print("[评分] 调用 opencode …")
            try:
                task_score, full_score, ocr = opencode_evaluation(
                    md_path.resolve(),
                    sub,
                    hermes_chat_id=r.chat_id,
                    timeout=args.opencode_timeout,
                    tee=args.tee,
                )
            except Exception as e:
                print(f"[评分失败] {md_path}: {e}", file=sys.stderr)
                exit_code = 1
                continue
            print(f"[评分] opencode chat_id={ocr.chat_id} returncode={ocr.returncode}")
            print(f"[评分] 输出文件={ocr.output_path}")
            if ocr.returncode != 0:
                exit_code = 1
                if ocr.returncode == 124:
                    print("注意：opencode 子进程已超时，评分输出可能不完整", file=sys.stderr)
            if task_score is not None and full_score is not None:
                score_rows.append((task_score, full_score))
                print(f"[评分] TASK_SCORE={task_score} FULL_SCORE={full_score}")
            else:
                print(
                    "[评分] 未能从 opencode 输出中解析 TASK_SCORE=..., FULL_SCORE=...",
                    file=sys.stderr,
                )
                exit_code = 1

    if not args.skip_eval and score_rows:
        total_s = sum(s for s, _ in score_rows)
        total_f = sum(f for _, f in score_rows)
        print(f"\n[本批评分汇总] 总分 {total_s:g} / 满分 {total_f:g}")
        if hermes_runs > len(score_rows):
            print(
                f"[本批评分汇总] 提示：共 {hermes_runs} 次 hermes 运行，"
                f"仅 {len(score_rows)} 次解析到有效分数。",
                file=sys.stderr,
            )
    elif not args.skip_eval and hermes_runs > 0:
        print(
            "\n[本批评分汇总] 未能汇总：没有任何任务解析到 TASK_SCORE / FULL_SCORE。",
            file=sys.stderr,
        )

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

# sample usage:
# python3 hermes_pinchbench.py selected_tasks/task_polymarket_briefing.md ./pinchbench_runs
# python3 hermes_pinchbench.py selected_tasks ./pinchbench_runs --tee
# python3 ./hermes_pinchbench.py ./lytton_selected_tasks/ ./runs/Qwen3.6-35B-A3B --tee
