# PDF 翻译工作台 v2.1.3 的第三方组件

程序源代码和构建步骤见 [项目仓库](https://github.com/qdTXTbp/pdf-translation-studio)。同一目录中提供构建环境锁文件、组件来源和随发行文件提供的声明。dependencies.json 列出开发和打包工具，实际安装文件以目录内容为准。

- [PyMuPDF 与 MuPDF](https://pymupdf.readthedocs.io/en/latest/about.html) 用于分析、重排和预览 PDF，发行方提供 AGPL 与商业许可选项。本版由发布方按其确认的商业授权发布。licenses/AGPL-3.0-only.txt 为上游开源许可文本。
- [Qt for Python](https://doc.qt.io/qtforpython-6/licenses.html) 的 PySide6 Essentials 和 Shiboken6 作为独立动态库提供。适用的 LGPL、GPL 与第三方声明见 licenses 和 packages。Qt 库源码可从 [Qt 下载档案](https://download.qt.io/archive/qt/) 和 [PySide 发布档案](https://download.qt.io/official_releases/QtForPython/pyside6/) 按版本获取。
- [RapidOCR](https://github.com/RapidAI/RapidOCR)、[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)、[ONNX Runtime](https://github.com/microsoft/onnxruntime)、[OpenCV](https://github.com/opencv/opencv)、[CTranslate2](https://github.com/OpenNMT/CTranslate2) 和 [SentencePiece](https://github.com/google/sentencepiece) 用于识别和本机推理。OCR 权重随 rapidocr-onnxruntime 提供。
- 内置 [STIX Two Math](https://github.com/google/fonts/tree/main/ofl/stixtwomath) 和 [Noto Sans Symbols 2](https://github.com/google/fonts/tree/main/ofl/notosanssymbols2)。两款字体以 SIL Open Font License 1.1 随软件提供。未经修改的字体和各自的完整许可文本、来源、校验摘要见 studio/assets/fonts 目录。不会安装到系统字体目录。
- 论文排版使用 Studio Serif SC，基于 [Noto Serif SC](https://github.com/google/fonts/tree/d50d12f162efc7bde4ce60f64b03949c56c9f317/ofl/notoserifsc) 生成 440 和 680 两档静态字重并更名。原字体版权归 Google Inc.，修改版同样按 SIL Open Font License 1.1 提供。完整许可和构建来源见 studio/assets/fonts/notoserifsc-OFL.txt 与 sources.json。
- [openpyxl](https://openpyxl.readthedocs.io/)、[et_xmlfile](https://pypi.org/project/et-xmlfile/) 和 [defusedxml](https://github.com/tiran/defusedxml) 用于术语文件交换。
- 本地执行程序和翻译权重另行下载。使用前请查看 [llama.cpp](https://github.com/ggml-org/llama.cpp)、[Argos 模型索引](https://github.com/argosopentech/argospm-index)、[腾讯 HY-MT 1.8B](https://huggingface.co/tencent/HY-MT1.5-1.8B-GGUF) 和 [7B](https://huggingface.co/tencent/HY-MT1.5-7B-GGUF) 的许可。Argos 语言包中保留 OPUS-MT 作者、出处及授权说明。
- 发布程序使用 [cryptography](https://github.com/pyca/cryptography) 的 Ed25519 校验签名。程序文件清单与更新清单均只含公开校验信息。选择 CUDA 时还需要单独获取相应运行库。
- [Hy-MT3 项目](https://github.com/Tencent-Hunyuan/Hy-MT3)的 1.8B、7B 和 30B-A3B GGUF 文件不随安装包提供。下载前查看引擎详情和具体版本的许可。
- 通用许可文本来自 [SPDX License List](https://github.com/spdx/license-list-data)，仅对应相应的第三方组件。

本版不变更项目原授权。各第三方组件保留其各自的许可和声明，其他构建者需自行核对其使用与分发所需的授权。
