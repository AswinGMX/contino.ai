"""Two AI agents per picture: the Image Agent (artist) and the Review Agent (critic).

    Image Agent draws v1 ──► Review Agent scores it ──► pass? ── yes ──► done, waits for a person
                 ▲                                       │
                 └──── fixes the listed problems ◄─── no ┘   (from the BEST version so far)

Each step is an ordinary queued job (draw, check, fix), so the loop survives restarts, works on
serverless hosts (each step fits in one request) and scales with the job queue. The decision to
continue is made atomically on the picture's record, so a duplicate or neighbour re-check can never
start a second fix.

Limits (config.yaml `agents:`): max rounds, cost cap per picture, stop when a round brings no real
gain. When the agents stop, the best version is made current (free copy, no image call). The agents
never approve: a person always does.
"""
from __future__ import annotations

import logging
import time

from ..domain.models import AgentRun, AgentStep, ImageCheck, Issue, Review, Status
from ..logging_setup import log
from .context import Ctx
from .gates import GateError
from .llm import job_cost
from .repo import Repo

logger = logging.getLogger(__name__)
MAX_LOG = 40


# ------------------------------------------------------------------ shared rules

def new_run(ctx: Ctx, pass_score: float) -> AgentRun:
    a = ctx.cfg.agents
    return AgentRun(max_rounds=max(1, a.max_rounds), cost_cap_usd=a.cost_cap_usd, min_gain=a.min_gain,
                    pass_score=pass_score)


def wanted(ctx: Ctx, flag: bool | None) -> bool:
    return ctx.cfg.agents.enabled if flag is None else bool(flag)


def _add(run: AgentRun, step: AgentStep) -> None:
    run.log = [*run.log, step][-MAX_LOG:]


def _finish(run: AgentRun, state: str, reason: str) -> None:
    run.state, run.stop_reason, run.finished_at = state, reason, time.time()  # type: ignore[assignment]
    _add(run, AgentStep(agent="system", text=reason))


def on_drawn(run: AgentRun | None, version: int, text: str) -> AgentRun | None:
    """Image Agent finished a draw (called inside the record update of the draw job)."""
    if run is None or not run.active:
        return run
    run = run.model_copy(deep=True)
    cost = job_cost()
    run.round += 1
    run.cost_usd = round(run.cost_usd + cost, 6)
    run.last_drawn = version
    _add(run, AgentStep(agent="image", text=text, version=version, cost_usd=cost))
    return run


def _decide(run: AgentRun, version: int, score: float, passed: bool, issues: list[Issue], fixable: bool) -> str:
    """Review Agent's decision after scoring a version: 'pass', 'fix' or 'stop' (run is updated)."""
    cost = job_cost()
    run.cost_usd = round(run.cost_usd + cost, 6)
    prev_best = run.best_score
    run.scores[str(version)] = score
    if run.best_score is None or score >= run.best_score:
        run.best_version, run.best_score = version, score
    majors = [i.problem for i in issues if i.severity == "major"]
    top = "; ".join((majors or [i.problem for i in issues])[:2])
    verdict = "passed ✓" if passed else "needs work ✗"
    _add(run, AgentStep(agent="review", version=version, score=score, cost_usd=cost,
                        text=f"v{version} scored {score:g}: {verdict}" + (f" ({top})" if top and not passed else "")))
    if passed:
        _finish(run, "passed", f"Passed with {score:g} after {run.round} round{'s' * (run.round > 1)}.")
        return "pass"
    if run.round >= run.max_rounds:
        _finish(run, "stopped", f"Used all {run.max_rounds} rounds. Best: v{run.best_version} ({run.best_score:g}).")
        return "stop"
    per_round = run.cost_usd / max(1, run.round)
    if run.cost_usd + per_round > run.cost_cap_usd:
        _finish(run, "stopped", f"Another round would pass the ${run.cost_cap_usd:.2f} cost cap "
                                f"(spent ${run.cost_usd:.2f}). Best: v{run.best_version} ({run.best_score:g}).")
        return "stop"
    if prev_best is not None and score < prev_best + run.min_gain:
        _finish(run, "stopped", f"No real improvement this round. Best: v{run.best_version} ({run.best_score:g}).")
        return "stop"
    if not fixable:
        _finish(run, "stopped", "The Review Agent found nothing specific left to fix.")
        return "stop"
    return "fix"


# ------------------------------------------------------------------ storyboard panels

def cancel_panel(repo: Repo, shot_id: str, reason: str) -> None:
    def fn(cur):
        if cur is None or cur.agent is None or not cur.agent.active:
            return None
        run = cur.agent.model_copy(deep=True)
        _finish(run, "cancelled", reason)
        return cur.model_copy(update={"agent": run})
    repo.mutate_panel(shot_id, fn)


def fail_panel(repo: Repo, shot_id: str, error: str) -> None:
    def fn(cur):
        if cur is None or cur.agent is None or not cur.agent.active:
            return None
        run = cur.agent.model_copy(deep=True)
        _finish(run, "stopped", f"Stopped: {error[:160]}")
        return cur.model_copy(update={"agent": run})
    repo.mutate_panel(shot_id, fn)


