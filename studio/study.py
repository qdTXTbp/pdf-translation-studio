"""Document tools share one source selection with the native reader."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QGraphicsView,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QSpinBox,
    QTabWidget,
    QWidget,
)

from . import library, store, structure
from .quality import TARGETS
from .ui import Combo, Dialog, ask, box, button, entry, field, label, row, warn
from .viewer import Canvas


def page_name(i, r):
    evidence = r.get("analysis", r)
    marks = " · ".join(evidence.get("labels", [])) or "旧版记录"
    return f"第 {i + 1} 页   {marks}" + (
        "  ·  需核查" if r.get("warnings") or evidence.get("route", "native") != "native" else ""
    )


def risk_dialog(parent, item):
    d = Dialog(parent, "逐页预检", 900, 720)
    d.layout_box.addWidget(label(item.get("title") or Path(item["path"]).name, "lead", True))
    pages = QListWidget()
    pages.setAccessibleName("逐页风险与来源")
    pages.setWordWrap(True)
    view = Canvas("原页预览")
    view.setMinimumHeight(315)
    note = label("", "sub", True)

    def pick(i):
        if i < 0:
            return
        view.display(item["path"], i)
        a = item["risks"][i]
        note.setText(
            f"原生字符 {a['chars']}  ·  未解码 {a['unknown']}  ·  可疑字符 {a['suspect']}  ·  "
            + (f"已按字体还原 {a['font_recovered']} 个  ·  " if a.get("font_recovered") else "")
            + {"native": "保留文字层", "page": "建议本页 OCR", "region": "仅检查缺失区域"}[a["route"]]
            + "  ·  "
            + a["confidence"]
        )

    pages.addItems([page_name(i, r) for i, r in enumerate(item.get("risks", []))])
    pages.currentRowChanged.connect(pick)
    pages.setCurrentRow(0)
    if d.width() < 580:
        pages.setMinimumHeight(106)
        pages.setMaximumHeight(160)
        d.layout_box.addWidget(pages)
        d.layout_box.addWidget(view, 1)
    else:
        d.layout_box.addLayout(row((pages, 2), (view, 3)), 1)
    d.layout_box.addWidget(note)
    d.layout_box.addWidget(
        label("推荐智能保真。图表优先可选严格复刻，长译文可选阅读优先。扫描件先试译三页。", "sub", True)
    )
    d.outer.addWidget(button("返回文献", d.accept, "primary"))
    d.exec()


def memory_dialog(parent, review=None):
    key = review.uid if review else None
    d = Dialog(parent, "翻译记忆 · 本地", 790, 650)
    prefs = review.value["settings"] if review else {}
    source = Combo({"auto": "请选择源语言", **TARGETS}, prefs.get("source", "auto"), "记忆源语言")
    domain = entry("专业或文档类型", prefs.get("genre", "学术论文"))
    scope = QCheckBox("检索其他文献和导入的候选")
    scope.setChecked(prefs.get("tm_scope") == "global")
    machine = QCheckBox("同时收录机器候选")
    if review:
        d.layout_box.addLayout(row(source, scope, machine))
    d.layout_box.addLayout(row(label("文档类型", "sub"), (domain, 1)))
    items = QListWidget()
    items.setAccessibleName("双语记忆与匹配来源")
    msg = label("仅提供候选。带入后仍需核对和保存。", "sub", True)
    data = []

    def refresh():
        data.clear()
        items.clear()
        if review and review.current and source.value() != "auto":
            data.extend(
                library.candidates(
                    key,
                    dict(prefs, source=source.value(), genre=domain.text()),
                    review.selected(),
                    scope.isChecked(),
                )
            )
        else:
            data.extend(library.entries(key, scope.isChecked() if review else True))
        for e in data:
            rank = ("严格匹配" if e.get("exact") else f"候选 {e.get('score', '')}") if review else e["pair"]
            items.addItem(f"{rank} · {e['domain']} · {e['origin']}\n{e['src']}\n{e['tgt']}")

    def act(what):
        try:
            result = None
            if what == "add":
                if source.value() == "auto":
                    raise ValueError("先选择实际源语言。")
                result = library.collect(key, machine.isChecked(), source.value())
            elif what == "undo":
                library.retire(key)
                msg.setText("已撤回最近一批记忆，原译稿保留。")
            elif what == "import":
                path, _ = QFileDialog.getOpenFileName(d, "导入双语 TMX", "", "TMX (*.tmx)")
                if path:
                    result = library.import_tmx(path, domain.text())
            elif what == "export":
                path, _ = QFileDialog.getSaveFileName(d, "导出当前列表", "记忆.tmx", "TMX (*.tmx)")
                if path:
                    library.export_tmx(path, data)
                    msg.setText("已导出当前列表。")
            elif what == "apply":
                i = items.currentRow()
                if i < 0 or source.value() == "auto":
                    raise ValueError("先指定语言并选择匹配候选。")
                d.accept()
                if not review.panel.isVisible():
                    review.toggle_edit()
                review.edited.setPlainText(data[i]["tgt"])
                return
            if result:
                msg.setText(f"新收录 {result[0]} 条，冲突 {result[1]} 条，冲突保留两种译法。")
            refresh()
        except (OSError, ValueError) as exc:
            warn(d, exc)

    items.setWordWrap(True)
    d.layout_box.addWidget(items, 1)
    d.layout_box.addWidget(msg)
    tools = row(button("导出 TMX", lambda: act("export")), button("撤回上批", lambda: act("undo")))
    if review:
        tools.addWidget(button("收录本篇", lambda: act("add")))
        tools.addWidget(button("带入编辑", lambda: act("apply"), "primary"))
    else:
        tools.addWidget(button("导入 TMX", lambda: act("import"), "primary"))
    d.layout_box.addLayout(tools)
    source.currentIndexChanged.connect(refresh)
    scope.toggled.connect(refresh)
    domain.editingFinished.connect(refresh)
    refresh()
    d.exec()


def study_dialog(r):
    if not r.uid or r.busy or not r.can_leave():
        return
    key = r.uid
    old = r.selected()
    p = r.idx
    meta = r.data["pages"][p]
    d = Dialog(r, f"文献工具   /   第 {p + 1} 页", 935, 750)
    tabs = QTabWidget()
    d.layout_box.addWidget(tabs, 1)

    def tab(title):
        body = QWidget()
        tabs.addTab(body, title)
        return box(body, pad=12)

    page = tab("页图与目录")
    pages = QListWidget()
    pages.setAccessibleName("页级问题地图")
    pages.setWordWrap(True)
    pages.addItems(
        [
            page_name(i, m) + f"  ·  {sum(bool(r.issues(r.blocks[k])) for k in r.by_page[i])} 项"
            for i, m in enumerate(r.data["pages"])
        ]
    )
    original = Canvas("原页缩略预览")
    original.setMinimumHeight(310)
    detail = label("", "sub", True)

    def display(i):
        if i >= 0:
            original.display(store.original(key), i)
            mm = r.data["pages"][i]
            a = mm.get("analysis", {})
            detail.setText(
                f"未解码 {a.get('unknown', '—')} · 来源缺口 {len(mm.get('unmapped', []))} · "
                + " / ".join(dict.fromkeys(mm.get("warnings", []) + r.page_warnings[i]))[:200]
            )

    pages.currentRowChanged.connect(display)
    pages.setCurrentRow(p)
    if d.width() < 580:
        pages.setMinimumHeight(106)
        pages.setMaximumHeight(160)
        page.addWidget(pages)
        page.addWidget(original, 1)
    else:
        page.addLayout(row((pages, 2), (original, 3)), 1)
    page.addWidget(detail)

    def jump(n, bid=None):
        d.accept()
        r.jump(n + 1)
        if bid in r.blocks:
            r.pick(bid)

    toc = Combo(
        {
            j: "  " * (min(5, max(1, x[0])) - 1) + x[1]
            for j, x in enumerate(r.data.get("toc", []))
            if 0 < x[2] <= len(r.data["pages"])
        },
        name="文献目录",
    )
    toc.activated.connect(lambda _: jump(r.data["toc"][toc.value()][2] - 1))
    if toc.count():
        page.addWidget(toc)
    pages.itemDoubleClicked.connect(lambda *_: jump(pages.currentRow()))
    page.addWidget(button("打开所选页", lambda: jump(pages.currentRow()), "primary"))
    edit = tab("原文结构")
    edit.addWidget(label("修改仅影响所选段落。已存旧译可通过撤销恢复。合并只处理同栏相邻段落。", "sub", True))
    text = QPlainTextEdit(old.get("src", ""))
    text.setAccessibleName("更正原文或 OCR")
    edit.addWidget(text, 1)
    if raw := structure.without_recovery(old):
        edit.addLayout(
            row(
                button("预览撤销字形还原", lambda: text.setPlainText(raw)),
                button("恢复现有原文", lambda: text.setPlainText(old["src"])),
                None,
            )
        )
        edit.addWidget(label("缺字以 � 显示。可对照原页更正后保存，保存前不会改变译稿。", "sub", True))
    kind = Combo(structure.KINDS, old.get("kind", "text"), "区域类型")
    keep = QCheckBox("原样保留")
    keep.setChecked(bool(old.get("preserve") and not old.get("joined_to")))
    hint = label("图表标签可单独修订。空间不足时另排对照，保留原图和数据。", "sub", True)

    def lock_art(*_):
        locked = (kind.value() in ("figure", "cell") or old.get("inside_art", False)) and not old.get(
            "art_label"
        )
        hint.setVisible(locked)
        keep.setEnabled(not locked)
        if locked:
            keep.setChecked(True)

    kind.currentIndexChanged.connect(lock_art)
    lock_art()
    edit.addWidget(hint)
    cut = QSpinBox()
    cut.setRange(1, max(1, len(old.get("source_rows", [])) - 1))
    cut.setSuffix(" 行后")

    def submit(action):
        try:
            if action in ("重新识别", "框选识别"):
                if action == "框选识别" and not selection:
                    raise ValueError("请在原页预览中拖出选区。")
                if not ask(
                    d,
                    "另存来源修订？",
                    "重新识别会使位置或原文改变的译段失效。请检查冲突列表。原页、旧译和旧版输出保留，可撤销。",
                    "开始识别",
                ):
                    return
                r.host.queue.append(
                    dict(
                        job=key,
                        op="structure",
                        page=p,
                        rev=r.value["revision"],
                        action=action,
                        clip=selection or None,
                    )
                )
                d.accept()
                return
            if action not in ("本页排版", "上移", "下移", "反转栏序") and not ask(
                d, "保存来源修订？", "受影响的段落需要重新翻译。之前的内容可撤销恢复。", "保存"
            ):
                return
            selected = structure.revise(
                key,
                p,
                r.value["revision"],
                action,
                r.current,
                src=str(cut.value()) if action == "拆分" else text.toPlainText(),
                kind=policy.value() if action == "本页排版" else kind.value(),
                preserve=keep.isChecked(),
            )
            d.accept()
            r.load(key, selected)
            if not selected:
                r.jump(p + 1)
        except (ValueError, OSError, InterruptedError) as exc:
            warn(d, exc or "任务状态已改变")

    edit.addLayout(row(kind, keep, None, button("保存原文与分类", lambda: submit("更正原文"), "primary")))
    edit.addLayout(
        row(
            button("上移", lambda: submit("上移")),
            button("下移", lambda: submit("下移")),
            button("合并下段", lambda: submit("合并下段")),
            None,
            cut,
            button("拆分", lambda: submit("拆分")),
        )
    )
    policy = Combo(
        {"inherit": "随全文", "smart": "智能保真", "strict": "严格复刻"},
        meta.get("policy", "inherit"),
        "本页保真策略",
    )
    if old.get("column_group"):
        edit.addLayout(
            row(
                label(
                    f"第 {old['column']} 栏  ·  仅改变所选区域的阅读顺序，栏内次序和译文保持不变", "sub", True
                ),
                None,
                button("反转栏序", lambda: submit("反转栏序")),
            )
        )
    edit.addLayout(
        row(label("保真底页策略"), policy, None, button("保存本页排版", lambda: submit("本页排版")))
    )
    ocr = tab("重新识别")
    selection = []
    canvas = Canvas("按住鼠标左键拖出识别区域")
    canvas.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
    canvas.setMinimumHeight(335)
    canvas.display(store.original(key), p)

    def area(box_):
        selection[:] = box_
        canvas.boxes = {"clip": box_}
        canvas.selection = "clip"
        canvas.mark()

    canvas.region.connect(area)
    ocr.addWidget(label("拖框时请完整包含文字块。单页重识别不请求翻译服务。", "sub"))
    ocr.addWidget(canvas, 1)
    ocr.addLayout(
        row(
            button("重新识别本页", lambda: submit("重新识别")),
            None,
            button("框选识别", lambda: submit("框选识别"), "primary"),
        )
    )
    if meta.get("conflicts"):
        conflicts = QPlainTextEdit()
        conflicts.setReadOnly(True)
        conflicts.setPlainText("\n\n".join(x["src"] + "\n" + x["text"] for x in meta["conflicts"]))
        tab("来源冲突").addWidget(conflicts)
    terms = tab("术语与记忆")
    q = entry("搜索专业词、译名或上下文")
    terms.addWidget(q)
    hits = QListWidget()
    hits.setAccessibleName("文档术语使用位置与冲突")
    ids = []

    def search():
        hits.clear()
        ids.clear()
        for bid, b in r.blocks.items():
            uses = [f"{s} → {t}" for s, t in b.get("terms", [])]
            uses.extend("冲突 · " + str(c) for c in b.get("conflicts", []))
            value = "   ".join(uses)
            if uses and q.text().casefold() in (value + b["src"] + b["text"]).casefold():
                hits.addItem(f"第 {b['page'] + 1} 页   {value}\n{b['src'][:105]}\n{b['text'][:105]}")
                ids.append(bid)

    q.textChanged.connect(search)
    search()
    terms.addWidget(hits, 1)

    def locate():
        if hits.currentRow() >= 0:
            bid = ids[hits.currentRow()]
            jump(r.blocks[bid]["page"], bid)

    hits.itemDoubleClicked.connect(lambda *_: locate())

    def tm():
        d.accept()
        memory_dialog(r, r)

    terms.addLayout(
        row(
            button("查看使用位置", locate),
            button("统一译名…", lambda: term_dialog(d, r, q.text())),
            None,
            button("文档记忆与匹配", tm, "primary"),
        )
    )
    notebook = tab("笔记与导出")
    title, doi, link = library.metadata(r.value, r.data)
    title_box = entry("题名", title)
    doi_box = entry("核对原件 DOI", doi)
    link_box = entry("Zotero 回链（选填）", link)
    notebook.addLayout(row(field("文献题名", title_box), field("DOI 候选", doi_box)))

    def save_meta():
        try:
            library.describe(key, title_box.text(), doi_box.text(), link_box.text())
            r.host.toast("文献资料已保存")
        except ValueError as e:
            warn(d, e)

    def read_meta():
        from PySide6.QtWidgets import QInputDialog

        path, _ = QFileDialog.getOpenFileName(d, "选择本地导出的 CSL JSON 文件", "", "CSL JSON (*.json)")
        if not path:
            return
        try:
            items = library.citations(path)
        except (ValueError, OSError) as exc:
            warn(d, exc)
            return
        choices = [f"{i + 1}.  {title}   {doi}" for i, (title, doi, _) in enumerate(items)]
        default = next(
            (
                i
                for i, (_, doi, _) in enumerate(items)
                if doi and doi.casefold() == doi_box.text().strip().casefold()
            ),
            0,
        )
        choice, yes = QInputDialog.getItem(
            d, "导入文献资料", "选择记录，核对后点击「保存资料」", choices, default, False
        )
        if yes:
            title, doi, link = items[choices.index(choice)]
            title_box.setText(title)
            doi_box.setText(doi)
            link_box.setText(link)
            title_box.setFocus()

    def open_zotero():
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        from .engines import offline

        if offline(r.value["settings"]):
            return warn(d, "严格离线模式不启动外部应用。")
        url = link_box.text().strip()
        if not library.ZOTERO.fullmatch(url):
            return warn(d, "请先选择或填写有效的 Zotero 条目回链。")
        if not QDesktopServices.openUrl(QUrl(url)):
            warn(d, "请检查 Zotero 是否已安装并注册了本地回链。")

    notebook.addWidget(link_box)
    notebook.addLayout(
        row(
            button("导入 CSL JSON", read_meta),
            button("打开 Zotero", open_zotero),
            None,
            button("保存资料", save_meta),
        )
    )
    notebook.addWidget(
        label(
            f"原件 {r.value['sha'][:16]} · 同一原件共 {sum(j['sha'] == r.value['sha'] for j in store.all_jobs())} 份译稿",
            "sub",
        )
    )
    notes = QListWidget()
    notes.setAccessibleName("本篇书签及研究笔记")
    notebook.addWidget(notes, 1)
    saved = []

    def refresh():
        notes.clear()
        saved[:] = library.notes(key)
        notes.addItems([f"第 {m['page'] + 1} 页   {m['body']}" for m in saved])

    def open_note(*_):
        if notes.currentRow() >= 0:
            n = saved[notes.currentRow()]
            jump(n["page"], n["bid"])

    notes.itemDoubleClicked.connect(open_note)
    refresh()
    memo = QPlainTextEdit()
    memo.setPlaceholderText("输入研究笔记。留空保存为书签。")
    memo.setMaximumHeight(95)
    notebook.addWidget(memo)

    def save_note():
        library.annotate(key, p, r.current, memo.toPlainText())
        memo.clear()
        refresh()

    notebook.addLayout(
        row(
            button("摘录原译", lambda: memo.setPlainText(old.get("src", "") + "\n" + old.get("text", ""))),
            button("保存笔记", save_note),
            button("跳转", open_note),
        )
    )
    fmt = Combo(
        {"md": "Markdown", "html": "HTML", "tsv": "TSV", "jsonl": "JSONL", "docx": "DOCX 阅读版"},
        "md",
        "摘录格式",
    )

    def export():
        word = fmt.value() == "docx"
        folder = QFileDialog.getExistingDirectory(
            d, "保存阅读版（含所有原页影像和笔记）" if word else "导出逐段双语文本"
        )
        if folder:
            try:
                if word:
                    r.host.queue.append(
                        dict(op="docx", source_job=key, revision=r.value["revision"], destination=folder)
                    )
                    d.accept()
                    r.host.toast("正在后台导出双语阅读版，可在顶部暂停。")
                    return
                result = library.exchange(key, folder, fmt.value())
                d.accept()
                r.host.toast("已保存 " + str(result))
            except (ValueError, OSError) as e:
                warn(d, e)

    help_text = label("笔记随 Markdown、HTML 和 DOCX 导出", "sub")
    fmt.currentIndexChanged.connect(
        lambda: help_text.setText(
            "含全部原页影像、摘录和笔记，按页重排。"
            if fmt.value() == "docx"
            else "笔记随 Markdown、HTML 和 DOCX 导出"
        )
    )
    notebook.addLayout(row(help_text, None, fmt, button("导出双语摘录", export, "primary")))
    from .outline import populate

    populate(tab("文献结构树"), r, jump)
    d.outer.addWidget(button("返回阅读", d.reject, "flat"))
    d.exec()


def term_dialog(parent, review, search):
    d = Dialog(parent, "统一译名 · 先预览再创建候选", 765, 610)
    term = entry("原文术语", search)
    current = entry("当前译名")
    target = entry("建议译名")
    d.layout_box.addLayout(
        row(field("原文术语", term), field("当前译名", current), field("建议译名", target))
    )
    result = QListWidget()
    result.setAccessibleName("术语修改影响范围")
    result.setWordWrap(True)
    hint = label("仅检查本文。已确认段落、保留项、已有候选和科学信息变化项只列出，不改动。", "sub", True)

    def reset(*_):
        result.clear()
        d.ok.setEnabled(False)

    def propose():
        ids = [
            result.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(result.count())
            if result.item(i).checkState() == Qt.CheckState.Checked
        ]
        try:
            count = library.propose_terms(
                review.uid, review.value["revision"], term.text(), current.text(), target.text(), ids
            )
        except ValueError as exc:
            warn(d, exc)
            return
        d.accept()
        parent.accept()
        review.load(review.uid, ids[0])
        review.host.toast(f"已创建 {count} 条候选，原译文未覆盖。可在校对区核对或撤销整批。")

    def preview():
        reset()
        try:
            rows = library.term_preview(review.blocks.values(), term.text(), current.text(), target.text())
        except ValueError as exc:
            warn(d, exc)
            return
        for record in rows:
            prefix = record["skip"] or "可建议"
            item = QListWidgetItem(
                f"第 {record['page'] + 1} 页 · {prefix}\n{record['source']}\n{record['before']}\n→ {record['after']}"
            )
            item.setData(Qt.ItemDataRole.UserRole, record["id"])
            if record["skip"]:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
            else:
                item.setCheckState(Qt.CheckState.Checked)
            result.addItem(item)
        count = sum(not e["skip"] for e in rows)
        hint.setText(f"查到 {len(rows)} 段，其中 {count} 段可创建候选。勾选需要的段落，再逐条确认。")
        d.ok.setEnabled(bool(count))

    d.layout_box.addLayout(row((hint, 1), button("全文预览", preview, "flat")))
    d.layout_box.addWidget(result, 1)
    d.actions("创建所选候选", propose)
    for control in (term, current, target):
        control.textChanged.connect(reset)
    reset()
    d.exec()
