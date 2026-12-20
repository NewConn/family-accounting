import pytest

from ledger.config import load_config


def test_default(tmp_path):
    assert load_config(tmp_path)["版本"] == 1
    assert not (tmp_path / "config.json").exists()


@pytest.mark.parametrize(
    "bad",
    [
        '{"a":1,"a":2}',
        '{"版本":1}',
        "[]",
        '{"版本": ',
        '{"版本":1,"成员":[{"编号":"M","姓名":"甲","账户":[{"编号":"1","平台":"微信"}]},{"编号":"N","姓名":"乙","账户":[{"编号":"1","平台":"微信"}]}],"文件归属":{},"分类规则":[],"核对决定":[]}',
    ],
)
def test_bad(tmp_path, bad):
    p = tmp_path / "config.json"
    p.write_text(bad, encoding="utf8")
    with pytest.raises(ValueError, match="config.json"):
        load_config(tmp_path)
    assert p.read_text(encoding="utf8") == bad


def test_bad_rule_types(tmp_path):
    import json

    sample = load_config(tmp_path)
    sample["核对决定"] = [{"对象编号": ["123"], "动作": "排除"}]
    p = tmp_path / "config.json"
    p.write_text(json.dumps(sample))
    with pytest.raises(ValueError, match="config.json"):
        load_config(tmp_path)
