# 小说质量 benchmark

SillyDraft harness 接受 `fixture.json story-id output-dir base-url [reviewer-model]`。可选第五个参数把独立审读模型存为正式 `review` 职责，正文、规划、返修和资料整理仍沿用原有模型；不传则审读沿用正文模型。首次运行保存 `run-config.json`，续跑必须使用相同故事和完整模型连接配置；已有未记录配置的旧作品不能中途增加审读模型。四参数旧入口保持兼容。

协议及适用边界见 [novel-benchmark-protocol.md](../../docs/novel-benchmark-protocol.md)。
本次结果、原文证据和评审缺项见 [完整评测报告](../../docs/novel-benchmark-report.md)。
这些入口调用真实生产写作流程；生成和 `judge` 命令会调用真实模型。
`self-check`、`metrics` 和 `summarize` 只使用本地数据。

在仓库根目录启动记录代理，终端会打印端口，同时写入输出目录的 `proxy.json`：

```sh
python3 tool/novel_benchmark/capture_proxy.py build/novel-benchmark/2026-11-05
```

记录代理统一使用 `User-Agent: SillyDraft-Benchmark/1.0`，避免 Tianji 将 Python 默认请求标识拦截为 403。已启动的代理需要在当前任务结束后重启才能加载修改；重启后端口会变化，后续命令使用新 `proxy.json` 中的地址。

以下以端口 `50157` 和开发故事 `tidemark` 为例；保留故事 ID 为 `nightbus`。
每次独立生成使用新目录。同一目录只能运行一个进程，已完成章节可续跑；
恢复前先核对日志、原生任务状态和进程，不能把仍在工作的任务重复启动。
旁路整理失败或已由原生恢复流程标记为中断时，会记录状态和错误后继续，不重新抽样；未结束的任务须先人工核对。主机退出后先备份并确认进程已结束，再调用原生恢复接口；不要把仍在工作的任务标记为中断。

```sh
# 在 packages/sillydraft_core 目录执行：
dart run tool/novel_benchmark.dart ../../tool/novel_benchmark/fixtures.json tidemark ../../build/novel-benchmark/2026-11-05/sillydraft-tidemark http://127.0.0.1:50157/sillydraft-tidemark/v1

# 在仓库根目录执行，InkOS checkout 须已构建 packages/core：
node tool/novel_benchmark/inkos.mjs build/novel-benchmark/inkos-source tool/novel_benchmark/fixtures.json tidemark build/novel-benchmark/2026-11-05/inkos-tidemark http://127.0.0.1:50157/inkos-tidemark/v1

# 两部同输入作品均完成全部 16 章后，在仓库根目录执行：
python3 tool/novel_benchmark/evaluate.py judge tool/novel_benchmark/fixtures.json tidemark build/novel-benchmark/2026-11-05/sillydraft-tidemark build/novel-benchmark/2026-11-05/inkos-tidemark build/novel-benchmark/2026-11-05/judging-baseline-tidemark http://127.0.0.1:50157/judging-baseline-tidemark/v1
```

InkOS 本次固定在 `53adac4e974b54dafda975edc4edd07cad364c18`，安装及构建命令为
`corepack pnpm@10.32.1 install --frozen-lockfile` 和
`corepack pnpm@10.32.1 --filter @actalk/inkos-core build`。
SillyDraft 使用其锁文件：在核心包执行 `dart pub get --enforce-lockfile`。

本地检查和统计：

```sh
python3 tool/novel_benchmark/capture_proxy.py --self-check
python3 tool/novel_benchmark/evaluate.py self-check
python3 tool/novel_benchmark/evaluate.py metrics build/novel-benchmark/2026-11-05/sillydraft-tidemark
python3 tool/novel_benchmark/evaluate.py summarize build/novel-benchmark/2026-11-05/judging-baseline-tidemark
node --check tool/novel_benchmark/inkos.mjs
node tool/novel_benchmark/inkos_test.mjs build/novel-benchmark/inkos-source
# 在 packages/sillydraft_core 目录执行，无真实模型请求：
dart test tool/novel_benchmark_test.dart
```

