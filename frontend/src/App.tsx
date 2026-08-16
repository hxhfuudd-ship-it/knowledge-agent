import { useEffect, useRef, useState } from "react";
import { AlertCircle, KeyRound, RefreshCw, WifiOff, X } from "lucide-react";
import { Composer } from "./components/Composer";
import { Conversation } from "./components/Conversation";
import { Inspector } from "./components/Inspector";
import { PluginCenter } from "./components/PluginCenter";
import { ProjectHome } from "./components/ProjectHome";
import { Sidebar } from "./components/Sidebar";
import { TopBar } from "./components/TopBar";
import { useAgentWorkspace } from "./hooks/useAgentWorkspace";
import { usePluginCatalog } from "./hooks/usePluginCatalog";
import type { AppView } from "./types";
import "./styles.css";

const SIDEBAR_PREFERENCE_KEY = "knowledge-agent.desktop-sidebar";

function SidebarToggleIcon() {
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
      <path d="M9.25 4.5v15" />
    </svg>
  );
}

function prefersDesktopSidebarOpen() {
  try {
    return window.localStorage.getItem(SIDEBAR_PREFERENCE_KEY) !== "closed";
  } catch {
    return true;
  }
}

export default function App() {
  const workspace = useAgentWorkspace();
  const [activeView, setActiveView] = useState<AppView>("chat");
  const plugins = usePluginCatalog(activeView === "plugins");
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  const [desktopSidebarOpen, setDesktopSidebarOpen] = useState(prefersDesktopSidebarOpen);
  const [inspectorOpen, setInspectorOpen] = useState(() => window.innerWidth >= 1180);
  const initialViewResolvedRef = useRef(false);

  useEffect(() => {
    try {
      window.localStorage.setItem(SIDEBAR_PREFERENCE_KEY, desktopSidebarOpen ? "open" : "closed");
    } catch {
      // The desktop layout still works when storage is unavailable.
    }
  }, [desktopSidebarOpen]);

  useEffect(() => {
    if (workspace.booting) return;
    if (!initialViewResolvedRef.current) {
      initialViewResolvedRef.current = true;
      if (workspace.activeProject && !workspace.activeThread) setActiveView("project");
      return;
    }
    if (activeView === "project" && !workspace.activeProject) setActiveView("chat");
  }, [activeView, workspace.activeProject, workspace.activeThread, workspace.booting]);

  useEffect(() => {
    const onShortcut = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.shiftKey && event.key.toLowerCase() === "i") {
        event.preventDefault();
        if (activeView !== "chat") return;
        setInspectorOpen((current) => {
          const next = !current;
          if (next && window.matchMedia?.("(max-width: 1159px)").matches) setMobileSidebarOpen(false);
          return next;
        });
      } else if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "n") {
        event.preventDefault();
        setActiveView("chat");
        void workspace.createThread();
      }
    };
    window.addEventListener("keydown", onShortcut);
    return () => window.removeEventListener("keydown", onShortcut);
  }, [activeView, workspace.createThread]);

  const inspectRun = (runId: string) => {
    setActiveView("chat");
    workspace.selectRun(runId);
    if (window.matchMedia?.("(max-width: 1159px)").matches) setMobileSidebarOpen(false);
    setInspectorOpen(true);
  };

  const openSidebar = () => {
    if (window.matchMedia?.("(max-width: 860px)").matches) {
      setInspectorOpen(false);
      setMobileSidebarOpen(true);
      return;
    }
    setDesktopSidebarOpen(true);
  };

  const toggleDesktopSidebar = () => setDesktopSidebarOpen((current) => !current);

  const toggleInspector = () => {
    if (activeView !== "chat") return;
    setInspectorOpen((current) => {
      const next = !current;
      if (next && window.matchMedia?.("(max-width: 1159px)").matches) setMobileSidebarOpen(false);
      return next;
    });
  };

  const openPlugins = () => {
    setActiveView("plugins");
    setInspectorOpen(false);
    setMobileSidebarOpen(false);
  };

  const selectThread = (threadId: string) => {
    setActiveView("chat");
    workspace.selectThread(threadId);
  };

  const selectProject = (projectId: string) => {
    setActiveView("project");
    setInspectorOpen(false);
    void workspace.selectProject(projectId);
  };

  const openProject = async () => {
    const project = await workspace.openProjectFolder();
    if (!project) return;
    setActiveView("project");
    setInspectorOpen(false);
    setMobileSidebarOpen(false);
  };

  const createProjectThread = (projectId: string) => {
    setActiveView("chat");
    void workspace.createThread("新任务", projectId);
  };

  const createThread = () => {
    setActiveView("chat");
    void workspace.createThread();
  };

  return (
    <div
      className={`app-shell ${window.knowledgeAgentDesktop ? "app-shell--desktop" : ""} ${desktopSidebarOpen ? "" : "app-shell--sidebar-collapsed"} ${activeView === "chat" && inspectorOpen ? "app-shell--inspector-open" : ""} ${activeView === "plugins" ? "app-shell--plugin-view" : ""}`}
    >
      <button
        type="button"
        className="icon-button desktop-sidebar-toggle"
        onClick={toggleDesktopSidebar}
        aria-label={desktopSidebarOpen ? "收起侧栏" : "打开任务侧栏"}
        aria-expanded={desktopSidebarOpen}
        aria-controls="task-sidebar"
        title={desktopSidebarOpen ? "收起侧栏" : "打开任务侧栏"}
      >
        <SidebarToggleIcon />
      </button>
      <Sidebar
        threads={workspace.threads}
        projects={workspace.projects}
        activeThreadId={workspace.activeThreadId}
        activeProjectId={workspace.activeProjectId}
        projectAction={workspace.projectAction}
        connection={workspace.connection}
        runtime={workspace.runtime}
        mobileOpen={mobileSidebarOpen}
        activeView={activeView}
        onCloseMobile={() => setMobileSidebarOpen(false)}
        onSelect={selectThread}
        onSelectProject={selectProject}
        onCreate={createThread}
        onOpenProject={() => void openProject()}
        onCreateProjectThread={createProjectThread}
        onRename={workspace.renameThread}
        onDelete={workspace.deleteThread}
        onRescanProject={(projectId) => void workspace.rescanProject(projectId)}
        onRevealProject={(projectId) => void workspace.revealProject(projectId)}
        onRelocateProject={(projectId) => void workspace.relocateProject(projectId)}
        onRenameProject={workspace.renameProject}
        onArchiveProject={(projectId) => {
          if (workspace.activeProjectId === projectId) setActiveView("chat");
          void workspace.archiveProject(projectId);
        }}
        onOpenPlugins={openPlugins}
        onRefreshRuntime={() => void workspace.refreshRuntime()}
      />
      <button
        type="button"
        className={`mobile-scrim ${mobileSidebarOpen ? "mobile-scrim--open" : ""}`}
        onClick={() => setMobileSidebarOpen(false)}
        aria-label="关闭任务侧栏"
        aria-hidden={!mobileSidebarOpen}
        tabIndex={mobileSidebarOpen ? 0 : -1}
      />

      <main className="workspace">
        {activeView === "chat" ? (
          <>
            <TopBar
              thread={workspace.activeThread}
              project={workspace.activeProject}
              connection={workspace.connection}
              runtime={workspace.runtime}
              sidebarOpen={mobileSidebarOpen}
              inspectorOpen={inspectorOpen}
              onOpenSidebar={openSidebar}
              onToggleInspector={toggleInspector}
              onRefreshRuntime={() => void workspace.refreshRuntime()}
            />
            {workspace.connection === "offline" && (
          <div className="connection-banner" role="status">
            <WifiOff size={15} />
            <span>
              {workspace.runtime.status === "offline"
                ? "未连接本地 Agent 服务，当前为离线演示模式。"
                : "Agent 服务连接已中断；已有内容仍可查看，重新连接后继续。"}
            </span>
            <button type="button" onClick={() => void workspace.reconnect()}>
              <RefreshCw size={13} /> 重新连接
            </button>
          </div>
            )}
            {workspace.connection === "online" && workspace.runtime.agentReady === false && (
          <div className="connection-banner connection-banner--config" role="status">
            <KeyRound size={15} />
            <span>{workspace.runtime.setupHint || "请先配置模型 API Key，Agent 才能开始运行。"}</span>
            <button type="button" onClick={() => void workspace.refreshRuntime()}>
              <RefreshCw size={13} /> 重新检测
            </button>
          </div>
            )}
            <Conversation
              messages={workspace.messages}
              runs={workspace.runs}
              booting={workspace.booting}
              skills={workspace.skills || []}
              onPrompt={(prompt) => void workspace.sendMessage({ content: prompt, attachments: [] })}
              onInspectRun={inspectRun}
              onRetryRun={(runId) => void workspace.retryRun(runId)}
              onResolveApproval={workspace.resolveApproval}
              onReconcileToolIntent={workspace.reconcileToolIntent}
            />
            <Composer
              activeRun={workspace.activeRun}
              runtimeReady={workspace.runtime.agentReady !== false}
              runtimeSetupHint={workspace.runtime.setupHint}
              onSubmit={(input) => void workspace.sendMessage(input)}
              onStop={(runId) => void workspace.cancelRun(runId)}
            />
          </>
        ) : activeView === "project" && workspace.activeProject ? (
          <>
            <TopBar
              thread={null}
              project={workspace.activeProject}
              connection={workspace.connection}
              runtime={workspace.runtime}
              sidebarOpen={mobileSidebarOpen}
              inspectorOpen={false}
              showInspector={false}
              onOpenSidebar={openSidebar}
              onToggleInspector={() => undefined}
              onRefreshRuntime={() => void workspace.refreshRuntime()}
            />
            <ProjectHome
              project={workspace.activeProject}
              catalog={workspace.activeProjectCatalog}
              loading={workspace.projectCatalogLoading}
              busy={Boolean(workspace.projectAction?.endsWith(workspace.activeProject.id))}
              onNewTask={() => createProjectThread(workspace.activeProject!.id)}
              onRescan={() => void workspace.rescanProject(workspace.activeProject!.id)}
              onReveal={() => void workspace.revealProject(workspace.activeProject!.id)}
              onRelocate={() => void workspace.relocateProject(workspace.activeProject!.id)}
            />
          </>
        ) : (
          <PluginCenter
            plugins={plugins.plugins}
            marketplaces={plugins.marketplaces}
            selectedPlugin={plugins.selectedPlugin}
            loading={plugins.loading}
            detailLoading={plugins.detailLoading}
            busyKey={plugins.busyKey}
            error={plugins.error}
            onRefresh={plugins.refresh}
            onSelect={plugins.selectPlugin}
            onCloseDetail={plugins.closeDetail}
            onInstall={plugins.install}
            onEnable={plugins.enable}
            onDisable={plugins.disable}
            onUninstall={plugins.uninstall}
            onClearError={plugins.clearError}
          />
        )}
      </main>

      <button
        type="button"
        className={`inspector-scrim ${activeView === "chat" && inspectorOpen ? "inspector-scrim--open" : ""}`}
        onClick={() => setInspectorOpen(false)}
        aria-label="关闭运行 Inspector"
        aria-hidden={activeView !== "chat" || !inspectorOpen}
        tabIndex={activeView === "chat" && inspectorOpen ? 0 : -1}
      />

      <Inspector
        open={activeView === "chat" && inspectorOpen}
        run={workspace.selectedRun}
        runs={workspace.runs}
        selectedRunId={workspace.selectedRunId}
        onSelectRun={workspace.selectRun}
        onDownloadArtifact={workspace.downloadArtifact}
        onReconcileToolIntent={workspace.reconcileToolIntent}
        onClose={() => setInspectorOpen(false)}
      />

      {workspace.error && (
        <div className="error-toast" role="alert">
          <AlertCircle size={16} />
          <span>{workspace.error}</span>
          <button type="button" onClick={workspace.clearError} aria-label="关闭提示">
            <X size={14} />
          </button>
        </div>
      )}
    </div>
  );
}
