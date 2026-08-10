# 阶段二：混合执行

## 目标

按 `release-plan.json` 在真实环境中执行 Playwright + Python 测试，完成 Recovery、实现盲区洞察、双结论和证据化报告。

## 步骤

### 1. 初始化 Run 与环境预检

```powershell
python C:\Users\qss\.agents\skills\test-release-workflow\scripts\init_run.py `
  --plan D:\code\testcase\<PRD>\release-plan.json `
  --output D:\code\testcase\<PRD>\runs
```

真实调用所有可用 Playwright MCP endpoint，记录：

- 工具命名空间；
- 浏览器实例标识；
- endpoint 验活证据；
- 页面可达性；
- 是否与其他 endpoint 真正隔离；
- 可用的 session profile。

通过 `run_coordinator.py set-build` 记录 build 指纹；每批次前复核。登录态只在当前绑定 endpoint 的 Run 开始、登录批次开始前和鉴权异常后验活，不得另起浏览器或 MCP。指纹变化后停止领取新批次、标记 `BUILD_CHANGED`，基于新 build 创建续跑 Run，不得合并结果。

两个独立 endpoint 可用时，协调器为每个 endpoint 创建并固定绑定一个执行单元（可由子 Agent 承担），协调器只负责调度和汇总，不直接抢占浏览器；否则记录 `fallback_reason`，由单执行单元串行。endpoint 验活必须生成结构化执行回执。

### 2. Wave 0

中性浏览器检查页面可达、真实渲染、公共核心入口、关键失败请求和致命 Console 错误。发现缺陷立即反馈，但只阻塞相同根因路径。

### 3. 生成批次并执行

- Wave 0 之后按 `test_level` 排 L0 → L1 → L2；同层再按 priority、依赖、数据和账号态排序。L0 的失败立即记录缺陷/风险，但不停止不依赖同根因的 L1/L2。
- 所有用户用例必须分配到且只分配到一个批次。
- 不同 endpoint 可并行；执行单元通过 `run_coordinator.py claim-batch` 唯一租约领取批次，同 endpoint 同时最多一个 `leased` 批次。
- 每 60 秒调用 `heartbeat`；崩溃后只领取未完成用例。存在未知副作用时先做只读确认。
- 执行单元只写唯一 shard，不直接写 `run-state.json`。
- 每完成一条用例立即原子更新 shard。
- 每条结果独立记录动作、步骤、断言、actual、证据引用、执行回执和异常哨兵回执；未预期运行时信号先写异常事实再分类，禁止直接标 PASS。
- 同优先级内先执行代码审查 `BLOCKER/HIGH` 映射的具体断言；断言必须针对发现机制，不能只验证页面可见。若映射探索焦点，在其 seed 用例后立即执行该定向探索，不等待常规模块探索。
- Python 只执行 `release-plan.json.scripts` 中登记且 SHA-256 一致的脚本，每次执行生成回执。
- 批次完成后，执行单元必须调用 `run_coordinator.py complete-batch`；该命令仅在 shard 已完整闭合时释放租约。

### 3.1 主控验收与问题闭环

子 Agent 的自然语言“完成”不作为批次完成依据。主控按事件检查：首条结果生成时验证一次，之后监控 60 秒心跳和 shard 增量，Agent 返回时执行完整契约验收。

1. 连续两个心跳周期无新回执或 shard 增量：检查 Agent 状态、endpoint、登录态、页面和最后一条回执，写 `record-intervention`。
2. Agent 停止但 endpoint 可用：用 `reopen-batch` 保留可信 shard 事实，启动新 Agent 继续 pending 用例。
3. endpoint 或 Session 失效：记录 Recovery，重建当前执行单元；仍不可用时切换已验活 endpoint 或串行降级。
4. 返回结果缺动作、断言、证据或用例：拒绝 `complete-batch`，按 `EXECUTION_INCOMPLETE` 重派；不得将缺失项批量写成 BLOCKED/NOT_RUN。
5. 执行技术不适用但契约仍正确：更新 Agent 操作方案并重试；动作、断言、账号态或预期口径本身错误：暂停新批次，修订计划并创建新 Run，不混合不同计划结果。
6. 产品缺陷：立即记录和反馈，只阻塞同签名路径，继续无关测试。

