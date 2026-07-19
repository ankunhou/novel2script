# Novel2Script

把一部长篇中文小说改编为一部或多部连续电影剧本的可恢复 CLI。

Python 负责确定性流程，Agno 调用 DeepSeek；模型输入输出经过 Pydantic 校验。原著、
中间产物、审查问题和每次场景修订均可追溯，程序不会修改原著文件。

## 技术栈

- uv、Python 3.12、Ruff、Pydantic、Typer
- Agno、DeepSeek（默认 `deepseek-v4-pro`）
- ReportLab、pypdf（中文剧本 PDF）

## 安装与密钥

```powershell
uv sync
uv run n2s --help
```

在项目目录或任意祖先目录的 `.env` 中配置：

```dotenv
DEEPSEEK_API_KEY=你的密钥
```

程序选择距离项目最近的 `.env`。密钥不会写入配置、日志或生成物。

## 推荐：一键运行

先初始化项目，再从任意目录通过全局 `--project` 指定它：

```powershell
uv run n2s init "电影项目" --name "星港余烬三部曲"
uv run n2s --project "电影项目" run --source "星港余烬.txt" --films 3
```

如果一个项目目录下还保留了带 `novel2script.toml` 的旧项目，程序在子目录执行时会按
“最近配置”切换上下文。`n2s doctor` 会纯本地提示这类嵌套配置；此时请始终显式传入
`--project`，避免把产物写入错误项目。

`status` 会重新验证当前依赖链，而不只重放历史成功记录；`doctor` 只做本地配置、
缓存内容哈希、审批门、字体、写入权限和嵌套项目诊断，不会发起网络请求：

```powershell
uv run n2s --project "电影项目" status
uv run n2s --project "电影项目" doctor
```

默认在三个需要判断的节点暂停：改编方案、每部 Treatment/场景卡、锁稿。按提示批准后
执行 `resume`，所有已完成调用通过内容指纹和检查点复用：

```powershell
uv run n2s --project "电影项目" approve candidate-01
uv run n2s --project "电影项目" resume
uv run n2s --project "电影项目" approve-stage treatment --film 1
uv run n2s --project "电影项目" approve-stage scene-cards --film 1
uv run n2s --project "电影项目" resume
uv run n2s --project "电影项目" lock --film 1
uv run n2s --project "电影项目" resume
```

需要无人值守时，必须显式授权自动批准：

```powershell
uv run n2s --project "电影项目" run `
  --source "第七卷.txt" --films 3 --revision-rounds 1 --auto-approve
```

## 分阶段工作流

```powershell
uv run n2s ingest "小说.txt"
uv run n2s analyze --dry-run
uv run n2s analyze --pilot 3
uv run n2s analyze
uv run n2s plan --films 3 --runtime 110
uv run n2s plan-list
uv run n2s approve candidate-01
uv run n2s outline

# 每部均需批准；多部电影批准完后建立跨部状态
uv run n2s approve-stage treatment --film 1
uv run n2s approve-stage scene-cards --film 1
uv run n2s voice-bible
uv run n2s continuity

uv run n2s draft --film 1
uv run n2s review --film 1
uv run n2s quality --film 1 --mode dialogue
uv run n2s quality --film 1 --mode actionability
uv run n2s quality --film 1 --mode rhythm
uv run n2s revise --film 1
uv run n2s converge --film 1 --max-rounds 3
```

`review` 同时执行确定性连续性和可复算的篇幅/时长估算检查。连续性账本覆盖人物位置、修为、伤势、
生死、知识、关系和道具；时长由对白速度、动作节拍、字符数和标准排版行数计算，不采信
模型自报分钟数。这是可配置的工程估算，不等同于拍摄完成后的实际片长。`converge` 按场景预算定向修订并逐轮复算；
全片严重不足或修订无效时，
只生成场景卡重规划提案，不会静默覆盖已批准大纲：

```powershell
uv run n2s replan-apply --film 1 --note "确认补足结构缺口"
uv run n2s approve-stage scene-cards --film 1
uv run n2s draft --film 1
```

默认验收范围、结构回退阈值和最小轮次进展可在配置的 `[quality]` 中调整；
对白/旁白/动作速率、节拍停顿和每页行数在 `[estimation]` 中调整。每份篇幅报告都保存
完整估算参数和版本，便于复算与比较。

## 版本、问题和锁稿

每场修订保存为 `R001`、`R002` 等不可变版本，始终使用最新版本作为下一次输入：

```powershell
uv run n2s revision-history F01-S003 --film 1
uv run n2s revision-diff F01-S003 --film 1 --from 0 --to 2
uv run n2s rollback F01-S003 --film 1 --version 1 --note "恢复原对白节奏"
```

需要程序员或编剧手工精修单场时，先导出带基线指纹的 JSON 编辑包，修改其中的 `scene`
后再导入。导入必须说明目的，会自动进入修订链并立即重跑连续性、篇幅和模型审查：

```powershell
uv run n2s scene-export F01-S003 --film 1
uv run n2s scene-import F01-S003 "output/edits/F01-S003.edit.json" `
  --film 1 --note "收紧父子冲突" --resolve ISS-F01-007
```

