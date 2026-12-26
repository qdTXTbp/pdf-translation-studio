# 2.1.0-rc.1 回归与发布记录

**结论**　可在保留工作区备份的前提下试用。**暂不作为正式版发布。** 自动检查能定位部分风险，尚无独立双语人工评分和新手测试，也没有达到真实文献 99% 可见正文的证据。2.0.3 仍为原稳定版本。未切换老用户选择的引擎。

## 本次构建验证

- 源码沿用 [2.0.3 基线 9d12d93](https://github.com/qdTXTbp/pdf-translation-studio/tree/9d12d93d9cd769a4b5d6a1ab98259202d2fdae17)。原版本测试通过 173 项。[历史验收](validation.md)单列。
- 系统为 Windows x64 10.0.26300，32 个逻辑处理器，物理内存约 61.7 GiB，NVIDIA GeForce RTX 5070 Ti Laptop GPU 约 12 GiB，AMD Radeon 610M 集显。Python 3.12.13，依赖见[环境锁文件](../requirements-lock.txt)。本次没有在真实低端机上测试。
- **末次回归 275 项通过，0 失败，118.01 秒**。测试和构建在外层 Windows 作业里串行运行，1 个逻辑处理器、低于正常优先级、目标上限 10%。这比产品默认策略更严格。Ruff 检查通过。Qt 使用离屏平台，使用合成 PDF、本地回环模拟服务与测试副本。覆盖正常和失败队列、暂停续作、局部重译、跳过校对、恢复删除、预算、缓存失效、更新信任与回退。未发送用户论文或使用付费接口。
- [低占用专项测试](../tests/test_performance210.py)验证旧任务也读取当前限额、核对 CPU 启动参数、禁止静默测速和预加载、模拟 RAM 紧张后保存暂停状态、核验摘要可中止、清理 OCR 会话、回收 Windows 子进程、全队列暂停和性能档的有界并行顺序。模拟内存和参数测试不足以证明实际 4 GiB 机型的延迟或温度。
- 开发中出现过术语模式变量与资源模式重名、特定版本的 PDF 库不返回数值缓存大小、OCR 测试清理重复删除对象。均已修复并从头完成全量回归。使用固定页数清理缓存，保留原有 OCR 分辨率及质量保护。
- [桌面尺寸记录](qa210/virtual-screens.json)使用 [Qt offscreen 虚拟屏幕](https://code.qt.io/cgit/qt/qtbase.git/tree/src/plugins/platforms/offscreen/qoffscreenintegration.cpp)。开发阶段检查 100/125/150/200/250% 以及双屏切换，1366×768 至 3840×2160，含窄窗、深色、视图切换。最后一次资源设置改动后复查 100%，高 DPI 未按最终改动重测。屏幕均为模拟，未完成实体显示器和全新 Windows 10/11 全矩阵。

[新建文献](screenshots/rc210/home.png) · [阅读校对](screenshots/rc210/review.png) · [逐句](screenshots/rc210/parallel.png) · [差异](screenshots/rc210/diff.png) · [深褐夜读](screenshots/rc210/night.png) · [窄窗](screenshots/rc210/narrow.png) · [低占用设置](screenshots/rc210/resources.png)

## 原件、排版和可见性

下列是**开发阶段**的原始记录。多个中间版本共用候选版本号，模型实测早于最后的低占用、并发与部分规则修复。文档、模型和方法不同的结果分开列。为避免影响前台使用，没有在用户机器上用最终包重新执行大模型或整篇压力测试。

- [合成文档记录](qa210/structural.json)覆盖论文、图书、手册、专利、标准和通用文档各三份，18 份共 143 页。共 180 份输出，智能、严格、阅读三种排版和阅读版三种双语组合。21 处预期批注，记录中未出现非预期告警。此组用确定性译文检查版面。
- [16 个边界样本](qa210/edges.json)使用程序生成的文件、本机真实 OCR、模拟译文。第 4 页异常且前 3 页正常的用例只在第 4 页执行 OCR。包含隐藏层、混排、旧扫描、虚假隐藏文字、空白、CJK、竖排、旋转、三栏、光谱、俄文、不可排方向、超大页面、损坏与加密。14 份可处理文件生成 28 份 PDF，损坏与加密文件被拦截。记录包含原件摘要、目标语言和预期行为。
- 另有 6 份公开 PDF，合计 40 份不同开发样本。下表中同篇 EJM 以两个引擎各跑一次。并未将这些文件计入独立盲测。每份的源摘要、页数、OCR 和表格统计、阶段耗时、风险、双语和单语输出摘要见 [Argos 实测](qa210/public.json)及 [Hy-MT3 实测](qa210/research.json)。

| 公开 PDF | 模型 | 页数 | 正文可见 / 自动应译 | 仅批注 | 暂留候选 | 耗时秒 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| [W3C Word 双栏](https://www.w3.org/WAI/WCAG22/Techniques/pdf/PDF3) | Argos | 1 | 13 / 23 | 0 | 10 | 6.219 |
| [W3C OpenOffice 双栏](https://www.w3.org/WAI/WCAG22/Techniques/pdf/PDF3) | Argos | 1 | 13 / 21 | 2 | 6 | 11.984 |
| [W3C 表格](https://www.w3.org/WAI/WCAG22/working-examples/pdf-table-headers/table-example-repaired.pdf) | Argos | 1 | 9 / 9 | 0 | 0 | 0.875 |
| [NIST 计量论文](https://www.nist.gov/publications/uncertainty-and-dimensional-calibrations) | Argos | 30 | 518 / 1,174 | 130 | 265 | 240.844 |
| [EJM 34, 95](https://ejm.copernicus.org/articles/34/95/2022/) | Argos | 14 | 284 / 373 | 15 | 72 | 192.562 |
| [EJM 34, 95](https://ejm.copernicus.org/articles/34/95/2022/) | Hy-MT3 7B Q4 | 14 | 282 / 373 | 7 | 73 | 299.563 |
| [EJM 32, 545](https://ejm.copernicus.org/articles/32/545/2020/) | Hy-MT3 7B Q4 | 11 | 214 / 337 | 45 | 59 | 332.094 |

两份 PDF 逐份回读，表内为单语正文。分母来自程序的应译块判定，缺少逐段人工真值。可见量排除了仅在批注中的译文和仍未采用的候选。W3C 双栏有拉丁占位文字，用于观察栏序。表格另有 16 个数字单元保持原样。NIST 有原数学字体映射难以可靠解码的符号，保留原区。EJM 试验暴露矿物名、科学表达和图表附近的排版问题。后续修订未用重复跑分替换这些记录。

## 引擎、速度与资源

[全配置对照表](qa210/timings.md)列出新旧模型、量化、CPU、Vulkan、CUDA、单路及双路等组合。输入为同一个自制的 **8 段短 PDF**。关闭词库，固定自动修复。加载一次服务，冷态一次、热态三次，计入提取、翻译、检查和排版。热 P95 是三个观察值的最大值。适合判断变化方向，无法外推整篇论文。

| 固定样本 | Vulkan 路数 | 冷态秒 | 热态 P50 秒 | 冷态首段秒 |
| --- | ---: | ---: | ---: | ---: |
| 2.0.3 HY-MT 1.5 1.8B Q4 | 1 | 8.704 | 3.078 | 6.094 |
| 2.1 开发版 Hy-MT3 1.8B Q4 | 2 | 6.766 | 0.672 | 5.531 |
| 2.0.3 HY-MT 1.5 7B Q4 | 1 | 13.031 | 3.422 | 10.000 |
| 2.1 开发版 Hy-MT3 7B Q4 | 2 | 10.766 | 1.625 | 8.969 |

模型和并发都发生了变化。小样本的速度差异不能证明语义等效、达到论文提速目标或新默认策略更快。[四项试译](qa210/trial.json)只覆盖固定例句。大模型还测试过 [AMD 集显](qa210/integrated.json)和 [8 层部分卸载](qa210/partial.json)。CUDA 7B Q8 测到 NVIDIA 总显存用量约 11,852 MiB，接近设备容量，随后提高大权重显存余量并关闭默认 GPU 卸载。两篇 EJM 的进程树峰值工作集约 10,506 和 11,740 MiB。工作集和显存属于不同指标。

[长任务实测](qa210/stress.json)采用合成的 100 和 300 页文档，Argos、源码 worker。取消后停止耗时约 0.234 和 0.156 秒，保留 10 和 9 个已写入检查点。继续后分别用时 17.906 和 49.063 秒，worker 峰值工作集约 208 和 231 MiB。两份 PDF 均读回 501/501 和 1,501/1,501 段，原件摘要一致。重复的短句易于复用，此组用于检验断点和尾页。

## 科研语料和人工验收

[10 篇 EJM 文献](qa210/articles.md)各取英文正文 10 段，按文章编号、段落序号与摘要追踪，随机种子 210731。两个 7B Q4 模型各产生 100 份非空译文。按[开发期检查记录](qa210/corpus-metrics.json)，1.5 触发提示 76 段，保留待确认 73 段，182 次调用。Hy-MT3 触发提示 52 段，保留待确认 51 段，165 次调用。未使用词库。每个段落可能有多个原因。风险提示数减少无法证明质量更高。

已准备本地 A/B 表和分开的答案表。**人工评分 0/100，独立未见 PDF 0/10，新手试用 0/5**。语料在开发中用于抽样和诊断，不能代替独立保留集。后续由双语评审分别记录漏译、增译、术语、否定和方向、数字与实体对应、严重度与证据，并另测首次完成率、用时和点击数。科学规则测试与两份 PDF 回读都不能证明语义零错误。

## 隐私、兼容和更新

- 已有严格离线、临时目录、只读外部模型登记、接口预算和日志脱敏测试。公共样本运行时的 Python 外联探针未记录到外部连接。此结论仅涵盖所监测的进程与路径，未覆盖操作系统级抓包、第三方程序或真实在线扣费。
- [旧版演练](qa210/legacy-pilot.json)以原 2.0.3 打包程序生成的独立资料副本为起点，验证早期候选安装包和便携包。各核对 22 个原偏好项、19 个旧文件（含 6 个 PDF）、人工修订与术语，原 4 个断点均保留，离线 Argos 续至 91/91 段。
- [更新与回退演练](qa210/switch-lab.json)采用独立测试密钥和两套隔离构建，实际执行安装版暂存、便携版解包、rc.1 到测试 rc.2 的切换、启动探针与回退。测试安装标记使用模拟注册项，未写入用户安装注册、未覆盖用户环境。网络发现和异常下载由模拟服务验证。
- 最终包实测见 [安装包与便携包回归](qa210/legacy-final.json)。对最终两个包再次校验签名并在隔离副本启动实际 Qt 窗口，进入任务队列。每份验证 22 项旧偏好、19 个旧文件和 4 个已保存译段，保留人工修订 r3、暂停的原任务，读取默认低占用模式。使用打包 worker 对两页旧稿重排并生成两份 PDF，没有发起新翻译。采用 Inno 暂存提取，未创建真实卸载注册项。
- 发布签名覆盖程序树与两种包的更新清单。公钥内置，私钥存放在构建用户的 Windows DPAPI 保护目录。Windows 可执行文件未作 Authenticode 签名。轮换先经旧的可信版本加入新公钥，再切换签发方并吊销旧标识。旧密钥泄露时需从可信渠道人工重建信任，不接受未经验证的替换公钥。
- 缺少物理低端 CPU、全新双系统安装与卸载、实际断电和睡眠恢复、真实账户在线调用及完整权限故障矩阵。正式分发还需审核[组件授权](../packaging/NOTICE.md)。本次没有自动升级正在使用的旧程序。

## 复查与复现

在仓库根目录、已安装锁定依赖的 Python 3.12 环境运行。常规回归以临时工作区为边界，不需要个人配置与翻译密钥。[末次测试输出](qa210/pytest.txt)和[文件摘要](qa210/SHA256SUMS.txt)随附。构建脚本接受本机虚拟环境的绝对路径，-SignUpdate 仅用于有受保护发布密钥的工作站。

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
$env:RAYON_NUM_THREADS = '1'
python -m pytest -q --tb=short
ruff check desktop.py studio tests tools
python tools/benchmark.py --result .scratch/structure.json
python tools/edge210.py .scratch/edges.json
```

本次全量 pytest 运行在受限的父进程中。在 Windows 复现实测的额外限制时，可用如下命令代替上面的 pytest 命令。它只影响当前新建的测试进程和子进程。

```powershell
python -c "import subprocess,sys; from studio.performance import Policy,constrain; assert constrain(Policy('quiet',1,10)); sys.exit(subprocess.call([sys.executable,'-m','pytest','-q','--tb=short']))"
```

**仅在空闲的专用测试机上复现开发期压力或真实模型实验。** 工具需要独立的 PTS_HOME 和只读资源路径 PTS_PRIVATE_BASE。先备齐对应模型、运行程序和获准的公开资料。基线使用单独检出的原版本及匹配接口。请保留原始记录，比较时核对模型、文件摘要、并行度、量化与修订。下列参数只列出示例，不能自动下载论文和模型。

```powershell
$env:PTS_HOME = Join-Path (Get-Location) '.scratch\lab'
$env:PTS_PRIVATE_BASE = Join-Path (Get-Location) '.scratch\test-models'
python tools/compare210.py .scratch/vulkan-run.json --runtime llama-vulkan --slots 1 2 --allow-load
python tools/stress210.py .scratch/stress.json --pages 100 300 --allow-load
python tools/public_workflow.py .scratch/articles.json .scratch/public/ejm-34-95-2022.pdf --engine hy-3-7 --runtime llama-vulkan --parallel 2 --allow-load
python tools/corpus210.py .scratch/xml .scratch/corpus --translate --allow-load
```

[跨版本测试工具](../tools/legacy_lab.py)依赖隔离的原版程序、原版源码、预制的工作区和签名包。先在专用机器生成测试副本，再用 `--stage` 指向含 release 和 dist 的构建目录。默认仅验证旧记录并重新排版，实际续译需显式选择。另见[签名切换与回退工具](../tools/upgrade_lab.py)。请勿针对真实工作区运行这些工具。
