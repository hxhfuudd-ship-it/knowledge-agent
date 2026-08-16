import {
  Activity,
  CloudOff,
  Folder,
  PanelLeftOpen,
} from "lucide-react";
import type { AgentThread, ConnectionState, Project, RuntimeStatus } from "../types";
import { cn, projectStatusLabel } from "../utils";

interface TopBarProps {
  thread: AgentThread | null;
  project?: Project | null;
  connection: ConnectionState;
  runtime: RuntimeStatus;
  inspectorOpen: boolean;
  sidebarOpen?: boolean;
  onOpenSidebar: () => void;
  onToggleInspector: () => void;
  onRefreshRuntime?: () => void;
  showInspector?: boolean;
}

function RightPanelToggleIcon() {
  return (
    <svg
      className="sidebar-toggle-icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="3.25" y="4" width="17.5" height="16" rx="3" />
      <path d="M14.75 4.5v15" />
    </svg>
  );
}

export function TopBar({
  thread,
  project = null,
  connection,
  runtime,
  inspectorOpen,
  sidebarOpen = false,
  onOpenSidebar,
  onToggleInspector,
  onRefreshRuntime,
  showInspector = true,
}: TopBarProps) {
  const connectionLabel = connection === "online" && runtime.agentReady === false
    ? "需要配置"
    : connection === "online" && runtime.dispatcherReady === false
      ? "调度异常"
    : connection === "online" && runtime.status === "degraded"
      ? "模型连接异常"
    : connection === "online"
      ? "本地服务在线"
      : connection === "connecting"
        ? "正在连接"
        : runtime.status === "offline"
          ? "离线演示"
          : "连接中断";

  return (
    <header className="topbar">
      <div className="topbar__left">
        <button
          id="open-task-sidebar-mobile"
          type="button"
          className="icon-button topbar__sidebar-toggle"
          onClick={onOpenSidebar}
          aria-label="打开任务侧栏"
          aria-expanded={sidebarOpen}
          aria-controls="task-sidebar"
        >
          <PanelLeftOpen size={18} />
        </button>
        <div className="topbar__title">
          <strong>{thread?.title || project?.displayName || "新任务"}</strong>
          {project && (
            <span className="topbar__project-context" title={`${project.rootPath}\n${project.activeRevisionId || "尚无修订"}`}>
              <Folder size={11} />
              {thread && <span>{project.displayName}</span>}
              <small>{projectStatusLabel(project.scanStatus)} · {project.tableCount} 张表</small>
              {project.activeRevisionId && <code>{project.activeRevisionId.slice(0, 10)}</code>}
            </span>
          )}
        </div>
      </div>
      <div className="topbar__actions">
        <button
          type="button"
          className={cn(
            "connection-pill",
            `connection-pill--${connection}`,
            connection === "online" && runtime.status === "degraded" && "connection-pill--degraded",
          )}
          onClick={onRefreshRuntime}
          title="重新检测 Agent 服务"
          aria-label={`服务状态：${connectionLabel}；点击重新检测`}
        >
          {connection === "offline" ? <CloudOff size={13} /> : <Activity size={13} />}
          <span>{connectionLabel}</span>
        </button>
        {showInspector && (
          <button
            type="button"
            className="icon-button topbar__inspector-toggle"
            onClick={onToggleInspector}
            aria-label={inspectorOpen ? "关闭运行 Inspector" : "打开运行 Inspector"}
            aria-expanded={inspectorOpen}
            aria-controls="run-inspector"
            title="运行 Inspector"
          >
            <RightPanelToggleIcon />
          </button>
        )}
      </div>
    </header>
  );
}
