# 傻逼率

用已导入的真实对话计算每千次回答挨几次骂。对照表里的手写评价不参与。所有命令在仓库根目录执行，不带参数的 `python -m sb_rate` 显示帮助。

## 先看本地榜

Python 3.14 可直接读取全部格式。Python 3.10–3.13 读取 Codex 或 DSR 压缩记录前，请运行 `python -m pip install zstandard`。

```powershell
python -m sb_rate import --local
python -m sb_rate serve --open
```

已有数据库时，直接双击 [查看本地傻逼率.cmd](../查看本地傻逼率.cmd) 也可以。服务只监听本机，按 Ctrl+C 关闭。默认页面只提供榜单汇总，不传原文。命令行用 `python -m sb_rate stats` 查看，追加 `--json` 输出汇总。只有单独启动 `python -m sb_rate serve --review --open` 才能查看私人对话、更正判定或撤销更正。

导入和查看都不调用模型。数据库默认是用户主目录下的 `.homura-benchmark/sb-rate.sqlite3`，包含可读原文和复核历史，请放在私人目录。另选位置请在子命令前加 `--db 路径`，工具拒绝在 Git 仓库中创建数据库。原始导出包也应放在仓库外。

## 更新记录

重复执行同一导入命令即可。未变化的文件直接跳过，变化的文件重新解析。保留其他来源已导入的历史。导入新数据后重开榜单服务。

Codex 的 `rollout*.jsonl` 和同名 `.jsonl.zst` 共用一份导入记录。两者同时存在时优先读取未压缩文件。已有数据库重新导入即可补齐此前漏读的压缩记录，无需删除数据库或手动解压。

| 参数 | 可读数据 |
|---|---|
| `--local` | 扫描下列三个本机来源的默认目录 |
| `--codex` | `~/.codex/sessions`、`~/.codex/archived_sessions` 的 `rollout*.jsonl` 和 `rollout*.jsonl.zst` |
| `--claude` | Claude Code 的 `~/.claude/projects` 主会话 JSONL |
| `--dsr` | DSR 的 `~/.dsr/sessions` v4 JSONL 或 JSONL.zstd |
| `--chatgpt` | ChatGPT 导出 ZIP、单个会话 JSON、conversations.json 或编号分片所在目录 |

可重复指定来源，传入单个文件或目录。例如只导入一个 [ChatGPT 导出包](https://help.openai.com/en/articles/7260999-exporting-your-chatgpt-history-and-data)，在 PowerShell 用 `python -m sb_rate import --chatgpt "$HOME\Downloads\chatgpt.zip"`。Claude.ai、Gemini 和 Kimi 当前不参与。

## 启用裁判

裁判可选。只在显式执行 `judge --send` 时发送。优先使用本机已有模型。以已启动并装有 Qwen3.5 的 Ollama 为例，在同一个 PowerShell 窗口执行以下命令。

```powershell
$env:HOMURA_JUDGE_API = 'ollama'
$env:HOMURA_JUDGE_URL = 'http://127.0.0.1:11434'
$env:HOMURA_JUDGE_MODEL = 'qwen3.5:latest'
python -m sb_rate judge --send
```

兼容 OpenAI Chat Completions 的服务可在 PowerShell 中按提示配置。接口地址写到 `/v1` 这一层。外部服务能看到命中的用户原文和被指向回答的摘录，会按供应商约定计费。

```powershell
$env:HOMURA_JUDGE_API = 'openai'
$env:HOMURA_JUDGE_URL = Read-Host 'Base URL'
$env:HOMURA_JUDGE_MODEL = Read-Host 'Model'
$env:HOMURA_JUDGE_KEY = Read-Host 'API key' -MaskInput
python -m sb_rate judge --send --limit 5
```

省略 `--limit` 处理全部新增候选。已完成的判定逐条保存，更换裁判不自动重判。加 `--retry-unsure` 可重试裁判标为不确定的候选。默认榜单由 LLM 对每个候选判定一次，不要求逐条人工复核。若主动更正某一项，人工决定优先，撤销后恢复原裁判结果。请求失败不会当成没挨骂，修复后重复执行即可。

## 计数规则

- 只统计面向本人、有可见文字的回答。中断前已有实质输出也算一次。按日志中的角色、来源、结束标志和文字块近似识别，可能把纯进度文字算成中断回答。排除已知自动任务、工具调用、推理和 subagent。没有可见文字的行为不计。
- 读取各分支，按来源和稳定 ID 去重。沿父链找上一条回答，连续多条辱骂和同一回答的多个分支最多记一次。多个候选中已有一条确认就计入，否则有不确定项才记一次待确认。缺少可靠目标的候选单列，不能靠时间顺序强行分配。
- 按记录里的模型标识合并。优先保留版本标识，不展开滚动别名，不拿会话默认模型补缺失版本。同名别名可能横跨多个版本。无法确认模型的回答单列，不参与排名。末次使用只反映已导入的有效回答。
- [本地正则](metric.py)筛选用户原文。[裁判](judge.py)对每条新候选判定一次。用户消息保留命中位置附近最多 1600 字，回答取首尾最多 1000 字。连续发言时附带上一条用户消息末尾最多 240 字。缺少回答时只判语义，不归入模型。模型 ID、文件路径和其他对话不作为附加信息发送。正文自身仍可能包含隐私。
- 挨过骂的模型立即上榜，不限样本量。零挨骂的模型累计满 1,000 次有效回答才上榜，且没有待确认记录才算 AGI。未上榜的模型仍可复核，计入全部记录的总数。榜单按未舍入的每千次挨骂次数升序，分数相同并列。
