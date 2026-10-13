# GitHub 参考项目

2026-10-13 通过 GitHub 官方仓库 API 核对，下表按当时 Star 降序排列；Star 会变化。Star 表示关注度，不证明方案适合本项目或研究结论成立。本次借鉴公开设计与接口思想，没有复制第三方源码，也没有把这些大型框架加入离线核心依赖。

| 项目 | Star 快照 | 适合参考的内容 | 本项目中的位置 |
| --- | ---: | --- | --- |
| [huggingface/transformers](https://github.com/huggingface/transformers) | 167,618 | 模型定义、统一配置、训练和推理生态 | 后续可替换模型适配器；当前未集成 |
| [pytorch/pytorch](https://github.com/pytorch/pytorch) | 104,755 | 张量、自动微分、模块和优化器 | 后续学习型世界模型的训练实现 |
| [karpathy/nanoGPT](https://github.com/karpathy/nanoGPT) | 63,759 | 简洁训练循环、检查点、损失评测 | 理解训练工程；其目标是语言模型，并非本项目世界模型 |
| [langchain-ai/langgraph](https://github.com/langchain-ai/langgraph) | 43,167 | 状态图、持久化、可恢复执行 | 参考编排/持久化思想；本核心直接用 Protocol 与 SQLite 实现 |
| [tinygrad/tinygrad](https://github.com/tinygrad/tinygrad) | 33,747 | 小型张量/自动微分、后端分离 | 学习训练底层；无需先重写计算框架 |
| [karpathy/micrograd](https://github.com/karpathy/micrograd) | 17,878 | 标量自动微分和极小神经网络 | 零基础最适合精读的第一份训练代码 |
| [Farama-Foundation/Gymnasium](https://github.com/Farama-Foundation/Gymnasium) | 12,658 | 环境与智能体接口、状态和终止条件 | 参考环境接口边界，不把奖励或预测当作真实成功 |
| [facebookresearch/vjepa2](https://github.com/facebookresearch/vjepa2) | 4,754 | 自监督视频表征、行动条件化世界模型 | 与杨立昆方向最相关的后期研究参考 |
| [karpathy/makemore](https://github.com/karpathy/makemore) | 4,464 | 字符级建模、逐步理解训练过程 | 继 micrograd 后学习数据、损失与训练循环 |
| [facebookresearch/jepa](https://github.com/facebookresearch/jepa) | 4,178 | 在表征空间预测，而非重建所有像素 | 研究表征目标与预测器；当前核心尚无 JEPA 实现 |
| [danijar/dreamerv3](https://github.com/danijar/dreamerv3) | 3,868 | 学习动力学模型、想象轨迹、策略学习 | 后续研究预测与规划闭环及误差累积 |
| [eloialonso/diamond](https://github.com/eloialonso/diamond) | 2,118 | 用扩散模型模拟环境 | 视觉世界模型扩展参考；当前不需要视觉模型 |

这些都不是整套原构想的直接替代品。最接近当前核心的是环境、持久化编排与世界模型实验的组合。训练入门项目也不等于“历史上最早的 AI 训练项目”：GitHub 出现得远晚于神经网络研究。

## 实际使用顺序

1. 先运行本仓库 demo、snapshot-demo 与 replay，理解执行事实、预测和验证的区别。
2. 精读 micrograd 的 `engine.py` 和 `nn.py`，手算一次前向计算/梯度，再运行其 demo；它的教学体量比高 Star 框架更适合入门。
3. 用 makemore/nanoGPT 理解训练批次、验证集、损失和检查点。nanoGPT README 已提示项目较旧并指向 nanochat；本项目只借鉴训练循环。
4. M11 用 PyTorch 训练一个小状态预测器，遵循 WorldModelPort，与随机、启发式、精确搜索基线比较。先报告单步预测误差和相同预算下真实成功率。
5. 基线可复现后再读 JEPA/V-JEPA 2、DreamerV3，研究表征学习、行动条件化预测、长轨迹误差及规划。

不要把状态外置存储称为“解决了世界模型”，也不要把积累试错日志称为“已经持续学习”。这些能力需要独立训练、评测和迁移证据。
