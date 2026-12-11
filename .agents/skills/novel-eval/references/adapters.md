# 适配器、网关与运行目录规范

本文件说明如何对接各类写作解决方案、不同模型、自定义网关及外部生成作品。

---

## 1. 标准运行目录契约（Run Directory Contract）

任何方案或模型，只要产出以下目录结构，就可以直接进入 `quality.py metrics / check / compare / report` 和 `import_run.py calibrate`：

```text
<run-dir>/
├── fixture.json       # 所用题集快照（校验 story 内容与 chapterCharacters 一致，允许不同 writer）
├── run-meta.json      # 方案与模型元数据（solution, writerModel, reviewerModel?, notes?）
├── 01.txt             # 第 1 章纯正文（UTF-8，连续编号 01.txt .. NN.txt）
├── 01.json            # 第 1 章统计/任务元数据（可选，含 hanzi/usage 等）
├── 02.txt
└── ...
```

`run-meta.json` 示例：
```json
{
  "solution": "SillyDraft",
  "writerModel": "group/gemini-4-argon",
  "reviewerModel": "codex/gpt-6-astra",
  "story": "rule_hospital",
  "chapterTarget": 2000,
  "notes": "prompt-v6-no-summary-ending"
}
```

---

## 2. 录制代理与自定义模型网关 (`capture_proxy.py`)

```sh
# 方式 A：默认转发本机 Magpie (http://127.0.0.1:3425, Bearer magpie)
python3 tool/novel_benchmark/capture_proxy.py build/novel-benchmark/<实验目录>

# 方式 B：转发任意 OpenAI 兼容网关（OpenRouter / DeepSeek / 自建中转等）
python3 tool/novel_benchmark/capture_proxy.py build/novel-benchmark/<实验目录> \
  --upstream https://openrouter.ai/api/v1 \
  --api-key "$OPENROUTER_API_KEY" \
  --timeout 900

# 方式 C：如果不同进程各自传不同 Key，开启 --pass-auth 透传客户端 Authorization
python3 tool/novel_benchmark/capture_proxy.py build/novel-benchmark/<实验目录> \
  --upstream https://api.example.com/v1 --pass-auth
```

- 代理会自动在 `<实验目录>/proxy.json` 写出实际监听端口；
- 请求路由格式：`http://127.0.0.1:<端口>/<tag>/v1`（`<tag>` 允许 `[a-z0-9_-]`）；
- 所有请求/响应/耗时落盘到 `<实验目录>/<tag>/http/`。

---

## 3. SillyDraft 适配器 (`packages/sillydraft_core/tool/novel_benchmark.dart`)

运行真实 `WritingService → TaskRunner → 审读与自动采纳 → SidecarAgent` 全链路。

```sh
cd packages/sillydraft_core

# 基础用法（读 fixture['writer']）
dart run tool/novel_benchmark.dart \
  ../../tool/novel_benchmark/fixtures-genres.json rule_hospital \
  ../../build/novel-benchmark/<实验目录>/sd-run \
  http://127.0.0.1:<端口>/sd-run/v1

# 换写作模型 + 指定前 K 章 + 指定独立内部审读模型（第 5 参数）+ 自定义备注
NOVEL_BENCHMARK_WRITER="deepseek/deepseek-v3.2" \
NOVEL_BENCHMARK_CHAPTERS=4 \
NOVEL_BENCHMARK_SOLUTION="SillyDraft-V6" \
NOVEL_BENCHMARK_NOTES="测试新章尾提示词" \
NOVEL_BENCHMARK_API_KEY="magpie" \
dart run tool/novel_benchmark.dart \
  ../../tool/novel_benchmark/fixtures-genres.json rule_hospital \
  ../../build/novel-benchmark/<实验目录>/sd-deepseek \
  http://127.0.0.1:<端口>/sd-deepseek/v1 \
  "codex/gpt-6-astra"
```

环境变量：
- `NOVEL_BENCHMARK_WRITER`：覆盖 `fixture.json` 中的 `writer` 模型；
- `NOVEL_BENCHMARK_CHAPTERS`：只写到第 `K` 章即停，调大 `K` 后可在同目录续写；
- `NOVEL_BENCHMARK_API_KEY`：覆盖默认 `magpie`；
- `NOVEL_BENCHMARK_SOLUTION` / `NOVEL_BENCHMARK_NOTES`：写入 `run-meta.json` 供报告区分版本。

续跑要求：同一目录的 `run-config.json` 冻结了故事和模型配置，换模型或换审读模型必须使用新目录。

