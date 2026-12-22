# P2 async analysis module

`src/tachyonpulse/analysis/async_stacks.py` converts one backend
`get_all_awaited_by()` snapshot into canonical `StackSample` task records.
It accepts attribute-based backend objects or mapping fixtures and does not
import CPython's private inspection package. Frames are emitted root-to-leaf;
await links are not traversed again because each task's coroutine stack already
contains its await chain.

`src/tachyonpulse/analysis/blockers.py` contains `AsyncAnalyzer`. Feed it task
or thread samples in observed order, then call `finish()`. It keeps a candidate
only while the stack leaf and identity stay stable and sample gaps stay within
two expected intervals. Explicitly suspended tasks and tasks without an ID are
discarded. A finding is always `suspected`: sampled span is not proof of
continuous blocking. Unknown task state can still produce a suspected finding,
so callers must preserve that uncertainty.

Example:

```python
from tachyonpulse.analysis.blockers import AsyncAnalyzer

analyzer = AsyncAnalyzer(threshold_ms=50, sample_rate_hz=100)
for sample in samples:
    analyzer.observe(sample)
findings = analyzer.finish()
```

Unit and labeled-sample checks:

```sh
uv run pytest -q tests/test_async_fixtures.py tests/test_async_sampling.py tests/test_blockers.py tests/test_blocker_accuracy.py
```

The labeled accuracy test uses synthetic samples; live attachment accuracy
still depends on the separate-process integration test and platform permissions.
The CLI currently captures samples but does not persist analyzer findings.