每个生成目录保存冻结输入、原生状态、逐章结果和 `http/` 下的原始请求与响应。
SillyDraft 逐章导出正文，InkOS 在整本完成后导出，因此途中不能用顶层 TXT 数量比较进度。
InkOS 途中查看 `works/<故事 ID>/source/chapters/index.json`。
统计中的汉字数由同一个函数重算，不混用两个系统自身的字数口径。

盲评每次发起四个请求：两个评委分别评两种 A/B 排序。
`unblinding.json` 保存映射和输入哈希，评委请求中不含系统名称。
无效引文、格式错误或截断输出不会自动重试，原始产物全部保留。
人工确认失败原因后才可指定新的 `--attempt 2`；统计会列出全部有效尝试，不能择优。
若只有部分评审失败，可同时传 `--only 0:0 --only 0:1`（评委索引:排序索引），只补跑已诊断的失败项，避免重复请求已通过的评审；不改变提示词或校验规则。
本次引文提示曾在查看分数前修订，原因及完整重跑规则见协议；修订前对照保留在 `judging-control-tidemark`，修订后主对照在 `judging-control-tidemark-evidence-v2`，不混合统计。每项最多三次尝试，超过则报告缺项。
`http/` 的 usage 是接口返回量，不等于供应商实际计费量，缺失项也不视为零成本。

本次未修改基线保存于 `build/novel-benchmark/2026-11-05/sillydraft-baseline-source.tar`，
来自 `1375544eb15a6eba359f2c0051ca1e42bf1746f2`。
对照生成使用该源码和同一份 benchmark 入口，保留新的独立数据库及请求记录。

## 长篇连续性改进复测

新实验使用 `fixtures-continuity.json`，开发故事为 `projection`，确认故事为 `bindery`。
生成前冻结的改进范围和达标标准见 [长篇连续性方案](../../docs/longform-continuity-plan.md)。
确认集的评分在开发版选择冻结后才解封；不能使用确认集挑选实现。

汇总器对每位评委的两个排序等权平均，保留全部有效尝试；缺少任一单元不算达标。
连续性、因果、伏笔回收三维均值差与八维总分差都不得低于 InkOS 0.3 分，两位评委均须通过。

```sh
python3 tool/novel_benchmark/summarize_continuity.py --self-check
python3 tool/novel_benchmark/summarize_continuity.py build/novel-benchmark/2026-11-06-continuity/judging-v1-projection build/novel-benchmark/2026-11-06-continuity/sillydraft-v1-projection
```

完整小说、请求、评分尝试及版本冻结记录保存在 `build/novel-benchmark/2026-11-06-continuity/`。
该目录是本地实验产物，复现或交接时需单独保留；不把接口返回的 token 用量当成实际账单。

## 补充核验评委可靠性

`audit_evidence.py` 使用 Kaon Router 的 `tianji/kaon/gemini-4-argon`，分别阅读匿名完整作品，按同一组检查项目核对事实、因果和伏笔。程序给段落编号并回填原文，保留原始请求、响应、无效输出和全部出处。它只允许开发故事；确认集仍封存。该审计用于诊断，不代替原有双评委、双排序评分，也不改变达标门槛。

```sh
# 本地测试，不调用模型：
python3 -m unittest discover -s tool/novel_benchmark -p 'audit_evidence_test.py'

# 以下调用真实模型；输出目录必须未使用过：
python3 tool/novel_benchmark/audit_evidence.py calibrate tool/novel_benchmark/evidence-audit-spec.json build/novel-benchmark/2026-11-06-continuity/audit-gemini-calibration-001 http://127.0.0.1:57443/audit-gemini-calibration-001/v1
python3 tool/novel_benchmark/audit_evidence.py audit tool/novel_benchmark/fixtures-continuity.json projection build/novel-benchmark/2026-11-06-continuity/sillydraft-v3-projection tool/novel_benchmark/evidence-audit-spec.json build/novel-benchmark/2026-11-06-continuity/audit-gemini-v3-projection-001 http://127.0.0.1:57443/audit-gemini-v3-projection-001/v1
```

