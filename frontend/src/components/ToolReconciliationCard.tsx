import { useState } from "react";
import { AlertTriangle, Check, CircleHelp, LoaderCircle, X, XCircle } from "lucide-react";
import type { ToolIntent, ToolReconciliationDisposition } from "../types";
import { cn, safeJson } from "../utils";

interface ToolReconciliationCardProps {
  intent: ToolIntent;
  onReconcile?: (intent: ToolIntent, disposition: ToolReconciliationDisposition) => Promise<void>;
  compact?: boolean;
}

const choices: Array<{
  disposition: Exclude<ToolReconciliationDisposition, "unknown">;
  label: string;
  icon: typeof Check;
  className: string;
}> = [
  { disposition: "applied", label: "已执行", icon: Check, className: "button--primary" },
  { disposition: "not_applied", label: "未执行", icon: X, className: "button--secondary" },
  { disposition: "failed", label: "执行失败", icon: XCircle, className: "button--ghost-danger" },
];

export function ToolReconciliationCard({ intent, onReconcile, compact = false }: ToolReconciliationCardProps) {
  const [resolving, setResolving] = useState<ToolReconciliationDisposition | null>(null);
  if (!intent.needsReconciliation && intent.state !== "effect_unknown") return null;

  const reconcile = async (disposition: Exclude<ToolReconciliationDisposition, "unknown">) => {
    if (!onReconcile || resolving) return;
    setResolving(disposition);
    try {
      await onReconcile(intent, disposition);
    } finally {
      setResolving(null);
    }
  };

  return (
    <section
      className={cn("reconciliation-card", compact && "reconciliation-card--compact")}
      aria-label={`待核对工具 ${intent.toolName}`}
    >
      <div className="reconciliation-card__icon">
        <CircleHelp size={compact ? 17 : 20} />
      </div>
      <div className="reconciliation-card__content">
        <div className="reconciliation-card__eyebrow">
          <AlertTriangle size={13} />
          外部效果待核对
          <span>需要你的判断</span>
        </div>
        <h4>{intent.toolName} 可能已经产生外部影响</h4>
        <p>
          Harness 无法确认工具是否完成。选择实际结果后，系统才能安全地恢复或重试本次运行。
        </p>
        {intent.error && <p className="reconciliation-card__reason">原因：{intent.error}</p>}
        {!compact && intent.arguments && Object.keys(intent.arguments).length > 0 && (
          <details className="reconciliation-card__details">
            <summary>查看调用参数</summary>
            <pre>{safeJson(intent.arguments)}</pre>
          </details>
        )}
        <div className="reconciliation-card__actions">
          {choices.map(({ disposition, label, icon: Icon, className }) => (
            <button
              type="button"
              className={cn("button", className)}
              onClick={() => void reconcile(disposition)}
              disabled={!onReconcile || Boolean(resolving)}
              key={disposition}
            >
              {resolving === disposition ? <LoaderCircle className="spin" size={14} /> : <Icon size={14} />}
              {resolving === disposition ? "保存中" : label}
            </button>
          ))}
        </div>
      </div>
    </section>
  );
}
