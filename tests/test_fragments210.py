from studio.documents import joined
from studio.fragments import bibliography, stitch


def line(x, y, w, t, g=5, **options):
    return dict(rect=[x, y, x + w, y + 10], src=t, size=10, group=g, **options)


def test_reassemble_justified_hanging_citations_and_keep_provenance():
    rows = [
        line(30, 34, 75, "References", 4),
        line(30, 54, 180, "Smith, A., Jones, B. The diffrac-"),
        line(40, 66, 19, "tion", 6),
        line(73, 66, 32, "pattern", 6),
        line(119, 66, 10, "of", 6),
        line(143, 66, 65, "magnetite", 6),
        line(40, 78, 160, "https://doi.org/10.12345/a-", 6),
        line(40, 90, 160, "b, 2024.", 6),
        line(30, 102, 180, "Miller, V., Wong, C. The other citation.", 6),
    ]
    result = stitch(rows, [])
    bibliography(result)
    assert len(result) == 6
    assert len({r["reference"] for r in result[1:5]}) == 1
    assert result[1]["reference"] != result[-1]["reference"]
    for piece in result[2]["fragments"]:
        assert result[2]["src"][piece["offset"] :].startswith(piece["text"])
    text = joined([r["src"] for r in result[1:5]])
    assert "diffraction pattern of magnetite" in text and "10.12345/a-b" in text


def test_do_not_cross_cell_hidden_artwork_or_gutter():
    rows = [line(20, 35, 32, "Alpha"), line(60, 35, 28, "Beta"), line(96, 35, 32, "Gamma")]
    assert len(stitch(rows, [])) == 1
    assert len(stitch(rows, [[10, 20, 145, 60]])) == 3
    for key in ("cell", "unsafe", "hidden", "art", "ocr", "inset", "rot"):
        assert len(stitch([rows[0], dict(rows[1], **{key: True}), rows[2]], [])) == 3
    other = [dict(r, rect=[r["rect"][0] + 134, 35, r["rect"][2] + 134, 45]) for r in rows]
    assert len(stitch(rows + other, [])) == 2
    assert len(stitch([rows[0], dict(rows[1], group=10), rows[2]], [])) == 3
