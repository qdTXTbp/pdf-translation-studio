"""Revisioned user dictionaries and context-aware exact phrase matching."""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections import Counter, defaultdict
from functools import lru_cache

from .paths import HOME, ROOT, read, save
from .termio import read_table

DOMAINS = {
    "academic-general": "通用学术",
    "agriculture": "农业科学",
    "astronomy": "天文学",
    "biology": "生物学",
    "chemistry": "化学",
    "civil": "土木工程",
    "cs-ai": "计算机与人工智能",
    "earth": "地球科学",
    "economics": "经济学",
    "education": "教育学",
    "ee": "电子与电气",
    "energy": "能源工程",
    "environment": "环境科学",
    "law": "法律",
    "linguistics": "语言学",
    "management": "管理学",
    "materials": "材料科学",
    "mathematics": "数学",
    "mechanical": "机械工程",
    "medicine": "医学与临床",
    "neuroscience": "神经科学",
    "philosophy": "哲学",
    "physics": "物理学",
    "psychology": "心理学",
    "statistics": "统计学",
    "patents": "专利与知识产权",
    "standards": "行业标准与合规",
    "manuals": "设备与技术手册",
    "publishing": "书籍与出版",
    "optics": "光学与光电",
    "sensing": "遥感与地理信息",
    "software": "软件工程",
    "metrology": "计量与测试",
    "semiconductor": "半导体制造",
    "medical-imaging": "医学影像",
    "materials-plus": "材料表征与加工",
    "chemistry-plus": "分析化学",
    "inspection": "外观与质量检验",
}
MODES = {"assist": "智能推荐＋手动多选", "auto": "完全自动", "manual": "完全手动"}
GENRES = ("自动识别", "学术论文", "书籍", "技术手册", "专利", "行业标准", "普通文档")
PATH = HOME / "vocab" / "current.json"
CLUES = {
    "earth": "weather rainfall rain snow watershed hydrology climate storm annual meteorological mineralogy silicate mineral minerals crystalline petrography",
    "materials": "alloy metal heat ageing aging annealing precipitate steel grain hardening phase cooling",
    "chemistry": "solution chemical solvent reaction compound reagent solubility",
    "patents": "claim claims invention embodiment wherein applicant",
    "standards": "shall conformity specification normative compliance applicable",
    "cs-ai": "neural training dataset learning inference",
    "medicine": "patients patient clinical diagnosis hospital",
    "statistics": "regression statistical variance covariance interval",
    "manuals": "switch install plug connector disconnect device",
}


def detect_genre(text):
    for label, pattern in (
        ("专利", r"\b(?:claims?|wherein|embodiments?)\b|权利要求"),
        ("行业标准", r"\b(?:iso|iec|astm|normative references)\b|规范性引用"),
        ("技术手册", r"user (?:guide|manual)|safety instructions|操作手册"),
        ("书籍", r"\bisbn\b|chapter [0-9]+|出版(?:社|日期)"),
        ("学术论文", r"\b(?:abstract|et al\.|doi|references)\b|摘要"),
    ):
        if re.search(pattern, text[:7000], re.I):
            return label
    # Older scans often have a damaged abstract heading. Bibliographic dates
    # plus figure/table references provide independent evidence later in the paper.
    sample = text[:60000]
    if (
        len(re.findall(r"\((?:18|19|20)\d{2}\)", sample)) >= 3
        and len(re.findall(r"\b(?:fig(?:ure)?|table)\.?\s*\d+", sample, re.I)) >= 2
    ):
        return "学术论文"
    return "普通文档"


@lru_cache(1)
def builtins():
    data = {}
    for name, label in DOMAINS.items():
        path = ROOT / "glossary" / (name + "-zh.csv")
        if not path.is_file():
            continue
        items, bad = read_table(path).entries(
            domain=label, origin="内置 · v2.0" if list(DOMAINS).index(name) >= 25 else "内置 · v1.0"
        )
        if bad:
            raise ValueError(f"{label}术语表有空行或缺失字段。")
        data[name] = {"name": label, "builtin": True, "terms": items}
    return data


