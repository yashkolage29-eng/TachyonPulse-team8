import pytest

from tachyonpulse.contracts import Frame
from tachyonpulse.profiles.aggregate import build_tree, count_stacks, normalize_path


def row(*frames, kind="thread"):
    """frames are (function, path, line), root -> leaf."""
    return {
        "stack_kind": kind,
        "frames": [
            {"function_name": n, "file_path": p, "line_number": line} for n, p, line in frames
        ],
    }


@pytest.mark.parametrize("path, expected", [
    ("/Users/a/.local/lib/python3.15/asyncio/runners.py", "asyncio/runners.py"),
    ("/x/.venv/lib/python3.15/site-packages/uvicorn/main.py", "uvicorn/main.py"),
    ("/home/me/project/app.py", "/home/me/project/app.py"),
    ("<frozen runpy>", "<frozen runpy>"),
    (None, None),
])
def test_normalize_path(path, expected):
    assert normalize_path(path) == expected


def test_line_numbers_do_not_split_a_stack():
    rows = [row(("work", "app.py", 9)), row(("work", "app.py", 12))]
    assert count_stacks(rows, "thread") == {(Frame("work", "app.py", None),): 2}


def test_keep_lines_splits_by_line():
    rows = [row(("work", "app.py", 9)), row(("work", "app.py", 12))]
    assert len(count_stacks(rows, "thread", keep_lines=True)) == 2


def test_different_installs_merge():
    rows = [
        row(("run", "/a/lib/python3.15/asyncio/runners.py", 1)),
        row(("run", "/b/lib/python3.15/asyncio/runners.py", 1)),
    ]
    assert list(count_stacks(rows, "thread").values()) == [2]


def test_views_are_never_mixed():
    rows = [row(("a", "app.py", 1)), row(("b", "app.py", 1), kind="task")]
    assert count_stacks(rows, "task") == {(Frame("b", "app.py", None),): 1}


def test_tree_values_are_inclusive():
    main, a, b = (Frame(n, "app.py", None) for n in ("main", "a", "b"))
    root = build_tree({(main, a): 3, (main, b): 2, (main,): 1})
    assert root.value == 6
    (top,) = root.children
    assert (top.name, top.value) == ("main (app.py)", 6)
    assert {c.name: c.value for c in top.children} == {"a (app.py)": 3, "b (app.py)": 2}


def test_empty_tree_is_valid():
    root = build_tree({})
    assert (root.value, root.children) == (0, [])
