# 执行、恢复与报告

## 派发

主控按 manifest 的依赖和顺序，将一个完整任务交给一个已验真的浏览器通道。指令只需包含 manifest 路径、任务 ID、endpoint、状态契约、已通过的能力探针和返回格式。Runner 不直接编辑 manifest。

Runner 必须：

1. 复用任务级能力探针；只有探针缓存失效、状态漂移或恢复后才重新执行一次 `prepare`/`verify`；
2. 按任务顺序完成真实交互，不能用 `evaluate()` 或 DOM 存在性替代用户动作；
3. 对每条用例返回已执行步骤、核心断言的 expected/actual/status 和证据；
4. 同步观察 UI、接口、控制台、持久化、连续操作及异常恢复，发现可疑点就做最小探索；
5. 状态被改变时执行 `restore` 后继续；失败则把现场和已尝试动作交回主控，不自行标记 `BLOCKED`。

主控收到结果后串行写入：

```powershell
python scripts\workflow.py result --manifest <manifest> --task <TASK-ID> --case <CASE-ID> --payload-file <result.json>
python scripts\workflow.py exploration --manifest <manifest> --task <TASK-ID> --payload-file <exploration.json>
```

PASS 结果必须覆盖该用例全部 `compiled_steps` 和核心 `compiled_assertions`。FAIL payload 同时携带完整 `defect`：标题、模块/场景、前置、复现步骤、实际、预期、复现率、影响、替代路径、账号态、通道、证据和时间。

## 恢复与监督

子 Agent 返回不等于完成。主控必须检查：

- 用例是否全部返回；
- 动作、断言和证据是否真实且与用例匹配；
- 是否把可恢复问题误报为跳过；
- 是否存在同一根因阻塞的后续用例；
- 探索发现是否经过最小验证。

Runner 卡住、登录态失效、数据状态漂移或准备方法失效时，主控负责调查、更新恢复方法并重新派发未闭合用例：

```powershell
python scripts\workflow.py intervene --manifest <manifest> --task <TASK-ID> --payload-file <intervention.json>
```

只有主控完成恢复尝试仍不可执行时，才可用 `result` 写入 `BLOCKED`，并提供 `actor_role=CONTROLLER`、`blocker_type`、结构化 `recovery_attempts`、`recovery.disposition`、`recovery.exhausted=true` 和运行证据。`disposition` 只能是 `MISSING_RESOURCE`、`PREPARED_BUT_FAILED`、`UNSUPPORTED_ENDPOINT` 或 `PRODUCT_DEFECT`；可构造资源、可从账号池获取的账号、可复用底图或尚未尝试的输入不得写成 BLOCKED。Runner 交回的可恢复问题保持 `NOT_RUN/NEEDS_RECOVERY`；产品缺陷只阻塞同根因路径，其他任务继续。

本轮端点明确不支持的用例在预检阶段标记 `OUT_OF_SCOPE`，不进入 Runner，也不计入适用用例和执行率。错误批量终态可由主控使用 `reopen` 恢复：

```powershell
python scripts\workflow.py reopen --manifest <manifest> --payload-file <reopen.json>
```

## 覆盖门禁与报告

每轮任务结束运行：

```powershell
python scripts\workflow.py check --manifest <manifest>
```

根据返回的 pending、invalid 和 retry 列表继续补跑。用户主动停止时先记录：

```powershell
python scripts\workflow.py stop --manifest <manifest> --reason <原因>
```

最终收口：

```powershell
python scripts\workflow.py check --manifest <manifest> --final
python scripts\workflow.py report --manifest <manifest> --output-dir <目录>
```

最终报告包含适用用例、真实执行率、范围外用例、逐条结果、标准缺陷、探索发现和发布风险建议。存在合法 BLOCKED 时状态为 `PARTIAL_WITH_BLOCKERS`；缺陷数量不是通过门禁，遗漏、伪 PASS、缺陷字段不全或未经主控恢复的 BLOCKED 才会阻止收口。
