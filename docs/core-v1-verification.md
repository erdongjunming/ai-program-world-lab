# 离线核心 v0.1 审查与验收

日期：2026-10-13。实现基于已发布的 v1.0 制作计划及冻结契约；Schema 1.0.0，环境 reg4/1.0.0，契约摘要 `sha256:5d64f2f0b576b5f1d841bdc817c0c8097982a3aa7cd570e5ffd30cf989a98aa5`。

## 实现范围

已交付工程底座、公共契约与数据验证、确定性 Runtime、独立 Verifier、SQLite Store、冻结任务集、三个离线规划器、编排、回放评测与 CLI。模块通过 Protocol 注入；只有 CLI 组合根连接具体实现。实现 M00-M07 的离线范围以及 M09/M10。

真实 provider（M08）与学习型世界模型（M11）尚未实现。没有下载模型、使用 GPU 或调用收费 API。DecisionPort/Factory 和 WorldModelPort 是后续对接点，接口存在不代表已经兼容实测主流 LLM。

## 第一轮：接口、事务与事实核验

独立审查者检查了执行/验证分离、持久化预算、规划器边界与回放。修复：

- Runtime 执行中的 KeyboardInterrupt 没有回滚事务，取消后再次读写会失败。事务现在在 BaseException 上回滚并保留取消信号；回归验证 cancelled 摘要、零提交和零执行计量。
- 回放仅检查执行预算，没有检查 provider 调用量、Token、耗时和费用。现在从 provider_usage 控制事件重算并比较，六类指标篡改测试全部拒绝。
- CLI 直接执行绕过评测登记，报告缺少 planner/family，且没有回放导出使拒绝动作数不明。CLI 统一经 EvaluationRunner 执行并在报告前审计导出；审计失败返回非零退出码。

此外修正生成器和随机规划器的跨模块导入，明确冻结契约摘要。第一轮相关测试 53 项通过，随后全量 373 项通过；类型检查与导入边界通过。

## 第二轮：取消、分支与错误归属

独立审查者实际复现后，逐项先添加失败回归再修复：

- Store 接受未激活分支的成功摘要。finish_run 现在在同一事务中从初始分支和 branch_selected 记录推导活跃分支；错误摘要被拒绝且 run 保持可写。
- planner.usage 的异常覆盖 decide 的取消。采集用量保留主异常，未知值持久化为 null；取消仍归 cancelled。
- Runtime 返回不合 Schema 的转移被误记 provider_error。现在归 audit_failed，事务回滚，不把环境实现错误算作模型错误。

第二轮相关 98 项测试通过，严格类型检查通过。多币种费用不能相加，汇总货币与金额均保持未知。

## 第三轮：安装、来源与可复现性

独立审查者从新 wheel 安装到含中文和空格的隔离目录，并测试 CLI、报告、回放、覆盖保护和外部类型使用。修复：

- 任务清单仍记录旧生成器源码摘要。当前生成器在新目录重新生成后，公开 smoke/dev 与私有生成轨迹逐字节相同，仅更新来源证据；回归核对整个冻结集合与清单。
- wheel 缺少根包 py.typed，外部 strict mypy 导入环境实现被判无类型。补齐根标记与包数据，增加 wheel 资源验收；独立客户端复验通过。
- Windows cp936 下 emoji 路径已写完报告，但输出 JSON 时编码失败。终端 JSON 使用 ASCII 转义；UTF-8 规范文件及哈希规则不变。cp936 加 emoji 路径回归与新 wheel 独立复验通过。

设置仓库文本统一 LF，防止不同操作系统的换行转换破坏冻结字节与源码摘要。

## 最终检查

- `python -m pytest -q`：379 passed。
- `python -m mypy src tests/integration/test_ports.py`：34 个源文件通过。
- `python scripts/check_imports.py`：通过。
- `python -m pip check`：依赖一致。
- `python docs/plan-v1/tools/verify_plan.py`：通过；这项仅证明原规格内部一致。
- 新 wheel 的 Schema、digest、compatibility、golden 和根类型标记完整，安装后 demo/run/snapshot/replay、外部 strict mypy 与 cp936/emoji evaluate 实测通过。
- 拒绝复用非空输出目录，原导出文件哈希保持不变。

审查者执行 smoke30 × 三个规划器，seed 7，共 90 次运行，全部回放有效：random 5/30 成功，heuristic 30/30，exact_search 25/30；其他运行按预算耗尽记录，未改为成功。

开发集 dev100 × 三个规划器，seed 42，共 300 次运行，全部回放有效。真实调用量为零；CLI demo、snapshot-demo、单项 run、evaluate 和独立 replay 都返回 0。

| 规划器 | 成功 | 预算耗尽 | 成功率 |
| --- | ---: | ---: | ---: |
| random | 9 | 91 | 9% |
| heuristic | 100 | 0 | 100% |
| exact_search | 82 | 18 | 82% |

这次验收在提交前运行，结果来源标为 uncommitted，不冒充已发布提交的运行证据。上述小任务是集成/正确性验证，不是通用智能或训练增益证据。精确搜索可能在预算内耗尽；combined family 可以用 SET 直接到达目标，不足以证明复杂长程规划能力。

## 复测和下一模块对接

安装与运行命令见根 README。单项实验导出可独立 replay；评测输出含逐项导出和审计。原契约、模块所有权和合并要求见 `docs/plan-v1/`；不需要各模型自行推测字段或签名。

先制作 M08 的离线 mock/provider 协议验收，再做真实服务测试；M11 独立训练与验证预测器，对比相同任务、预算、种子下的真实成功率。不得由预测结果直接签发任务成功。

当前可信 Python 进程不是恶意代码安全沙箱，公开/私有任务分目录也不是安全隔离。回放证明导出内部与确定性语义一致，不证明外部模型账单真实或日志未被整体重写。系统故障会回滚事务；不能持久化的故障保留可恢复的 running 记录，而不会伪造终止成功。