如果导出后场景已产生新版本，旧编辑包会被拒绝，避免覆盖他人或模型的新修订。

审查问题保留稳定 ID 和 `open / resolved / accepted / rejected / regressed` 生命周期：

```powershell
uv run n2s issue-status ISS-F01-007 accepted --film 1
```

从旧版问题账本升级时先做只读预演，再以明确原因归档旧账本并建立当前草稿纪元：

```powershell
uv run n2s issue-rebuild --film 1
uv run n2s issue-rebuild --film 1 --apply --reason "升级到分范围问题账本"
```

新草稿会进入新纪元；完整审查和已运行的专项检查分别记录检查范围，旧草稿问题不会
误阻当前锁稿，缺失或过期的必要范围也不会被静默放行。

锁稿后不能重新生成初稿，但仍可通过 `revise` 留痕修订；需要重生成时先明确解锁：

```powershell
uv run n2s lock --film 1 --note "制片会议通过"
uv run n2s unlock --film 1 --note "结构调整"
```

`lock` 会重新验证审查是否对应当前修订、是否仍有 `open/regressed` 严重问题，以及正文
确定性时长估算是否在 `[quality]` 配置范围内。`--auto-approve` 不会代替人工锁稿。确需带风险
锁定时必须显式留下审计原因：

```powershell
uv run n2s lock --film 1 --override-reason "试映版暂时接受篇幅偏差"
```

## 专业交付和报告

```powershell
uv run n2s metrics --film 1
uv run n2s breakdown --film 1
uv run n2s export --film 1 --format fountain
uv run n2s export --film 1 --format fdx
uv run n2s export --film 1 --format pdf
```

默认只能导出与当前有效锁稿对应的最终交付，文件名为 `film-01-final.*`。确需在锁稿前交流时，
必须显式导出并标记工作稿：

```powershell
uv run n2s export --film 1 --format pdf --working
```

工作稿文件名为 `film-01-working.*`，不会被冒充为最终交付。

- FDX 可导入 Final Draft 等编剧软件。
- PDF 自动发现并嵌入可用的中文字体，包含标题页、自动场号、修订日期、页眉和剧本页码；
  可通过 `N2S_PDF_FONT` 指定 TTF/TTC 字体文件。导出后会重新验证字体嵌入、中文文本、
  页眉和逐页页码；找不到可嵌入字体时明确失败，不再回退到可能乱码的未嵌入 CID 字体。
  Ubuntu/Debian 建议安装 ReportLab 可直接嵌入的 `fonts-wqy-zenhei`，视觉回归另需
  `poppler-utils`。`fonts-noto-cjk` 默认使用 PostScript 轮廓，不能直接交给 ReportLab
  的 `TTFont` 嵌入。
