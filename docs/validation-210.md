# 2.1.0 发布记录与验证范围

[安装与迁移](v2.1.0.md) · [公式、字体和图表](science-210.md) · [文件校验值](qa210/SHA256SUMS-2.1.0.txt) · [候选版历史基准](bench-210.md)

发布时已停止最后一轮复跑和补充下载。pytest 最后打印到 84%，本轮没有完整结论。以下只列已经取得的记录。未做人工双语盲评、五人试用、独立低端设备或全部 Windows 和显卡组合验收。可见段数只衡量排版，不能据此推断语义准确率，也不能保证真实文献达到 99% 覆盖。

## 已有记录

| 范围 | 观察及限制 |
|---|---|
| [结构和导出](qa210/structural-stable.json) · [异常文档](qa210/edge-stable.json) | 18 份合成文件、143 页，三种版式和双语组合合计 180 份输出。另列 16 个异常用例，包括老编码、混排、损坏和加密文档。 |
| [打包程序](qa210/controlled-stable.json) | 10 个合成样本，使用本地模拟服务。单语和双语成品核对 120 个应译段及受保护的图表区域，另有反例检查。模拟译文只验证流程。 |
| [公开样本](qa210/source-210.json) · [独立样本](qa210/public-extra-results.json) | 原有 6 份文件共 58 页。另按[预定清单](qa210/public-extra-plan.json)检查 14 份 W3C PDF，共 24 页，含 2 页 OCR。额外的[期刊抽样](qa210/holdout-plan.json)未完成，不计入结果。 |
| [离线英中引擎](qa210/argos-stable.json) · [修正前](qa210/argos-before-month.json) | Argos 小样本可见 26/26。真实公开文档的补充复跑中，两份样本分别为 13/23 和 15/21，余段仍需核对。整轮中止，未作整体评分。 |
| [旧稿复排](qa210/replay-210.json) | 复用历史机译，不重新请求模型。部分论文存在候选、原样保留和续页。历史引擎、提取方式与本版不同，分母不可直接比较。 |
| [低占用](qa210/low-resource-stable.json) · [100 和 300 页](qa210/stress-stable.json) | 打包版在隔离工作区使用 Argos，暂停分别用时 0.171 和 0.125 秒，均保住 4 个进度点。恢复后完成 501 和 1501 段。样本大量重复，命中缓存 396 和 1196 次，不能外推长论文用时。 |
| [旧版迁移](qa210/legacy-stable.json) · [升级及回退](qa210/switch-stable.json) | 在隔离副本核对 2.0.3 数据、人工修订和原件。安装版和便携版均验证候选版升级至正式构建再回退。未替换用户正在使用的工作区。 |
| [界面尺寸](qa210/virtual-stable.json) · [笔记与导出](screenshots/stable210/notebook.png) | Qt 离屏虚拟显示器，100%、125%、150%、200%、250% 缩放。Word 阅读版经独立渲染器检查，未完成原生 Office 全流程验收。 |

测试环境为 Windows x64 10.0.26300、约 61.7 GiB 内存、Python 3.12.13。主要复跑用 Windows 作业限制至一个逻辑处理器并调低优先级。设备和早期 GPU 结果见[历史记录](bench-210.md)。正式版更新清单使用 Ed25519 签名，安装文件未做 Authenticode 签名。请使用自己的工作区备份和可信发布渠道。

## 复现入口

在隔离环境安装[锁定依赖](../requirements-lock.txt)，按[构建说明](install.md)准备 Windows 程序。`python -m pytest -q tests` 和 `ruff check desktop.py studio tests tools` 用于常规回归。结构、异常、受控样本及公开资料分别见 [benchmark](../tools/benchmark.py)、[edge210](../tools/edge210.py)、[controlled210](../tools/controlled210.py)、[independent210](../tools/independent210.py)。[公开文献工作流](../tools/public_workflow.py)及[压力测试](../tools/stress210.py)会加载真实引擎，只在空闲测试机上显式添加 `--allow-load`。原始论文、密钥和本机工作区不随发布包提供。
