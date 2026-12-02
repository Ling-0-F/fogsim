"""Regression checks for the online information boundary, event semantics and certificates."""

from types import SimpleNamespace

import numpy as np
import pytest
from fogsim.instances.spec import (
    InstanceSpec,
    OptionSpec,
    ResourceSpec,
    TaskSpec,
    WorkflowSpec,
)

from .batch import SlackDispatcher, tariff_score
from .certificate import certified_bound, relaxed_bound
from .indistinguishable import fork, measure
from .oracle import exact_span, tiny
from .policy import Config, Network, Owner
from .reference import run_reference
from .simulator import simulate
from .workload import Stream, draw, from_spec


def instance(tasks, edges=()):
    resources = tuple(
        ResourceSpec(name, kind)
        for name, kind in (("B", "MOBILE"), ("A", "MOBILE"), ("E", "EDGE"))
    )
    job = WorkflowSpec(19, "A", 0.0, tuple(tasks), tuple(edges))
    return InstanceSpec(resources, (job,))


def check_fixed(spec, config=Config(), warmup=0):
    stream = from_spec(spec, warmup)
    result = simulate(stream, config, trace=True)
    ref = run_reference(SimpleNamespace(spec=spec), stream, config)
    assert (result.decisions, result.completions, result.events, result.probes) == ref
    return stream, result


def test_two_ready_tasks_are_separately_reserved_and_use_download_capacity():
    # One fast server alone would finish these after 16 s. Two parallel slots achieve 10 s.
    tasks = [
        TaskSpec(name, (OptionSpec("A", 0.0, 8.0, 0.0), OptionSpec("E", 1.0, 3.0, 6.0)))
        for name in ("x", "y")
    ]
    stream, result = check_fixed(instance(tasks))
    assert result.makespan == exact_span(stream)[0] == 10
    assert {v[0] for v in result.decisions.values()} == {1, 2}
    assert certified_bound(stream, result) == pytest.approx(10, abs=0.002)


def test_disjoint_options_peers_unsorted_sources_and_coincident_events():
    resources = (
        ResourceSpec("A", "MOBILE"),
        ResourceSpec("B", "MOBILE"),
        ResourceSpec("E", "EDGE"),
    )

    def task(name, r):
        return TaskSpec(name, (OptionSpec(r, 0.0, 3.0, 0.0),))

    flows = (
        WorkflowSpec(15, "B", 0.0, (task("x", "A"), task("y", "E")), ()),
        WorkflowSpec(9, "A", 10.0, (task("x", "B"),), ()),
        WorkflowSpec(4, "B", 2.0, (task("x", "A"),), ()),
        WorkflowSpec(1, "A", 0.0, (task("x", "B"),), ()),
    )
    stream, result = check_fixed(
        InstanceSpec(resources, flows), Config(probes=1), warmup=1
    )
    assert result.makespan == 13
    assert certified_bound(stream, result) <= exact_span(stream)[0]
    assert (
        relaxed_bound(stream, result, seconds=0.05)[0] <= exact_span(stream)[0] + 1e-8
    )


def test_append_future_arrival_leaves_prefix_decisions_unchanged():
    stream = draw("small", 3, 71398)
    prefix = Stream(stream.nodes, stream.mobiles, stream.jobs[:8], 0)
    prefix_run = simulate(prefix, trace=True)
    complete = simulate(stream, trace=True)
    cutoff = stream.jobs[8].release

    def before(run):
        return {
            k: (r, sent)
            for k, (r, sent, _, _) in run.decisions.items()
            if sent < cutoff
        }

    assert before(prefix_run) == before(complete)


def test_feedback_mean_and_gossip_use_only_received_messages():
    owner = Owner(0, 2, Config())
    for i, wait in enumerate((3.0, 0.0, 9.0)):
        owner.record((0, i), 1, 10.0)
        owner.complete((0, i), 10.0 + wait)
    assert owner.extra[1] == pytest.approx(12.0 / 6)
    assert not owner.pending
    network = Network(4, Config())
    assert network.snapshot(0, 2, 0.0, 100.0)[2] == 100.0
    assert network.snapshot(1, 3, 0.0, 0.0)[2] == 0.0
    learned = network.snapshot(1, 2, 1.0, 0.0)[2]
    assert network.snapshot(1, 3, 2.0, learned)[2] == 100.0


def test_delayed_notifications_and_local_only_clock():
    config = Config(rtt=1.0)
    job = from_spec(instance([TaskSpec("x", (OptionSpec("E", 3.0, 2.0, 3.0),))])).jobs[
        0
    ]
    net = Network(3, config)
    net.snapshot(0, 2, 0.0, 100.0)
    owner = SlackDispatcher(job.owner, 3, config)
    quotes = owner.probe(job, [0], 0.0, net, delay=1.0)
    assert owner.horizon < 100.0
    assert net.notices == 0
    assert net.snapshot(0, 2, 0.0, 0.0)[0] == 0.0
    owner.receive(job, quotes, net)
    assert owner.horizon == 100.0
    assert net.snapshot(0, 2, 1.0, 0.0)[0] == 9.0
    s = from_spec(instance([TaskSpec("x", (OptionSpec("A", 0.0, 2.0, 1.0),))]))
    run = simulate(s, Config(rtt=1.0))
    assert (run.makespan, run.probes, run.events) == (3.0, 0, 4)


