# test-release-workflow

面向 C 端 Web/H5 快速发布的测试总控技能：从 PRD、最终用例和可选代码输入，生成可追溯的测试设计，按账号/资源/浏览器能力准备执行契约，驱动 Playwright MCP 与已登记 Python 脚本完成测试，并输出缺陷与发布风险。

## 工作流

```text
输入与范围 → 需求精简 → 测试点/用例/评审 → 测试方案
→ 代码审查（有代码时）→ 用例契约编译
→ 从用例推导账号标签 → 账号池 resolve/prepare
→ Wave 0 → L0 → L1 → L2/探索
→ 主控验收、恢复、缺陷合并 → 测试报告/缺陷报告/风险建议
```

机器事实只有：

- `release-plan.json`：需求来源、无损用例、执行契约、账号脱敏引用、脚本和调度信息；
- `runs/<run_id>/run-state.json`：批次、回执、结果、缺陷、恢复、探索和洞察。

## 账号策略

账号不是用户预先填写的固定输入。工作流先从用例前置条件、测试数据和 session profile 推导匿名/角色/领域/能力/状态/隔离标签，再调用 `account-session-provider`。唯一匹配则验活并生成 storage state，多匹配请求选择，无匹配才向用户索取并登记；密码、Cookie、Token 永不写入模型上下文或报告。详见 [account-resolution.md](references/account-resolution.md)。

## 目录

- `SKILL.md`：入口规则与主控职责
- `phases/`：设计、执行准备、混合执行
- `references/`：契约、证据、安全、代码审查和账号资源规则
- `scripts/`：导入、初始化、协调、合并、校验、报告与代码审查脚本

## 常用命令

```powershell
python scripts\import_cases.py --help
python scripts\init_run.py --help
python scripts\validate_contract.py --help
python scripts\run_coordinator.py --help
python scripts\merge_shards.py --help
python scripts\build_report.py --help
```

执行前必须完成测试地址、授权、账号资源和用例契约编译；未执行的用例不得标记 PASS。
