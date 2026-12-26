# 安装、构建和恢复

## 使用 Windows 成品

从 [v2.1.0 发布页](https://github.com/qdTXTbp/pdf-translation-studio/releases/tag/v2.1.0) 选择安装包或便携包。

面向 Windows 10 / 11 x64，安装后由应用自带的 Python 与 Qt 运行。预留至少 1 GiB 给主程序及解压临时空间，另为每份原件、历史修订与可选引擎留出空间。桌面程序不监听旧版 8760 端口。运行托管大模型时，本机推理进程会临时使用一个带随机访问密钥的回环地址。

| 文件 | 操作 |
| --- | --- |
| `PDFTranslationStudio-2.1.0-win-x64-setup.exe` | 按当前用户安装，默认目录为 `%LOCALAPPDATA%\Programs\PDFTranslationStudio`。可创建桌面和开始菜单快捷方式。 |
| `PDFTranslationStudio-2.1.0-win-x64-portable.zip` | 完整解压，保留 `_internal`，双击目录内的 `PDFTranslationStudio.exe`。 |
| `update-2.1.0.json` | 受信发布构建附带的 Ed25519 签名清单，供后续版本的升级入口校验。 |
| `SHA256SUMS.txt` | 程序包和随附更新清单的校验值。请与同一次构建的清单核对。 |

此构建没有 Authenticode 签名。核对下载来源和文件摘要，避免运行来源不明的程序。便携版与安装版默认使用同一账号的工作目录。第一次启动请先[选择引擎](engines.md)。

首次从 2.0.3 升级前，退出旧程序，并复制一份完整工作区。详见[安装、回退和首次使用](v2.1.0.md)。以下 PowerShell 命令适用于已备齐清单所列文件的目录。

```powershell
Get-Content -LiteralPath .\SHA256SUMS.txt | ForEach-Object {
    $expected, $file = $_ -split '  ', 2
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $expected) {
        throw "校验失败 $file"
    }
    Write-Output "通过 $file"
}
```

## 从源码构建

推荐 CPython 3.12.13 x64、uv 或 Python Launcher、PowerShell 和 Inno Setup 6。构建脚本固定环境依赖，运行测试、生成图标和组件声明、调用 PyInstaller，再制作 ZIP 和安装程序。构建依赖需要联网或本机已有包缓存。脚本会更新本仓库的 `build`、`dist` 和 `release` 构建目录。

```powershell
git clone https://github.com/qdTXTbp/pdf-translation-studio.git
Set-Location pdf-translation-studio
.\build.ps1
```

- Inno Setup 装在其他路径时传入 `-Iscc 'D:\Tools\Inno Setup 6\ISCC.exe'`。只需便携版时传入 `-SkipInstaller`。
- 使用已有锁定环境可传入 `-Python '.\.venv-build\Scripts\python.exe'`。若仅调试源码，可先执行下列命令。
- 构建输出位于 `release`。直接启动 `dist\PDFTranslationStudio\PDFTranslationStudio.exe` 或双击 `start.cmd`。启动脚本优先选择已有的本地构建。

```powershell
uv venv --python 3.12.13 .venv-build
uv pip install --python .venv-build\Scripts\python.exe -r requirements-lock.txt
.\.venv-build\Scripts\python.exe -X utf8 desktop.py
```

构建普通本地副本无需发布密钥。项目所有者可在已配置密钥的 Windows 用户环境使用 `-SignUpdate`，同时生成程序文件清单和更新清单签名。内置公钥、轮换和吊销记录见 [trust.py](../studio/trust.py)。签名程序拒绝使用不匹配的密钥。请勿把用户绑定的 DPAPI 私钥文件提交到源码或安装包。具体发布检查见[正式版记录](validation-210.md)。

## 从 v1 迁移

1. 先结束旧版任务，保留原程序目录。打开 **偏好设置 → 从 v1 迁移**，选择含 `config.json`、`glossary` 或 `out` 的旧目录。
2. 预览数量，分别选择语言和服务设置、密钥、词表或成品。旧密钥只在明确选中对应项时写入 Windows 凭据管理器，已有凭据保留。旧文件仍在原位置。
3. 相同词表和已导入的只读 PDF 会跳过。旧版未保存任务和成品内部的段落历史无法从 PDF 还原。希望继续修改时，可用新设置重新导入一份 PDF。
4. 先用少量页面检查模型名称、方向、字体和扫描页。迁移过程发生错误时，新创建的只读记录、词表和设置会尝试回滚。异常强制关机后仍应对照迁移前的备份核查。

## 工作区与备份

默认位置为 `%LOCALAPPDATA%\PDFTranslationStudio\v2`。可设置环境变量 `PTS_HOME`，在独立目录调试或打开备份的副本。

| 位置 | 内容 |
| --- | --- |
| `library.sqlite3` | 任务索引、原文与译文、修订、检查点、导出登记 |
| `jobs\<编号>` | 原件、版面记录、按修订划分的 PDF 和映射清单 |
| `vocab`、`settings.json` | 自建词表与撤销历史、偏好和提供方地址 |
| `models`、`engines` | 选装组件及外部 GGUF 路径登记 |
| `cache`、`logs` | 预览、下载分片、进程通信和错误栈摘要 |

在 **偏好设置 → 备份工作区** 选择工作目录外的文件夹。每次生成新的备份文件夹，包含已保存的原件、修订、已登记成品、词库和设置。备份使用 SQLite 快照并回读核对文件。密钥、模型权重、外部模型路径登记和临时预览不随备份复制。备份含文档正文及本机路径，按原件同等保密。

恢复时先退出应用，复制备份到新的空目录，保留备份原件和当前工作目录。示例从解压后的便携程序目录启动，路径根据实际位置调整。

```powershell
$env:PTS_HOME = 'D:\我的译稿\已恢复的工作区'
.\PDFTranslationStudio.exe
```

该目录的第一层应包含 `library.sqlite3` 与 `jobs`。验证历史、词库和最近的修订后，再按需补装引擎。换机时重新登记 GGUF 和凭据。重新试排已有修订无需模型。回退到 v1 时从保留的旧目录启动 v1，不要让旧程序操作 v2 数据目录。卸载 v2 会保留任务数据。

## 代码结构

- `desktop.py` 与 `studio/desktop.py` 启动独立桌面窗口。`tasks.py` 和 `worker.py` 用子进程隔离解析、推理、预览与导出。
- `documents.py`、`tables.py` 负责来源坐标、识别和顺序。`layout.py`、`typesetting.py`、`flow.py`、`annotations.py` 负责写回、分页、导航与回读。
- `store.py`、`pipeline.py` 和 `quality.py` 管理版本、翻译、检查和人工确认。引擎不会在单纯重排时启动。
- `resources.py`、`downloads.py`、`inference.py` 管理组件，`termio.py` 和 `vocabulary.py` 管理术语交换与选择。
- `tests`、`tools/benchmark.py` 及 `tools/benchmark_engines.py` 提供[复测入口](validation.md)。
