# PDF 翻译工作台 v2.1.0-rc.1 的第三方组件

程序源代码和构建步骤见 [项目仓库](https://github.com/qdTXTbp/pdf-translation-studio)。同一目录中提供构建环境锁文件、组件来源和随发行文件提供的声明。dependencies.json 列出开发和打包工具，实际安装文件以目录内容为准。

- [PyMuPDF 与 MuPDF](https://pymupdf.readthedocs.io/en/latest/about.html) 用于分析、重排和预览 PDF，发行方提供 AGPL 与商业许可选项。此本地构建未配置商业许可。许可文本见 licenses/AGPL-3.0-only.txt。
- [Qt for Python](https://doc.qt.io/qtforpython-6/licenses.html) 的 PySide6 Essentials 和 Shiboken6 作为独立动态库提供。适用的 LGPL、GPL 与第三方声明见 licenses 和 packages。Qt 库源码可从 [Qt 下载档案](https://download.qt.io/archive/qt/) 和 [PySide 发布档案](https://download.qt.io/official_releases/QtForPython/pyside6/) 按版本获取。
- [RapidOCR](https://github.com/RapidAI/RapidOCR)、[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)、[ONNX Runtime](https://github.com/microsoft/onnxruntime)、[OpenCV](https://github.com/opencv/opencv)、[CTranslate2](https://github.com/OpenNMT/CTranslate2) 和 [SentencePiece](https://github.com/google/sentencepiece) 用于识别和本机推理。OCR 权重随 rapidocr-onnxruntime 提供。
- 内置 [STIX Two Math](https://github.com/google/fonts/tree/main/ofl/stixtwomath) 和 [Noto Sans Symbols 2](https://github.com/google/fonts/tree/main/ofl/notosanssymbols2)。两款字体以 SIL Open Font License 1.1 随软件提供。未经修改的字体和各自的完整许可文本、来源、校验摘要见 studio/assets/fonts 目录。不会安装到系统字体目录。
- [openpyxl](https://openpyxl.readthedocs.io/)、[et_xmlfile](https://pypi.org/project/et-xmlfile/) 和 [defusedxml](https://github.com/tiran/defusedxml) 用于术语文件交换。
- 本地执行程序和翻译权重另行下载。使用前请查看 [llama.cpp](https://github.com/ggml-org/llama.cpp)、[Argos 模型索引](https://github.com/argosopentech/argospm-index)、[腾讯 HY-MT 1.8B](https://huggingface.co/tencent/HY-MT1.5-1.8B-GGUF) 和 [7B](https://huggingface.co/tencent/HY-MT1.5-7B-GGUF) 的许可。Argos 语言包中保留 OPUS-MT 作者、出处及授权说明。
- 发布程序使用 [cryptography](https://github.com/pyca/cryptography) 的 Ed25519 校验签名。程序文件清单与更新清单均只含公开校验信息。选择 CUDA 时还需要单独获取相应运行库。
- [Hy-MT3 项目](https://github.com/Tencent-Hunyuan/Hy-MT3)的 1.8B、7B 和 30B-A3B GGUF 文件不随安装包提供。下载前查看引擎详情和具体版本的许可。
- 通用许可文本来自 [SPDX License List](https://github.com/spdx/license-list-data)，仅对应相应的第三方组件。

本构建用于项目所有者本地验证。公开分发可执行文件之前，需核实项目整体授权、对应版本源码提供方式、字体、模型和所有第三方库的再分发条件。项目未附加新的整体授权声明。
