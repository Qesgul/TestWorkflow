# run-state.json 契约

`run-state.json` 是执行期间和执行后的唯一状态事实源，schema 为 `3.0`。执行单元写 shard，协调器负责合并。

## 最小结构

```json
{
  "schema_version": "3.0",
  "plan_sha256": "...",
  "run": {
    "run_id": "run-20260728-120000",
    "started_at": "2026-07-28T12:00:00+08:00",
    "finished_at": null,
    "status": "RUNNING"
  },
  "environment": {
    "status": "PENDING",
    "endpoints": [],
    "worker_bindings": [],
    "build_epoch": {"fingerprint": "...", "source": "header", "verified_at": "..."},
    "build_changed": false,
    "session_profiles": [],
    "execution_mode": "serial",
    "fallback_reason": null
  },
  "execution_plan": {"batches": [], "shards": []},
  "orchestration": {"status": "ACTIVE", "last_progress_at": null, "interventions": []},
  "data_registry": {"marker": "q7", "items": [], "cleanup": []},
  "results": [],
  "observability": {
    "sentinel_policy": "STRICT",
    "sentinels": ["CONSOLE_ERROR", "PAGE_ERROR", "REQUEST_FAILURE", "UNEXPECTED_HTTP_ERROR", "UNEXPECTED_NAVIGATION", "UNEXPECTED_DIALOG", "UNEXPECTED_TOAST"],
    "silent_recovery_count": 0
  },
  "anomalies": [],
  "defects": [],
  "exploration": {"status": "PENDING", "results": []},
  "recovery": {"entries": []},
  "insights": [],
  "execution_outcome": null,
  "risk_advice": null
}
```

## 异常与正式缺陷

每个已执行的 COMPILED 用例必须有异常哨兵回执。哨兵覆盖 Console/Page 错误、请求失败和非预期 HTTP、跳转、弹窗、Toast；无信号也写空 `anomaly_ids`，用于证明观察确实开启。

```json
{
  "observability": {
    "sentinel_receipt": "evidence/receipts/TC-001-sentinels.json",
    "observed_anomaly_ids": ["ANOM-001"],
    "unplanned_recovery_actions": []
  }
}
```

异常事实写入 `anomalies`，包含 `id`、`case_id`、类型、状态、现象、实际值、期望上下文、分类原因和证据。最终 Run 不允许 `OPEN` 异常；`PASS` 只能关联 `EXPECTED` 或 `DISMISSED` 异常，且不允许未计划恢复动作。

确认的产品问题写入 `defects`。缺陷必须在执行现场记录完整事实，报告阶段不得根据用例标题反向猜测：

```json
{
  "id": "BUG-001",
  "failure_signature": "favorite-state-lost-after-reload",
  "source": "PLANNED_ASSERTION_FAILURE",
  "status": "OPEN",
  "severity": "HIGH",
  "module": "收藏模块",
  "scenario": "收藏后刷新持久化",
  "preconditions": "用户已登录且模板未收藏",
  "page_url": "https://example.test/template/1",
  "endpoint_id": "browser-a",
  "session_profile": "account-a",
  "first_case_id": "TC-001",
  "related_case_ids": ["TC-001"],
  "title": "收藏后刷新状态丢失",
  "reproduction_steps": ["打开模板详情并点击收藏", "刷新页面", "检查收藏状态"],
  "reproducibility": {"attempts": 2, "reproduced": 2},
  "actual": "刷新后恢复为未收藏",
  "expected": "刷新后保持已收藏",
  "impact_scope": "登录用户收藏状态",
  "workaround_available": false,
  "risk_factors": ["STATE_LOSS"],
  "discovered_at": "2026-08-05T10:00:00+08:00",
  "confirmation": {"result": "REPRODUCED"},
  "evidence": ["evidence/dom/BUG-001.json"]
}
```

`failure_signature` 是归一化的失败根因标识，用于同根因去重；`reproduction_steps` 必须为有序非空步骤数组；`reproducibility` 记录尝试次数与成功复现次数。环境和 Build 从 `release-plan.requirement` 读取，浏览器与账号态由 defect 的 endpoint/session 字段锁定。由代码审查风险复现的缺陷还必须写 `source_code_review_id`。`CONFIRMED_FAILED.issue_id` 与 `BLOCKED_BY_BUG.blocked_by_bug_id` 必须引用该事实。探索直接发现的缺陷可由 `source_exploration_id` 关联，不要求伪造用户用例失败。最终固定生成 `defect-report.md` 和 `defect-report.xlsx`；没有缺陷也生成零缺陷报告。

## 模块探索结果

每个 charter 在最终 Run 必须有唯一结果、独立 `started_at/finished_at` 时间窗和 `completed_focuses`。`NO_NEW_DEFECT` 必须完成全部计划焦点；`NO_NEW_DEFECT` 和 `DEFECT_CONFIRMED` 至少包含一条位于该时间窗内的真实 Playwright 动作回执。探索期间的异常使用 `source_exploration_id` 关联，确认的缺陷使用同名字段关联。探索被阻塞、自动化失败或未运行会降低执行完整度；高风险历史基准未覆盖会提升发布风险建议。