短题校准通过、编号有效都不能证明整本判断正确。关键结论仍须核对前后文、可能的解释和实际运算；不能因为评委漏检就手工改分，也不能反复补评到出现有利分数。

## 段落编号双评委盲评

原逐字引文协议用尽补评次数后，按[预登记修订](../../docs/novel-evaluation-amendment.md)单独重评基线与 V3。维度、模型和门槛不变，程序用作品前缀的段落编号回填原文；原协议的失败和分数保留，不混合汇总。每单元最多三次，已有有效单元不重跑。

```sh
# 本地测试，不调用真实模型：
python3 -m unittest discover -s tool/novel_benchmark -p 'evaluate_sources_test.py'

# 调用真实模型；同一入口也用于冻结后的确认集：
python3 tool/novel_benchmark/evaluate_sources.py tool/novel_benchmark/fixtures-continuity.json projection build/novel-benchmark/2026-11-06-continuity/sillydraft-v3-projection build/novel-benchmark/2026-11-06-continuity/inkos-projection build/novel-benchmark/2026-11-06-continuity/judging-sources-v3-projection http://127.0.0.1:57443/judging-sources-v3-projection/v1
```

`unblinding.json` 记录新协议及脚本哈希；每次 `.resolved.json` 保存被引段落全文。汇总仍用 `summarize_continuity.py`。编号有效不代表论证正确，仍须对关键结论核查前后文。

## 质量评分卡（单章与长线）

用于迭代内置写作提示词，同时给出单章分和长线分，可与固定版本的 InkOS 或另一版本对比。设计见 [评分卡设计](../../docs/superpowers/specs/2026-11-15-quality-scorecard-design.md)。评分标准在 `quality-spec.json`，包括：
- 通用单章检查点；
- 成对比较维度；
- AI 味规则；
- 各题的章纲检查点和全书检查点（目前只有开发题 `projection`）。

改动标准就是换了一把尺子，旧结果不能和新结果直接比较。

网文题在 `fixtures-webnovel.json`。开发题 `junkyard`《灵气复苏，我在旧货站收执念》是原创的“系统 × 灵气复苏”设定，结构按黄金三章、阶段回报、卷末钩子安排。它挂了 `webnovel` 题材配置，额外检查：
- 主角是否主动；
- 爽点是否兑现；
- 有没有毒点；
- 金手指是否守规矩；

成对比较也多一项“爽感”。

交叉评分时重复传 `--judge`，例如 `--judge codex/gpt-6-astra --judge codex/gpt-6.1-sol`。报告的数值取评审平均，小字列出各自的分数；稳定性一节会列出评审之间的一致度。所有请求都经记录代理转发到本机 Magpie（127.0.0.1:3425）。

分三类评判：
- **程序指标**：字数和目标比、AI 味密度、段长均匀度、跨章重复句，不调用模型。
- **检查点**：逐条判 met / partial / violated / uncertain，并给出段落编号。
- **同章成对比较**：两种先后顺序各评一次。

报告不合成总分。非 `development` 的故事默认拒绝，需显式 `--holdout`。评审与写作模型相同时会给出警告，报告中也会标注。

稳定性：
- 温度 0，每个单元默认评 3 次（`--samples`），每次的检查点或维度顺序都轮换，取中位数。
- 报告第一节是稳定性，对照 `quality-spec.json` 的达标线逐项打 ✓ 或 ✗，并列出判断不一致的检查点。没有全部打 ✓ 时，不要用它比较提示词。
- 成对比较的稳定性看汇总胜率在多次判断间的极差。单次判断常在“胜”与“平”之间摇摆，所以只作诊断。逐章胜率也只作参考，单章对比以检查为准。
- 有效结果按请求内容缓存在 `build/novel-benchmark/quality-cache/`（可用 `--cache` 指定），换目录重评同一部书会直接复用，分数完全相同。

