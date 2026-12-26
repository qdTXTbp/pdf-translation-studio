"""A native, keyboard-accessible, offline palette for the current edit."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QListWidget, QListWidgetItem

from .formula_bank import entries
from .scientific_fonts import register_ui
from .ui import Combo, Dialog, entry, label, row


def choose(parent, source):
    data = list(entries(source))
    dialog = Dialog(parent, "公式与符号", 690, 625)
    groups = {"all": "全部分类", **{category: category for category, _, _ in data}}
    category = Combo(groups, "all", "公式分类")
    search = entry("搜索名称、单位或公式")
    search.setAccessibleName("搜索公式与符号")
    results = QListWidget()
    results.setAccessibleName("可插入的公式与符号")
    results.setMinimumHeight(148)
    preview = label("", "lead", True)
    preview.setTextFormat(Qt.TextFormat.PlainText)
    preview.setAccessibleName("将插入的内容")
    preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    font = QFont(parent.font())
    font.setFamilies(["STIX Two Math", "Microsoft YaHei UI", *register_ui()])
    font.setPixelSize(max(16, font.pixelSize() + 2))
    results.setFont(font)
    preview.setFont(font)
    dialog.layout_box.addLayout(row(category, (search, 1)))
    dialog.layout_box.addWidget(results, 1)
    dialog.layout_box.addWidget(preview)
    dialog.layout_box.addWidget(
        label("原文条目取自本段。内置示例仅供手动插入，请按论文核对变量、单位和适用条件。", "sub", True)
    )
    dialog.actions("插入到光标处")

    def select():
        item = results.currentItem()
        dialog.ok.setEnabled(bool(item))
        preview.setText(item.data(Qt.ItemDataRole.UserRole) if item else "没有匹配内容，请换个关键词")

    def populate(*_):
        key = category.value()
        phrase = search.text().strip().casefold()
        results.clear()
        for group, name, value in data:
            if key not in ("all", group) or phrase not in f"{group} {name} {value}".casefold():
                continue
            item = QListWidgetItem(f"{value}    ·    {name}")
            item.setToolTip(group + " · " + name)
            item.setData(Qt.ItemDataRole.UserRole, value)
            results.addItem(item)
        results.setCurrentRow(0)
        select()

    search.textChanged.connect(populate)
    category.currentIndexChanged.connect(populate)
    results.currentRowChanged.connect(lambda *_: select())
    results.itemActivated.connect(lambda *_: dialog.accept())
    populate()
    search.setFocus()
    if dialog.exec() and results.currentItem():
        return results.currentItem().data(Qt.ItemDataRole.UserRole)
    return ""
