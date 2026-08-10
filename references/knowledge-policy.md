# 知识读取与沉淀规则

## 读取优先级

1. 当前 PRD、用户明确口径、当前任务上下文。
2. 中心知识库索引：`D:\code\test-knowledge-base\_index.md`。
3. 中心知识库正式卡：`D:\code\test-knowledge-base\knowledge\` 下按触发词读取。
4. 中心知识库踩坑库：`D:\code\test-knowledge-base\playbooks\` 下按需读取。

读取时先搜中心索引，再按触发词读取相关正式卡；局部知识作为项目覆盖层补充，不把中心库和项目库混成同一来源。

## 冲突处理

- 当前 PRD / 用户明确口径 > 项目局部知识 > 中心知识库历史卡。
- PRD 与知识卡冲突时，信 PRD，不强套旧卡。
- 发现冲突后标记“疑似过时”，建议用 `$test-knowledge-curator` 修正或废弃旧卡。

## 写入位置

| 内容 | 写入位置 |
|---|---|
| 跨项目可复用业务规则、契约、测试启发式、评审模式、事故复盘 | `D:\code\test-knowledge-base` |
| 业务规则、契约、测试启发式 | `D:\code\test-knowledge-base\knowledge\` |
| 已解决的自动化调试方法、selector 解法 | `D:\code\test-knowledge-base\playbooks\` |
| 单次研发功能缺陷 | 不入库，只按规则 8 反馈 |

## 入库门槛

1. 是否跨需求复用？本需求特有内容留在 PRD 或报告，不入通用库。
2. 是机制还是容易变的数字？计价明细默认不入通用规则；若必须保留，只能作为带来源的历史卡或矩阵。
3. 缺陷是否复发到第 2 次？单次缺陷反馈用户；同模式第 2 次才沉淀为高频缺陷模式。

## 中心库发布规则

- 正式卡必须有来源、适用范围、验证方法和 frontmatter。
- 候选知识先进入 `candidates/` 或复盘报告，不直接混入正式索引。
- 发布后运行：

```powershell
python C:\Users\qss\.agents\skills\test-knowledge-curator\scripts\validate_knowledge.py D:\code\test-knowledge-base
python C:\Users\qss\.agents\skills\test-knowledge-curator\scripts\build_index.py D:\code\test-knowledge-base
```

如果本机 `python` 不在 PATH，使用 Codex 桌面依赖里的 Python。
