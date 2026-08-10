---
name: test-release-workflow
description: >
  面向三天左右上线节奏的 C 端 Web/H5 提测后完整测试闭环。用于根据 PRD、最终用例、测试地址，以及可选技术方案和代码仓库，完成测试设计、代码审查、真实 Playwright MCP/Python 执行、缺陷报告与发布风险建议。
---

# Test Release Workflow

## 目标

- 所有用户用例进入范围并获得唯一可信终态；测试完整度与发布风险建议分开输出。
- 有代码输入时，代码审查同时沉淀项目质量命令、关键单测有效性和接口/数据/缓存/配置等可测性事实，并映射到后续测试。
- 用例设计同时保留原始 PRD/附件与 slim 工作索引，规则、表格和矩阵覆盖写入计划契约。
- Playwright 只做真实浏览器动作；已登记 Python 脚本才可做接口、DB、Redis、造数和清理。
- 结果不允许伪 PASS、静默恢复、静默遗漏或同一 endpoint 抢占。
- 运行时缺陷生成独立 Markdown/XLSX 缺陷报告；确认的代码缺陷也进入该缺陷包的独立章节。

工作目录：`D:\code\testcase\<PRD>`。

## 读取顺序

1. 读取 `C:\Users\qss\.codex\AGENTS.md` 与命中知识卡。
2. 按需读取 [阶段零](phases/phase-0-test-design.md)、[阶段一](phases/phase-1-execution-preparation.md)、[阶段二](phases/phase-2-hybrid-execution.md)。
3. 以 [计划契约](references/release-plan-contract.md)、[运行契约](references/run-state-contract.md)、[执行规则](references/execution-rules.md) 和 [代码审查规则](references/code-review-rules.md) 为准。

## 唯一执行链

```text
release-plan.json → 批次租约 → 唯一 shard → run-state.json → 报告
```

机器事实只有两个：

1. `release-plan.json`：输入、无损用例、执行契约、代码审查、脚本、lane。
2. `runs/<run_id>/run-state.json`：环境、批次、结果、异常、缺陷、Recovery、洞察与双结论。

`shards/` 仅是并发增量记录。禁止 Agent 维护独立结果 JSON、`final_results.json`、账号矩阵或执行检查清单。

## 执行单元与账号

- 默认请求两个真实独立 Playwright MCP endpoint；不足时记录原因并串行。
- 每个 READY endpoint 固定一个执行单元；同 endpoint 严格串行，不用逻辑标签伪造多浏览器。
- 账号需求必须先从测试方案、用例前置条件、测试数据和 session profile 推导为脱敏标签，再交给 `account-session-provider` 查询；不得先向用户索取一组未经分析的账号。
- 账号解析顺序固定为：唯一匹配则验活并准备 `storage_state_path`；多匹配则请求选择；无匹配则向用户索取满足标签的账号并按账号池规范登记；登录态失效则在当前 endpoint 内重新登录。
- 账号与 `storage_state_path` 从 `account-session-provider` 获取，只在 `release-plan.json` 中记录脱敏引用；不在 Skill、提示词或结果中写账号密码。
- 登录态只在当前绑定 endpoint 中验活：Run 开始、需要登录的批次开始前、以及出现鉴权异常后。不得另起 MCP 或浏览器做轮询检查。
- 每个执行单元按计划领取批次、持续心跳、原子写 shard，最后调用 `complete-batch`；协调器不执行页面操作。

## 用例设计与分层

- `test_level`（L0/L1/L2）只决定用户用例的执行顺序；`priority` 仍表示业务风险，二者不得混用。
- 当前 Wave 0 仅做环境预检；之后按 L0 → L1 → L2 调度。L0 失败立即建缺陷与风险，但继续执行不依赖同根因的用例。
- `execution.route` 决定 Browser/API/Data/Hybrid/Manual 的执行方式；API、DB、Redis、造数和清理仍必须使用已登记 Python 脚本。

## Agent 指令最小要求

每个 Agent 指令只提供：已绑定 endpoint、领取批次、session profile、shard 路径和当前用例契约。要求它：

