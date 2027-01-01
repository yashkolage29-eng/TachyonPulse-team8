import json

import pytest

from tachyonpulse.contracts import Frame, to_json_dict
from tachyonpulse.profiles.diff import compare
from tachyonpulse.profiles.snapshot import ComparisonError, ProfileSnapshot


def stack(*names):
    return tuple(Frame(n, "app.py", None) for n in names)


def snap(stacks, cid="a", view="thread", mode="wall"):
    return ProfileSnapshot(cid * 32, view, mode, stacks)


def test_identical_captures_have_zero_delta():
    s = snap({stack("main", "a"): 3, stack("main", "b"): 7})
    assert all(d.delta_share == 0 for d in compare(s, s).stacks)


def test_capture_length_does_not_matter():
    short = snap({stack("a"): 1, stack("b"): 3})
    long = snap({stack("a"): 10, stack("b"): 30}, "b")
    assert all(d.delta_share == 0 for d in compare(short, long).stacks)


def test_new_removed_and_grown_stacks():
    result = compare(
        snap({stack("old"): 20, stack("same"): 80}),
        snap({stack("new"): 50, stack("same"): 50}, "b"),
    )
    got = {d.frames[-1].function_name: d for d in result.stacks}
    assert (got["new"].baseline_count, got["new"].candidate_count) == (0, 50)
    assert got["new"].delta_share == pytest.approx(0.5)
    assert got["old"].delta_share == pytest.approx(-0.2)
    assert got["same"].delta_share == pytest.approx(-0.3)
    assert [d.frames[-1].function_name for d in result.stacks] == ["new", "same", "old"]


def test_deltas_sum_to_zero():
    result = compare(
        snap({stack("a"): 3, stack("b"): 4}), snap({stack("b"): 1, stack("c"): 9}, "b"),
    )
    assert sum(d.delta_share for d in result.stacks) == pytest.approx(0)


def test_ties_are_sorted_by_name():
    result = compare(snap({stack("x"): 1}), snap({stack("c"): 1, stack("b"): 1}, "b"))
    assert [d.frames[-1].function_name for d in result.stacks] == ["x", "b", "c"]


@pytest.mark.parametrize("other", [
    snap({stack("a"): 1}, mode="cpu"),
    snap({stack("a"): 1}, view="task"),
    snap({}),
])
def test_incomparable(other):
    with pytest.raises(ComparisonError) as err:
        compare(snap({stack("a"): 1}), other)
    assert err.value.detail.code == "INCOMPARABLE_CAPTURES"


def test_result_is_json_ready():
    s = snap({stack("a"): 1})
    assert json.loads(json.dumps(to_json_dict(compare(s, s))))["baseline_samples"] == 1
