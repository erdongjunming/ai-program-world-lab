# AI 程序世界实验平台

可验证、可回放、兼容可替换模型的程序执行与世界模型实验平台。

当前已实现 **v0.1 离线核心**：确定性四寄存器环境、独立验证器、SQLite 事务存储、快照与分支、持久化预算、三个离线规划器、编排、回放审计、评测报告和 CLI。原有 **v1.0 多模型制作计划** 保留，所有模块通过冻结的 Protocol/JSON Schema 对接。

这是世界模型研究的可验证实验底座。真实大模型服务（M08）、可训练世界模型（M11）、持续学习和裸机系统尚未实现；目前没有接入收费 API，没有模型训练结果或相对 LLM 的性能增益结论。

## 运行核心

需要 Python 3.14。Windows PowerShell 在仓库根目录运行：

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r scripts/dev-requirements.lock.txt
& .\.venv\Scripts\python.exe -m pip install --no-build-isolation -e .
& .\.venv\Scripts\python.exe -m world_model_lab demo --output runs/demo
& .\.venv\Scripts\python.exe -m world_model_lab replay --export runs/demo/run-export.json
& .\.venv\Scripts\python.exe -m world_model_lab snapshot-demo --output runs/snapshot-demo
& .\.venv\Scripts\python.exe -m world_model_lab run --task-set tasks/public/smoke.jsonl --task-id swap-demo-001 --planner heuristic --output runs/one
& .\.venv\Scripts\python.exe -m world_model_lab evaluate --task-set tasks/public/dev.jsonl --planners random,heuristic,exact_search --seed 42 --output runs/dev42
& ./scripts/check.ps1
```

macOS/Linux 将解释器路径换成 `.venv/bin/python`，检查用 `python -m pytest -q`、`python -m mypy src tests/integration/test_ports.py` 和 `python scripts/check_imports.py`。

输出目录必须新建或为空，避免覆盖实验资料。`demo/run` 输出 SQLite、摘要、导出、回放审计和 JSON/Markdown 报告；`evaluate` 输出逐项导出与总体报告。快照演示是未结束的双分支实验，不宣称任务成功。离线运行不需要 GPU。

## 第一性原理与后续研究

可验证的智能行为至少需要可观测状态、行动、真实状态转移、目标、受限资源和反馈。因此核心先把这些事实建立起来：Runtime 定义转移，Verifier 独立核验，Store 原子提交执行与预算，Planner 只能提议，回放重建事实。预测正确与真实执行成功分别计量。

原设想的“语义、时间、分支、意图”是软件数据抽象，不是额外的物理空间。快照和分支本身不产生 JEPA 世界模型，也不让模型权重持续学习。下一步应在此底座训练状态/行动到下一状态的预测器，再比较相同预算下的规划表现；研究成立后再讨论底层运行时迁移。

- [核心范围与依赖澄清](docs/core-v1-scope.md)
- [按 Star 排序的参考项目及使用顺序](docs/github-references.md)
- [三轮对抗审查与验收记录](docs/core-v1-verification.md)

## 从这里开始

- [完整制作计划与执行顺序](docs/plan-v1/00-README.md)
- [公共接口与行为契约](docs/plan-v1/01-contract.md)
- [多模型对接与合并规约](docs/plan-v1/02-integration.md)
- [12 个模块任务卡](docs/plan-v1/03-modules/)
- [模型派发提示词与交接模板](docs/plan-v1/04-handoff-prompts.md)
- [世界模型研究路线](docs/plan-v1/05-research-roadmap.md)
- [验收案例与组合测试](docs/plan-v1/06-acceptance.md)
- [计划一致性校验记录](docs/plan-v1/07-plan-verification.md)
- [模块依赖与文件所有权清单](docs/plan-v1/module-manifest.json)

## 协作顺序

先完成 M00 工程底座，再完成 M01 公共契约。冻结同一提交与契约摘要后，各模型在独立分支和工作树中制作分配模块。集成人按依赖顺序合并并复测。

每个执行者必须提交实现、测试、契约摘要和交接单；模块独立测试通过后仍须组合验收。计划校验通过不代表应用已实现、真实模型已兼容或研究增益成立。

## 复测计划

使用 Python 3.14，在仓库根目录创建独立环境：

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install jsonschema==4.25.1
& .\.venv\Scripts\python.exe docs/plan-v1/tools/verify_plan.py
```

macOS/Linux 使用 `.venv/bin/python` 替换上面的 Windows 解释器路径。

计划包含 25 个文件、12 个模块任务卡和 24 项验收案例。冻结规格位于 `docs/plan-v1/contracts/v1/`，应用实现位于 `src/world_model_lab/`，对应回归测试位于 `tests/`。计划一致性校验与应用验收分别报告。
