# patent-agent（PatentClaw v0.1）

> 输入一篇论文（LaTeX 或带文字层的 PDF），一条命令生成中国发明专利的技术交底书和全套申请文件：权利要求书、说明书、说明书摘要、说明书附图、请求书信息，并自动检查、自动修复。

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-0.1-orange.svg)](#项目状态)
[![Demo](https://img.shields.io/badge/demo-GitHub%20Pages-a8352c.svg)](https://lzlfwow.github.io/PatentClaw/)

[在线展示](https://lzlfwow.github.io/PatentClaw/) ·
[真实运行示例](https://lzlfwow.github.io/PatentClaw/example.html) ·
[PatentGenerator 文档](PatentGenerator/README.md) ·
[PatentReviewer 文档](PatentReviewer/README.md) ·
[PatentDrafter 文档](PatentDrafter/README.md)

本仓库是 [PatentClaw](https://github.com/lzlfwow/PatentClaw) 的代码仓库，包含一键入口 `patentclaw`
以及生成（PatentGenerator）、审查改稿（PatentReviewer）、申请文件起草（PatentDrafter）三个子模块。
在线展示和真实运行示例页面沿用 PatentClaw 的 GitHub Pages。

![PatentClaw 演示封面](web/assets/promo-poster.jpg)

PatentClaw 面向希望把论文技术成果整理为专利材料的科研人员。系统保留论文证据，先将
研究叙述转换为技术问题、技术方案、实施方式和有益效果，再依据中国发明专利技术交底
书要求逐项检查，输出修改意见、修改记录和最终版交底书。

当前仓库为第一版原型（`v0.1`）。生成和审查结果用于辅助发明人及专利代理师整理
材料，不构成新颖性、创造性、授权概率、侵权判断或法律意见。

如有商业合作意向请联系tangkaihua@tongji.edu.cn或xuyang_palm@seu.edu.cn

## 核心能力

- **PDF 或 LaTeX 直接输入**：`.tex`、工程目录、`.zip` 或带文字层的 `.pdf`；PDF 依据字号和编号恢复标题、摘要、章节并建立同样的证据账本（扫描版 PDF 无 OCR，会明确提示）。
- **专利申请文件一次产出**：PatentDrafter 把审查后的交底书起草成权利要求书（方法、设备、存储介质三类独立权利要求加从属权利要求）、说明书（技术领域、背景技术、发明内容、附图说明、具体实施方式）、不超过 300 字的摘要、说明书附图和请求书信息，输出分文件 Word、合并版 Word、Markdown 和压缩包。
- **按专利法要求自动检查并修复**：对权利要求形式（编号、唯一句号、独立/从属权利要求格式、引用规则、先行词、禁用语）、说明书各部分、附图与标记一致性、摘要字数等做程序化检查；有问题时由模型逐部分修复，只采纳使检查分数提高的修改；模型调用失败时回退为规则生成，整条流水线不因单点失败而中断。
- **多 Agent 论文理解与成稿**：五个正文 Agent 分别负责论文理解、发明挖掘、技术
  方案、实施例与证据、交底书撰写。
- **证据可追溯**：解析 LaTeX 章节、公式、表格、算法和图注，建立证据编号及字段
  映射，减少无依据扩写。
- **中国专利固定检查表**：Reviewer 使用30项版本化检查项，覆盖13个维度；其中18项
  为确定性规则，12项为在线语义检查。
- **逐问题独立改稿**：每个未通过的 `check_id` 由单独的问题 Agent 处理，只能提交
  对应字段的局部补丁，不能顺便改动其他内容。
- **多轮审查闭环**：改稿后重新执行完整检查表，直到全部通过、没有安全修改，或达到
  配置的轮数上限；某一轮改稿让得分下降时自动回滚该轮修改。
- **结构化产物**：Generator 和 Reviewer 均输出 JSON、Markdown、DOCX，同时保留
  初审、终审、证据、逐项改稿和修改前后对比。
- **离线与在线模式**：离线模式用于验证解析、规则和数据流；在线模式通过任何 OpenAI
  兼容的 Chat Completions 端点完成结构化语义生成、审查和改稿，自动适配端点差异（见“接入不同端点”）。

## 系统架构

PatentGenerator、PatentReviewer、PatentDrafter 是三个独立 Python 包，通过 `job.json` 等文件契约
协作，不直接依赖彼此的内部模块；`patentclaw` 一键入口负责按顺序调度三者并汇总交付物。

```text
LaTeX / LaTeX ZIP / 带文字层的 PDF
        │
        ▼
┌──────────────────────────────────────────────┐
│ PatentGenerator                              │
│ 解析与证据账本                               │
│   → Paper Understanding Agent                │
│   → Invention Mining Agent                   │
│   → Technical Solution Agent                 │
│   → Embodiment & Evidence Agent              │
│   → Disclosure Writer Agent                  │
└──────────────────────┬───────────────────────┘
                       │ job.json + 初稿 + 证据
                       ▼
┌──────────────────────────────────────────────┐
│ PatentReviewer                               │
│ 18项规则检查 + 12项在线语义检查              │
│   → 每个未通过项独立改稿                     │
│   → 局部补丁合并                             │
│   → 完整复审与多轮追修                       │
└──────────────────────┬───────────────────────┘
                       │ final_disclosure.json
                       ▼
┌──────────────────────────────────────────────┐
│ PatentDrafter                                │
│ 权利要求书、说明书、摘要、附图、请求书信息   │
│   → 程序化形式检查                           │
│   → 按部分修复，只采纳使得分提高的修改       │
└──────────────────────┬───────────────────────┘
                       │
                       ▼
 最终交底书 + 专利申请文件 + 初终审报告 + 变更记录
```

Reviewer 不会为了提高分数编造论文未披露的参数、步骤或实验结果。缺少原始事实时，
对应问题会标记为阻塞，并输出需要发明人补充的材料。

## 目录结构

```text
patent-agent/
├── PatentGenerator/      # LaTeX论文解析、证据构建和技术交底书初稿生成
├── patentclaw/           # 一键入口：patentclaw run / revise / doctor
├── PatentReviewer/       # 固定检查表审查、逐问题多轮改稿和终审
├── PatentDrafter/        # 专利申请文件起草：权利要求书、说明书、摘要、附图、请求书信息，含自动检查与修复
├── web/                  # GitHub Pages展示页、演示视频和真实运行示例
├── .github/workflows/    # 自动测试（tests.yml）与 GitHub Pages 部署
├── LICENSE
└── README.md
```

各模块的完整配置、API 和数据契约请分别查看
[PatentGenerator/README.md](PatentGenerator/README.md)、
[PatentReviewer/README.md](PatentReviewer/README.md) 与
[PatentDrafter/README.md](PatentDrafter/README.md)。

## 快速开始（一条命令）

要求 Python 3.10 或更高版本。在同一虚拟环境中安装四个包（生成、审查、起草、一键入口）：

```bash
git clone https://github.com/12liurunze/patent-agent.git
cd patent-agent

python -m venv .venv
source .venv/bin/activate

python -m pip install -e './PatentGenerator[dev]' -e './PatentReviewer[dev]' -e './PatentDrafter[dev]' -e .
```

复制统一配置并填写密钥与模型（一份 `.env` 同时供三个子模块使用）：

```bash
cp .env.example .env      # 填写 PATENTCLAW_API_KEY、PATENTCLAW_BASE_URL、PATENTCLAW_MODEL
patentclaw doctor my_paper.zip --ping   # 检查安装、配置、输入和中文字体
```

一条命令完成“生成初稿 → 固定检查表审查 → 逐问题改稿 → 终审”：

```bash
patentclaw run my_paper.pdf            # 也可传 .tex、LaTeX 工程目录或 .zip
```

不需要中途干预：运行结束后，`patentclaw_runs/<时间>-<论文名>/deliverables/` 里有

- `专利申请文件/`：权利要求书、说明书、说明书摘要、说明书附图、请求书信息（均为 Word）、合并版 Word、
  Markdown、检查报告和压缩包；
- 技术交底书最终稿、初审/终审意见、重绘附图、变更记录；
- `00_请先阅读.md`：分数、仍需处理的问题、补充材料入口和提交前必须人工完成的事项。

任何一步失败都不会让整条流水线白跑：每次模型调用会先自动重试（限流、超时、网络中断、输出截断或结构不合格）；
仍然失败时，生成阶段的该环节和起草阶段的该部分回退为规则生成，审查改稿失败时改用生成阶段的初稿继续起草，
并都在终端和 `00_请先阅读.md` 中用 ⚠ 注明。密钥错误、模型不存在这类配置问题不会回退，而是直接报错。

### 提交前必须由人完成的部分

工具不能、也不会替你完成：申请人/发明人/联系人信息（发明人按创造性贡献确定，不等于论文作者）、专利检索、
论文/预印本/开源代码公开日期对新颖性的影响核实、最终保护范围的把关、技术事实与附图的核对。
`请求书信息.docx` 中这些项目均标为“【待填写】/【待确认】”，不会被编造。

### 补充材料后继续改稿

论文里没有写的事实（实现参数、系统结构、数据来源等），系统不会替你编造，而是写进
`04_发明人补充材料.md`。填写“**补充内容**”后：

```bash
patentclaw revise patentclaw_runs/<运行目录> --inventor-notes patentclaw_runs/<运行目录>/deliverables/04_发明人补充材料.md
```

这条命令只重跑审查与改稿并重新起草申请文件，不重新解析和生成初稿，并以上一轮最终稿为起点。补充内容会作为带
`N0001` 编号的证据参与审查与改稿；每一轮的补充材料都归档在运行目录的 `notes/` 下并累积使用。
`--offline` 只用于验证流程，不能产出正式交底书。

## 在线验证（首次接入真实模型）

按下面顺序做，每一步都比上一步贵一点，哪一步失败就先解决哪一步：

```bash
# 0. 配置（.env 里至少填 PATENTCLAW_API_KEY、PATENTCLAW_BASE_URL、PATENTCLAW_MODEL）
cp .env.example .env

# 1. 免费：检查安装、配置，并探测接口可达
patentclaw doctor --ping

# 2. 几乎免费：对四个模型调用点各做一次极小的真实结构化调用（生成、独立审查、审查改稿、起草）
patentclaw doctor --probe

# 3. 冒烟：用只有一页的示例论文跑完整链路，只改稿 1 轮，调用量小
patentclaw run PatentGenerator/examples/sample.tex --rounds 1

# 4. 真实论文（费用主要在审查改稿阶段；每次调用的输入默认不超过约 10 万字符，见 PATENTCLAW_MAX_INPUT_CHARS）
patentclaw run my_paper.pdf
```

`patentclaw run` 在线模式默认会先做第 2 步的探测，失败就在花钱之前停下（`--no-probe` 可跳过）。

**怎么判断“在线真的工作了”**：看运行结束时终端最后几行。

- 出现 `⚠ 生成阶段有 N 个环节的模型调用失败，已改用离线规则完成`：这些环节不是模型写的，检查网络或端点后重跑。
- 出现 `⚠ 起草阶段有 N 处模型调用失败，已回退为规则生成`：该部分不是模型写的，只是按交底书字段排版，规则检查仍会通过，**不能当作在线成功**。
- 出现 `⚠ 审查改稿阶段有 N 次模型调用失败`：看 `review/*/artifacts/revision_attempts.json` 里 `outcome` 为 `rejected` 的原因。
- `改稿记录：修改 … 阻塞 …`：`阻塞` 是正常现象，表示缺少论文以外的事实，需要发明人补充。
- 没有 ⚠ 行，且 `00_请先阅读.md` 的“专利申请文件”一节没有“回退”，才说明三个模块都由模型完成。

**常见失败与处理**

| 现象 | 原因与处理 |
| --- | --- |
| `404` / 找不到模型 | `PATENTCLAW_BASE_URL`（通常以 `/v1` 结尾）或模型名不是该端点提供的。未设置 `PATENTCLAW_MODEL` 时各子项目会使用自己的默认模型名，第三方端点上通常不存在 |
| `401` / `403` | 密钥无效或无权使用该模型 |
| 多次“未通过结构校验” | 模型没能按要求输出 JSON（已自动尝试 json_schema → json_object → 提示词约束，并带错误说明重试）：换用指令遵循更强的模型，或调大 `PATENTCLAW_CALL_ATTEMPTS` |
| 输入超出上下文 | 会自动裁剪后重试；上下文较小的模型（如 64k）可直接设 `PATENTCLAW_MAX_INPUT_CHARS=40000` |
| 超时 | 换更快的模型，或调大 `PATENTCLAW_TIMEOUT_SECONDS` |
| 个别网关直接拒绝请求 | 设置 `PATENTCLAW_USER_AGENT` |
| `429` | 所有阶段都会按 `Retry-After` 或指数退避自动重试；频繁限流时调小 `PATENTCLAW_CONCURRENCY` |

### 接入不同端点

三个模块共用同一个模型调用层（`structured_llm.py`，三个包各有一份完全相同的副本，测试会校验三份一致），
它对各家 OpenAI 兼容端点的差异自动适配，通常不需要任何配置：

| 端点行为 | 自动处理 |
| --- | --- |
| 不支持 `response_format=json_schema` 或 `strict` | 依次降级为 `json_object`、仅提示词约束；输出都在本地按 Schema 校验。同一端点和模型在一次运行中只摸索一次，`doctor --probe` 会提示降级结果 |
| 输出长度参数名或上限不被接受 | `max_tokens` / `max_completion_tokens` 互换；按错误信息中的上限（如 `[1, 8192]`）调低；都不行就不发送 |
| 输入超出上下文 | 先按 `PATENTCLAW_MAX_INPUT_CHARS` 裁剪（截断论文全文、按相关性保留证据清单的前部，并标注“已按上下文预算截断”）；端点仍报超长时缩小到 60% 再试 |
| 输出被截断（`finish_reason=length`） | 调高输出上限并要求精简后重试 |
| 输出夹带 Markdown 代码块、说明文字或 `<think>` 推理 | 自动提取其中的 JSON |
| 输出不符合 Schema | 把校验错误发回模型重试 |
| 限流、5xx、超时、网络中断 | 按 `Retry-After` 或指数退避重试，最多 `PATENTCLAW_CALL_ATTEMPTS` 次 |
| 密钥无效（401/403）、模型或地址不存在（404） | 立即停止并给出处理建议，不浪费重试 |

所有可调项见 `.env.example`。

**只调起草、不重跑前面（省钱）**

```bash
patentclaw draft patentclaw_runs/<运行目录>
```

它复用已有的交底书最终稿，只重新起草申请文件，适合反复调整提示词或检查规则；
`PD_MAX_REPAIR_ROUNDS=1` 可限制检查—修复的轮数。

## 分步运行（高级）

### 1. 安装

安装方式同上。若只需要其中一个子项目，可以只安装对应的包。

Windows PowerShell 激活命令为：

```powershell
.venv\Scripts\Activate.ps1
```

### 2. 生成技术交底书初稿

离线模式只验证解析、Agent 接口和导出结构：

```bash
cd PatentGenerator
export L2D_OFFLINE_MODE=true
latex2disclosure examples/sample.tex
```

正式在线生成需要配置一个 OpenAI 兼容的 Chat Completions 端点：

```bash
export L2D_OFFLINE_MODE=false
export OPENAI_API_KEY='your-api-key'
export OPENAI_BASE_URL='https://api.openai.com/v1'
export L2D_MODEL='your-model'
export L2D_REVIEW_MODEL='your-review-model'

latex2disclosure /path/to/paper.tex
# 或：latex2disclosure /path/to/latex-project.zip
```

任务完成后，Generator 在 `PatentGenerator/data/l2d-<id>/artifacts/` 下生成：

```text
job.json
technical_disclosure.md
technical_disclosure.docx
```

### 3. 审查并生成最终版

Reviewer 同时读取 Generator 的 `job.json` 和原始 LaTeX 材料：

```bash
cd ../PatentReviewer

export PR_OPENAI_API_KEY='your-api-key'
export PR_OPENAI_BASE_URL='https://api.openai.com/v1'
export PR_OPENAI_MODEL='your-model'
export PR_MAX_REVISION_ROUNDS=3

patent-reviewer run \
  --generator-job ../PatentGenerator/data/l2d-<id>/artifacts/job.json \
  --source /path/to/paper.tex \
  --output ./data \
  --online
# 可选：--inventor-notes 发明人补充材料.md   --base-disclosure 上一轮的final_disclosure.json
```

Reviewer 在 `PatentReviewer/data/review-<id>/artifacts/` 下输出：

```text
initial_review.json / .md     # 初审结果与固定检查表状态
revision_plan.json            # 修订计划
revision_attempts.json        # 每轮、每个问题Agent的修改或阻塞结论
change_log.json               # 局部修改前后内容及关联问题
final_disclosure.json / .md / .docx
final_review.json / .md       # 终审结果
inventor_requests.md / .json  # 需要发明人补充的材料清单（可直接填写后回填）
job.json                      # 完整任务快照
```

### 4. 运行测试

```bash
python -m pytest -q                                  # 一键入口与共用模型调用层
(cd PatentGenerator && python -m pytest -q)
(cd PatentReviewer && python -m pytest -q)
(cd PatentDrafter && python -m pytest -q)
```

测试全部离线运行，不调用任何模型；GitHub Actions（`.github/workflows/tests.yml`）在 Python 3.10 和 3.12 上自动运行。

## HTTP API

两个模块也可以作为独立 FastAPI 服务运行。

```bash
# Generator，默认 http://127.0.0.1:8100
latex2disclosure-api

# Reviewer，默认 http://127.0.0.1:8011
patent-reviewer-api
```

Generator 提供任务上传、状态轮询和产物下载接口；Reviewer 提供审查任务接口。当前
版本适合单机原型，尚未集成统一的任务队列、账户权限、数据库和对象存储。

## 当前输入支持

| 模块 | 当前支持 | 尚未支持 |
| --- | --- | --- |
| PatentGenerator | 单个 `.tex`、LaTeX工程目录、LaTeX `.zip`、带文字层的 `.pdf` | Word论文；扫描版/图片PDF（无OCR） |
| PatentReviewer | Generator `job.json` + `.tex`、目录、LaTeX `.zip` 或 `.pdf`（复用Generator已解析的论文结构） | Word原文 |
| PatentDrafter | PatentReviewer的 `final_disclosure.json` + Generator `job.json` | — |
| Web | 静态功能展示、演示视频、真实运行示例 | 在线上传并执行Agent的完整工作台 |

PDF 论文的公式和表格只能文本近似提取，技术细节以 LaTeX 源文件为准；有源文件时请优先使用。
不要通过修改扩展名的方式把 Word 当作 LaTeX 或 PDF 输入。论文中的 PDF/PNG/JPG 图像
资源可以被 LaTeX 解析器识别并用于现有文档导出，但当前版本不会把论文图自动重绘为
符合专利表达习惯的新附图。

## 项目状态

当前为第一版原型（`v0.1`）。

验证情况：四个包的离线测试全部通过（Python 3.10 / 3.12，由 GitHub Actions 自动运行）；
用一篇 22 页的中文 PDF 论文离线跑通了“生成 → 审查改稿 → 起草”完整链路。
在线模式的完整链路目前只在本机模拟的 OpenAI 兼容端点上跑通过，尚未在真实的第三方模型端点上做系统测试；
首次接入真实模型请按上文“在线验证”的步骤逐级进行。

已完成：

- [x] LaTeX论文解析和证据账本
- [x] 多 Agent 技术交底书初稿生成
- [x] JSON、Markdown、DOCX 导出
- [x] 面向中国发明专利交底书的30项固定检查表
- [x] 按问题隔离的多轮审查与局部改稿
- [x] 初审、终审、逐项改稿和变更记录
- [x] FastAPI 接口及静态展示页
- [x] 一键命令 `patentclaw run`、启动前检查 `patentclaw doctor` 和统一 `.env` 配置
- [x] 发明人补充材料回流 `patentclaw revise --inventor-notes`

后续计划：

- [ ] **根据论文内容生成专用于专利申请的附图**：从论文的算法、系统结构、数据流和
  实验流程中提炼专利附图，而不是直接复用论文插图。
- [ ] 建立“论文证据—技术特征—附图节点/连线—正文引用”的可追溯映射。
- [ ] 支持流程图、系统框图、模块连接图和关键步骤示意图，并统一专利附图编号、标记
  和黑白线稿风格。
- [ ] 对生成附图执行节点完整性、连线一致性、正文引用和证据支持检查。
- [x] 接入 PDF 论文输入（带文字层）；Word 与扫描版 PDF（OCR）仍待支持。
- [x] 权利要求书、说明书、摘要、附图、请求书信息的自动起草、检查与修复（PatentDrafter）。
- [ ] 建设可上传、运行、查看证据和人工确认问题的统一 Web 工作台。
- [ ] 引入持久化任务队列、数据库、对象存储、身份认证和调用成本控制。

## 使用边界

- 模型不得补造原始材料未公开的技术事实；材料不足的问题需要发明人确认。
- 评分用于定位交底书材料风险，不代表专利授权概率。
- 当前系统不替代专利代理师的检索、权利要求撰写和法律审阅。
- 提交专利申请前，应由发明人核对事实、参数、附图和实施方式，并由专业人员复核。
- API 密钥只应放在环境变量或被 Git 忽略的 `.env` 中，不要提交到仓库。

## Web 展示

`web/` 是纯静态展示站点，由 GitHub Actions 发布到 GitHub Pages：

- 项目首页：<https://lzlfwow.github.io/PatentClaw/>
- 真实运行示例：<https://lzlfwow.github.io/PatentClaw/example.html>

本地预览：

```bash
python -m http.server 8000 --directory web
```

然后访问 <http://127.0.0.1:8000/>。

## Citation
```
@software{patentclaw2026,
  title       = {PatentClaw: Turning Every Paper into a Filable Invention Disclosure},
  author      = {Liu, Runze and Wu, Junqi and Tang, Kaihua and Yang, Xu and Yang, Ziyue},
  year        = {2026},
  url         = {https://github.com/lzlfwow/PatentClaw},
  institution = {Southeast University and Tongji University}
}
```

## License

本项目采用 [MIT License](LICENSE)。