```sh
# 不调用模型：
python3 tool/novel_benchmark/quality.py metrics tool/novel_benchmark/fixtures-continuity.json projection build/novel-benchmark/2026-11-06-continuity/sillydraft-v3-projection
python3 -m unittest discover -s tool/novel_benchmark -p 'quality_test.py'

# 快速循环：只写前 4 章（在 packages/sillydraft_core 目录执行），之后加大 K，在同一目录续写：
NOVEL_BENCHMARK_CHAPTERS=4 dart run tool/novel_benchmark.dart ../../tool/novel_benchmark/fixtures-continuity.json projection ../../build/novel-benchmark/<日期>/sillydraft-<版本>-projection http://127.0.0.1:<端口>/sillydraft-<版本>-projection/v1

# 以下调用真实模型；--judge 可重复，建议不要用写作模型当评审：
python3 tool/novel_benchmark/quality.py check tool/novel_benchmark/fixtures-continuity.json projection <作品目录> <检查输出目录> http://127.0.0.1:<端口>/<名称>/v1 --judge codex/gpt-6-astra
python3 tool/novel_benchmark/quality.py compare tool/novel_benchmark/fixtures-continuity.json projection <作品目录> build/novel-benchmark/2026-11-06-continuity/inkos-projection <比较输出目录> http://127.0.0.1:<端口>/<名称>/v1 --judge codex/gpt-6-astra --right-label InkOS

# 生成 HTML 评分卡。每个检查目录对应一部书，按传入顺序并排；比较目录的标签与检查目录相同时，并入逐章对照：
python3 tool/novel_benchmark/quality.py report <报告.html> <检查输出目录>... <比较输出目录>...
```

续跑规则：
- 已有有效结果的单元会跳过，作品写长后再运行只补新章节和更长的全书检查。
- 无效结果原样保留，不会重发；诊断后用 `--attempt 2` 只重跑仍无效的单元，每个单元最多三次。
- 连接失败、什么都没收到时，可以重发同一次尝试。
- 前面章节或标准有改动时拒绝续跑，需要换新目录。

判断改动是否有效之前，先比较两次未改代码的生成（例如 `sillydraft-v3-projection` 与 `sillydraft-v3-control-projection`），看清随机波动有多大。

## 通用评估技能：方案对比与模型对比（`novel-eval`）

完整的标准化操作手册已封装为仓库内技能 [`.agents/skills/novel-eval/SKILL.md`](../../.agents/skills/novel-eval/SKILL.md)，支持：
- **方案 vs 方案**：SillyDraft、InkOS、纯模型基线（`direct_model.py`）及任意外部方案导入（`import_run.py pack`）；
- **模型 vs 模型**：`capture_proxy.py` 支持 `--upstream` / `--api-key`，`novel_benchmark.dart` / `inkos.mjs` 支持 `NOVEL_BENCHMARK_WRITER`、`NOVEL_BENCHMARK_CHAPTERS` 覆盖，`direct_model.py` 提供统一提示词的纯模型直连基线，`quality.py` 允许不同 `writerModel` 的 run 并排比较并在报告中自动识别「模型对比 / 方案对比」及逐对象标注自评告警；
- **多题材原创题集**：`fixtures-genres.json` + `--spec tool/novel_benchmark/quality-spec-genres.json`（保留原冻结 `quality-spec.json` 不变），涵盖女频古言快穿（`brocade_ledger`）、无限智斗（`seven_day_game`，对标《十日终焉》赛道）、民俗戏道末世（`opera_ash`，对标《我不是戏神》赛道）、玄幻（`sword_furnace`）、科幻（`orbital_salvage`）、都市鉴宝（`antique_eye`）、规则怪谈（`rule_hospital`）、历史权谋（`salt_envoy`）、年代实业（`factory_1988`）和留出刑侦推理（`mirror_detective`）；
- **本地参考样本校准**：`import_run.py calibrate` 针对本地合法参考样章计算离线指标四分位基线并与待评 run 对照。

本地扩展测试（无真实模型请求）：

```sh
python3 -m unittest discover -s tool/novel_benchmark -p 'eval_extensions_test.py' -v
```
