# 账号需求解析与账号池交接

## 目标

让工作流根据测试方案和用例自动判断所需账号，只在账号池无法满足时向用户索取，不让用户提前猜测账号组合。

## 推导输入

从 `test-plan.md`、`release-plan.json` 和每条用例读取：

- `session_profile`：匿名、登录、跨账号、跨设备等；
- `preconditions_text` 与 `test_data`：领域、会员、业务能力、状态数据；
- `depends_on_case_ids` 与 `exclusive_resources`：并发和隔离要求；
- `execution.route`：是否需要账号以外的接口、数据库、Redis 或专项工具。

## 标签与解析

先合并去重为脱敏标签，再调用 `account-session-provider resolve`：

| 结果 | 主控动作 |
|---|---|
| `MATCHED` | 选唯一账号，调用 `prepare`，在目标 endpoint 验活 storage state |
| `NEEDS_DECISION` | 给用户候选的脱敏标签和关联用例，请用户选择 |
| `NEEDS_ACCOUNT` | 告知缺失标签、用途、关联用例和最低要求；用户提供后登记账号池 |
| `BLOCKED` | 记录原因，只阻塞依赖该标签的用例，其他批次继续 |

登录态失效时只在当前绑定 endpoint 内重新准备；`.znzmo.com` 与 `.ai.znzmo.cn` 必须使用独立 session。

## 安全与交接

- 只交接 `credential_ref`、标签和脱敏 `storage_state_path`。
- 不在提示词、`release-plan.json`、shard、run-state 或报告写密码、Cookie、Token 明文。
- 同一账号并发受账号池限制；需要多 endpoint 时先检查并发上限，不能用逻辑标签伪造独立浏览器。