def libraries():
    return {**builtins(), **read(PATH, {}).get("libraries", {})}


def update(changes, action):
    old = read(PATH, {"libraries": {}})
    uid = uuid.uuid4().hex
    save(PATH.parent / "history" / (uid + ".json"), old)
    new = {**old["libraries"]}
    for key, value in changes.items():
        if key in builtins():
            raise ValueError("请将内置术语表另存为自定义副本后修改。")
        if value is None:
            new.pop(key, None)
        else:
            new[key] = value
    save(PATH, dict(libraries=new, previous=uid, action=action))


def undo():
    last = read(PATH, {})
    prev = last.get("previous")
    if not prev or not re.fullmatch("[a-f0-9]{32}", prev):
        raise ValueError("没有可撤销的术语库更改。")
    data = read(PATH.parent / "history" / (prev + ".json"))
    if not data:
        raise ValueError("无法读取上一版术语表。")
    save(PATH, data)
    return last.get("action", "")


def _fold(t):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", t).strip()).casefold()


def _key(row):
    src = row["source"]
    return (
        src if src.isupper() and len(src) <= 5 else _fold(src),
        row.get("src_lng", "en"),
        row.get("tgt_lng", "zh"),
        row.get("domain", ""),
    )


def merge(existing, new, policy="both"):
    if policy not in ("both", "skip", "incoming"):
        raise ValueError("术语冲突处理方式不正确。")
    groups = defaultdict(dict)
    duplicates, conflicts, added = 0, [], 0
    for row in existing:
        groups[_key(row)][_fold(row["target"])] = row
    for row in new:
        bucket = groups[_key(row)]
        target = _fold(row["target"])
        if target in bucket:
            duplicates += 1
            continue
        if bucket:
            conflicts.append((next(iter(bucket.values())), row))
            if policy == "skip":
                continue
            if policy == "incoming":
                bucket.clear()
        bucket[target] = row
        added += 1
    return [row for bucket in groups.values() for row in bucket.values()], dict(
        duplicates=duplicates, conflicts=conflicts, added=added
    )


def commit(name, rows, lib=None, policy="both"):
    if not name.strip():
        raise ValueError("请输入术语库名称。")
    existing = libraries().get(lib, {}).get("terms", [])
    items, details = merge(existing, rows, policy)
    key = lib if lib and lib not in builtins() else "custom-" + uuid.uuid4().hex
    update({key: dict(name=name.strip(), terms=items, builtin=False)}, "合并术语" if lib else "新建术语库")
    return key, details


def _matches(term, text, start):
    end = start + len(term)

    def latin(ch):
        return ch.isascii() and (ch.isalnum() or ch == "_")

    if start and latin(term[0]) and latin(text[start - 1]):
        return False
    if end < len(text) and latin(term[-1]) and latin(text[end]):
        return False
    return True


