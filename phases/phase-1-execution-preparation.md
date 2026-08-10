# 阶段一：执行准备

## 目标

按输入条件先完成代码审查，再把最终用例无损转换为可执行、可校验、可并行调度的 `release-plan.json`，并在一次用户授权前准备好账号、脚本和 endpoint 需求。

## 步骤

### 0. 条件代码审查

仅在输入含技术方案与代码仓库/分支时执行；否则写 `code_review.status=NOT_APPLICABLE` 和原因。

1. 使用 `capture_code_scope.py` 锁定每个仓库的 base/head commit、diff SHA-256、变更文件和未提交文件；PRD、接口与技术方案同时记录路径、角色和 SHA-256。
2. 以 PRD、接口文档和技术方案为权威依据，先按模块自拟关键检查项，再审查需求覆盖、边界/并发、前后端与跨系统契约、状态清理、数据一致性、性能和部署依赖。
3. 每个变更/未提交文件必须有审查结论或带理由排除；每条发现必须包含位置、机制、证据、触发条件和建议。
4. 记录项目已有的静态检查、类型检查和单元测试命令；无法执行也必须写明原因。单元测试针对本次关键业务路径检查有效性，不以全局覆盖率替代有效断言。
5. 从技术方案与代码提取接口、DDL/数据变更、缓存、配置/开关、联调和测试数据依赖，形成 `testability` 清单；每个 READY 项映射到具体断言或模块探索焦点，PENDING 项写明阻塞原因。
6. `BLOCKER/HIGH` 发现映射到既有用例的具体断言或模块探索焦点；无法运行时验证时记录 `NOT_TESTABLE` 原因。
7. 生成 `code-review-report.md` 与 `code-review-findings.xlsx`。数据库取证只允许测试库只读授权；没有权限时写清触发数据条件，不执行 SQL。

具体证据、置信度、分类和运行时映射规则见 [code-review-rules.md](../references/code-review-rules.md)；账号标签与交接规则见 [account-resolution.md](../references/account-resolution.md)。

代码审查被阻塞不停止 UI 测试，但必须记录原因，最终发布风险至少为 `HIGH`。

### 1. 无损导入

使用 `scripts/import_cases.py` 读取 Markdown、XLSX 或 JSON。保留原始编号、标题、优先级、层级、前置条件、步骤、预期、具体测试数据和来源，并生成源文件摘要、用例总数和逐条原始字段指纹。

禁止在导入阶段：

- 把所有预期统一转为 DOM 文本断言；
- 未经依据假设登录态；
- 把多步骤合并成一个动作；
- 把工作流生成用例标为用户提供。

### 2. 模型编译执行契约

逐条补齐：

- `contract_status=COMPILED`；
- `session_profile`、`execution_lane`；
- `required_actions`；
- `assertions`，包含 `expected`、`source_step_id`、`core`；
- `test_data_required`、测试数据和准备方式；
- `test_level`（L0/L1/L2）和 `route`（BROWSER/API/DATA/HYBRID/MANUAL/SPECIAL_TOOL）；
- `depends_on_case_ids`、`exclusive_resources`；
- `evidence_level`；
- 需要的 `python` 步骤和 `script_ref`。

对状态类行为，至少编译一个正向断言和一个不变量/反向断言；不得用“元素存在”替代必填、提交、持久化、排序、权限或视口行为验证。

不确定项使用 `contract_status=NEEDS_DECISION` 并记录 `decision_blocker`。它只阻塞该用例，不能靠猜测通过门禁，也不能阻塞其他已编译用例。

### 3. 账号需求解析与资源准备

根据已编译用例的 `preconditions_text`、`test_data`、`session_profile`、角色/领域和设备隔离要求，生成脱敏账号需求标签。标签至少区分：匿名设备、登录身份、业务能力、状态数据、领域/会员和并发隔离。

对每个标签调用 `account-session-provider`：

1. `MATCHED`：选择唯一账号，在目标 endpoint 内验活并取得 `storage_state_path`。
2. `NEEDS_DECISION`：保留候选的脱敏引用，请用户选择，不把多个账号随机分配。
3. `NEEDS_ACCOUNT`：向用户说明缺失的标签、用途和关联用例；用户提供后按账号池规范登记，再执行登录脚本生成登录态。
4. `BLOCKED`：记录登录失败或资源原因；只阻塞依赖该账号的用例，其他匿名/已有资源用例继续准备。

账号密码、Cookie 和 Token 不进入模型上下文、计划或报告；计划只记录 `credential_ref`、标签、session profile 和脱敏 `storage_state_path`。跨域账号必须按目标域生成独立 session，不复用其他域 Cookie。

### 4. 风险与执行分道

- 用户用例全部进入范围。
- 复核 `test_design`：原始 PRD、slim 工作索引、规则/表格映射、矩阵策略和线上基线均可追溯；`NEEDS_DECISION` 只阻塞对应条目。
- CR 发现和 `testability` 的 READY 映射目标进入风险优先排序；同优先级内先执行 `BLOCKER/HIGH` 对应目标。
- 模型补充边界、异常、状态转换、角色和可观测性场景，最多为用户用例的 20%。
- 先按 L0→L1→L2、账号态、目标域和实验组排序，再按共享 setup、副作用和依赖切批；L0 失败不停止无关用例。
- 默认请求两个独立 Playwright MCP endpoint；同 endpoint 内串行。
- 上传、复杂弹窗、重副作用场景每批 1～5 条；普通批次最多 20 条。
- 埋点和专门监听场景放在最后一轮。
- 每个模块补一个有时间边界的探索任务，覆盖反向操作、取消/关闭、重复操作、刷新持久化、异常恢复及适用的角色/视口边界。

### 5. 脚本准备

先查现有脚本，再按需生成业务专用 Python 脚本。登记字段统一为：

- `id`、`path`、`sha256`、`purpose`；
- `operation=readonly|mutating`；
- `params`、`timeout_seconds`；
- `cleanup_script`；
- `requires_confirmation`；
- `sensitive_fields`。

脚本必须通过 `py_compile`；只读脚本 dry run 必须输出单个 JSON。工作流核心脚本变更后还必须运行对应 smoke test，不能只做编译检查。

### 6. 一次授权

向用户展示范围、模型补充、账号、endpoint、脚本和副作用清单。用户确认后写入 `authorization.status=APPROVED` 并进入阶段二。新增高风险副作用仍需单独确认。

## 门禁

```powershell
python C:\Users\qss\.agents\skills\test-release-workflow\scripts\validate_contract.py `
  --plan D:\code\testcase\<PRD>\release-plan.json
```

门禁必须证明：

- 源摘要、用例数量和原始字段指纹一致，无遗漏、无重复或改写；
- 所有范围内用例已编译或有明确 `NEEDS_DECISION`；
- 用例层级、具体测试数据、执行路由和设计覆盖映射完整；
- 交互动作和核心断言完整；
- Python 引用全部登记；
- endpoint、lane、依赖和独占资源字段完整；
- 用户一次授权已记录。
- 有代码输入时 CR 已完成或明确阻塞；所有变更文件均已评审/排除，质量命令及关键单测有效性已记录，高风险发现和 READY 可测性项均已映射运行时目标或说明不可测试原因。