## Endpoint

```json
{
  "id": "browser-a",
  "tool_namespace": "mcp__playwright_a",
  "instance_id": "verified-instance-a",
  "status": "READY",
  "profiles": ["account-a"],
  "verification_receipt": "evidence/receipts/browser-a-verification.json"
}
```

并行模式至少需要两个 `READY` endpoint，且 `tool_namespace` 和 `instance_id` 均不同，并保存真实验活回执。每个 endpoint 固定绑定一个 READY 执行单元；否则必须记录串行降级原因。

每个批次必须同时记录 `execution_unit_id` 和唯一 `lease_id`，二者必须匹配固定 endpoint 绑定。协调器不执行页面动作，只分配批次、合并 shard 和运行最终门禁。

批次由 `run_coordinator.py claim-batch` 原子领取，并记录 `lease_owner`、心跳和过期时间。Run 支持 `RUNNING`、`PAUSED`、`ABORTED`、`BUILD_CHANGED`、`COMPLETED`；暂停不会领取新批次，终止必须写出当前副作用状态。

主控干预写入 `orchestration.interventions`，记录批次、问题类型、现场说明、处置动作、结果、证据与时间。停滞或未闭合批次用 `reopen-batch` 保留已落盘 shard 后重新入队。最终 `COMPLETED` Run 必须关闭所有 `OPEN` 干预；Agent 消息不能替代 shard 和契约验收。

## Result

PASS 结果必须包含全部动作与核心断言：

```json
{
  "case_id": "TC-001",
  "status": "PASS",
  "stability": "STABLE",
  "attempts": 1,
  "performed_actions": [
    {
      "action_id": "ACT-1",
      "type": "click",
      "status": "PASS",
      "actual": "收藏按钮已点击",
      "execution_receipt": "evidence/receipts/TC-001-ACT-1.json"
    }
  ],
  "step_results": [
    {
      "step_id": "STEP-1",
      "status": "PASS",
      "assertions": [
        {
          "assertion_id": "ASSERT-1",
          "status": "PASS",
          "expected": "collected",
          "actual": "collected",
          "source_step_id": "SOURCE-STEP-2",
          "evidence": ["evidence/dom/TC-001-ASSERT-1.json"],
          "execution_receipt": "evidence/receipts/TC-001-ASSERT-1.json"
        }
      ]
    }
  ]
}
```

用例状态：`PASS`、`CONFIRMED_FAILED`、`BLOCKED`、`BLOCKED_BY_BUG`、`AUTOMATION_ERROR`、`NOT_RUN`、`NEEDS_DECISION`。

最终 `NOT_RUN` 只允许 `MANUAL_ONLY`、`OUT_OF_SCOPE`、`CROSS_TIME_WINDOW`。

`MANUAL_ONLY` 必须记录 `capability_gap`；`OUT_OF_SCOPE` 必须在授权排除清单中并记录 `scope_ref`；`CROSS_TIME_WINDOW` 必须记录 `time_window`。P0/P1 例外会进入风险清单。

`CONFIRMED_FAILED` 必须记录 `defect_severity`、`impact_scope`、`workaround_available` 和 `risk_factors`。用例优先级不能代替缺陷严重度。

## 执行回执

回执位于 `evidence/receipts/`，至少包含 `kind`、`producer`、`call_ref`、开始/结束时间和对应的 case/action/assertion/step 标识。Playwright 回执同时包含 endpoint、工具命名空间、浏览器实例、URL 和操作类型；Python 回执包含脚本摘要、脱敏参数、退出码、stdout JSON 和 cleanup 结果。

## Recovery

```json
{
  "case_id": "TC-001",
  "error_class": "STALE_SESSION",
  "original_evidence": ["evidence/console/TC-001-attempt-1.json"],
  "remedy_actions": ["重新获取登录态并重建 Session"],
  "session_rebuilt": true,
  "original_attempt": 1,
  "retry_attempt": 2,
  "result_status": "PASS",
  "completed_at": "2026-07-28T12:30:00+08:00"
}
```

自动化问题最多进行一次 Recovery。重试通过使用 `status=PASS`、`stability=FLAKY`，保留首次失败证据；产品缺陷的只读确认重放不属于 Recovery，禁止自动补救式重试。
无法安全重试的非幂等操作使用 `status=SKIPPED`、`skip_reason=UNSAFE_TO_RETRY`，先完成只读确认。

## Insight

```json
{
  "id": "INSIGHT-001",
  "type": "IMPLEMENTATION_RISK",
  "risk": "HIGH",
  "title": "请求失败后状态可能未回滚",
  "description": "发布 diff 中失败分支未恢复 loading 状态",
  "related_case_ids": ["TC-001"],
  "runtime_evidence": [],
  "implementation_refs": ["src/template.ts:120"],
  "recommendation": "补充接口失败场景验证",
  "verified": false
}
```

`OBSERVED_RISK` 必须有运行时证据；`IMPLEMENTATION_RISK` 必须有实现引用且未验证时 `verified=false`；`OPEN_QUESTION` 必须说明冲突来源。
