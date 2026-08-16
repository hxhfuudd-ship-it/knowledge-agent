import { useState } from "react";
import { AlertTriangle, ArrowRight, Check, LoaderCircle, ShieldAlert, X } from "lucide-react";
import type { ApprovalRequest } from "../types";
import { safeJson } from "../utils";

interface ApprovalCardProps {
  approval: ApprovalRequest;
  onResolve: (decision: "approve" | "always" | "reject") => Promise<void>;
}

export function ApprovalCard({ approval, onResolve }: ApprovalCardProps) {
  const [resolving, setResolving] = useState<"approve" | "always" | "reject" | null>(null);
  if (approval.status !== "pending") return null;

  const resolve = async (decision: "approve" | "always" | "reject") => {
    if (resolving) return;
    setResolving(decision);
    try {
      await onResolve(decision);
    } finally {
      setResolving(null);
    }
  };

  return (
    <section className="approval-card" aria-label="工具执行确认">
      <div className="approval-card__icon">
        <ShieldAlert size={20} />
      </div>
      <div className="approval-card__content">
        <div className="approval-card__eyebrow">
          <AlertTriangle size={13} />
          需要你的确认
          <span>{approval.riskLevel === "high" ? "高风险" : "受保护操作"}</span>
        </div>
        <h4>允许 Agent 执行 {approval.toolName}？</h4>
        <p>{approval.reason}</p>
        {approval.input && Object.keys(approval.input).length > 0 && (
          <details className="approval-card__details">
            <summary>查看调用参数</summary>
            <pre>{safeJson(approval.input)}</pre>
          </details>
        )}
        <div className="approval-card__actions">
          <button type="button" className="button button--primary" onClick={() => void resolve("approve")} disabled={Boolean(resolving)}>
            {resolving === "approve" ? <LoaderCircle className="spin" size={15} /> : <Check size={15} />} 仅允许这次
          </button>
          <button type="button" className="button button--secondary" onClick={() => void resolve("always")} disabled={Boolean(resolving)}>
            {resolving === "always" ? <LoaderCircle className="spin" size={14} /> : null}
            本次运行始终允许 <ArrowRight size={14} />
          </button>
          <button type="button" className="button button--ghost-danger" onClick={() => void resolve("reject")} disabled={Boolean(resolving)}>
            {resolving === "reject" ? <LoaderCircle className="spin" size={15} /> : <X size={15} />} 拒绝
          </button>
        </div>
      </div>
    </section>
  );
}