---

## 4. InkOS 适配器 (`tool/novel_benchmark/inkos.mjs`)

运行固定版本 InkOS 的真实 `PipelineRunner.initBook / writeChapters` 与原生 `longform-novel` 技能。

```sh
# 确认 InkOS checkout 已构建 packages/core：
# corepack pnpm@10.32.1 install --frozen-lockfile
# corepack pnpm@10.32.1 --filter @actalk/inkos-core build

NOVEL_BENCHMARK_WRITER="group/gemini-4-argon" \
NOVEL_BENCHMARK_CHAPTERS=4 \
node tool/novel_benchmark/inkos.mjs \
  build/novel-benchmark/inkos-source \
  tool/novel_benchmark/fixtures-genres.json rule_hospital \
  build/novel-benchmark/<实验目录>/inkos-gemini \
  http://127.0.0.1:<端口>/inkos-gemini/v1
```

支持环境变量：`NOVEL_BENCHMARK_WRITER`、`NOVEL_BENCHMARK_CHAPTERS`、`NOVEL_BENCHMARK_API_KEY`、`NOVEL_BENCHMARK_SOLUTION`、`NOVEL_BENCHMARK_NOTES`。

---

## 5. DirectLLM 纯模型统一基线 (`tool/novel_benchmark/direct_model.py`)

剥离规划/审读/记忆系统，用统一极简系统提示词 + 完整前文逐章直连 OpenAI 兼容接口生成：

```sh
python3 tool/novel_benchmark/direct_model.py \
  tool/novel_benchmark/fixtures-genres.json rule_hospital \
  build/novel-benchmark/<实验目录>/direct-claude \
  http://127.0.0.1:<端口>/direct-claude/v1 \
  --writer "anthropic/claude-sonnet-4.5" \
  --chapters 4 \
  --temperature 0.7 \
  --max-tokens 16000 \
  --context-chars 120000 \
  --solution "DirectLLM" \
  --notes "纯模型基线"
```

- 超过 `--context-chars` 时自动保留最近章节全文，并对更早章节做确定性首尾节略（记录在每章 `.json` 的 `historyTruncated` 中）；
- 断点续跑：调大 `--chapters` 在同一目录重跑即可跳过已完成章节；
- 禁止在同一目录更换 `--writer` 或 `--temperature`。

---

## 6. 任意外部方案 / 人工作品导入 (`tool/novel_benchmark/import_run.py pack`)

用于接入其他写作 Agent（如 `awesome-novel`、CrewAI、人工试写、第三方产品导出）的结果：

```sh
# 从章节目录导入（自动按数字自然排序 01.txt / 1.md / 第1章.txt 等）
python3 tool/novel_benchmark/import_run.py pack \
  tool/novel_benchmark/fixtures-genres.json rule_hospital \
  /path/to/chapters-dir \
  build/novel-benchmark/<实验目录>/other-solution \
  --solution "AwesomeNovel" \
  --writer "deepseek/deepseek-v3.2" \
  --strip-heading

# 或从单个合并 txt/md 自动按「第X章 / Chapter N」切分导入
python3 tool/novel_benchmark/import_run.py pack \
  tool/novel_benchmark/fixtures-genres.json rule_hospital \
  /path/to/full-novel.md \
  build/novel-benchmark/<实验目录>/other-solution \
  --solution "ExternalTool" \
  --writer "gpt-5" \
  --chapters 8 \
  --strip-heading
```

导入后即可像原生 run 一样直接跑 `quality.py metrics / check / compare / report`。

---

## 7. 本地参考文本离线校准 (`tool/novel_benchmark/import_run.py calibrate`)

针对用户自行合法保存的本地参考小说（按题材分组存放更佳），统计离线程序指标的中位数和 P25–P75 区间，并与待评 run 对照：

```sh
python3 tool/novel_benchmark/import_run.py calibrate \
  /path/to/local-refs/webnovel-rules \
  --spec tool/novel_benchmark/quality-spec-genres.json \
  --compare build/novel-benchmark/<实验目录>/sd-run \
  --compare build/novel-benchmark/<实验目录>/inkos-run \
  --out build/novel-benchmark/<实验目录>/calibration.json \
  --markdown build/novel-benchmark/<实验目录>/calibration.md
```

输出会标注各待评 run 相对参考样本四分位区间的位置（`↑` 高于 P75、`↓` 低于 P25），辅助区分“该题材本来就常用的表达（如网文情绪词）”与“真正过量的 AI 模板腔”。
