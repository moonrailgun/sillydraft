---
name: novel-eval
description: >-
  评估中文长篇小说写作「解决方案 vs 解决方案」（如 SillyDraft vs InkOS、提示词版本对比、自定义写作工作流）
  与「模型 vs 模型」（同方案换模型或统一极简基线纯测模型），覆盖离线程序指标、单章与长线质量评分卡、
  多题材网文评估、本地参考样本校准及整本双评委盲评。当用户要求对比写作方案、对比不同大模型写小说能力、
  跑小说质量评测/评分卡、导入外部作品评测、或用本地参考小说校准评估指标时使用。
---

# 小说写作多方案 / 多模型评估技能 (`novel-eval`)

本技能将仓库 `tool/novel_benchmark/` 与 `packages/sillydraft_core/tool/novel_benchmark.dart` 封装为标准化评测工作流，支持四类核心场景：

1. **方案 vs 方案**：固定同一写作模型与固定题集，对比不同写作系统或提示词版本（如 `SillyDraft` vs `InkOS`、`DirectLLM` 裸模型基线、或导入的任意外部 Agent）。
2. **模型 vs 模型**：固定同一方案（`DirectLLM` 纯模型基线，或在 `SillyDraft` / `InkOS` 中切换 `NOVEL_BENCHMARK_WRITER`），对比多个大模型的长篇写作表现。
3. **本地参考样本校准**：读取用户自备的本地合法参考小说/样章（不爬取受版权/反爬保护的商业平台），统计离线指标分布并与待评作品对照，区分“题材常规风格”与“真实 AI 味异常”。
4. **整本双评委盲评**：作为大版本冻结前的最终确认基线（使用未修改的冻结脚本 `evaluate_sources.py` + `summarize_continuity.py`）。

---

## 核心纪律（执行前必读）

- **真实模型调用需明确授权**：离线指标（`metrics`）、本地校准（`calibrate`）和单元测试不调模型；启动生成或评委打分前，先确认目标题集、模型、章节数 `K` 与网关地址。
- **严防自评偏差**：评审模型（`--judge`）尽量与所有待评写作模型及内部审读模型不同；优先用两个不同家族的评委交叉评分（重复传 `--judge`）。
- **稳定性先于结论**：报告首节检查评分稳定性达标线（逐条一致 ≥ 0.85、二值一致 ≥ 0.90、极差 ≤ 0.10、多评委二值一致 ≥ 0.80）；未达标前不用分数下结论，先审视不稳定条目。
- **开发集与确认集隔离**：非 `development` 题目（如 `nightbus`、`bindery`、`curtain`、`mirror_detective`）默认封存，仅在候选方案冻结后加 `--holdout` 解封验证，绝不用确认集调参。
- **证据保留与不可篡改**：绝不静默重试失败评委响应，绝不改动冻结协议脚本（`evaluate.py`、`evaluate_sources.py`、`audit_evidence.py`）和历史冻结 `fixtures*.json` / `quality-spec.json`。
- **对比前看随机波动**：结论差距应明显大于同一代码/模型重跑两次的随机波动，不凭单次微小分差宣称胜出，且始终核验原文引文上下文。
- **版权与访问控制边界**：不得使用爬虫、逆向下载工具或绕过反爬/加密字体去批量抓取商业小说平台正文；参考样本仅使用原创题集或用户自行合法提供的本地文本。

---

## 标准执行流程

### 第一步：确定评测矩阵与题集

先明确要跑的对比维度并新建独立实验目录（例如 `build/novel-benchmark/<日期>-<主题>/`）：

| 场景 | 固定变量 | 变化变量 | 推荐生成入口 |
| --- | --- | --- | --- |
| **方案 vs 方案** | 同一 `fixture + story + writerModel` | 方案/提示词版本 | `novel_benchmark.dart`、`inkos.mjs`、`direct_model.py`、`import_run.py pack` |
| **模型 vs 模型（纯模型）** | 同一 `fixture + story` + `DirectLLM` 统一提示词 | `--writer <model>` | `tool/novel_benchmark/direct_model.py` |
| **模型 vs 模型（同方案）** | 同一 `fixture + story` + 同一方案 | `NOVEL_BENCHMARK_WRITER=<model>` | `novel_benchmark.dart` 或 `inkos.mjs` |
| **工作流增益评估** | 同一 `fixture + story + writerModel` | `DirectLLM` vs `SillyDraft` / `InkOS` | 同模型分别跑 `direct_model.py` 与完整工作流 |

可选题集与对应评分标准（详情见 [references/genre-profiles.md](./references/genre-profiles.md)）：

