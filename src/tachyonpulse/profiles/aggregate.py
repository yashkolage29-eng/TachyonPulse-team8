"""Stack records -> counted stacks and profile trees. Owner: P1.

A stack is a tuple of Frames, root -> leaf. Counting happens on raw keys
first, so paths are normalized once per unique stack, not once per sample.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping

from tachyonpulse.contracts import Frame, ProfileNode, ProfileView

Stack = tuple[Frame, ...]

# Everything up to the stdlib or site-packages folder differs per machine.
_INSTALL_PREFIX = re.compile(r"^.*/lib/python\d+\.\d+/(?:site-packages/)?")

def normalize_path(path: str | None) -> str | None:
    return _INSTALL_PREFIX.sub("", path) if path else None

def count_stacks(
        rows: Iterable[dict], view: ProfileView, *, keep_lines: bool = False
) -> Counter[Stack]:
    """Count identical stacks in one view. rows are ProfileStore.read_samples() dicts.

    keep_lines=False is for comparisons, True for a single profile.
    """
    raw: Counter[tuple] = Counter()
    for row in rows:
         if row["stack_kind"] == view:
             raw[tuple(
                 (f["function_name"], f["file_path"], f["line_number"] if keep_lines else None)
                 for f in row["frames"]
             )] += 1

    stacks: Counter[Stack] = Counter()
    for key, count in raw.items():
        # += because two raw keys can normalize to the same stack
        stacks[tuple(Frame(name, normalize_path(path), line) for name, path, line in key)] += count
    return stacks

def frame_label(frame: Frame) -> str:
    """'work (app.py:9)', 'work (app.py)' or 'work'."""
    if frame.file_path is None:
        return frame.function_name
    line = "" if frame.line_number is None else f":{frame.line_number}"
    return f"{frame.function_name} ({frame.file_path}{line})"

def build_tree(stacks:Mapping[Stack, int]) -> ProfileNode:
    """Merge shared prefixes into a flamegraph tree. Values are inclusive."""
    root = ProfileNode("root")
    # (parent node id, label) -> child: avoids scanning children lists
    index: dict[tuple[int, str], ProfileNode] = {}
    for stack, count, in stacks.items():
        root.value += count
        node = root
        for frame in stack:
            label = frame_label(frame)
            child = index.get((id(node), label))
            if child is None:
                child = ProfileNode(label)
                index[id(node), label] = child
                node.children.append(child)
            child.value += count
            node = child
    return root

