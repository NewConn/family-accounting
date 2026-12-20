import pytest
from openpyxl import load_workbook

from ledger.manual import ManualError, create_manual, read_history, read_manual


def test_manual_number_and_sort(tmp_path):
    path = tmp_path / "输入.xlsx"
    members = ["甲", "乙"]
    create_manual(path, members)
    wb = load_workbook(path)
    sh = wb.active
    assert sh.column_dimensions["G"].hidden
    sh.append(["工资", "2026-04-01", "收入", "工作收入", 1250.35, "甲"])
    sh.append(["打车", "2026-04-02", "支出", "交通", 25, "乙"])
    wb.save(path)
    doc = read_manual(path, {}, members, {})
    assert len(doc.rows) == 2 and doc.rows[0].cents == 125035
    dest = tmp_path / "带编号.xlsx"
    doc.save(dest)
    wb = load_workbook(dest)
    sh = wb.active
    prev = doc.snapshot
    one = list(sh.values)[1:]
    assert sh["G2"].value in prev
    sh.delete_rows(2, 2)
    for r in reversed(one):
        sh.append(r)
    wb.save(dest)
    doc = read_manual(dest, prev, members, {})
    assert doc.snapshot == prev
    sh["E2"] = 10
    wb.save(dest)
    assert read_manual(dest, prev, members, {}).snapshot[one[1][6]][4] == 1000
    sh.delete_rows(2)
    wb.save(dest)
    with pytest.raises(ManualError):
        read_manual(dest, prev, members, {})
    doc = read_manual(dest, prev, members, {one[1][6]: "恢复"})
    assert doc.snapshot == prev
    assert len(read_manual(dest, prev, members, {one[1][6]: "删除"}).rows) == 1


def test_manual_invalid(tmp_path):
    p = tmp_path / "输入.xlsx"
    create_manual(p, ["甲"])
    b = load_workbook(p)
    b.active.append(["=2", "2026-04-01", "收入", "学习办公", 1250.35, "甲"])
    b.save(p)
    with pytest.raises(ValueError, match="公式"):
        read_manual(p, {}, ["甲"], {})


def test_history(tmp_path):
    p = tmp_path / "历史.xlsx"
    create_manual(p, ["甲"])
    b = load_workbook(p)
    b.active.title = "汇总"
    b.active.delete_cols(7)
    b.active.append(["购物", "2026-02-01 12:30", "支出", "购物", 35.2, "未标明"])
    b.save(p)
    rows = read_history(p)
    assert rows[0].order.startswith("H")
    assert rows[0].cents == 3520


OLD = {"M1": ["原件", "2026-04-01 00:00:00", "支出", "家用", 1000, "甲"]}
ORIGINAL = ["原件", "2026-04-01", "支出", "家用", 10, "甲", "M1"]
COPY = ["副本", "2026-04-02", "支出", "交通", 15, "甲", "M1"]


def manual_rows(tmp_path, *rows):
    path = tmp_path / "副本.xlsx"
    create_manual(path, ["甲"])
    book = load_workbook(path)
    for r in rows:
        book.active.append(r)
    book.save(path)
    return path


@pytest.mark.parametrize("rows,extra", [((COPY, ORIGINAL), 2), ((ORIGINAL, COPY), 3)])
def test_duplicate_any_order(tmp_path, rows, extra):
    path = manual_rows(tmp_path, *rows)
    with pytest.raises(ManualError) as err:
        read_manual(path, OLD, ["甲"])
    old, options = err.value.conflicts["M1"]
    assert old == OLD["M1"] and set(options) == {2, 3}
    doc = read_manual(path, OLD, ["甲"], {f"行{extra}": "新增"})
    assert doc.snapshot["M1"] == OLD["M1"]
    assert len(doc.snapshot) == 2 and doc.book.active.cell(extra, 7).value != "M1"
    doc.save(path)
    assert read_manual(path, doc.snapshot, ["甲"]).snapshot == doc.snapshot


def test_duplicate_dialog(tmp_path, qapp, monkeypatch):
    from PySide6.QtWidgets import QComboBox, QDialog, QLabel, QPushButton

    from ledger.dialogs import repair_manual

    path = manual_rows(tmp_path, COPY, ORIGINAL)
    with pytest.raises(ManualError) as err:
        read_manual(path, OLD, ["甲"])

    def choose(d):
        texts = " ".join(c.text() for c in d.findChildren(QLabel))
        assert "上次" in texts and "副本" in texts and "原件" in texts
        save = next(c for c in d.findChildren(QPushButton) if "应用" in c.text())
        a, b = d.findChildren(QComboBox)
        for cb in (a, b):
            cb.setCurrentIndex(cb.findData("新增"))
        assert not save.isEnabled()
        b.setCurrentIndex(b.findData("保留"))
        assert save.isEnabled()
        return True

    monkeypatch.setattr(QDialog, "exec", choose)
    choices = repair_manual(err.value)
    assert read_manual(path, OLD, ["甲"], choices).snapshot["M1"] == OLD["M1"]


@pytest.mark.parametrize("key", ["M1", "unknown", 0])
def test_empty_id_alongside_original(tmp_path, key):
    path = manual_rows(tmp_path, ORIGINAL, [None] * 6 + [key])
    with pytest.raises(ManualError, match="空行"):
        read_manual(path, OLD, ["甲"])
    doc = read_manual(path, OLD, ["甲"], {"行3": "清除"})
    assert doc.changed and doc.book.active["G3"].value is None and doc.snapshot == OLD


def test_empty_id_missing(tmp_path):
    path = manual_rows(tmp_path, [None] * 6 + ["M1"])
    with pytest.raises(ManualError) as exc:
        read_manual(path, OLD, ["甲"])
    assert exc.value.missing == OLD
    assert read_manual(path, OLD, ["甲"], {"M1": "恢复"}).snapshot == OLD
    assert not read_manual(path, OLD, ["甲"], {"M1": "删除"}).snapshot


def test_hidden_formula(tmp_path):
    path = manual_rows(tmp_path, ORIGINAL, [None] * 6 + ["=1+1"])
    with pytest.raises(ValueError, match="公式"):
        read_manual(path, OLD, ["甲"])
