"""End-to-end application test with explicit bilingual truth and a loopback fixture.

No external model/API. This tests delivery of known translations, not semantics.
A separate set of journal articles exercises native source-layer extraction.
"""

import argparse
import json
import os
import random
import re
import subprocess
import sys
import threading
import uuid
import zipfile
from collections import Counter
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pymupdf as fitz

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio import VERSION, artwork, settings, store, updater, worker  # noqa: E402
from studio.engines import _protect  # noqa: E402
from studio.paths import HOME, digest, read, save, worker_cmd  # noqa: E402
from studio.quality import changes  # noqa: E402

PAIRS = [
    ("The sample thickness was {} mm.", "样品厚度为 {} mm。"),
    ("The first layer contains {} crystals.", "第一层含有 {} 个晶体。"),
    ("The chamber was held at {} °C.", "腔室保持在 {} °C。"),
    ("The total mass was {} g.", "总质量为 {} g。"),
    ("The length of the lens was {} cm.", "透镜长度为 {} cm。"),
    ("The measurement took {} s.", "测量用时 {} s。"),
    ("The crystal contains SiO2 at {} %.", "晶体含有 SiO2，比例为 {} %。"),
    ("The image shows {} regions.", "图像显示 {} 个区域。"),
    ("The mineral was found in {} sites.", "该矿物在 {} 处发现。"),
    ("We used {} reference specimens.", "我们使用了 {} 份参照样品。"),
    ("Raman spectra were recorded at {} K.", "在 {} K 下记录了拉曼光谱。"),
    ("Figure 1. The specimen after {} days.", "图 1. 放置 {} 天后的样品。"),
]
NEGATIVES = [
    ("The pressure was 5 MPa.", "压力为 50 MPa。"),
    ("Use 10 mm.", "使用 10 μm。"),
    ("It was not detected.", "已检测到。"),
    ("Space group P 4/nmm.", "空间群 P 4/纳米米。"),
    ("The value was −5.", "数值为 5。"),
    ("The sample contains Fe³⁺.", "样品含 Fe²⁺。"),
    ("As reported in [12].", "如文献 [21] 所述。"),
    ("We use 2d sin θ = nλ.", "使用 2d sin θ = n。"),
]
ART = fitz.Rect(46, 508, 550, 670)


