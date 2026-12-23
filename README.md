# Local Memory V0.5（同步自 WeaveDesk `v0.5.0-macos`）· 本地多 AI 跨端记忆与决定账本

> 独立体验仓库（同步自 [WeaveDesk](https://github.com/zhitao050213-creator/weavedesk) V0.5 记忆模块 `58d908a`）。macOS 已完成四组回归、安全安装与真实 Codex CLI ↔ Antigravity CLI 双向接续实测；Windows 真机待补测。

一套**纯本地、零云端依赖、零第三方依赖（仅需 Python 3.9+（候选在 3.14 验证） 标准库）**的 AI 对话记忆框架，用于在 **Antigravity**、**Codex** 与 **DSH 工作区**之间共享上下文、以 **SQLite FTS5 两阶段漏斗**实现万轮毫秒级动态分层召回，并用本地硬核验机制管理用户的正式决定。

---

## 核心特性

1. **三端互通（Antigravity / Codex / DSH）**：
   - Antigravity（`PreInvocation` / `Stop`）与 Codex（`UserPromptSubmit` / `Stop`）支持原生本地钩子自动读存。
   - **DSH 工作区**通过 `src/dsh_adapter.py` 兼容导入 `对话工作档案/*.md` 与 JSON/JSONL 会话日志，支持定时增量同步与 `AGENTS.md` 回答前检索，与 Codex / Antigravity 共享同一个 `memory.sqlite`。
2. **时期热 / 温 / 冷动态分层**：
   - **🔴 热记忆**：头名放宽至 2,500 字尽量全文（超长自动附 `原件定位` 指针提醒 AI 按需读全文），次名 950 字。
   - **🟡 温记忆**：仅注入 ~240 字精简摘要或摘录。
   - **🔵 冷记忆**：不注入，追问时按需读取原件。
   - 对话注入默认预算为 4,500 字，首条热记忆和置顶决定有独立处理。成本取决于客户端实际传入的上下文。
3. **主模型「正式决定账本」+ 本地硬核验（防误改、防幻觉）**：
   - 项目操作约定由主模型登记决定。程序过滤自报名，操作者身份由项目流程约束。
   - 本地代码强制校验：**证据文件存在 + 原始消息角色匹配 + 原话逐字包含**。
   - 自动维护 **现行 / 历史（可追溯）/ 待确认（AI 建议）/ 冲突待裁定** 状态，**置顶注入且永不截断**。
   - 遇到同号异文、多条并发替代同一旧决定、循环替代或目标缺失时自动拦截并置顶报警，交由用户裁定。
4. **实用止血、隐私保护与渐进式回读机制（V0.4.5 新增）**：
   - **SQLite FTS5 两阶段漏斗**：写时按中文双字切词建倒排索引、查时 C 内核毫秒级粗排 + Python 时期热/温/冷精排。10,000 轮实测耗时约 62 ms、峰值内存 < 1 MiB（相比全表扫提速约 43×、省内存 99%+），且词表更新时自动重建索引。
   - **三层渐进式只读回查（`search` → `timeline` → `get`）**：除钩子自动注入外，支持按需先查极短目录、再看某轮前后时间线、最后按 `turn_uid` 或 `原件定位` 精准拉取单条未截断原文。
   - **行内局部隐私标签 + 精准密钥脱敏**：支持 `<private>...</private>` 与 `【私密】...【/私密】` 局部隐藏敏感段落（不丢整轮记忆），同时将真实密钥（`sk-...`、`ghp_...`、`Bearer`、`?token=`、私钥块）就地打码为 `[已脱敏]`。
   - **平台文件锁实现**：macOS/Linux 使用 `fcntl`，Windows 路径使用 `msvcrt` 文件锁，真机并发验收待完成。
   - **噪声隔离与防串窗**：自动区分正常对话、联调测试、窗口模板与系统标签。按多窗角色优先续接同窗历史，短句主动拒答，语音同音纠偏仅作用于检索索引。

---

## 目录结构

```text
local-memory-v04/
├── demo.py            # 30 秒一键演示（纯虚构毕业论文 A→B 替代 + C 待确认 + 撤回与依赖提醒）
├── setup_hooks.py     # 一键为你的目标项目生成 Antigravity / Codex 钩子配置
├── src/
│   ├── config.py      # 检索阈值、字符预算、重试间隔及 Tk 主题
│   ├── paths.py       # 跨平台路径与文件锁（支持 macOS / Linux / Windows）
│   ├── links.py       # 提问 ↔ 回复 ↔ 后续反馈双向关联链
│   ├── store.py       # SQLite 增量索引、脱敏、去噪、语音纠偏、时期热温冷召回
│   ├── associations.py # 实体与证据轮次的直接关联
│   ├── semantic.py    # 可选本地 BGE 和 RRF 融合
│   ├── decisions.py   # 主模型决定账本、原文核验、状态机与冲突拦截
│   ├── bridge.py      # Antigravity / Codex 自动钩子桥接入口
│   ├── desktop.py     # Codex 桌面端后台监听与备用读取入口
│   ├── dsh_adapter.py # DSH 工作区 Markdown 档案 & 会话日志适配、定时同步与 CLI 检索
│   ├── enrich.py      # 可选：用本地 MLX 小模型（如 Qwen 1.5B）离线补线索与摘要
│   └── memory_ui.py   # 本地 Tkinter 桌面搜索与决定账本查看界面
└── tests/
    ├── run_all.py     # 一键运行全部四组回归测试
    ├── test_all.py    # 基线回归测试
    └── test_*_v05.py  # 决定、钩子和检索验收
```

---

## V0.5 使用与验证

在仓库根目录运行下列命令（测试使用临时目录和虚构资料）：

```bash
python3 -B tests/run_all.py
python3 -B demo.py
```

### 追踪决定与受影响的稿件

首次访问现有 V0.4.5 库时，程序补建三张表，按脱敏问答回填关联索引。历史文件改动无法倒推。以下示例假设数据目录中已有经核验的决定 A，且用户确实在对应消息中逐字撤回了它。

```bash
python3 src/decisions.py --data-dir .local-memory depend --id A --type draft --ref docs/method.md --by GPT
python3 src/decisions.py --data-dir .local-memory add --id R --topic 实验方案 --kind retracted --actor user --replaces A --summary 撤回方案A --source raw/paper.json --msg S --quote "撤回方案A，暂不设替代" --by GPT
python3 src/decisions.py --data-dir .local-memory list
python3 src/decisions.py --data-dir .local-memory validate
```

- 主模型负责判断原话含义。程序检查消息角色、引用、登记者名称和替代关系，无法仅凭名称认证调用者身份。
- `decision_deps` 需要显式绑定。替代或撤回会在同一事务内将已绑定的旧稿标为 `stale`，并发替代会标为 `conflict`。提醒显示在账本与相关检索结果中，原稿保持原样。撤回不会恢复更早的决定。
- `turn_files` 保存 Stop 事件中可核实的项目相对路径。支持客户端报告的改动列表、Codex 成功的 FileChange 和 Antigravity 带成功回执的 write_file/edit_file。没有结构化证据的 shell 写入可能漏记。用 `python3 src/store.py --data-dir .local-memory get "会话编号#轮次编号"` 查看 files。文件改动不会自动认定为决定依赖。
- `entity_edges` 从脱敏文本提取“方案 B”或显式标记 `[[论文方法]]`，只追踪一跳到提及该实体的原始问答。仅询问“运作原理”等泛词时保留决定提示，省略猜测性对话。

### 可选语义回退

默认关闭。若 Python 环境有 numpy 和 onnxruntime，可将环境变量 `MEMORY_BGE_DIR` 指向可信的本地中文 BGE 目录（含 model.onnx、vocab.txt）。运行 `python3 -B tests/test_recall_v05.py` 可额外验证本机模型。钩子进程需要继承该变量，不自动下载模型。

没有热命中且非续接、非显式实体时，在词法候选和最近 32 个有效轮次范围内做向量比较。分数和领先幅度均达到配置阈值才用 RRF 合并排名。缺少插件或模型异常时沿用词法结果。语义候选只作线索。

### Windows 验收边界

生成的命令用前置 `--root` 和 `--data-dir` 覆盖同名用途的环境变量。Windows 面向 cmd.exe，含 % 或 ! 的路径会被拒绝。macOS 已完成四组回归、演示、安全安装与真实 Codex CLI 0.180.0 ↔ Antigravity CLI 1.6.3 双向接续实测，并在 macOS 上回放了 Windows 盘符、空格、中文和 file URI。Windows 真机仍需在含中文和空格的临时项目运行 `py -3 -B tests/run_all.py`，再验证 cmd.exe 原生命令、文件锁竞争、两个客户端的信任流程、提问、Stop 与跨端回读。真实 GUI、跨机迁移、旧库大样本恢复和长任务 Token 成本仍待验收。

## 接入你自己的项目（Antigravity / Codex）

安装器把 WeaveDesk 钩子追加到现有配置，保留其他项目、事件、匹配器和字段。下面用一个示例项目路径说明。

```bash
# 预览将要生成的钩子配置（不写入文件）
python3 setup_hooks.py /path/to/your-project --dry-run

# 正式写入 .agents/hooks.json 与 .codex/hooks.json
python3 setup_hooks.py /path/to/your-project
```

- 安装前检查两份钩子配置。JSON 无效、目标事件结构错误或发现指向当前桥接脚本的冲突命令时，先在报告所列文件中手动修复或合并，再重试。
- `--dry-run` 运行同一套检查并预览修改计划。参数相同的重装保留已有配置字节和修改时间。
- 数据目录默认是 `.local-memory/`。目录缺少 `.gitignore` 时创建默认忽略规则。已有 `.gitignore` 保留原字节，嵌套白名单继续按 Git 原有规则生效。在 Git 工作区内，含自定义规则的数据目录须已被上级规则整体忽略。也可通过 `--data-dir` 使用仓库外的专用目录。安装前会检查数据目录中的 Git 跟踪项，目录自身的 `.gitignore` 可跟踪。其他跟踪项会阻止安装。
- 安装先写数据目录的忽略规则，再逐份替换钩子配置。捕获写入失败时，保留已落盘的忽略规则，并尝试恢复本次已替换且仍匹配安装内容的钩子。出现外部修改或回滚失败时，错误消息会列出需人工核对的文件。
- 进程被强制终止或断电时，可能留下部分已安装的钩子和临时文件。核对两份钩子与数据目录的保护状态后，用相同参数重跑 `--dry-run` 和安装即可补齐缺失项。先停止其他编辑再重试，避免在检查与替换之间并发改写。
- 安装器输出可追加到项目 `AGENTS.md` 的决定登记与原件回读规则。

> **首次信任授权提示（重要）**：
> - **Codex CLI（0.180.0+）**：Codex 将「信任项目目录」与「信任 `.codex/hooks.json` 项目钩子」分开管理。即使已信任项目目录（或使用 `codex exec --trust`），首次在新项目启用时仍须在交互式 Codex 会话中明确批准项目钩子信任（按界面提示或执行 `/hooks` 授权），否则 `UserPromptSubmit` 与 `Stop` 钩子会被静默跳过（不会生成 `.live` 回执）。仅在受控的隔离自动化测试中可显式传入 `--dangerously-bypass-hook-trust`，日常使用推荐交互批准。
> - **Antigravity**：首次在目标项目启用钩子时，按客户端提示完成一次信任授权后，`PreInvocation` 与 `Stop` 自动生效。
> - **单轮跳过**：临时不想带记忆时，在提问中加入 **`不带记忆`** 四个字即可跳过检索与归档。

---

## 接入 DSH 工作区（支持 Markdown 档案与会话日志）

DSH 没有内置 `hooks.json`，因此通过 `src/dsh_adapter.py`（增量同步 + 回答前 CLI 检索 + `AGENTS.md` 规则）与 Antigravity / Codex 共享同一套记忆库与正式决定账本：

```bash
# 1. 一键导入 DSH 工作区里的「对话工作档案/*.md」（可额外用 --sessions 指定 DSH JSON/JSONL 会话目录）
MEMORY_PROJECT_ROOT=/path/to/your-dsh-workspace \
MEMORY_DATA_DIR=/path/to/your-dsh-workspace/.local-memory \
python3 src/dsh_adapter.py sync --workspace /path/to/your-dsh-workspace

# 2. 按需启动后台每 20 秒增量同步（只扫修改过的文件，不改动原始档案）
MEMORY_PROJECT_ROOT=/path/to/your-dsh-workspace \
MEMORY_DATA_DIR=/path/to/your-dsh-workspace/.local-memory \
python3 src/dsh_adapter.py watch --workspace /path/to/your-dsh-workspace --interval 20

# 3. 回答前按当前问题检索热/温记忆与置顶决定（可写入 DSH 工作区的 AGENTS.md 让主模型自动调用）
MEMORY_DATA_DIR=/path/to/your-dsh-workspace/.local-memory \
python3 src/dsh_adapter.py recall "你的问题关键词"
```

---

## 三层渐进式只读回查 CLI（按需深挖原件）

当自动注入的热记忆被截断（附带 `原件定位`）或需要追溯旧方案的来龙去脉时，可直接按“目录 → 时间线 → 单条原文”三步精准读取：

```bash
# 第 1 层：FTS5 目录检索（极省 Token）
MEMORY_DATA_DIR=/path/to/your-project/.local-memory \
python3 src/store.py search "实验方案 样本量" --limit 8

# 第 2 层：查看某条记忆前后 2 轮的时间线上下文
MEMORY_DATA_DIR=/path/to/your-project/.local-memory \
python3 src/store.py timeline "<turn_uid>" --window 2

# 第 3 层：按 turn_uid 或 原件定位 精准拉取单条未截断原文（自动保留隐私与密钥脱敏）
MEMORY_DATA_DIR=/path/to/your-project/.local-memory \
python3 src/store.py get "raw/s2.json" "#u2"
```

---

## 打开本地桌面查看器（可选）

```bash
MEMORY_PROJECT_ROOT=/path/to/your-project \
MEMORY_DATA_DIR=/path/to/your-project/.local-memory \
python3 src/memory_ui.py
```

V0.4.5 界面支持关键词/同义词检索、勾选显示测试与初始化记录、点击 **「查看决定账本」** 核对正式决定，以及手动复制高亮片段。

桌面与命令行共用 `store.search_for_ui()`。桌面先筛选消息，再用 `build_chunks()` 生成带原文位置的分块索引，通过 `chunk_index` 传入，保留高亮和复制范围。命令行默认按完整问答检索，两种排序可能不同。自动召回的 FTS5 与全表路径共用 `_score_and_stratify()`，各自保留原有候选范围与词频统计。

---

## 选配本地小模型：离线补线索与摘要（可选）

> **先说明**：本仓库**不会**自动下载任何模型，**不装小模型也能 100% 正常使用**全部核心能力（热/温/冷时期分层、主模型决定账本与自动读存均零依赖。未启用小模型时，温记忆会自动回退为围绕命中词截取的 240 字原文）。

如果你希望在闲时用本机小模型离线给历史对话补全「指代线索」（把“它/这个”还原成明确名词）和「80 字温记忆摘要」，可按电脑平台参考以下方式：

### 1. Apple Silicon Mac（M1 / M2 / M3 / M4，支持 MLX）

```bash
# 安装 MLX 推理框架与下载工具
pip3 install mlx-lm huggingface_hub

# 下载 4-bit 量化千问 1.5B 到本地文件夹（约 839 MB，仅需下载一次）
huggingface-cli download mlx-community/Qwen2.5-1.5B-Instruct-4bit \
  --local-dir ./models/qwen2.5-1.5b-4bit

# 对目标项目的本地记忆库增量补全线索与摘要（仅处理新增轮次，不改动原话）
MEMORY_PROJECT_ROOT=/path/to/your-project \
MEMORY_DATA_DIR=/path/to/your-project/.local-memory \
python3 src/enrich.py --run --model ./models/qwen2.5-1.5b-4bit
```

查看索引与补全覆盖进度：

```bash
MEMORY_DATA_DIR=/path/to/your-project/.local-memory python3 src/enrich.py --status
```

### 2. Windows / Intel Mac / Linux

- `mlx-lm` 仅支持苹果 M 系列芯片。可在其他平台尝试默认标准库路径。候选的双端合成回放在 macOS 完成。
- 如需在 Windows 上扩展本地小模型离线整理，推荐安装 [Ollama](https://ollama.com/) 并拉取 `ollama pull qwen2.5:1.5b`，将 `src/enrich.py` 中的推理函数对接到本机 `http://127.0.0.1:11434/api/generate` 即可复用同一套 SQLite 索引表。

> **权限边界**：项目约定由本地小模型生成线索和摘要，由主模型判定并登记决定。`src/decisions.py` 检查自报名、角色和原话，调用者身份由本地操作流程约束。

---

## 隐私与安全约定

- 所有对话原件与 `memory.sqlite` 均保存在本地被 `.gitignore` 忽略的数据目录中，**请勿将私人原话提交到公开仓库**。
- 本仓库代码本身不包含任何个人对话、本机绝对路径或凭据。
