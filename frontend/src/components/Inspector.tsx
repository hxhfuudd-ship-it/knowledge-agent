import { useEffect, useRef, useState } from "react";
import {
  Activity,
  Ban,
  BarChart3,
  Box,
  Check,
  ChevronDown,
  Clock3,
  Download,
  ExternalLink,
  FileText,
  Gauge,
  Image as ImageIcon,
  Layers3,
  Link2,
  LoaderCircle,
  PanelRightClose,
  Radio,
  Sparkles,
  TerminalSquare,
  XCircle,
} from "lucide-react";
import type {
  AgentRun,
  Artifact,
  ToolIntent,
  ToolReconciliationDisposition,
} from "../types";
import {
  cn,
  formatDuration,
  formatFileSize,
  runStatusLabel,
  safeExternalHref,
  safeJson,
} from "../utils";
import { ToolReconciliationCard } from "./ToolReconciliationCard";

type InspectorTab = "timeline" | "sources" | "artifacts" | "trace";

interface InspectorProps {
  open: boolean;
  run: AgentRun | null;
  runs: AgentRun[];
  selectedRunId: string | null;
  onSelectRun: (runId: string) => void;
  onDownloadArtifact: (artifact: Artifact) => Promise<void>;
  onReconcileToolIntent?: (intent: ToolIntent, disposition: ToolReconciliationDisposition) => Promise<void>;
  onClose: () => void;
}

const tabs: Array<{ id: InspectorTab; label: string; icon: typeof Activity }> = [
  { id: "timeline", label: "运行", icon: Activity },
  { id: "sources", label: "来源", icon: Link2 },
  { id: "artifacts", label: "产物", icon: Box },
  { id: "trace", label: "Trace", icon: Radio },
];

function EmptyInspectorState({ type }: { type: InspectorTab }) {
  const copy = {
    timeline: [Activity, "暂无运行轨迹", "发送任务后，Agent 的步骤和工具调用会出现在这里。"],
    sources: [Link2, "本轮没有引用来源", "当 Agent 使用 RAG 检索知识库时，会保留引用与相关度。"],
    artifacts: [Box, "本轮没有生成产物", "图表、数据表和报告会集中保存在这里。"],
    trace: [Radio, "暂无 Trace 数据", "模型调用、工具耗时和 token 用量会显示在这里。"],
  }[type] as [typeof Activity, string, string];
  const Icon = copy[0];
  return (
    <div className="inspector-empty">
      <span>
        <Icon size={19} />
      </span>
      <strong>{copy[1]}</strong>
      <p>{copy[2]}</p>
    </div>
  );
}

