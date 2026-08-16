import { useEffect, useState } from "react";
import {
  AlertCircle,
  Check,
  ChevronDown,
  ChevronRight,
  Clock3,
  LoaderCircle,
  RotateCcw,
  Sparkles,
  TerminalSquare,
} from "lucide-react";
import type {
  AgentRun,
  ApprovalRequest,
  ToolIntent,
  ToolReconciliationDisposition,
} from "../types";
import { cn, formatDuration, humanizeAgentError, runStatusLabel } from "../utils";
import { ApprovalCard } from "./ApprovalCard";
import { ToolReconciliationCard } from "./ToolReconciliationCard";

interface RunActivityProps {
  run: AgentRun;
  onInspect: () => void;
  onRetry: () => void | Promise<void>;
  onResolveApproval: (approval: ApprovalRequest, decision: "approve" | "always" | "reject") => Promise<void>;
  onReconcileToolIntent?: (intent: ToolIntent, disposition: ToolReconciliationDisposition) => Promise<void>;
}

export function RunActivity({ run, onInspect, onRetry, onResolveApproval, onReconcileToolIntent }: RunActivityProps) {
  const isActive = run.status === "queued" || run.status === "running" || run.status === "waiting_approval";
  const [expanded, setExpanded] = useState(isActive || run.status === "failed");
  const [retrying, setRetrying] = useState(false);

  useEffect(() => {
    setExpanded(isActive || run.status === "failed");
  }, [isActive, run.id, run.status]);

  const retry = async () => {
    if (retrying) return;
    setRetrying(true);
    try {
      await onRetry();
    } finally {
      setRetrying(false);
    }
  };

  const totalDuration = run.trace?.totalDurationMs ??
    (run.startedAt && run.completedAt ? new Date(run.completedAt).getTime() - new Date(run.startedAt).getTime() : undefined);
  const pendingApprovalCount = run.approvals.filter((approval) => approval.status === "pending").length;
  const pendingReconciliationCount = (run.toolIntents || [])
    .filter((intent) => intent.needsReconciliation || intent.state === "effect_unknown").length;
  const activeTool = [...run.toolCalls]
    .reverse()
    .find((tool) => tool.status === "running" || tool.status === "waiting_approval");
  const activeStep = [...run.steps]
    .reverse()
    .find((step) => step.status === "running" || step.status === "waiting");
  const headerMeta = [
    pendingApprovalCount ? `${pendingApprovalCount} 项待确认` : null,
    pendingReconciliationCount ? `${pendingReconciliationCount} 项待核对` : null,
    run.toolCalls.length ? `${run.toolCalls.length} 个工具` : null,
    totalDuration != null ? formatDuration(totalDuration) : null,
  ].filter(Boolean).join(" · ");

  return (
    <div className={cn("run-activity", `run-activity--${run.status}`)}>
      <button
        type="button"
        className="run-activity__header"
        onClick={() => setExpanded((value) => !value)}
        aria-expanded={expanded}
        aria-controls={`run-details-${run.id}`}
      >
        <span className="run-activity__state">
          {isActive ? <LoaderCircle className="spin" size={15} /> : run.status === "completed" ? <Check size={14} /> : <AlertCircle size={15} />}
        </span>
        <span className="run-activity__title">{runStatusLabel(run.status)}</span>
        {run.skill && (
          <span className="run-skill">
            <Sparkles size={11} /> {run.skill}
          </span>
        )}
        <span className="run-activity__meta">{headerMeta}</span>
        {expanded ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
      </button>

      {expanded && (
        <div className="run-activity__body" id={`run-details-${run.id}`} role="region">
          {isActive && (activeTool || activeStep || run.status === "queued") && (
            <div className="run-current-action" aria-label="当前动作">
              <span className="run-current-action__icon">
                {activeTool?.status === "waiting_approval" || activeStep?.status === "waiting" ? (
                  <Clock3 size={13} />
                ) : (
                  <LoaderCircle className="spin" size={13} />
                )}
              </span>
              <span className="run-current-action__copy">
                <small>{activeTool?.status === "waiting_approval" ? "等待确认" : "当前动作"}</small>
                <strong>
                  {activeTool ? (
                    <><TerminalSquare size={13} /><code>{activeTool.name}</code></>
                  ) : activeStep ? (
                    activeStep.label
                  ) : (
                    "正在准备运行"
                  )}
                </strong>
              </span>
            </div>
          )}

          {run.approvals
            .filter((approval) => approval.status === "pending")
            .map((approval) => (
              <ApprovalCard
                approval={approval}
                onResolve={(decision) => onResolveApproval(approval, decision)}
                key={approval.id}
              />
            ))}

          {(run.toolIntents || [])
            .filter((intent) => intent.needsReconciliation || intent.state === "effect_unknown")
            .map((intent) => (
              <ToolReconciliationCard
                intent={intent}
                onReconcile={onReconcileToolIntent}
                key={intent.id}
              />
            ))}

          {run.error && (
            <div className="run-error">
              <AlertCircle size={15} />
              <div className="run-error__copy">
                <strong>{humanizeAgentError(run.error)}</strong>
              </div>
            </div>
          )}

          <div className="run-activity__footer">
            <button type="button" onClick={onInspect}>在 Inspector 中查看完整运行</button>
            {(run.status === "failed" || run.status === "cancelled") && (
              <button type="button" onClick={() => void retry()} disabled={retrying}>
                {retrying ? <LoaderCircle className="spin" size={13} /> : <RotateCcw size={13} />} {retrying ? "重试中" : "重试"}
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
