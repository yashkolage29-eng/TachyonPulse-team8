from tachyonpulse.contracts import Frame
from tachyonpulse.profiles.diff import compare
from tachyonpulse.profiles.snapshot import ProfileSnapshot


def stack(*names):
    return tuple(Frame(n, "app.py", None) for n in names)


def run(base, cand):
    result = compare(
        ProfileSnapshot("a" * 32, "thread", "wall", base),
        ProfileSnapshot("b" * 32, "thread", "wall", cand),
    )
    return [(r.frame.function_name, round(r.delta_share, 3)) for r in result.regressions]


def test_grown_leaf_is_flagged_but_not_its_caller():
    got = run(
        {stack("main", "slow"): 100, stack("main", "ok"): 900},
        {stack("main", "slow"): 400, stack("main", "ok"): 600},
    )
    assert got == [("slow", 0.3)]


def test_same_leaf_under_two_callers_adds_up():
    got = run(
        {stack("a", "f"): 50, stack("b", "f"): 50, stack("idle"): 900},
        {stack("a", "f"): 150, stack("b", "f"): 150, stack("idle"): 700},
    )
    assert got == [("f", 0.2)]


def test_small_sample_noise_is_not_flagged():
    # +5 points, but 20 samples per side cannot tell that from chance
    assert run({stack("a"): 10, stack("b"): 10}, {stack("a"): 11, stack("b"): 9}) == []


def test_tiny_change_is_not_flagged_even_with_many_samples():
    got = run(
        {stack("a"): 1_000, stack("b"): 999_000},
        {stack("a"): 4_000, stack("b"): 996_000},
    )
    assert got == []


def test_biggest_growth_first():
    got = run(
        {stack("idle"): 1000},
        {stack("x"): 100, stack("y"): 300, stack("idle"): 600},
    )
    assert [name for name, _ in got] == ["y", "x"]


def test_identical_captures_have_no_regressions():
    s = {stack("a"): 30, stack("b"): 70}
    assert run(s, s) == []