class Matcher:
    def __init__(self, libs, target, source="auto"):
        self.index = defaultdict(list)
        self.libs = libs
        self.max_len = 1
        for key, lib in libs.items():
            for term in lib["terms"]:
                if (
                    term.get("tgt_lng", "zh") != target
                    or source != "auto"
                    and term.get("src_lng", "en") not in ("", source)
                ):
                    continue
                for spelling in [term["source"], *re.split(r"\s*\|\s*", term.get("aliases", ""))]:
                    norm = _fold(spelling)
                    if not norm:
                        continue
                    self.index[norm[0]].append((norm, spelling, key, term["target"]))
        for c in self.index:
            self.index[c].sort(key=lambda v: -len(v[0]))

    def hits(self, text):
        t = re.sub(r"\s+", " ", text)
        clean = t.lower()
        hits = defaultdict(list)
        end = 0
        for i, c in enumerate(clean):
            if i < end:
                continue
            if i and c.isascii() and c.isalnum() and clean[i - 1].isascii() and clean[i - 1].isalnum():
                continue
            for pattern, spelling, key, value in self.index.get(c, ()):
                if not clean.startswith(pattern, i) or not _matches(pattern, clean, i):
                    continue
                raw = t[i : i + len(pattern)]
                if spelling.isupper() and len(spelling) <= 5 and raw != spelling:
                    continue
                hits[(i, i + len(pattern), raw)].append((key, value))
        return hits

    def scores(self, text, hits):
        result = Counter()
        for pos, opts in hits.items():
            weight = 2 if len(pos[2]) > 8 else 1
            for key in set(k for k, v in opts):
                result[key] += weight
        words = set(re.findall("[a-z]+", text.lower()))
        for key, v in CLUES.items():
            if key in self.libs:
                matches = words.intersection(v.split())
                if matches:
                    result[key] += len(matches) * 2
        return result

    def recommend(self, text, limit=4):
        matches = self.hits(text)
        score = self.scores(text, matches)
        return [k for k, v in score.most_common(limit) if v > 0]

    def assign(self, blocks, mode="assist", selected=None, excluded=()):
        selected = [] if selected is None else list(selected)
        if mode not in MODES:
            raise ValueError("请选择有效的术语库模式。")
        per = []
        total = Counter()
        section = Counter()
        for b in blocks:
            if b.get("preserve") and not b.get("cell"):
                per.append(({}, Counter(), Counter()))
                continue
            hits = self.hits(b.get("label_input", b["src"]))
            weights = self.scores(b["src"], hits)
            if b.get("kind") == "title":
                section = weights.copy()
            total.update(weights)
            per.append((hits, weights, section))
        rec = [key for key, _ in total.most_common(5) if key not in excluded]
        used = set()
        for b, (hits, weights, chapter) in zip(blocks, per):
            b.pop("exact_term", None)
            evidence = set(re.findall(r"[a-z]+", b.get("context", "").casefold()))
            physical = (
                len(
                    evidence.intersection(
                        {
                            "measurement",
                            "thickness",
                            "film",
                            "coating",
                            "inspection",
                            "defect",
                            "specimen",
                            "surface",
                            "quality",
                            "roughness",
                            "texture",
                            "optical",
                            "material",
                            "materials",
                            "appearance",
                            "cracks",
                            "smooth",
                            "uniform",
                        }
                    )
                )
                >= 2
            )
            terms = []
            conflicts = []
            end = 0
            for (i, j, raw), choices in sorted(hits.items(), key=lambda item: (item[0][0], -item[0][1])):
                if i < end:
                    continue
                ranked = Counter()
                providers = {}
                for key, value in choices:
                    chosen = mode != "auto" and key in selected
                    if (
                        key == "inspection"
                        and " " not in raw
                        and not chosen
                        and not (b.get("cell") and physical)
                    ):
                        continue
                    if mode == "manual" and key not in selected:
                        continue
                    if mode == "assist" and (
                        key in excluded
                        or not (
                            key in selected
                            or key in rec
                            or weights[key] > 1
                            or key == "inspection"
                            and physical
                        )
                    ):
                        continue
                    if mode != "auto" and key in selected:
                        points = 10000 - selected.index(key)
                    else:
                        points = weights[key] * 5 + chapter[key] * 2 + min(4, total[key] / 4)
                    ranked[value] = max(points, ranked.get(value, 0))
                    providers[value] = key
                if not ranked:
                    continue
                top = ranked.most_common()
                if len(top) > 1 and (
                    top[0][1] == top[1][1] or top[0][1] < 1000 and top[0][1] - top[1][1] < 2
                ):
                    if not any(e[0] == raw for e in conflicts):
                        conflicts.append([raw, [t for t, _ in top]])
                else:
                    term = [raw, top[0][0]]
                    provider = providers[term[1]]
                    used.add(provider)
                    if _fold(raw) == _fold(b["src"]) and (
                        provider == "inspection" and physical or mode != "auto" and provider in selected
                    ):
                        b["exact_term"] = term[1]
                    if term not in terms:
                        terms.append(term)
                end = j
            b["terms"] = terms
            b["conflicts"] = conflicts
        return rec, sorted(used)
