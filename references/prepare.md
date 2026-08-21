# 前置准备与批准

## 主控职责

主控为每个任务补齐可重复执行的状态契约：

- `prepare`：怎样构造账号、设备分组、登录、数据、文件或页面状态；
- `verify`：怎样通过 UI、接口或数据证明状态正确；
- `restore`：用例改变状态后怎样恢复，允许使用已授权的页面操作或登记脚本；
- `escalate`：哪些失败必须交回主控处理。

编排先为任务生成 `requirements`。READY payload 的 `verified_requirements` 必须逐项提供 requirement、实际结果和证据；缺一项就保持 `FAILED/NEEDS_RECOVERY`，不能请求正式执行批准。若任务全部依赖本轮未提供的宿主或端点，标记 `OUT_OF_SCOPE`，不要伪装成 READY 后再批量 BLOCKED。

## 本需求资源索引

每次 Run 在预检前创建一个独立的 `resource_index.json`，只登记本需求实际需要的资源引用和验活结果；不建立跨需求共享夹具，也不复制账号密码、Cookie 或业务数据。资源由 `test-resource-manager` 按需求标签查询，任务只引用索引中的 `ref`。

```json
{
  "scope": "DEMAND",
  "run_id": "run-20260820",
  "entries": [
    {"ref": "account:member-a", "kind": "account", "label": "已登录会员", "status": "VERIFIED"},
    {"ref": "fixture:history-2-images", "kind": "data", "label": "两张历史参考图", "status": "MISSING"}
  ]
}
```

索引缺失只影响引用它的任务；主控必须先判断资源是否可构造、可复用或可从账号池获取，再尝试准备或修复。`VERIFIED` 才能进入 READY；`MISSING/UNKNOWN` 必须保持 NEEDS_RECOVERY，`OUT_OF_SCOPE` 直接在预检阶段转为 OUT_OF_SCOPE。只有恢复动作耗尽仍不可用，才将相关任务标记为 BLOCKED；资源状态、有效期和证据必须写在索引中，不能只写“需要数据”。配置 Run 时传入索引路径：

```powershell
python scripts\workflow.py configure --manifest <manifest> --payload-file <run-config.json>
```

其中 `run-config.json` 使用 `resource_index` 字段；账号密码、Cookie 和临时登录脚本不得写入 manifest 或报告。

不要只写“需要实验组”“准备账号 A”。必须说明如何进入、如何判断和如何恢复。主控需亲自跑通方法一次；Runner 后续按相同方法自行准备。

## 资源与通道

- 账号、Cookie/storage state 和测试文件通过 `test-resource-manager` 获取。先从任务推导账号特征；无匹配或无法登录时再向用户索取，用户提供后按资源管理规范登记。
- 账号资源验真不仅检查登录成功，还要核对 `membership`、会员档位、权限和 `required_tags`；若账号角色与任务契约不符，记录为编排错误并退回重排，不得归入 BLOCKED。
- 数据库、Redis、接口造数或清理只能使用已确认环境和已登记脚本；不可逆或范围不清的操作必须再次请求授权。
- 每个 Playwright MCP endpoint 都要实际打开目标 URL、执行一个无副作用操作并验证身份独立。一个 endpoint 只绑定一个 Runner。
- 设备切量必须通过独立浏览器数据和可见 UI/接口标志验真；不能用标签页冒充不同设备。

先写入环境、资源和浏览器通道：

```powershell
python scripts\workflow.py configure --manifest <manifest> --payload-file <run-config.json>
```

对每个任务记录已跑通的契约：

```powershell
python scripts\workflow.py preflight --manifest <manifest> --task <TASK-ID> --payload-file <preflight.json>
```

READY payload 至少包含：

```json
{
  "status": "READY",
  "state_contract": {
    "prepare": [{"action": "构造状态", "tool": "browser|script"}],
    "verify": [{"check": "状态标志", "expected": "明确期望"}],
    "restore": [{"action": "恢复方法", "tool": "browser|script"}],
    "escalate": ["恢复脚本失败时交回主控"]
  },
  "actual": "主控实际验证结果",
  "evidence": ["evidence/preflight-task-id.png"],
  "verified_requirements": [
    {"requirement": "endpoint:WEB", "actual": "目标页已打开", "evidence": ["browser:url"]}
  ],
  "probe": {
    "key": "endpoint:WEB|auth:LOGIN|group:EXPERIMENT|data:EMPTY",
    "checks": ["目标 URL", "登录/分组标识", "关键入口可见"],
    "duration_ms": 4200,
    "reused": false
  }
}
```

`probe` 是任务级能力探针，不是每条用例的额外等待：同一 `key` 的任务只执行一次，后续任务复用结果；首次探针只做无副作用的最小检查，预算上限 30 秒，通常应在数秒内完成。探针失败只允许恢复后重试一次，仍失败才交回主控；复用时填写 `reused: true` 和 `source_key`。超过预算必须优化检查或拆分能力，不得把固定 sleep 加进每条用例。

所有任务 READY 后，向用户展示范围、任务顺序、账号/数据、通道分配、状态方法和风险操作，并只请求一次正式执行批准。获批后记录：

```powershell
python scripts\workflow.py approve --manifest <manifest> --by <确认人>
```

批准后持续推进；只有新增账号、未授权高风险操作或用户主动终止才再次询问。