- **多题材网文套件（推荐）**：`tool/novel_benchmark/fixtures-genres.json` + `--spec tool/novel_benchmark/quality-spec-genres.json`
  - **女频古言 / 快穿**：`brocade_ledger`《穿成炮灰嫡女后，我靠查账掀翻侯府》（女频古言·快穿·宅斗逆袭，`female_lead`，`development`）
  - **无限智斗（对标《十日终焉》赛道）**：`seven_day_game`《七日棋局》（无限流·智斗博弈·时间循环，`death_game`，`development`）
  - **民俗戏道末世（对标《我不是戏神》赛道）**：`opera_ash`《灰雾戏台》（末世奇幻·中式民俗·戏道扮演，`folk_apocalypse`，`development`）
  - **玄幻**：`sword_furnace`《百炼废剑：从杂役开始的斩妖路》（东方玄幻·升级流，`xuanhuan`，`development`）
  - **科幻**：`orbital_salvage`《赤道轨道拾荒者》（星际废土·硬核求生，`scifi`，`development`）
  - **都市**：`antique_eye`《掌眼：从旧货街开始的鉴宝人生》（现代职业逆袭·鉴宝商战，`urban_modern`，`development`）
  - **规则怪谈**：`rule_hospital`《夜班急诊七条守则》（规则怪谈·悬疑脑洞，`rules_horror`，`development`）
  - **历史架空**：`salt_envoy`《寒门盐账》（历史架空·权谋种田，`historical`，`development`）
  - **年代实业**：`factory_1988`《1988：红星机电厂》（年代文·实业创业，`era_business`，`development`）
  - **刑侦确认题**：`mirror_detective`《失声证词》（都市悬疑·刑侦推理，`mystery`，`holdout` 封存确认题）
- **原有冻结题集**（默认 `quality-spec.json`）：
  - `fixtures-webnovel.json`：`junkyard`《灵气复苏，我在旧货站收执念》（都市系统·灵气复苏，`development`）
  - `fixtures-continuity.json`：`projection`《雨停后的放映场》（现实长线，`development`）/ `bindery`（`holdout`）
  - `fixtures-foundation.json`：`projection` / `curtain`（`holdout`）
  - `fixtures.json`：`tidemark` / `nightbus`（`holdout`）

> 快速迭代建议先设 `NOVEL_BENCHMARK_CHAPTERS=4`（覆盖黄金三章 + 第 4 章转折）验证方向，再加大 `K` 到 8 / 16 在同一目录续写；`quality.py check` 仅评已写章节与 `until <= K` 的长线检查点。

---

### 第二步：启动透明录制代理

所有真实模型请求优先经过本地录制代理，完整保留请求体、流式响应、耗时与 usage：

```sh
# 默认转发本机 Magpie (http://127.0.0.1:3425, Bearer magpie)
python3 tool/novel_benchmark/capture_proxy.py build/novel-benchmark/<实验目录>

# 或指定任意 OpenAI 兼容上游网关与 Key
python3 tool/novel_benchmark/capture_proxy.py build/novel-benchmark/<实验目录> \
  --upstream https://api.example.com/v1 --api-key "$API_KEY"
```

从 `build/novel-benchmark/<实验目录>/proxy.json` 读取 `baseUrl`（形如 `http://127.0.0.1:<端口>`），每个运行单元分配独立 `<tag>` 路由：`http://127.0.0.1:<端口>/<tag>/v1`。

---

### 第三步：运行待评方案 / 模型（或导入外部正文）

各适配器详细命令见 [references/adapters.md](./references/adapters.md)，常用速查：

```sh
# 1) SillyDraft（支持 NOVEL_BENCHMARK_WRITER / NOVEL_BENCHMARK_CHAPTERS / 第5参数独立审读模型）
(cd packages/sillydraft_core && \
  NOVEL_BENCHMARK_CHAPTERS=4 NOVEL_BENCHMARK_WRITER="<model>" \
  dart run tool/novel_benchmark.dart \
    ../../tool/novel_benchmark/fixtures-genres.json rule_hospital \
    ../../build/novel-benchmark/<实验目录>/sillydraft-m1 \
    http://127.0.0.1:<端口>/sillydraft-m1/v1)

# 2) InkOS（支持 NOVEL_BENCHMARK_WRITER / NOVEL_BENCHMARK_CHAPTERS）
NOVEL_BENCHMARK_CHAPTERS=4 NOVEL_BENCHMARK_WRITER="<model>" \
node tool/novel_benchmark/inkos.mjs build/novel-benchmark/inkos-source \
  tool/novel_benchmark/fixtures-genres.json rule_hospital \
  build/novel-benchmark/<实验目录>/inkos-m1 \
  http://127.0.0.1:<端口>/inkos-m1/v1

# 3) DirectLLM 纯模型统一基线（纯模型对比或无框架基线）
python3 tool/novel_benchmark/direct_model.py \
  tool/novel_benchmark/fixtures-genres.json rule_hospital \
  build/novel-benchmark/<实验目录>/direct-model-a \
  http://127.0.0.1:<端口>/direct-model-a/v1 \
  --writer "<model-a>" --chapters 4

# 4) 导入任意外部方案/人工样本目录或合并文件
python3 tool/novel_benchmark/import_run.py pack \
  tool/novel_benchmark/fixtures-genres.json rule_hospital \
  /path/to/external/chapters \
  build/novel-benchmark/<实验目录>/ext-agent \
  --solution "ExternalAgent" --writer "<model>" --strip-heading
```

