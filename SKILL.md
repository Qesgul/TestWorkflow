---
name: test-release-workflow
description: 面向快速发布的 C 端 Web/H5 测试闭环。根据需求、最终测试用例、转测资料和测试地址，完成用例设计、任务编排、前置方法验真、多浏览器执行、缺陷探索、覆盖补跑与正式报告；提供代码时可用代码审查增强风险测试。
---

# Test Release Workflow

## 目标

让每条用例获得可信且唯一的终态，同时主动发现用例之外的实现缺陷。主控对完整执行负责，Runner 只负责被分配的测试任务。

正式产物只有：

- `execution-plan.xlsx`：用户可读的任务编排与溯源；
- `execution-manifest.json`：唯一机器事实与运行状态；
- `test-report.xlsx`、`test-report.md`：结果、缺陷、探索发现和风险建议；
- `evidence/`：关键截图、接口响应和日志证据。

## 五阶段流程

1. **设计**：读取 [设计阶段](references/design.md)。完成需求精简、知识检索、用例生成与评审；有代码输入时旁路调用 `ai-code-review`。
2. **编排**：调用 `test-execution-planner`，先区分执行范围，再按相同前置能力和可连续状态重组任务并生成 plan 与 manifest。
3. **预检**：读取 [准备阶段](references/prepare.md)。先为本次需求创建独立资源索引，再验证每类前置状态的构造、校验和恢复方法，然后只请求一次正式执行批准。
4. **执行**：读取 [执行阶段](references/execute.md)。按独立浏览器通道分发任务，执行用例并同步探索；主控解决异常、修订恢复方法和重新派发。
5. **闭环**：脚本检查遗漏、重复、伪 PASS 和缺陷完整性；存在差集就补跑，通过后生成报告并按需调用 `test-knowledge-curator` 沉淀经验。

只读取当前阶段文档，不预加载后续阶段。

## 唯一运行模型

每个任务执行：`prepare → verify → execute → restore/retry`。

- 主控先实际验证“状态恢复方法可重复执行”，再把方法交给 Runner；不是只准备一次临时状态。
- Runner 在任务前自行准备并验真；状态被用例改变后按已验证方法恢复，不能直接跳过。
- Runner 无权最终判定 `BLOCKED`。恢复失败必须交回主控；主控解决、更新方法并重派后，仍不可执行才可标记。
- 子 Agent 返回只表示执行结束，不表示任务验收通过。主控必须运行覆盖门禁。

## 并行与分发

- 分发单位是“测试任务”，不是单条用例或固定数量切片。
- 任务按“端点能力 + 登录/分组 + 数据夹具 + 输入/提交/结果能力 + 网络条件”拆分；能力集合不同必须拆分，某个资源缺失只能阻塞对应任务。
- 一个独立 Playwright MCP/浏览器通道同一时间只绑定一个 Runner；两个已验真的独立通道才允许两个 Runner 并行。
- 标签页共享 Cookie，不视为独立匿名设备。同一通道严格串行。
- Runner 不直接修改 manifest；它返回结构化结果，由主控串行写入，避免并发覆盖。

## 强制门禁

- 每条原始用例必须且只能映射到一个任务；当前批准范围内最终为 `PASS / FAIL / BLOCKED`，明确不适用于本轮环境的用例为 `OUT_OF_SCOPE`，用户主动终止时才允许 `NOT_RUN`。
- `PASS` 必须覆盖全部编译步骤与核心断言，包含实际值和可追溯证据；DOM 存在性不能替代交互验证。
- `FAIL` 必须关联完整缺陷；`BLOCKED` 必须记录主控已经耗尽的恢复尝试、实际结果、失败证据和最终处置类型。可构造、可复用、可从账号池获取或尚未尝试的场景不得 BLOCKED。
- `OUT_OF_SCOPE` 只用于用户批准范围与用例端点明确不匹配的场景，不计入适用用例和执行率。
- `READY` 必须逐项验真任务的 endpoint、账号/分组、数据、隔离和专项资源，并记录一次任务级能力探针；同一探针键可复用，预算上限 30 秒且不得固定等待，通用模板或同一份证据不得替代任务验真。
- 账号契约必须校验业务角色：会员/非会员、会员档位、权限和数据状态通过 `membership`/`required_tags` 声明；账号数量相同但角色不匹配时禁止 READY，需拆分任务或恢复资源。
- 资源索引中只有 `VERIFIED` 资源允许 READY；`MISSING/UNKNOWN` 进入 NEEDS_RECOVERY，`OUT_OF_SCOPE` 在预检阶段收口。
- 资源只允许通过本次需求的 `resource_index` 引用；不得直接依赖全局账号、文件或历史数据池。
- 每个任务同时执行已有用例和现场探索。可疑点先做最小验证，确认后报缺陷，证据不足则记风险。
- 缺陷是测试成果，不要求 P0 全部通过；最终只给发布风险建议，不代替用户做发布决定。

## 脚本入口

所有确定性操作统一使用 `scripts/workflow.py`：

```powershell
python scripts\workflow.py init --manifest <execution-manifest.json>
python scripts\workflow.py check --manifest <execution-manifest.json> --final
python scripts\workflow.py report --manifest <execution-manifest.json> --output-dir <目录>
```

其他更新命令见 [准备阶段](references/prepare.md) 和 [执行阶段](references/execute.md)。禁止另建 run-state、shard、lease、heartbeat、批次结果或旁路进度文件。