def fixture(path, seed):
    rng = random.Random(seed)
    source = {}
    with fitz.open() as doc:
        p = doc.new_page(width=600, height=806)
        xs, ys = (48, 172, 277), (510, 550, 590, 630, 668)
        for x in xs:
            p.draw_line((x, ys[0]), (x, ys[-1]))
        for y in ys:
            p.draw_line((xs[0], y), (xs[-1], y))
        for y, cells in zip(
            ys,
            [
                ("Optical reading", "Result"),
                ("Upper region", "28.5"),
                ("Lower region", "25.3"),
                ("Reference", "Sample A"),
            ],
        ):
            for col, name in enumerate(cells):
                p.insert_text((xs[col] + 6, y + 24), name, fontsize=10)
        # A real bitmap, with live PDF lettering superimposed on it.
        with fitz.open() as bitmap:
            b = bitmap.new_page(width=216, height=148)
            b.draw_rect(b.rect, color=None, fill=(0.95, 0.94, 0.91))
            for j in range(6):
                h = rng.randrange(22, 105)
                b.draw_rect((j * 29 + 18, 129 - h, j * 29 + 38, 129), fill=(0.22, 0.42, 0.38), color=None)
            p.insert_image((324, 514, 540, 662), stream=b.get_pixmap().tobytes("png"))
        p.insert_text((348, 529), "Intensity profile", fontsize=9)
        p.insert_text((363, 657), "Wavelength", fontsize=9)
        p.insert_text((220, 459), "E = mc²", fontsize=14)
        nums = rng.sample(range(12, 99), len(PAIRS))
        for j, ((en, zh), n) in enumerate(zip(PAIRS, nums, strict=True)):
            if j == 11:
                x, y = 48, 706
            elif seed % 2:
                x, y = 48 + 264 * (j // 6), 60 + 61 * (j % 6)
            else:
                x, y = 49, 43 + j * 35
            src, tgt = en.format(n), zh.format(n)
            source[src] = tgt
            p.insert_text((x, y), src, fontsize=10 if seed % 2 else 11)
        doc.save(path, no_new_id=True)
    return source


def call(app, data):
    token = uuid.uuid4().hex
    save(worker.request_path(token, "request"), data)
    args = [app / updater.EXE, "--worker", token] if app else worker_cmd(token)
    child = subprocess.run(
        args, cwd=app or ROOT, timeout=90, creationflags=0x08000000 if os.name == "nt" else 0
    )
    result = read(worker.request_path(token, "result"))
    if child.returncode or not result or not result["ok"]:
        raise RuntimeError((data["op"], (result or {}).get("message")))
    return result["data"]


def clean(s):
    return re.sub(r"\s+", "", s)


def exercise(app, prefs, seed, responses, seen):
    root = HOME / "samples"
    root.mkdir(exist_ok=True)
    path = root / f"验证样本-{seed}.pdf"
    truth = fixture(path, seed)
    before = digest(path)
    responses.clear()
    seen.clear()
    for src, txt in truth.items():
        masked, objs = _protect(src)
        for i, obj in enumerate(objs, 1):
            assert obj in txt, (src, obj)
            txt = txt.replace(obj, f"⟦F{i}⟧", 1)
        responses[masked] = txt
    assert call(app, dict(op="inspect", paths=[str(path)], target="zh"))[0]["pages"] == 1
    key = store.create(path, settings.snapshot(prefs))
    call(app, dict(op="translate", job=key, attempt=store.start(key, "准备")))
    folder, info = store.products(key)
    job = store.job(key)
    rows = store.record(key)["blocks"]
    assert before == digest(path) == digest(store.original(key)) == info["source"]
    present = {b["src"]: b["text"] for b in rows if not b["preserve"]}
    assert Counter(seen) == Counter(responses.keys()), (
        set(seen) - set(responses),
        set(responses) - set(seen),
    )
    assert present == truth, {k: (v, present.get(k)) for k, v in truth.items() if v != present.get(k)}
    assert all(not changes(s, t) for s, t in present.items())
    assert all(not b.get("pending") and not b.get("error") for b in rows)
    assert all(b["src"] == b["text"] for b in rows if artwork.protected(b))
    assert info["protected_art"] >= 10 and info["revision"] == job["revision"]
    assert not info["warnings"] and not info["draft"], info["warnings"]
    for kind, item in info["outputs"].items():
        assert item["coverage"]["visible"] == item["coverage"]["expected"] == len(truth)
        assert set(item["locations"]) == {b["id"] for b in rows}
        assert item["sha256"] == digest(folder / item["file"])
        with fitz.open(path) as src, fitz.open(folder / item["file"]) as out:
            assert len(out) == 1
            rendered = clean(out[0].get_text())
            assert all(rendered.count(clean(txt)) == 1 for txt in truth.values())
            assert "E=mc²" in rendered
            dx = 600 if kind == "dual" else 0
            assert src[0].get_pixmap(clip=ART).samples == out[0].get_pixmap(clip=ART + (dx, 0, dx, 0)).samples
    if seed % 10 == 0:
        word = call(app, dict(op="docx", source_job=key, destination=str(root), revision=job["revision"]))
        with zipfile.ZipFile(word["saved_docx"]) as z:
            assert not z.testzip() and "word/media/p1.png" in z.namelist()
            assert sum(i.endswith(".odttf") for i in z.namelist()) == 2
        assert store.job(key) == job
    return dict(
        seed=seed,
        sha256=before,
        source_pages=1,
        columns=1 + seed % 2,
        source_unchanged=True,
        protected=info["protected_art"],
        art_pixels_equal=True,
        network="loopback",
        requests=len(seen),
        expected=len(truth),
        visible=len(truth),
        unique_translations=True,
        pdfs=2,
        docx=int(seed % 10 == 0),
    )


def run(app, dest):
    responses = {}
    seen = []

    class Mock(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.path == "/v1/chat/completions" and req["model"] == "controlled"
            assert "Intensity profile" not in str(req) and "Optical reading" not in str(req)
            value = req["messages"][-1]["content"].split("待译文献片段：\n")[-1]
            seen.append(value)
            data = json.dumps(
                {"choices": [{"message": {"content": responses.get(value, "意外请求")}}]}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    assert all(changes(s, t) for s, t in NEGATIVES)
    report = dict(
        version=VERSION,
        entry="packaged" if app else "source",
        model=False,
        negative_controls=len(NEGATIVES),
        cases=[],
    )
    store.initialize()
    with HTTPServer(("127.0.0.1", 0), Mock) as http:
        t = threading.Thread(target=http.serve_forever, daemon=True)
        t.start()
        try:
            prefs = settings.defaults()
            prefs.update(
                engine="openai",
                target="zh",
                source="en",
                ocr="off",
                performance="quiet",
                vocabulary="manual",
                manual=[],
                auto_check=False,
                local_only=True,
                qps=10,
            )
            prefs["providers"]["openai"].update(
                model="controlled", endpoint=f"http://127.0.0.1:{http.server_port}/v1"
            )
            settings.remember(prefs)
            for n in range(210100, 210110):
                row = exercise(app, prefs, n, responses, seen)
                print(n, row["visible"], row["protected"], flush=True)
                report["cases"].append(row)
                save(dest, report)
        finally:
            http.shutdown()
            t.join(2)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("result", type=Path)
    p.add_argument("--app", type=Path)
    args = p.parse_args()
    assert HOME.is_relative_to(ROOT / ".scratch") and os.environ.get("PTS_HOME") and __debug__
    os.environ.update(QT_QPA_PLATFORM="offscreen", PYINSTALLER_RESET_ENVIRONMENT="1")
    app = args.app.resolve() if args.app else None
    if app:
        assert app.is_relative_to(ROOT / ".scratch")
        updater.authenticate(app, VERSION)
    run(app, args.result)
