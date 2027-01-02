from tachyonpulse.analysis.blockers import AsyncAnalyzer
from tachyonpulse.contracts import Frame, StackSample

def sample(t, *, kind="task", task_id="t1", thread_id="thread-1", state="running", leaf="blocked"):
    return StackSample(capture_id="cap", sample_index=t, observed_at_ns=t,
        thread_id=thread_id, task_id=task_id if kind == "task" else None,
        stack_kind=kind, task_state=state,
        frames=(Frame("outer","app.py",1),Frame(leaf,"app.py",2)))

def test_repeated_running_task_leaf_emits_suspected_finding():
    a=AsyncAnalyzer(threshold_ms=20,sample_rate_hz=100)
    for t in (0,10_000_000,20_000_000): a.observe(sample(t))
    [f]=a.finish()
    assert f.confidence=="suspected" and f.task_id=="t1"
    assert f.observed_span_ns==20_000_000
    assert "cannot prove continuous blocking" in f.evidence

def test_real_shaped_unknown_task_state_is_analyzed():
    a=AsyncAnalyzer(threshold_ms=20,sample_rate_hz=100)
    for t in (0,10_000_000,20_000_000): a.observe(sample(t,state="unknown"))
    [f]=a.finish()
    assert f.task_id=="t1" and f.confidence=="suspected"

def test_explicitly_suspended_task_breaks_candidate():
    a=AsyncAnalyzer(threshold_ms=20,sample_rate_hz=100)
    a.observe(sample(0)); a.observe(sample(10_000_000,state="suspended"))
    a.observe(sample(20_000_000))
    assert a.finish()==[]

def test_gap_over_two_intervals_resets_candidate():
    a=AsyncAnalyzer(threshold_ms=20,sample_rate_hz=100)
    a.observe(sample(0)); a.observe(sample(30_000_000))
    assert a.finish()==[]

def test_out_of_order_sample_resets_candidate():
    a=AsyncAnalyzer(threshold_ms=20,sample_rate_hz=100)
    a.observe(sample(0)); a.observe(sample(20_000_000))
    a.observe(sample(10_000_000)); a.observe(sample(30_000_000))
    assert a.finish()==[]

def test_changed_leaf_resets_candidate():
    a=AsyncAnalyzer(threshold_ms=20,sample_rate_hz=100)
    a.observe(sample(0,leaf="blocked_a")); a.observe(sample(10_000_000,leaf="blocked_b"))
    a.observe(sample(20_000_000,leaf="blocked_a"))
    assert a.finish()==[]

def test_thread_samples_can_be_tracked_without_task_state():
    a=AsyncAnalyzer(threshold_ms=20,sample_rate_hz=100)
    for t in (0,10_000_000,20_000_000): a.observe(sample(t,kind="thread"))
    [f]=a.finish()
    assert f.task_id is None

def test_parallel_tasks_keep_separate_candidates():
    a=AsyncAnalyzer(threshold_ms=20,sample_rate_hz=100)
    for t in (0,10_000_000,20_000_000):
        a.observe(sample(t,task_id="task-a"))
        a.observe(sample(t,task_id="task-b",thread_id="thread-2"))
    assert {(f.thread_id,f.task_id) for f in a.finish()} == {
        ("thread-1","task-a"),("thread-2","task-b")}

def test_candidate_is_not_reported_before_threshold():
    a=AsyncAnalyzer(threshold_ms=20,sample_rate_hz=100)
    a.observe(sample(0)); a.observe(sample(10_000_000))
    assert a.finish()==[]

def test_blocker_is_kept_after_the_stack_moves_on():
    a=AsyncAnalyzer(threshold_ms=20,sample_rate_hz=100)
    for t in (0,10_000_000,20_000_000): a.observe(sample(t,kind="thread"))
    a.observe(sample(30_000_000,kind="thread",leaf="select"))
    [f]=a.finish()
    assert f.frames[-1].function_name=="blocked"
    assert f.observed_span_ns==20_000_000

def test_repeated_blocker_runs_merge_into_one_finding():
    a=AsyncAnalyzer(threshold_ms=20,sample_rate_hz=100)
    for t in (0,10_000_000,20_000_000): a.observe(sample(t,kind="thread"))
    for t in (100_000_000,110_000_000,120_000_000,130_000_000):
        a.observe(sample(t,kind="thread"))
    [f]=a.finish()
    assert f.observed_span_ns==30_000_000
    assert "longest of 2 run(s)" in f.evidence
    assert a.finish()[0].evidence==f.evidence


def test_task_parked_while_its_thread_runs_elsewhere_is_not_reported():
    a=AsyncAnalyzer(threshold_ms=20,sample_rate_hz=100)
    for t in (0,10_000_000,20_000_000):
        a.observe(sample(t,kind="thread",leaf="other"))
        a.observe(sample(t,state="unknown",leaf="sleep"))
    assert [f for f in a.finish() if f.task_id] == []

def test_task_whose_leaf_is_on_its_thread_stack_is_reported():
    a=AsyncAnalyzer(threshold_ms=20,sample_rate_hz=100)
    for t in (0,10_000_000,20_000_000):
        a.observe(sample(t,kind="thread"))
        a.observe(sample(t,state="unknown"))
    assert {f.task_id for f in a.finish()} == {None,"t1"}

def test_idle_event_loop_is_not_reported():
    a=AsyncAnalyzer(threshold_ms=20,sample_rate_hz=100)
    idle=(Frame("KqueueSelector.select","/lib/selectors.py",1),)
    for t in (0,10_000_000,20_000_000):
        a.observe(StackSample(capture_id="cap",sample_index=t,observed_at_ns=t,
            thread_id="thread-1",task_id=None,stack_kind="thread",
            task_state="unknown",frames=idle))
    assert a.finish()==[]
