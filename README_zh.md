# horizon-brief

每日科技/AI 简报流水线，拆成**抓取**与**摘要**两层，中间隔一个普通 JSON
文件。零依赖（Python 3.9+ 标准库），任意 OpenAI 兼容 API，输出 Markdown。

[English](README.md)

## 为什么解耦？

多数简报工具把抓取和 LLM 摘要焊死在一次运行里，坏法很无聊：模型 API 挂了
当天抓取也丢；想在同一批条目上比两个模型没法比；抓取的机器有网、放 key
的机器是另一台。

horizon-brief 拆开：

```bash
# 1. 只抓取——不需要 LLM key，产出 items.json
python -m horizon_brief --config config.yaml fetch --out items.json

# 2. 之后/别处/换两个模型各摘要一版
DEEPSEEK_API_KEY=... python -m horizon_brief --config config.yaml \
    summarize items.json --out digest.md

# 或一步到位；--mock 离线打分，完全不要 key
python -m horizon_brief --config config.yaml run --mock
```

同一份 `items.json`、两个模型、双版简报——这正是它来源的生产流水线的跑法
（一次晨间抓取，MiniMax 版 + DeepSeek 版）。

## 特性

- **信源**：RSS 2.0 / Atom + Hacker News（Algolia API，分数门槛）+ X/Twitter（FxTwitter 公开 RSS `fxtwitter.com/<user>/feed.xml`，免登录/cookie；顺序请求加间隔，单账号失败跳过）。单个源
  挂掉不拖垮整份简报，错误只报告不致命。瞬时失败（429/5xx/网络）带退避
  重试（`retries: 2`，尊重 `Retry-After` 且封顶），4xx 直接失败不重试。
- **去重**：规范化 URL + 标题双键（标题键 Unicode 感知，中文标题不会互相判重；
  `utm_*`/`fbclid` 等追踪参数剥掉，`?id=` 这类有意义参数保留）。
- **任意 OpenAI 兼容端点**：OpenAI、DeepSeek、MiniMax、Ollama、vLLM……
  YAML 里写 `base_url`/`model`/`api_key_env`，或用
  `HORIZON_BRIEF_BASE_URL`/`HORIZON_BRIEF_MODEL` 环境变量覆盖。
- **LLM 输出防御解析**：容忍代码围栏和尾随废话；模型漏掉的条目保留兜底分，
  不会悄悄消失；畸形分数（`"high"`、`null`、超范围）兜底或钳制，不崩整轮。
- **离线 mock 模式**：CI、演示、无 key 干跑。
- **配置**：YAML（内置子集解析器，装了 PyYAML 自动用它）或 JSON，
  见 [`config.example.yaml`](config.example.yaml)。

## 与同类对比

| | horizon-brief | Horizon（上游） | ai-news-brief | grok-ai-news-digest |
|---|---|---|---|---|
| 形态 | 双层 CLI，JSON 相隔 | 全流水线+MCP+邮件/webhook | 托管引擎+Postgres/pgvector | 单 CLI |
| 依赖 | 无（标准库） | 多 | Postgres、pgvector 等 | 无 |
| 信源 | RSS/Atom、HN、X（FxTwitter RSS） | RSS、HN、GitHub、Telegram、X、Reddit… | 370+ 含 X/YouTube/Reddit | 仅 RSS |
| LLM | 任意 OpenAI 兼容 | 多家 | 任意 OpenAI 兼容 | 仅 Grok |
| 无 key 先抓取 | 是，一等公民 | 内部阶段 | 否 | 不适用 |
| 同批条目重摘要 | 是（双版） | 非其模型 | 否 | 否 |

要全套系统选 Horizon，要托管多源引擎选 ai-news-brief；想要「把收集和判断
分开的最小工具」选 horizon-brief——挂 cron、对比双版、改一行换模型。

## 样例输出

见 [`examples/sample-brief.md`](examples/sample-brief.md)，由真实抓取
（Simon Willison + OpenAI News + Hacker News）以 `--mock` 生成。

## 测试

```bash
python -m unittest discover -s tests
```

## 许可证

MIT。蒸馏自一套生产每日简报系统，架构受开源 Horizon 流水线家族启发。