---

### 第四步：运行评分卡、离线指标与 HTML 报告

```sh
SPEC=tool/novel_benchmark/quality-spec-genres.json
FIX=tool/novel_benchmark/fixtures-genres.json
STORY=rule_hospital

# 1) 离线程序指标（零费用，立即查看篇幅、AI 味与跨章重复句）
python3 tool/novel_benchmark/quality.py metrics "$FIX" "$STORY" \
  build/novel-benchmark/<实验目录>/<run> --spec "$SPEC"

# 2) 单章 + 长线检查点（建议双评委交叉，避开写作模型）
python3 tool/novel_benchmark/quality.py check "$FIX" "$STORY" \
  build/novel-benchmark/<实验目录>/<run-a> \
  build/novel-benchmark/<实验目录>/check-a \
  http://127.0.0.1:<端口>/check-a/v1 \
  --spec "$SPEC" --label "方案A / 模型A" \
  --judge "<judge-1>" --judge "<judge-2>"

# 3) （可选）同章成对比较（仅供参考，不设达标线）
python3 tool/novel_benchmark/quality.py compare "$FIX" "$STORY" \
  build/novel-benchmark/<实验目录>/<run-a> \
  build/novel-benchmark/<实验目录>/<run-b> \
  build/novel-benchmark/<实验目录>/pair-ab \
  http://127.0.0.1:<端口>/pair-ab/v1 \
  --spec "$SPEC" --left-label "方案A / 模型A" --right-label "方案B / 模型B" \
  --judge "<judge-1>" --judge "<judge-2>"

# 4) 生成独立可交互 HTML 评分卡（支持 2–8 个对象并排）
python3 tool/novel_benchmark/quality.py report \
  build/novel-benchmark/<实验目录>/scorecard.html \
  build/novel-benchmark/<实验目录>/check-a \
  build/novel-benchmark/<实验目录>/check-b \
  build/novel-benchmark/<实验目录>/pair-ab
```

> 若有单元判定失败（`.invalid.json`），先人工排查失败原因再显式传 `--attempt 2`（最多 3 次）；网络中断未收完（`TRANSPORT`）可直接重跑同一次尝试。有效结果自动按请求哈希缓存，复评完全复现。

---

### 第五步：本地参考样本校准（可选）

若用户提供本地合法参考小说（单本 `.txt`/`.md`、章节目录或多书文件夹），用离线校准建立真实文本分布基线，防止把题材常态误判为 AI 味缺陷：

```sh
python3 tool/novel_benchmark/import_run.py calibrate \
  /path/to/local-reference-novels \
  --spec tool/novel_benchmark/quality-spec-genres.json \
  --compare build/novel-benchmark/<实验目录>/<run-a> \
  --compare build/novel-benchmark/<实验目录>/<run-b> \
  --out build/novel-benchmark/<实验目录>/calibration.json \
  --markdown build/novel-benchmark/<实验目录>/calibration.md
```

---

### 第六步：解读结果与归因复核

按 [references/methodology.md](./references/methodology.md) 完成结论交付：

1. **先查稳定性**：确认 HTML 评分卡首节全部检查稳定性打 `✓`；若某项不稳定，优先报告不稳定条目而不强行比较高低。
2. **分层汇报，不拼总分**：分别列出单章章纲兑现、单章通用检查、题材专项检查、长线检查（设定/连续性/伏笔/布局/人物）、篇幅目标比与 AI 味程序指标，以及每组方案/模型的请求次数与 token 用量（明确注明接口返回量不等于实际账单）。
3. **核查原文证据**：对前 3–5 项造成分差的关键 `partial`/`violated` 条目，必须回看 `.resolved.json` 引文和上下文，排除评委误判后再给出改进建议。
4. **需要最终整本确认时**：按 [references/methodology.md](./references/methodology.md) 执行 `evaluate_sources.py` + `summarize_continuity.py` 段落编号双评委盲评。

---

## 本地自检命令（零模型调用）

改动评测脚本、题集或标准后，先执行全部本地验证：

```sh
python3 tool/novel_benchmark/capture_proxy.py --self-check
python3 tool/novel_benchmark/evaluate.py self-check
python3 tool/novel_benchmark/summarize_continuity.py --self-check
python3 -m unittest discover -s tool/novel_benchmark -p '*_test.py' -v
node --check tool/novel_benchmark/inkos.mjs
(cd packages/sillydraft_core && dart test tool/novel_benchmark_test.dart)
```