def after_panel_review(ctx: Ctx, repo: Repo, shot_id: str, review: Review) -> None:
    from . import storyboard   # local import: storyboard imports this module
    decision: dict[str, object] = {}

    def fn(cur):
        if cur is None or cur.agent is None or not cur.agent.active:
            return None
        if cur.agent.last_drawn != review.panel_version or str(review.panel_version) in cur.agent.scores:
            return None   # a neighbour re-check or a duplicate review: not the agents' turn
        run = cur.agent.model_copy(deep=True)
        best_review = review if run.best_score is None or review.overall >= run.best_score else \
            repo.review(shot_id, run.best_version or review.panel_version)
        fixable = bool(best_review and storyboard.combined_fix(best_review.suggested_fix, best_review.issues))
        decision["action"] = _decide(run, review.panel_version, review.overall, review.verdict == "pass"
                                     and not any(i.severity == "major" for i in review.issues),
                                     review.issues, fixable)
        decision["best"], decision["current"] = run.best_version, cur.current.n if cur.current else None
        return cur.model_copy(update={"agent": run})

    if repo.mutate_panel(shot_id, fn) is None or not decision:
        return
    action, best = decision["action"], decision["best"]
    try:
        if action == "fix":
            out = storyboard.improve_panel(ctx, repo, shot_id, by_agent=True)
            _note_panel(repo, shot_id, "image", f"Fixing v{out['base_version']}: " + "; ".join(out["fixing"][:3]))
        elif best is not None and best != decision["current"]:
            storyboard.restore_version(ctx, repo, shot_id, int(best), by_agent=True)  # type: ignore[arg-type]
            _note_panel(repo, shot_id, "system", f"Kept the best version (v{best}) as current.")
    except GateError as exc:
        fail_panel(repo, shot_id, exc.message)
    log(logger, logging.INFO, "agent decision", item=shot_id, action=action, best=best)


def _note_panel(repo: Repo, shot_id: str, agent: str, text: str) -> None:
    def fn(cur):
        if cur is None or cur.agent is None:
            return None
        run = cur.agent.model_copy(deep=True)
        _add(run, AgentStep(agent=agent, text=text))  # type: ignore[arg-type]
        return cur.model_copy(update={"agent": run})
    repo.mutate_panel(shot_id, fn)


# ------------------------------------------------------------------ library pictures

def cancel_item(repo: Repo, item_id: str, reason: str) -> None:
    def fn(cur):
        if cur is None or cur.agent is None or not cur.agent.active:
            return None
        run = cur.agent.model_copy(deep=True)
        _finish(run, "cancelled", reason)
        return cur.model_copy(update={"agent": run})
    repo.mutate_item(item_id, fn)


def fail_item(repo: Repo, item_id: str, error: str) -> None:
    def fn(cur):
        if cur is None or cur.agent is None or not cur.agent.active:
            return None
        run = cur.agent.model_copy(deep=True)
        _finish(run, "stopped", f"Stopped: {error[:160]}")
        return cur.model_copy(update={"agent": run})
    repo.mutate_item(item_id, fn)


def after_library_check(ctx: Ctx, repo: Repo, item_id: str, check: ImageCheck) -> None:
    from . import library
    decision: dict[str, object] = {}

    def fn(cur):
        if cur is None or cur.agent is None or not cur.agent.active:
            return None
        if cur.agent.last_drawn != check.version or str(check.version) in cur.agent.scores:
            return None
        run = cur.agent.model_copy(deep=True)
        score = float(check.score)
        if run.best_score is None or score >= run.best_score:
            run.best_fix = check.suggested_fix
        passed = score >= run.pass_score and not any(i.severity == "major" for i in check.issues)
        decision["action"] = _decide(run, check.version, score, passed, check.issues, bool(run.best_fix.strip()))
        decision["best"], decision["fix"] = run.best_version, run.best_fix
        decision["current"] = cur.current.n if cur.current else None
        return cur.model_copy(update={"agent": run})

    if repo.mutate_item(item_id, fn) is None or not decision:
        return
    action, best = decision["action"], decision["best"]
    try:
        if action == "fix":
            fix = str(decision["fix"])[:590]
            library.request_generate(ctx, repo, item_id, comment=fix, by_agent=True, base_version=int(best))  # type: ignore[arg-type]
            _note_item(repo, item_id, "image", f"Fixing v{best}: {fix[:200]}")
        elif best is not None and best != decision["current"]:
            library.restore_version(repo, item_id, int(best))  # type: ignore[arg-type]
            _note_item(repo, item_id, "system", f"Kept the best version (v{best}) as current.")
    except GateError as exc:
        fail_item(repo, item_id, exc.message)
    log(logger, logging.INFO, "agent decision", item=item_id, action=action, best=best)


def _note_item(repo: Repo, item_id: str, agent: str, text: str) -> None:
    def fn(cur):
        if cur is None or cur.agent is None:
            return None
        run = cur.agent.model_copy(deep=True)
        _add(run, AgentStep(agent=agent, text=text))  # type: ignore[arg-type]
        return cur.model_copy(update={"agent": run})
    repo.mutate_item(item_id, fn)
