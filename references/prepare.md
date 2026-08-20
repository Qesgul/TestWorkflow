# 前置准备与批准

## 主控职责

主控为每个任务补齐可重复执行的状态契约：

- `prepare`：怎样构造账号、设备分组、登录、数据、文件或页面状态；
- `verify`：怎样通过 UI、接口或数据证明状态正确；
- `restore`：用例改变状态后怎样恢复，允许使用已授权的页面操作或登记脚本；
- `escalate`：哪些失败必须交回主控处理。

编排先为任务生成 `requirements`。READY payload 的 `verified_requirements` 必须逐项提供 requirement、实际结果和证据；缺一项就保持 `FAILED/NEEDS_RECOVERY`，不能请求正式执行批准。若任务全部依赖本轮未提供的宿主或端点，标记 `OUT_OF_SCOPE`，不要伪装成 READY 后再批量 BLOCKED。

不要只写“需要实验组”“准备账号 A”。必须说明如何进入、如何判断和如何恢复。主控需亲自跑通方法一次；Runner 后续按相同方法自行准备。

## 资源与通道

- 账号、Cookie/storage state 和测试文件通过 `test-resource-manager` 获取。先从任务推导账号特征；无匹配或无法登录时再向用户索取，用户提供后按资源管理规范登记。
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
  ]
}
```

所有任务 READY 后，向用户展示范围、任务顺序、账号/数据、通道分配、状态方法和风险操作，并只请求一次正式执行批准。获批后记录：

```powershell
python scripts\workflow.py approve --manifest <manifest> --by <确认人>
```

批准后持续推进；只有新增账号、未授权高风险操作或用户主动终止才再次询问。