function TimelinePanel({
  run,
  onReconcileToolIntent,
}: {
  run: AgentRun;
  onReconcileToolIntent?: (intent: ToolIntent, disposition: ToolReconciliationDisposition) => Promise<void>;
}) {
  const pendingReconciliations = (run.toolIntents || [])
    .filter((intent) => intent.needsReconciliation || intent.state === "effect_unknown");
  return (
    <div className="inspector-panel">
      {run.error && (
        <section className="inspector-run-error" aria-label="运行错误详情">
          <div>
            <XCircle size={15} />
            <strong>运行错误</strong>
          </div>
          <pre>{run.error}</pre>
        </section>
      )}

      <section className="inspector-section">
        <div className="inspector-section__heading">
          <span>执行流程</span>
          <small>{run.steps.length} 个步骤</small>
        </div>
        {run.steps.length ? (
          <div className="timeline">
            {run.steps.map((step, index) => (
              <div className={cn("timeline-item", `timeline-item--${step.status}`)} key={step.id}>
                <div className="timeline-item__rail">
                  <span>
                    {step.status === "completed" ? (
                      <Check size={11} />
                    ) : step.status === "running" ? (
                      <LoaderCircle className="spin" size={12} />
                    ) : step.status === "failed" ? (
                      <XCircle size={12} />
                    ) : step.status === "cancelled" ? (
                      <Ban size={12} />
                    ) : (
                      <span className="timeline-dot" />
                    )}
                  </span>
                  {index < run.steps.length - 1 && <i />}
                </div>
                <div className="timeline-item__copy">
                  <strong>{step.label}</strong>
                  {step.detail && <p>{step.detail}</p>}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <EmptyInspectorState type="timeline" />
        )}
      </section>

      {run.toolCalls.length > 0 && (
        <section className="inspector-section">
          <div className="inspector-section__heading">
            <span>工具调用</span>
            <small>{run.toolCalls.length} 次</small>
          </div>
          <div className="inspector-tools">
            {run.toolCalls.map((tool, index) => {
              const failed = tool.status === "failed" || tool.success === false;
              const waiting = tool.status === "waiting_approval";
              const cancelled = tool.status === "cancelled";
              const statusLabel = tool.status === "running"
                ? "运行中"
                : waiting
                  ? "等待确认"
                  : cancelled
                    ? "已跳过"
                    : failed
                      ? "执行失败"
                      : formatDuration(tool.durationMs);
              return (
              <details className="inspector-tool" key={tool.id}>
                <summary>
                  <span className={cn("inspector-tool__number", failed && "is-error", waiting && "is-waiting", cancelled && "is-cancelled")}>{index + 1}</span>
                  <TerminalSquare size={14} />
                  <code>{tool.name}</code>
                  <small>{statusLabel}</small>
                  <ChevronDown size={14} />
                </summary>
                <div className="inspector-tool__body">
                  {tool.input && Object.keys(tool.input).length > 0 && (
                    <>
                      <label>输入参数</label>
                      <pre>{safeJson(tool.input)}</pre>
                    </>
                  )}
                  {tool.output && (
                    <>
                      <label>执行结果</label>
                      <pre>{tool.output}</pre>
                    </>
                  )}
                  {tool.policy && (
                    <div className="policy-grid">
                      <span>风险等级<strong>{tool.policy.riskLevel || "low"}</strong></span>
                      <span>访问模式<strong>{tool.policy.readOnly ? "只读" : "可写"}</strong></span>
                      <span>权限结果<strong>{tool.policy.permissionAllowed === false ? "拒绝" : "允许"}</strong></span>
                    </div>
                  )}
                </div>
              </details>
              );
            })}
          </div>
        </section>
      )}

      {pendingReconciliations.length > 0 && (
        <section className="inspector-section inspector-section--reconciliation">
          <div className="inspector-section__heading">
            <span>待核对的工具效果</span>
            <small>{pendingReconciliations.length} 项</small>
          </div>
          <div className="reconciliation-list">
            {pendingReconciliations.map((intent) => (
              <ToolReconciliationCard
                intent={intent}
                onReconcile={onReconcileToolIntent}
                compact
                key={intent.id}
              />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

function SourcesPanel({ run }: { run: AgentRun }) {
  if (!run.sources.length) return <EmptyInspectorState type="sources" />;
  return (
    <div className="inspector-panel inspector-panel--cards">
      <div className="inspector-summary-line">
        <Layers3 size={14} />
        本轮引用 {run.sources.length} 个知识片段
      </div>
      {run.sources.map((source, index) => (
        <article className="source-card" key={source.id}>
          <div className="source-card__top">
            <span className="source-card__index">{index + 1}</span>
            <div>
              <strong>{source.title}</strong>
              <small>
                {source.chunkId && `chunk ${source.chunkId}`}
                {source.chunkId && source.score != null && " · "}
                {source.score != null && `${Math.round(source.score * 100)}% 相关`}
              </small>
            </div>
            {safeExternalHref(source.uri) && (
              <a href={safeExternalHref(source.uri)} target="_blank" rel="noreferrer" aria-label={`打开 ${source.title}`}>
                <ExternalLink size={14} />
              </a>
            )}
          </div>
          {source.excerpt && <p>{source.excerpt}</p>}
          {source.citation && <code>{source.citation}</code>}
          {source.score != null && (
            <div className="source-score">
              <span style={{ width: `${Math.min(100, Math.max(0, source.score * 100))}%` }} />
            </div>
          )}
        </article>
      ))}
    </div>
  );
}

function ArtifactIcon({ type }: { type: string }) {
  if (type === "chart") return <BarChart3 size={18} />;
  if (type === "image") return <ImageIcon size={18} />;
  return <FileText size={18} />;
}

function ArtifactsPanel({
  run,
  onDownloadArtifact,
}: {
  run: AgentRun;
  onDownloadArtifact: (artifact: Artifact) => Promise<void>;
}) {
  if (!run.artifacts.length) return <EmptyInspectorState type="artifacts" />;
  return (
    <div className="inspector-panel inspector-panel--cards">
      {run.artifacts.map((artifact) => (
        <article className="artifact-card" key={artifact.id}>
          {artifact.type === "chart" && (
            <div className="artifact-chart-preview" aria-hidden="true">
              <span style={{ height: "28%" }} />
              <span style={{ height: "42%" }} />
              <span style={{ height: "38%" }} />
              <span style={{ height: "68%" }} />
              <span style={{ height: "79%" }} />
              <span style={{ height: "91%" }} />
            </div>
          )}
          <div className="artifact-card__main">
            <span className="artifact-card__icon">
              <ArtifactIcon type={artifact.type} />
            </span>
            <div>
              <strong>{artifact.title}</strong>
              <small>
                {artifact.type}
                {artifact.size ? ` · ${formatFileSize(artifact.size)}` : ""}
              </small>
            </div>
            {artifact.url && (
              <button
                type="button"
                onClick={() => void onDownloadArtifact(artifact)}
                title="下载产物"
                aria-label={`下载 ${artifact.title}`}
              >
                <Download size={15} />
              </button>
            )}
          </div>
          {artifact.preview && <p>{artifact.preview}</p>}
          {artifact.path && <code>{artifact.path}</code>}
        </article>
      ))}
    </div>
  );
}

function TracePanel({ run }: { run: AgentRun }) {
  const trace = run.trace;
  if (!trace) return <EmptyInspectorState type="trace" />;
  return (
    <div className="inspector-panel">
      <div className="trace-id">
        <span>Trace ID</span>
        <code title={trace.traceId}>{trace.traceId}</code>
      </div>
      <div className="trace-metrics">
        <div>
          <Clock3 size={14} />
          <strong>{formatDuration(trace.totalDurationMs)}</strong>
          <small>总耗时</small>
        </div>
        <div>
          <Sparkles size={14} />
          <strong>{trace.llmCalls}</strong>
          <small>LLM 调用</small>
        </div>
        <div>
          <TerminalSquare size={14} />
          <strong>{trace.toolCalls}</strong>
          <small>工具调用</small>
        </div>
        <div>
          <Gauge size={14} />
          <strong>{trace.tokens.total.toLocaleString()}</strong>
          <small>Tokens</small>
        </div>
      </div>
      <section className="inspector-section">
        <div className="inspector-section__heading">
          <span>Span 明细</span>
          <small>{trace.spans.length} 条</small>
        </div>
        <div className="span-list">
          {trace.spans.map((span) => (
            <details className={cn("span-row", span.status === "error" && "span-row--error")} key={span.id}>
              <summary>
                <span className={`span-type span-type--${span.type}`}>{span.type}</span>
                <strong>{span.name}</strong>
                <small>{formatDuration(span.durationMs)}</small>
                <ChevronDown size={13} />
              </summary>
              {(span.metadata && Object.keys(span.metadata).length > 0) || span.error ? (
                <pre>{span.error || safeJson(span.metadata)}</pre>
              ) : (
                <p>没有额外 metadata</p>
              )}
            </details>
          ))}
        </div>
      </section>
      <div className="token-breakdown">
        <span>输入 <strong>{trace.tokens.input.toLocaleString()}</strong></span>
        <span>输出 <strong>{trace.tokens.output.toLocaleString()}</strong></span>
        {trace.toolErrors > 0 && <span className="is-error">错误 <strong>{trace.toolErrors}</strong></span>}
      </div>
    </div>
  );
}

export function Inspector({
  open,
  run,
  runs,
  selectedRunId,
  onSelectRun,
  onDownloadArtifact,
  onReconcileToolIntent,
  onClose,
}: InspectorProps) {
  const [tab, setTab] = useState<InspectorTab>("timeline");
  const [overlay, setOverlay] = useState(() => !window.matchMedia || window.matchMedia("(max-width: 1159px)").matches);
  const asideRef = useRef<HTMLElement>(null);
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!window.matchMedia) return undefined;
    const media = window.matchMedia("(max-width: 1159px)");
    const update = () => setOverlay(media.matches);
    update();
    media.addEventListener?.("change", update);
    return () => media.removeEventListener?.("change", update);
  }, []);

  useEffect(() => {
    if (!open) return undefined;
    if (!overlay) {
      const handleKeyDown = (event: KeyboardEvent) => {
        if (event.key === "Escape") {
          if (document.querySelector('[role="menu"], [role="dialog"][aria-modal="true"]')) return;
          event.preventDefault();
          onCloseRef.current();
        }
      };
      document.addEventListener("keydown", handleKeyDown);
      return () => document.removeEventListener("keydown", handleKeyDown);
    }
    previousFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const focusTimer = window.setTimeout(() => {
      const firstControl = Array.from(
        asideRef.current?.querySelectorAll<HTMLElement>(
          "button:not([disabled]), select:not([disabled]), a[href], summary, [tabindex]:not([tabindex='-1'])",
        ) || [],
      ).find((element) => element.offsetParent !== null);
      firstControl?.focus();
    }, 0);
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseRef.current();
        return;
      }
      if (event.key !== "Tab") return;
      const focusable = Array.from(
        asideRef.current?.querySelectorAll<HTMLElement>(
          "button:not([disabled]), select:not([disabled]), a[href], summary, [tabindex]:not([tabindex='-1'])",
        ) || [],
      ).filter((element) => element.offsetParent !== null);
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener("keydown", handleKeyDown);
      previousFocusRef.current?.focus();
    };
  }, [open, overlay]);

  const selectTab = (nextTab: InspectorTab, focus = false) => {
    setTab(nextTab);
    if (focus) {
      const index = tabs.findIndex((item) => item.id === nextTab);
      window.setTimeout(() => tabRefs.current[index]?.focus(), 0);
    }
  };

  return (
    <aside
      ref={asideRef}
      id="run-inspector"
      className={cn("inspector", open && "inspector--open")}
      aria-label="运行 Inspector"
      aria-hidden={!open}
      role={overlay ? "dialog" : undefined}
      aria-modal={overlay || undefined}
    >
      <div className="inspector__header">
        <div>
          <strong>Run Inspector</strong>
          <span>执行轨迹与证据</span>
        </div>
        <button type="button" className="icon-button" onClick={onClose} aria-label="关闭 Inspector">
          <PanelRightClose size={17} />
        </button>
      </div>

      {runs.length > 0 && (
        <div className="run-selector-wrap">
          <select value={selectedRunId || run?.id || ""} onChange={(event) => onSelectRun(event.target.value)} aria-label="选择运行">
            {runs.map((item, index) => (
              <option value={item.id} key={item.id}>
                Run {runs.length - index} · {runStatusLabel(item.status)}
              </option>
            ))}
          </select>
          <span className={cn("run-status-dot", `run-status-dot--${run?.status || "none"}`)} />
        </div>
      )}

      <nav className="inspector-tabs" aria-label="Inspector 页面" role="tablist">
        {tabs.map((item) => {
          const Icon = item.icon;
          const index = tabs.findIndex((candidate) => candidate.id === item.id);
          const count =
            item.id === "sources"
              ? run?.sources.length
              : item.id === "artifacts"
                ? run?.artifacts.length
                : item.id === "trace"
                  ? run?.trace?.spans.length
                  : undefined;
          return (
            <button
              ref={(element) => { tabRefs.current[index] = element; }}
              type="button"
              id={`inspector-tab-${item.id}`}
              role="tab"
              aria-selected={tab === item.id}
              aria-controls={`inspector-panel-${item.id}`}
              tabIndex={tab === item.id ? 0 : -1}
              className={cn(tab === item.id && "is-active")}
              onClick={() => selectTab(item.id)}
              onKeyDown={(event) => {
                if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
                event.preventDefault();
                const current = tabs.findIndex((candidate) => candidate.id === item.id);
                const next = event.key === "Home"
                  ? 0
                  : event.key === "End"
                    ? tabs.length - 1
                    : (current + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
                selectTab(tabs[next].id, true);
              }}
              key={item.id}
            >
              <Icon size={14} />
              <span>{item.label}</span>
              {Boolean(count) && <small>{count}</small>}
            </button>
          );
        })}
      </nav>

      <div
        className="inspector__content"
        id={`inspector-panel-${tab}`}
        role="tabpanel"
        aria-labelledby={`inspector-tab-${tab}`}
        tabIndex={0}
      >
        {!run ? (
          <EmptyInspectorState type={tab} />
        ) : tab === "timeline" ? (
          <TimelinePanel run={run} onReconcileToolIntent={onReconcileToolIntent} />
        ) : tab === "sources" ? (
          <SourcesPanel run={run} />
        ) : tab === "artifacts" ? (
          <ArtifactsPanel run={run} onDownloadArtifact={onDownloadArtifact} />
        ) : (
          <TracePanel run={run} />
        )}
      </div>
    </aside>
  );
}
