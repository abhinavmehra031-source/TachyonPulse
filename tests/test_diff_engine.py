from tachyonpulse.diff.diff_engine import compare_snapshots


def test_basic():
    a = [
        {"frames": [{"name": "foo", "file": "a.py", "line": 10}]},
        {"frames": [{"name": "bar", "file": "b.py", "line": 20}]},
    ]
    b = [
        {"frames": [{"name": "foo", "file": "a.py", "line": 10}]},
        {"frames": [{"name": "foo", "file": "a.py", "line": 10}]},
        {"frames": [{"name": "baz", "file": "c.py", "line": 30}]},
    ]
    res = compare_snapshots(a, b)
    assert res["regressed"][0]["function"] == "foo"
    assert res["regressed"][0]["cpu_difference"] == 1
    assert res["removed"][0]["function"] == "bar"
    assert res["new"][0]["function"] == "baz"
    assert res["summary"]["regressed_count"] == 1


def test_zero_cpu_safe():
    res = compare_snapshots([], [])
    assert res["summary"]["total_before"] == 0
    assert res["summary"]["total_after"] == 0
    assert res["regressed"] == []


def test_folded_strings():
    a = "foo 2\nbar 1"
    b = "foo 2\nbar 3"
    res = compare_snapshots(a, b)
    assert res["improved"] == []
    assert any(r["function"] == "bar" and r["cpu_difference"] == 2 for r in res["regressed"])
