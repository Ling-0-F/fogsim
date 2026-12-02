"""Run the live protocol inside the original B04 engine for trajectory cross-checks."""

from unittest.mock import patch

from fogsim import RunConfig
from fogsim.simulation import engine as original
from fogsim.simulation.events import JobArrivalEvent
from fogsim.simulation.readiness import ready_tasks
from fogsim.simulation.state import build_state

from .batch import SlackDispatcher
from .policy import Sender, Network


def run_reference(sample, stream, config, *, sequencing=None):
    if config.rtt:
        raise ValueError("The original B04 decision calls are synchronous")
    state = build_state(sample.spec)
    engine = original.Engine(
        state, RunConfig(trace_enabled=False, check_invariants=False)
    )
    if sequencing is not None:
        from paper import score_function, select
        from fogsim.rules.contexts import SequencingContext

        sequence_score = score_function(sequencing)
    network = Network(len(stream.nodes), config)
    cls = Sender if config.mode == "sender" else SlackDispatcher
    owners = [cls(i, len(stream.nodes), config) for i in range(stream.mobiles)]
    ids = {j.wid: {xml: t for t, xml in enumerate(j.ids)} for j in stream.jobs}
    node_id = {name: i for i, name in enumerate(stream.nodes)}
    dispatched = {}
    internal = {j.external_id: j.wid for j in stream.jobs}

    def key(task):
        w = internal[task.workflow.id]
        return w, ids[w][task.id]

    class Context(original.EventContext):
        def choose_route(self, task, round_number=1):
            w, t = key(task)
            job = stream.jobs[w]
            if not hasattr(self, "batch_selection"):
                ready = [ids[w][x.id] for x in ready_tasks(task.workflow, self.view())]
                self.batch_selection = owners[job.owner].decide(
                    job, ready, self.state.clock_time, network
                )
            name = stream.nodes[job.nodes[self.batch_selection[t]]]
            return next(o for o in task.options if o.resource.id == name)

        def dispatch(self, option):
            dispatched[key(option.task)] = self.state.clock_time
            return super().dispatch(option)

        def choose_next(self, resource):
            if sequencing is not None:
                context = SequencingContext(
                    resource, tuple(resource.waiting_queue), self.view()
                )
                return select(context, sequence_score, self.engine.trace)
            if config.fifo:
                return resource.waiting_queue[0]

            def priority(option):
                w, t = key(option.task)
                return -stream.jobs[w].tail[t]

            return min(resource.waiting_queue, key=priority)

        def begin_execution(self, ex):
            super().begin_execution(ex)
            network.workers[node_id[ex.resource.id]].start(
                key(ex.task), ex.start_time, ex.finish_time
            )

        def finish_execution(self, ex):
            super().finish_execution(ex)
            w, t = key(ex.task)
            owners[stream.jobs[w].owner].complete((w, t), ex.start_time)

    for w in state.workflows_by_id.values():
        engine.event_queue.stage(JobArrivalEvent(w), w.owner_device)
    with patch.object(original, "EventContext", Context):
        result = engine.run()
    if result.status != "SUCCEEDED":
        raise RuntimeError(result.reason)
    times = {
        key(ex.task): (
            node_id[ex.resource.id],
            dispatched[key(ex.task)],
            ex.start_time,
            ex.finish_time,
        )
        for ex in state.executions_by_task.values()
    }
    completions = [
        state.workflows_by_id[w.external_id].completion_time for w in stream.jobs
    ]
    return times, completions, result.processed_event_count, network.probes


def check(scale, devices, seed, config):
    from paper import generate
    from .workload import DAX, draw
    from .simulator import simulate

    stream = draw(scale, devices, seed)
    test = simulate(stream, config, trace=True)
    ref = run_reference(generate(DAX, scale, devices, seed), stream, config)
    if (test.decisions, test.completions, test.events, test.probes) != ref:
        different = [
            (k, values, ref[0].get(k))
            for k, values in test.decisions.items()
            if ref[0].get(k) != values
        ]
        raise AssertionError(
            f"Trajectory mismatch in {scale}/{devices}/{seed}: {different[:2]}"
        )
    return test.tasks
