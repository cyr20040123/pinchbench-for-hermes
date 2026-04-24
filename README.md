# Pinchbench for Hermes

面向 [Pinchbench](https://github.com/anthropics/pinchbench) 风格任务描述的本地评测流水线：从任务 Markdown 提取 **`## Prompt`** 与资源文件，资源文件到隔离工作目录中，调用 **Hermes** 执行 Agent，再可选地通过 **OpenCode** 按任务说明与评分标准打分并汇总。

## 功能概览

- **批量任务**：输入单个 `.md` 或含多个 `.md` 的目录，按文件逐个运行。
- **工作区预置**：任务 YAML 中的 `workspace_files` 可在每次运行目录下生成初始文件（内联 `path`+`content`，或从资源根拷贝 `source`→`dest`）。
- **Hermes 执行**：子进程运行 `hermes chat -q <提示词>`，工作目录为本次任务的运行子目录；原始输出与解析后的四段结构写入日志文件。
- **OpenCode 评分**（默认开启）：根据任务 `.md` 与运行产物目录构造评判提示，调用 `opencode run`；从输出末行解析 `TASK_SCORE=..., FULL_SCORE=...` 并做批次汇总。可用 `--skip-eval` 关闭。

## 模块与文件

| 文件 / 目录 | 作用 |
|-------------|------|
| `hermes_pinchbench.py` | 入口：收集任务、解析 frontmatter、应用 `workspace_files`、提取 `## Prompt`、调用 `hermes_chat` 与 `opencode_evaluation`。 |
| `hermes_chat.py` | 封装 `hermes chat`：重定向/tee 到 `{chat_id}_temp_output.txt`，解析 UI 框与 `Resume this session` 等，写出 `{chat_id}_output.txt`（`=== model/query/last_response/session_summary ===`）。 |
| `opencode_chat.py` | 封装 `opencode run`：将完整输出写入指定路径（或 `{chat_id}_opencode_output.txt`）。 |
| `selected_tasks/` | 示例或选用的任务 `.md`。 |
| `assets/` | `workspace_files` 中 `source`→`dest` 拷贝的默认资源根。 |
| `run_vllm_serve.sh` | 示例：用 vLLM 拉起 Qwen 等模型服务（与评测脚本独立，按需使用）。 |

## 路径与环境依赖

### 系统与 CLI

- **bash**：Hermes 通过 `bash -lc`、OpenCode 通过 `bash -c` 执行；需可用。
- **hermes**：Nous Hermes CLI，须在 `PATH` 中（子进程继承启动 Python 的环境；若仅在 `~/.bashrc` 里配置 PATH，非登录式子 shell 可能找不到命令）。
- **opencode**：评分阶段需要；同样依赖 `PATH`。可选 **`tee`**（`--tee` 时同时写文件与终端）。

### Python

```bash
python3 -m pip install -r requirements.txt
```

### 目录语义（运行本仓库脚本时务必弄清 cwd）

1. **资源根**（`workspace_files` 的 `source`→`dest`）：默认 `resolve_asset_root(Path.cwd())`，即**启动评测时进程当前目录**下的 `assets/` 或 `asset/`；可用 `--asset-root` 覆盖。
2. **Agent 工作目录**：每个任务独占子目录  
   `<output_dir>/<任务 stem>_<MMdd_HHmm>/`（同分钟冲突则后缀带秒），`hermes_chat(..., cwd=sub, base_dir=sub)`。
3. **OpenCode 评分 cwd**：`hermes_pinchbench` 中固定为 **`Path.cwd()`**（运行 `python hermes_pinchbench.py ...` 时的当前工作目录），与任务子目录不同；评判提示里写入的是任务 `.md` 与任务输出目录的**绝对路径**。
4. **日志文件名**：`{chat_id}_temp_output.txt`、`{chat_id}_output.txt`、评分 `{chat_id}_opencode_eval.txt`（`chat_id` 形如 `MMdd-HHmmss`）。

## 实现要点

- **任务解析**：`extract_yaml_frontmatter_raw` / `parse_task_frontmatter`（PyYAML）；`extract_prompt_from_markdown` 用 `markdown-it-py` 找第一个二级标题 **Prompt** 与下一 `h2` 之间的正文（剥离 frontmatter，避免围栏内 `##` 误判）。
- **工作区**：`apply_workspace_files_from_task_markdown` 禁止 `..` 与绝对路径；`source` 必须落在资源根内，`dest` 落在本次 `workspace` 内。
- **子进程**：`subprocess.run` + shell 管道；Hermes 使用 `set -o pipefail` + `tee` 可选；OpenCode 使用 `bash -c` 以减少登录 shell 重置 `PATH` 的问题。
- **分数解析**：正则匹配输出中的 `TASK_SCORE=..., FULL_SCORE=...`（自末行向上扫描）。

## 用法示例

```bash
# 单任务 → 输出根目录（其下自动建带时间戳的子目录）
python3 hermes_pinchbench.py selected_tasks/task_polymarket_briefing.md ./runs/my_batch

# 目录内全部 .md；终端与文件双写；自定义资源根
python3 hermes_pinchbench.py ./selected_tasks ./runs/Qwen3.6-35B-A3B --tee --asset-root ./assets

# 仅打印提取的 Prompt，不跑 Hermes
python3 hermes_pinchbench.py ./selected_tasks ./runs/dry --dry-run

# 只跑 Agent，不做 OpenCode 评分
python3 hermes_pinchbench.py task.md ./runs --skip-eval
```

单独调试 Hermes / OpenCode ：

```bash
python3 hermes_chat.py -f prompt.txt --cwd /path/to/workspace --output-dir ./hermes_output_logs --tee
python3 opencode_chat.py -q "your prompt" --cwd . --tee
```

## 任务文件约定

- 正文中必须存在二级标题 **`## Prompt`**，其下内容为发给 Agent 的完整指令；后续章节（Expected Behavior、Grading、Automated Checks 等）供人读或供评判模型/OpenCode 参考。

## TODO

- 目前 LLM Judge 的计分方式与分数汇总方法暂未固定，之后按需调整 LLM Judge 的 prompt 和 hermes_pinchbench.py 中的分数汇总规则。