主控只有在所有批次通过 `complete-batch` 且最终契约闭合后才能宣布执行结束。用户明确停止或 Build 变化时生成部分报告；子 Agent 中断不是终止依据。

### 3.5 模块探索与历史基准

用户用例及前置的高风险定向探索完成后，执行剩余 `exploration_charters`：每个任务围绕指定模块、seed 用例和 focuses 做有限真实交互，完成所有安全 focuses 后结束。发现确认缺陷只触发即时缺陷记录，不默认停止探索；仅时间预算、不可逆风险、环境阻塞或 build 变化可停止。探索写入所属 shard，记录独立时间窗、已完成 focuses，并保留至少一条真实动作回执。

`historical_benchmarks` 仅引用已验证知识卡；每条都必须映射到用例或探索任务。高风险基准未覆盖不伪造 PASS，而是使风险建议至少为 `HIGH`。

### 4. Recovery

汇总可补救的自动化问题，记录原始失败证据、错误分类、补救动作和 Session 处理，最多重试一轮：

- 登录态；
- 弹窗残留；
- 测试数据；
- 网络监听；
- 文件上传；
- 定位或超时。

产品缺陷不进入自动化 Recovery；如需确认，只允许一次安全的只读重放。确认异常也可生成正式缺陷，并在现场记录模块、场景、前置条件、页面、账号态、逐步复现、复现率、实际/预期、影响和证据。同根因后续用例只有证明相同失败前置步骤和错误签名时才使用 `BLOCKED_BY_BUG`。重试通过记录 `PASS + stability=FLAKY`，仍保留首次失败；非幂等写操作可标 `UNSAFE_TO_RETRY`，禁止直接重跑。任何未计划补救必须写 Recovery，不能静默恢复。

### 5. 实现盲区洞察

用户用例和 Recovery 完成后执行只读分析：

- 运行时证据始终参与；
- 用户提供的代码、接口和 diff 可选参与；
- 输出 `OBSERVED_RISK`、`IMPLEMENTATION_RISK`、`OPEN_QUESTION`；
- 同根因合并，不设数量上限；
- 高风险运行时洞察立即反馈；
- 不自动测试、建 Bug、补用例或入库。

### 6. 汇总与报告

协调器合并 shards 后运行：

```powershell
python C:\Users\qss\.agents\skills\test-release-workflow\scripts\merge_shards.py `
  --plan <release-plan.json> --run-state <run-state.json>

python C:\Users\qss\.agents\skills\test-release-workflow\scripts\validate_contract.py `
  --plan <release-plan.json> --run-state <run-state.json> --final

python C:\Users\qss\.agents\skills\test-release-workflow\scripts\build_report.py `
  --plan <release-plan.json> --run-state <run-state.json>
```

报告分别输出：

- 执行完整度：`COMPLETE` / `PARTIAL` / `INVALID`；
- 发布风险建议：`LOW` / `MEDIUM` / `HIGH` / `CRITICAL`；
- 缺陷、阻塞、自动化问题；
- 独立 `defect-report.md` 与 `defect-report.xlsx`，无缺陷时也明确记录；
- 模块探索与历史缺陷基准覆盖；
- 代码审查发现及其运行时验证结果；
- 实现盲区洞察；
- 核心断言追溯。

## 完成门禁

- 源用例指纹 100% 匹配，全部用户用例获得唯一可信终态。
- 具备条件的 P0/P1 已真实尝试。
- PASS 无缺失动作、步骤、核心断言或执行回执。
- Recovery 已闭合。
- 每条正式缺陷字段完整，复现步骤为非空步骤数组，且独立缺陷报告已生成。
- 无 endpoint 并发抢占。
- 洞察已完成或明确记录无新增洞察。
- `COMPLETED` Run 必须通过最终契约校验后生成报告；`ABORTED/BUILD_CHANGED` Run 生成部分报告，明确未执行范围但保留已确认缺陷。