- 只按 `release-plan.json` 的动作和断言执行；`evaluate()` 仅诊断，不能代替交互。
- 每条结果写 canonical shard schema；状态只能是 `PASS`、`CONFIRMED_FAILED`、`BLOCKED`、`BLOCKED_BY_BUG`、`AUTOMATION_ERROR`、`NOT_RUN`、`NEEDS_DECISION`。
- PASS 必须有全部动作、步骤、核心断言、实际值、证据、执行回执和异常哨兵回执。
- 发现异常先保存实际事实，再分类；产品缺陷立即写完整缺陷事实，但继续执行无关批次。

## 主控闭环职责

主控对“测试是否完整”负责，子 Agent 的完成消息只代表返回，不代表验收通过。每个批次必须执行：领取 → 首条可信结果检查 → 心跳与 shard 进度监控 → 返回后契约验收 → `complete-batch`。

- 连续两个心跳周期没有新回执或 shard 进度时，判定停滞；主控检查 Agent、endpoint、登录态和页面现场，记录干预并重启执行单元。
- Agent 返回后对照 `case_ids`、`completed_case_ids`、结果、动作、断言和回执；漏项、弱 PASS 或无真实操作一律退回执行。
- 自动化或 Session 问题先做一次有记录的 Recovery；仍失败时重开批次并由新的 Agent 继续未闭合用例，保留可信已完成结果。
- 调度不合理时只调整 `run-state.json` 的批次顺序/执行单元；动作、断言、账号态或预期口径不成立时，暂停领取新批次，修订 `release-plan.json` 并创建新 Run，不静默修改当前 Run。
- 产品缺陷立即落盘和反馈，仅阻塞同根因路径；主控继续推动其他独立用例和探索。
- 只有全部用户用例可信闭合，或用户明确终止/Build 变化，才允许结束 Run；子 Agent 停止、额度中断或工具异常不是结束条件。

所有诊断、重派和重规划写入 `run-state.json.orchestration.interventions`，不得维护旁路进度表。

## 反伪 PASS 门禁

拒绝以下 PASS：

- 缺少真实动作、步骤、核心断言、回执或异常哨兵。
- actual 为“需验证/未执行”等占位文本。
- 用“入口存在、字段显示、placeholder 存在”证明点击、必填、提交、持久化、排序、跨账号或响应式行为。
- 预期需要刷新、重复操作、尺寸切换或网络/数据验证，却没有对应动作与直接证据。
- 出现未解释异常或未记录 Recovery。

为状态类核心行为编译至少一个正向断言和一个不变量/反向断言，例如目标状态变化、旧状态消失、刷新后保持、非目标状态不变。

## 缺陷与探索

- 确认缺陷必须记录：`failure_signature`、模块/场景、前置、逐步复现、实际/预期、复现率、影响、替代路径、账号态、endpoint、证据与时间。
- 同签名且同探索来源的缺陷在合并时去重，关联用例和证据合并；同根因后续用例只有证明相同失败前置与签名时才标 `BLOCKED_BY_BUG`。
- 模块探索从 seed 用例现场出发，完成所有 focuses；发现一个缺陷后继续其余安全 focuses。仅在时间预算、不可逆风险、环境阻塞或 build 变化时停止。
- 每个模块至少覆盖反向操作、取消/关闭、重复操作、刷新持久化、异常恢复和适用的角色/视口边界。
- 洞察只写 `run-state.json.insights`；用户确认后才转为缺陷、用例或知识候选。

## 报告与收口

```powershell
python scripts\merge_shards.py --plan <PRD>\release-plan.json --run-state <run>\run-state.json
python scripts\validate_contract.py --plan <PRD>\release-plan.json --run-state <run>\run-state.json --final
python scripts\build_report.py --plan <PRD>\release-plan.json --run-state <run>\run-state.json
```

- `COMPLETED` Run 必须通过最终契约校验后生成报告。
- `ABORTED` 或 `BUILD_CHANGED` Run 必须生成部分执行报告：保留已确认缺陷、已执行事实和未执行范围，不把未执行计为 PASS。
- 报告固定输出 `test-report.md/.xlsx`、`defect-report.md/.xlsx`，并分别显示执行完整度与发布风险建议。

## 保留资源

- [证据分流](references/evidence-triage.md)
- [安全门禁](references/safety-gates.md)
- [账号需求解析](references/account-resolution.md)
- [埋点策略](references/tracking-strategy.md)
- [知识策略](references/knowledge-policy.md)
- [代码审查规则](references/code-review-rules.md)