def test_overlapping_probes_observe_only_own_confirmed_bookings():
    resources = tuple(
        ResourceSpec(r, "MOBILE" if r in ("A", "B") else "EDGE")
        for r in ("A", "B", "E0", "E1")
    )
    task = TaskSpec("x", tuple(OptionSpec(r, 0.0, 10.0, 0.0) for r in ("E0", "E1")))
    first = WorkflowSpec(0, "A", 0.0, (task,), ())
    for owner, end in (("A", 11.1), ("B", 21.0)):
        second = WorkflowSpec(1, owner, 0.1, (task,), ())
        s = from_spec(InstanceSpec(resources, (first, second)))
        result = simulate(s, Config(mode="earliest", rtt=1.0), trace=True)
        assert result.makespan == pytest.approx(end)
        assert result.decisions[1, 0][1] == pytest.approx(1.1)
        assert (result.decisions[0, 0][0] != result.decisions[1, 0][0]) == (
            owner == "A"
        )


def test_known_eight_to_ten_bottleneck_and_insensitive_control_delay():
    s = from_spec(
        instance(
            [
                TaskSpec(
                    "x",
                    (OptionSpec("A", 0.0, 30.0, 0.0), OptionSpec("E", 1.0, 3.0, 6.0)),
                )
            ]
        )
    )
    assert simulate(s, Config(rtt=1.0)).makespan == 11.0
    assert simulate(s, Config(mode="sender", rtt=1.0)).makespan == 10.0


@pytest.mark.parametrize("seed", range(12))
def test_certificate_bounds_independent_continuous_time_optimum(seed):
    s = tiny(44000 + seed)
    r = simulate(s)
    opt, _ = exact_span(s)
    assert certified_bound(s, r) <= opt + 1e-9 <= r.makespan + 1e-8


def test_local_slowdown_bound_for_published_score():
    end = np.array([80.0, 90.0, 101.0])
    service = np.array([25.0, 35.0, 40.0])
    load = np.array([0.9, 0.1, 0.2])
    value = np.array([0.95, 0.1, 0.3])
    budget = min(0.5 * (120.0 - end.min()), 0.8 * end.min())
    tariff = service[0] * (0.25 * load[0] + 2.0 * value[0] * budget / end.min())
    selected = tariff_score(end, service, load, value, 120.0, 0.0, 2.0).argmin()
    assert end[selected] - end.min() <= tariff + 0.98 * budget


def test_identical_prefix_precludes_uniform_clairvoyant_optimality():
    resources = (
        ResourceSpec("M", "MOBILE"),
        ResourceSpec("E0", "EDGE"),
        ResourceSpec("E1", "EDGE"),
    )
    one = lambda name: OptionSpec(name, 0.0, 1.0, 0.0)
    first = WorkflowSpec(0, "M", 0.0, (TaskSpec("a", (one("E0"), one("E1"))),), ())
    alone = from_spec(InstanceSpec(resources, (first,)))
    chosen = alone.nodes[simulate(alone, trace=True).decisions[0, 0][0]]
    second = WorkflowSpec(1, "M", 0.125, (TaskSpec("b", (one(chosen),)),), ())
    stream = from_spec(InstanceSpec(resources, (first, second)))
    assert simulate(stream).makespan == 2.0
    assert exact_span(stream)[0] == 1.125


def test_all_ten_mtgp_terminals_miss_the_sibling_dispatches():
    rules = [
        dict(scale="fixed", devices=1, trial=i, sequencing="PT", routing=route)
        for i, route in enumerate(("PT", "UT"), start=1)
    ]
    remote, local = measure(4, rules)
    assert remote["mtgp"] == 41.5
    assert local["mtgp"] == 400.5
    assert (
        remote["policy"]
        == local["policy"]
        == exact_span(from_spec(fork(4).spec))[0]
        == 11.5
    )


def test_both_engines_reject_positive_work_lost_to_clock_precision():
    resources = (ResourceSpec("M", "MOBILE"), ResourceSpec("E", "EDGE"))
    task = TaskSpec("x", (OptionSpec("E", 0.0, 1.0, 0.0),))
    flow = WorkflowSpec(0, "M", float(2**54), (task,), ())
    spec = InstanceSpec(resources, (flow,))
    stream = from_spec(spec)
    with pytest.raises(ValueError, match="Unrepresentable execution end"):
        simulate(stream)
    with pytest.raises(RuntimeError, match="execution duration lost"):
        run_reference(SimpleNamespace(spec=spec), stream, Config())