- `breakdown` 输出场景表、角色出场表、地点表和道具表（UTF-8 BOM CSV）。
- `metrics` 显示模型调用、Token、美元费用和剩余估算；加 `--film` 同时输出正文篇幅报告。
  费用按 [DeepSeek 官方 V4 价格表](https://api-docs.deepseek.com/quick_start/pricing/)
  区分缓存命中输入、未命中输入和输出 Token，并记录价格版本与来源。旧指标会按当前表回算并
  明确标记为估算；未知模型显示为未计价，不会静默记为零。

结构化剧本支持动作、对白、画外音、离屏对白、双人对白、旁白、蒙太奇、交叉剪辑、
字幕、特殊段落和转场。场景及关键动作携带 `source_refs`，可定位原著分块。

## 金标准质量回归

内置短场景同时执行原著事实、禁用事实、人物、引用和确定性篇幅硬检查，并用低温模型评审
忠实度、连续性和对白。套件可配置多个模型与创作温度，报告记录 Prompt 版本；传入历史
报告时会计算同名变体的分数变化：

```powershell
uv run n2s quality-eval
uv run n2s quality-eval --baseline "output/evaluations/departure-choice-v1-latest.json"
```

默认测试不会访问网络。显式授权后可运行一个变体、一个案例的真实 DeepSeek 集成测试
（两次结构化调用：写作和评分）：

```powershell
$env:N2S_RUN_LIVE_EVAL="1"
uv run pytest tests/test_evaluation.py -m integration
```

## 从全集拆卷

```powershell
uv run n2s split-volume "长篇小说.txt" --volume 2 --output "长篇小说_第二卷.txt"
```

拆卷只做本地标题边界识别，输出统一为 UTF-8，不调用模型。特殊标题可用 `--pattern`。

## 产物目录

```text
novel2script.toml                 用户配置
.novel2script/state.json          阶段状态
artifacts/source/                 规范化原文和章节索引
artifacts/analysis/               故事圣经、人物语言档案
artifacts/approvals/              Treatment、场景卡批准指纹
artifacts/outlines/               Treatment、Sequence、场景卡、跨部状态
artifacts/drafts/                 场景初稿、汇总剧本、不可变修订链
artifacts/reviews/                审查报告、问题账本、连续性报告
artifacts/metrics/                调用指标、确定性篇幅/时长估算报告
artifacts/locks/                  锁稿基线和审计历史
output/pdf/                       中文分页剧本
output/reports/                   篇幅报告和制片拆解表
output/evaluations/               金标准质量评测和历史基线
output/*.fountain、*.fdx          编剧软件交换文件
```

提示词、结构化输出 Schema、真实 Prompt 输入或上游内容变化都会使旧缓存明确过期。每份缓存还会
核对自身内容哈希，拒绝未经登记的直接改写。本版缓存戳增加了内容哈希；旧 `.meta.json` 会被安全地视为
过期，需从 `analyze`/`plan` 起重新生成相关缓存。模型审查按批次保存恢复点，中断后只重跑未完成批次。
旧产物不会被自动删除。

## 内容与版权

本仓库只授权 Novel2Script 软件代码，不授予任何小说、剧本、模型输入或模型输出的内容权利。
使用者必须确保对输入材料及生成内容拥有合法的使用、改编和传播权限，并遵守模型服务商条款。

示例、快照和自动化测试均使用原创或合成内容。原著、运行状态、模型输入、生成剧本和内部执行记录
不得提交到版本库或发布包；如需报告问题，请先提供不含受保护内容和个人数据的最小复现。

## 参与贡献

贡献前请阅读 [CONTRIBUTING.md](./CONTRIBUTING.md) 和
[CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md)。安全问题请按 [SECURITY.md](./SECURITY.md)
私密报告，不要在公开 Issue 中披露未修复漏洞或密钥。

## 许可证

本项目采用 [MIT License](./LICENSE)。

## 开发检查

```powershell
uv lock --check
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest --cov=novel2script --cov-branch --cov-report=term-missing
uv build
$env:N2S_REQUIRE_DIST="1"
uv run pytest tests/test_packaging.py
```

测试覆盖真实长篇本地分块、修订中断恢复、问题回归、连续性规则、导出快照、中文 PDF、
锁稿和一键断点续跑。所有 Python 文件均受 300 行上限约束。发布构建使用显式白名单；
`.env`、`novels/`、`.novel2script/`、`artifacts/`、`output/`、`tmp/`、内部执行文档和 `AGENTS.md`
不得进入发行包；已有当前版本归档即会被默认测试审计。
