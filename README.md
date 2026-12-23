# Local Memory V0.4.5 · 本地多 AI 跨端记忆与决定账本

一套**纯本地、零云端依赖、零第三方依赖（仅需 Python 3.9+ 标准库）**的 AI 对话记忆框架，用于在 **Antigravity**、**Codex** 与 **DSH 工作区**之间共享上下文、以 **SQLite FTS5 两阶段漏斗**实现万轮毫秒级动态分层召回，并用本地硬核验机制管理用户的正式决定。

---

## 核心特性

1. **三端互通（Antigravity / Codex / DSH）**：
   - Antigravity（`PreInvocation` / `Stop`）与 Codex（`UserPromptSubmit` / `Stop`）支持原生本地钩子自动读存；
   - **DSH 工作区**通过 `src/dsh_adapter.py` 兼容导入 `对话工作档案/*.md` 与 JSON/JSONL 会话日志，支持定时增量同步与 `AGENTS.md` 回答前检索，与 Codex / Antigravity 共享同一个 `memory.sqlite`。
2. **时期热 / 温 / 冷动态分层（实测约省 98% 历史 Token）**：
   - **🔴 热记忆**：头名放宽至 2,500 字尽量全文（超长自动附 `原件定位` 指针提醒 AI 按需读全文），次名 950 字；
   - **🟡 温记忆**：仅注入 ~240 字精简摘要或摘录；
   - **🔵 冷记忆**：不注入，追问时按需读取原件；
   - 单次总注入上限 4,500 字，聊到上千轮也不会撑爆预算。
3. **主模型「正式决定账本」+ 本地硬核验（防误改、防幻觉）**：
   - 仅允许主模型登记决定，**本地小模型（如千问）无权写入**；
   - 本地代码强制校验：**证据文件存在 + 原始消息角色匹配 + 原话逐字包含**；
   - 自动维护 **现行 / 历史（可追溯）/ 待确认（AI 建议）/ 冲突待裁定** 状态，**置顶注入且永不截断**；
   - 遇到同号异文、多条并发替代同一旧决定、循环替代或目标缺失时自动拦截并置顶报警，交由用户裁定。
4. **实用止血、隐私保护与渐进式回读机制（V0.4.5 新增）**：
   - **SQLite FTS5 两阶段漏斗**：写时按中文双字切词建倒排索引、查时 C 内核毫秒级粗排 + Python 时期热/温/冷精排；10,000 轮实测耗时约 62 ms、峰值内存 < 1 MiB（相比全表扫提速约 43×、省内存 99%+），且词表更新时自动重建索引；
   - **三层渐进式只读回查（`search` → `timeline` → `get`）**：除钩子自动注入外，支持按需先查极短目录、再看某轮前后时间线、最后按 `turn_uid` 或 `原件定位` 精准拉取单条未截断原文；
   - **行内局部隐私标签 + 精准密钥脱敏**：支持 `<private>...</private>` 与 `【私密】...【/私密】` 局部隐藏敏感段落（不丢整轮记忆），同时将真实密钥（`sk-...`、`ghp_...`、`Bearer`、`?token=`、私钥块）就地打码为 `[已脱敏]`；
   - **跨平台并发安全**：macOS/Linux 使用 `fcntl`，Windows 使用 `msvcrt` 文件锁；
   - **噪声隔离与防串窗**：自动区分正常对话、联调测试、窗口模板与系统标签；按多窗角色优先续接同窗历史，短句主动拒答，语音同音纠偏仅作用于检索索引。

---

## 目录结构

```text
local-memory-v04/
├── demo.py            # 30 秒一键演示（纯虚构毕业论文 A→B 替代 + C 待确认 + 安全拦截）
├── setup_hooks.py     # 一键为你的目标项目生成 Antigravity / Codex 钩子配置
├── src/
│   ├── config.py      # 检索阈值、字符预算、重试间隔及 Tk 主题
│   ├── paths.py       # 跨平台路径与文件锁（支持 macOS / Linux / Windows）
│   ├── links.py       # 提问 ↔ 回复 ↔ 后续反馈双向关联链
│   ├── store.py       # SQLite 增量索引、脱敏、去噪、语音纠偏、时期热温冷召回
│   ├── decisions.py   # 主模型决定账本、原文核验、状态机与冲突拦截
│   ├── bridge.py      # Antigravity / Codex 自动钩子桥接入口
│   ├── desktop.py     # Codex 桌面端后台监听与备用读取入口
│   ├── dsh_adapter.py # DSH 工作区 Markdown 档案 & 会话日志适配、定时同步与 CLI 检索
│   ├── enrich.py      # 可选：用本地 MLX 小模型（如 Qwen 1.5B）离线补线索与摘要
│   └── memory_ui.py   # 本地 Tkinter 桌面搜索与决定账本查看界面
└── tests/
    └── test_all.py    # 全套自动化回归测试
```

---

## 30 秒快速体验（无需配置任何 API）

```bash
# 1. 克隆仓库并进入目录
git clone https://github.com/zhitao050213-creator/local-memory-v04.git
cd local-memory-v04

# 2. 运行全套自动化测试（应输出 ALL TESTS PASSED）
python3 tests/test_all.py

# 3. 运行虚构论文交接演示（查看热温冷召回、决定账本与越权拦截）
python3 demo.py
```

---

## 接入你自己的项目（Antigravity / Codex）

假设你想给 `/path/to/your-project` 开启自动记忆：

```bash
# 预览将要生成的钩子配置（不写入文件）
python3 setup_hooks.py /path/to/your-project --dry-run

# 正式写入 .agents/hooks.json 与 .codex/hooks.json
python3 setup_hooks.py /path/to/your-project
```

运行后会：
1. 在目标项目自动生成 `.agents/hooks.json`（Antigravity）和 `.codex/hooks.json`（Codex）；
2. 在目标项目创建 `.local-memory/` 存放你的私有原话与 `memory.sqlite`（已自动写入 `.gitignore`，防止误提交）；
3. 打印一段可直接粘贴进目标项目 `AGENTS.md` 的主模型决定登记与原件回读规则。

> 首次在客户端启用项目级钩子时，请按客户端提示完成一次信任授权。临时不想带记忆时，在提问中加入 **`不带记忆`** 四个字即可跳过检索与归档。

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

> **先说明**：本仓库**不会**自动下载任何模型，**不装小模型也能 100% 正常使用**全部核心能力（热/温/冷时期分层、主模型决定账本与自动读存均零依赖；未启用小模型时，温记忆会自动回退为围绕命中词截取的 240 字原文）。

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

- `mlx-lm` 仅支持苹果 M 系列芯片；在 Windows / Intel Mac / Linux 上**直接使用默认纯标准库模式即可**（同样具备 ~98% 历史 Token 节省与主模型决定账本）。
- 如需在 Windows 上扩展本地小模型离线整理，推荐安装 [Ollama](https://ollama.com/) 并拉取 `ollama pull qwen2.5:1.5b`，将 `src/enrich.py` 中的推理函数对接到本机 `http://127.0.0.1:11434/api/generate` 即可复用同一套 SQLite 索引表。

> **权限边界**：本地小模型只负责生成检索线索与温记忆摘要，**严禁也不具备登记正式决定的权限**（由 `src/decisions.py` 代码层硬拦截）。

---

## 隐私与安全约定

- 所有对话原件与 `memory.sqlite` 均保存在本地被 `.gitignore` 忽略的数据目录中，**请勿将私人原话提交到公开仓库**。
- 本仓库代码本身不包含任何个人对话、本机绝对路径或凭据。
