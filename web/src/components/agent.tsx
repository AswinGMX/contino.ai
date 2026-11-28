// Image Agent + Review Agent: live work log and a small status badge.
import { useState } from "react";
import { AgentRun, AgentStep } from "../api";
import { Icon, IconName } from "./icons";
import { ActionButton, money } from "./ui";

const WHO: Record<AgentStep["agent"], { name: string; icon: IconName; cls: string }> = {
  image: { name: "Image Agent", icon: "image", cls: "ag-image" },
  review: { name: "Review Agent", icon: "eye", cls: "ag-review" },
  system: { name: "", icon: "check", cls: "ag-system" },
};

export function agentLabel(a: AgentRun): string {
  if (a.state === "running") return `Agents working · round ${Math.max(1, a.round)} of ${a.max_rounds}`;
  if (a.state === "passed") return `Agents: passed${a.best_score != null ? ` · ${a.best_score}` : ""}`;
  if (a.state === "cancelled") return "Agents stopped";
  return `Agents done${a.best_score != null ? ` · best ${a.best_score}` : ""}`;
}

/** Small pill for cards and filmstrips. */
export function AgentBadge({ agent }: { agent: AgentRun | null | undefined }) {
  if (!agent) return null;
  const tone = agent.state === "running" ? "ag-b-run" : agent.state === "passed" ? "ag-b-ok" : "ag-b-done";
  return (
    <span className={`ag-badge ${tone}`} title={agent.stop_reason || agentLabel(agent)}>
      {agent.state === "running" ? <span className="ag-pulse" /> : <Icon name={agent.state === "passed" ? "check" : "sparkles"} size={11} />}
      {agent.state === "running" ? `R${Math.max(1, agent.round)}/${agent.max_rounds}` : agent.state === "passed" ? "Passed" : "Agents"}
    </span>
  );
}

/** Full panel: who did what, round, cost, and a Stop button while running. */
export function AgentPanel({ agent, onStop }: { agent: AgentRun | null | undefined; onStop?: () => Promise<void> }) {
  const [open, setOpen] = useState(true);
  if (!agent) return null;
  const running = agent.state === "running";
  const pct = Math.min(100, (agent.cost_usd / Math.max(0.0001, agent.cost_cap_usd)) * 100);
  const steps = [...agent.log].reverse();
  return (
    <section className={`ag-panel ag-${agent.state}`} aria-live="polite">
      <header className="ag-head">
        <span className="ag-duo" aria-hidden>
          <span className="ag-av ag-image"><Icon name="image" size={14} /></span>
          <span className="ag-av ag-review"><Icon name="eye" size={14} /></span>
        </span>
        <span className="grow1 vstack" style={{ gap: 1 }}>
          <b className="small">{agentLabel(agent)}</b>
          <span className="faint xsmall">
            {money(agent.cost_usd)} of {money(agent.cost_cap_usd)} cap
            {agent.best_version != null && ` · best v${agent.best_version}${agent.best_score != null ? ` (${agent.best_score})` : ""}`}
          </span>
        </span>
        {running && onStop && <ActionButton kind="text" size="sm" icon="x" onClick={onStop}>Stop</ActionButton>}
        <button className="btn btn-text btn-sm btn-icon" onClick={() => setOpen((v) => !v)} aria-expanded={open}
          aria-label={open ? "Hide steps" : "Show steps"}>
          <Icon name="chevronDown" size={15} style={{ transform: open ? "rotate(180deg)" : undefined }} />
        </button>
      </header>
      <div className="ag-meter" aria-hidden><span style={{ width: `${pct}%` }} /></div>
      {open && (
        <ol className="ag-log">
          {running && (
            <li className="ag-step ag-now">
              <span className="spinner" style={{ width: 12, height: 12 }} />
              <span>{agent.log[agent.log.length - 1]?.agent === "image" ? "Review Agent is checking…" : "Image Agent is drawing…"}</span>
            </li>
          )}
          {steps.map((s, i) => {
            const w = WHO[s.agent];
            return (
              <li key={`${s.at}-${i}`} className={`ag-step ${w.cls}`}>
                <span className="ag-dot"><Icon name={w.icon} size={11} /></span>
                <span className="grow1">
                  {w.name && <b>{w.name}: </b>}{s.text}
                </span>
                {s.score != null && <span className={`ag-score ${s.score >= agent.pass_score ? "ok" : ""}`}>{s.score}</span>}
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
