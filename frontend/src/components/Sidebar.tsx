import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Check,
  ChevronRight,
  Ellipsis,
  Folder,
  FolderOpen,
  FolderPlus,
  PanelLeftClose,
  Pencil,
  Plus,
  Puzzle,
  RefreshCw,
  Search,
  SquarePen,
  Trash2,
  X,
} from "lucide-react";
import type { AgentThread, AppView, ConnectionState, Project, RuntimeStatus } from "../types";
import { cn, projectStatusLabel } from "../utils";
import { BrandMark } from "./BrandMark";

interface SidebarProps {
  threads: AgentThread[];
  projects?: Project[];
  activeThreadId: string | null;
  activeProjectId?: string | null;
  projectAction?: string | null;
  connection: ConnectionState;
  runtime: RuntimeStatus;
  mobileOpen: boolean;
  activeView?: AppView;
  onCloseMobile: () => void;
  onSelect: (threadId: string) => void;
  onCreate: () => void;
  onRename: (threadId: string, title: string) => void;
  onDelete: (threadId: string) => void;
  onSelectProject?: (projectId: string) => void;
  onOpenProject?: () => void;
  onCreateProjectThread?: (projectId: string) => void;
  onRescanProject?: (projectId: string) => void;
  onRevealProject?: (projectId: string) => void;
  onRelocateProject?: (projectId: string) => void;
  onRenameProject?: (projectId: string, displayName: string) => void;
  onArchiveProject?: (projectId: string) => void;
  onOpenPlugins?: () => void;
  onRefreshRuntime?: () => void;
}

type MenuTarget = { kind: "thread" | "project"; id: string };

export function Sidebar({
  threads,
  projects = [],
  activeThreadId,
  activeProjectId = null,
  projectAction = null,
  connection,
  runtime,
  mobileOpen,
  activeView = "chat",
  onCloseMobile,
  onSelect,
  onCreate,
  onRename,
  onDelete,
  onSelectProject,
  onOpenProject,
  onCreateProjectThread,
  onRescanProject,
  onRevealProject,
  onRelocateProject,
  onRenameProject,
  onArchiveProject,
  onOpenPlugins,
  onRefreshRuntime,
}: SidebarProps) {
  const [query, setQuery] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [projectsSectionExpanded, setProjectsSectionExpanded] = useState(true);
  const [recentSectionExpanded, setRecentSectionExpanded] = useState(true);
  const [expandedProjectIds, setExpandedProjectIds] = useState<Set<string>>(() => new Set(projects.map((project) => project.id)));
  const [menuTarget, setMenuTarget] = useState<MenuTarget | null>(null);
  const [menuPosition, setMenuPosition] = useState<{ top: number; left: number } | null>(null);
  const [editingThreadId, setEditingThreadId] = useState<string | null>(null);
  const [editingProjectId, setEditingProjectId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const [deleteCandidate, setDeleteCandidate] = useState<AgentThread | null>(null);
  const [mobileViewport, setMobileViewport] = useState(() => {
    if (typeof window === "undefined") return false;
    return window.matchMedia?.("(max-width: 860px)").matches ?? window.innerWidth <= 860;
  });
  const knownProjectIdsRef = useRef<Set<string>>(new Set(projects.map((project) => project.id)));
  const sidebarRef = useRef<HTMLElement>(null);
  const mobileCloseRef = useRef<HTMLButtonElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuTriggerRef = useRef<HTMLButtonElement | null>(null);
  const deleteDialogRef = useRef<HTMLElement>(null);
  const deletePreviousFocusRef = useRef<HTMLElement | null>(null);
  const mobilePreviousFocusRef = useRef<HTMLElement | null>(null);
  const onCloseMobileRef = useRef(onCloseMobile);
  onCloseMobileRef.current = onCloseMobile;

  useEffect(() => {
    setExpandedProjectIds((current) => {
      const next = new Set(current);
      let changed = false;
      for (const project of projects) {
        if (!knownProjectIdsRef.current.has(project.id)) {
          knownProjectIdsRef.current.add(project.id);
          next.add(project.id);
          changed = true;
        }
      }
      for (const knownId of [...knownProjectIdsRef.current]) {
        if (!projects.some((project) => project.id === knownId)) knownProjectIdsRef.current.delete(knownId);
      }
      if (activeProjectId && !next.has(activeProjectId)) {
        next.add(activeProjectId);
        changed = true;
      }
      return changed ? next : current;
    });
  }, [activeProjectId, projects]);

  useEffect(() => {
    if (!window.matchMedia) return undefined;
    const media = window.matchMedia("(max-width: 860px)");
    const update = () => setMobileViewport(media.matches);
    update();
    media.addEventListener?.("change", update);
    return () => media.removeEventListener?.("change", update);
  }, []);

  useEffect(() => {
    if (!searchOpen) return undefined;
    const timer = window.setTimeout(() => searchInputRef.current?.focus(), 0);
    return () => window.clearTimeout(timer);
  }, [searchOpen]);

  useEffect(() => {
    if (!menuTarget) return undefined;
    const closeMenu = () => {
      setMenuTarget(null);
      setMenuPosition(null);
    };
    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Node)) return;
      if (menuRef.current?.contains(target) || menuTriggerRef.current?.contains(target)) return;
      closeMenu();
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      closeMenu();
      window.setTimeout(() => menuTriggerRef.current?.focus(), 0);
    };
    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    window.addEventListener("resize", closeMenu);
    window.addEventListener("scroll", closeMenu, true);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("resize", closeMenu);
      window.removeEventListener("scroll", closeMenu, true);
    };
  }, [menuTarget]);

  useEffect(() => {
    if (!mobileOpen) return undefined;
    mobilePreviousFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const focusTimer = window.setTimeout(() => mobileCloseRef.current?.focus(), 0);
    const handleKeyDown = (event: KeyboardEvent) => {
      if (menuRef.current || deleteDialogRef.current) return;
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseMobileRef.current();
        return;
      }
      if (event.key !== "Tab") return;
      const focusable = Array.from(
        sidebarRef.current?.querySelectorAll<HTMLElement>(
          "button:not([disabled]), input:not([disabled]), [href], [tabindex]:not([tabindex='-1'])",
        ) || [],
      ).filter((element) => element.offsetParent !== null || element === document.activeElement);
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
      if (mobilePreviousFocusRef.current && document.contains(mobilePreviousFocusRef.current)) {
        mobilePreviousFocusRef.current.focus();
      }
    };
  }, [mobileOpen]);

  useEffect(() => {
    if (!deleteCandidate) return undefined;
    if (document.activeElement instanceof HTMLElement && document.activeElement !== document.body) {
      deletePreviousFocusRef.current = document.activeElement;
    }
    const focusTimer = window.setTimeout(() => {
      deleteDialogRef.current?.querySelector<HTMLButtonElement>("button")?.focus();
    }, 0);
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setDeleteCandidate(null);
        return;
      }
      if (event.key !== "Tab") return;
      const focusable = Array.from(
        deleteDialogRef.current?.querySelectorAll<HTMLElement>("button:not([disabled]), [href], input:not([disabled])") || [],
      );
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
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.clearTimeout(focusTimer);
      window.removeEventListener("keydown", handleKeyDown);
      if (deletePreviousFocusRef.current && document.contains(deletePreviousFocusRef.current)) {
        deletePreviousFocusRef.current.focus();
      }
    };
  }, [deleteCandidate]);

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const liveProjects = projects.filter((project) => !project.archived);
    const projectGroups = liveProjects.flatMap((project) => {
      const projectThreads = threads.filter((thread) => thread.projectId === project.id);
      if (!needle) return [{ project, threads: projectThreads }];
      const projectMatches = `${project.displayName} ${project.folderName}`.toLowerCase().includes(needle);
      const childMatches = projectThreads.filter((thread) => (
        `${thread.title} ${thread.preview || ""}`.toLowerCase().includes(needle)
      ));
      return projectMatches || childMatches.length
        ? [{ project, threads: projectMatches ? projectThreads : childMatches }]
        : [];
    });
    const recent = threads.filter((thread) => !thread.projectId && (
      !needle || `${thread.title} ${thread.preview || ""}`.toLowerCase().includes(needle)
    ));
    return { projectGroups, recent };
  }, [projects, query, threads]);

  const closeMenu = () => {
    setMenuTarget(null);
    setMenuPosition(null);
  };

  const toggleMenu = (target: MenuTarget, trigger: HTMLButtonElement) => {
    if (menuTarget?.kind === target.kind && menuTarget.id === target.id) {
      closeMenu();
      return;
    }
    const rect = trigger.getBoundingClientRect();
    const menuWidth = target.kind === "project" ? 176 : 132;
    const menuHeight = target.kind === "project" ? 190 : 78;
    const viewportPadding = 8;
    const gap = 4;
    const opensAbove = rect.bottom + gap + menuHeight > window.innerHeight - viewportPadding;
    menuTriggerRef.current = trigger;
    setMenuPosition({
      top: opensAbove ? Math.max(viewportPadding, rect.top - menuHeight - gap) : rect.bottom + gap,
      left: Math.min(window.innerWidth - menuWidth - viewportPadding, Math.max(viewportPadding, rect.right - menuWidth)),
    });
    setMenuTarget(target);
  };

  const beginThreadRename = (thread: AgentThread) => {
    closeMenu();
    setEditingProjectId(null);
    setEditingThreadId(thread.id);
    setDraftTitle(thread.title);
  };

  const beginProjectRename = (project: Project) => {
    closeMenu();
    setEditingThreadId(null);
    setEditingProjectId(project.id);
    setDraftTitle(project.displayName);
  };

  const finishThreadRename = (threadId: string) => {
    const title = draftTitle.trim();
    if (title) onRename(threadId, title);
    setEditingThreadId(null);
  };

  const finishProjectRename = (projectId: string) => {
    const title = draftTitle.trim();
    if (title) onRenameProject?.(projectId, title);
    setEditingProjectId(null);
  };

  const selectThread = (threadId: string) => {
    onSelect(threadId);
    onCloseMobile();
  };

  const selectProject = (projectId: string) => {
    onSelectProject?.(projectId);
    onCloseMobile();
  };

  const createThread = () => {
    onCreate();
    onCloseMobile();
  };

  const createProjectThread = (projectId: string) => {
    onCreateProjectThread?.(projectId);
    onCloseMobile();
  };

  const toggleSearch = () => {
    setSearchOpen((current) => {
      if (current) setQuery("");
      return !current;
    });
  };

  const toggleProject = (projectId: string, expanded?: boolean) => {
    setExpandedProjectIds((current) => {
      const next = new Set(current);
      const shouldExpand = expanded ?? !next.has(projectId);
      if (shouldExpand) next.add(projectId);
      else next.delete(projectId);
      return next;
    });
  };

  const renderThread = (thread: AgentThread, nested = false) => {
    const active = thread.id === activeThreadId;
    const editing = editingThreadId === thread.id;
    return (
      <div className={cn("thread-row", nested && "thread-row--nested", active && "thread-row--active")} key={thread.id}>
        {editing ? (
          <form
            className="thread-rename"
            onSubmit={(event) => {
              event.preventDefault();
              finishThreadRename(thread.id);
            }}
          >
            <input
              autoFocus
              value={draftTitle}
              onChange={(event) => setDraftTitle(event.target.value)}
              onBlur={() => finishThreadRename(thread.id)}
              aria-label="任务名称"
            />
            <button type="submit" className="thread-rename__submit" aria-label="保存任务名称"><Check size={14} /></button>
          </form>
        ) : (
          <button
            type="button"
            className="thread-row__select"
            onClick={() => selectThread(thread.id)}
            aria-current={active ? "page" : undefined}
            title={thread.preview || thread.title}
          >
            <span className="thread-row__title">{thread.title}</span>
          </button>
        )}
        {!editing && (
          <div className="thread-row__actions">
            <button
              type="button"
              className="thread-more"
              onClick={(event) => toggleMenu({ kind: "thread", id: thread.id }, event.currentTarget)}
              aria-label={`管理 ${thread.title}`}
              aria-expanded={menuTarget?.kind === "thread" && menuTarget.id === thread.id}
              aria-haspopup="menu"
              aria-controls={menuTarget?.kind === "thread" && menuTarget.id === thread.id ? "sidebar-actions-menu" : undefined}
            >
              <Ellipsis size={16} />
            </button>
          </div>
        )}
      </div>
    );
  };

  const menuThread = menuTarget?.kind === "thread" ? threads.find((thread) => thread.id === menuTarget.id) : null;
  const menuProject = menuTarget?.kind === "project" ? projects.find((project) => project.id === menuTarget.id) : null;
  const menuProjectBusy = Boolean(menuProject && projectAction?.endsWith(menuProject.id));
  const searchActive = Boolean(query.trim());
  const projectsSectionVisible = projectsSectionExpanded || searchActive;
  const recentSectionVisible = recentSectionExpanded || searchActive;

  return (
    <aside
      ref={sidebarRef}
      id="task-sidebar"
      className={cn("sidebar", mobileOpen && "sidebar--mobile-open")}
      aria-label="任务侧栏"
      aria-hidden={!mobileOpen && mobileViewport}
    >
      <div className="sidebar__titlebar" aria-hidden="true">
        <span className="sidebar__titlebar-drag sidebar__titlebar-drag--left" />
        <span className="sidebar__titlebar-drag sidebar__titlebar-drag--right" />
      </div>
      <div className="sidebar__header">
        <div className="sidebar__brand">
          <BrandMark size="sm" />
          <div><strong>Veyrin</strong><span>Clarity, with a trail.</span></div>
        </div>
        <button ref={mobileCloseRef} type="button" className="icon-button sidebar__mobile-close" onClick={onCloseMobile} aria-label="关闭侧栏">
          <PanelLeftClose size={18} />
        </button>
      </div>

      <nav className="sidebar-primary" aria-label="任务操作">
        <button type="button" className="sidebar-primary__item" onClick={createThread}>
          <SquarePen size={17} /><span>新建任务</span><kbd>⌘ N</kbd>
        </button>
        <button
          type="button"
          className={cn("sidebar-primary__item", searchOpen && "is-active")}
          onClick={toggleSearch}
          aria-expanded={searchOpen}
          aria-controls="sidebar-thread-search"
        >
          <Search size={17} /><span>搜索任务</span>
        </button>
        <button
          type="button"
          className={cn("sidebar-primary__item", activeView === "plugins" && "is-active")}
          onClick={() => {
            onOpenPlugins?.();
            onCloseMobile();
          }}
          aria-current={activeView === "plugins" ? "page" : undefined}
        >
          <Puzzle size={17} /><span>插件</span>
        </button>
      </nav>

      <div id="sidebar-thread-search" className={cn("sidebar-search-shell", searchOpen && "is-open")} aria-hidden={!searchOpen}>
        <label className="sidebar-search">
          <Search size={15} aria-hidden="true" />
          <input
            ref={searchInputRef}
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索项目和任务"
            aria-label="搜索任务"
            tabIndex={searchOpen ? 0 : -1}
          />
          {query && <button onClick={() => setQuery("")} aria-label="清空搜索" type="button" tabIndex={searchOpen ? 0 : -1}><X size={13} /></button>}
        </label>
      </div>

      <div className="thread-list">
        <section className="project-group" aria-labelledby="sidebar-projects-title">
          <div className="sidebar-section-heading">
            <h2 id="sidebar-projects-title" aria-label="项目">
              <button
                type="button"
                className="sidebar-section-heading__toggle"
                onClick={() => setProjectsSectionExpanded((current) => !current)}
                aria-label={projectsSectionVisible ? "收起项目" : "展开项目"}
                aria-expanded={projectsSectionVisible}
                aria-controls="sidebar-projects-content"
              >
                <span>项目</span>
                <ChevronRight size={12} aria-hidden="true" />
              </button>
            </h2>
            <button
              type="button"
              className="sidebar-section-heading__action"
              onClick={onOpenProject}
              aria-label="打开项目文件夹"
              title="打开文件夹"
              disabled={projectAction === "open"}
            >
              {projectAction === "open" ? <RefreshCw className="is-spinning" size={14} /> : <FolderPlus size={14} />}
            </button>
          </div>

          {projectsSectionVisible && (
            <div id="sidebar-projects-content">
              {visible.projectGroups.map(({ project, threads: childThreads }) => {
                const expanded = expandedProjectIds.has(project.id);
                const visibleExpanded = expanded || searchActive;
                const active = activeProjectId === project.id;
                const editing = editingProjectId === project.id;
                return (
                  <div className="project-tree" key={project.id}>
                    <div className={cn("project-row", active && "project-row--active")}>
                      <button
                        type="button"
                        className="project-row__toggle"
                        onClick={() => toggleProject(project.id)}
                        aria-label={visibleExpanded ? `收起 ${project.displayName}` : `展开 ${project.displayName}`}
                        aria-expanded={visibleExpanded}
                      >
                        <ChevronRight size={14} />
                      </button>
                      {editing ? (
                        <form
                          className="project-rename"
                          onSubmit={(event) => {
                            event.preventDefault();
                            finishProjectRename(project.id);
                          }}
                        >
                          <input
                            autoFocus
                            value={draftTitle}
                            onChange={(event) => setDraftTitle(event.target.value)}
                            onBlur={() => finishProjectRename(project.id)}
                            aria-label="项目名称"
                          />
                        </form>
                      ) : (
                        <button
                          type="button"
                          className="project-row__select"
                          onClick={() => selectProject(project.id)}
                          onKeyDown={(event) => {
                            if (event.key === "ArrowRight") {
                              event.preventDefault();
                              toggleProject(project.id, true);
                            } else if (event.key === "ArrowLeft") {
                              event.preventDefault();
                              toggleProject(project.id, false);
                            }
                          }}
                          aria-current={activeView === "project" && active ? "page" : undefined}
                          title={`${project.rootPath}\n${projectStatusLabel(project.scanStatus)}`}
                        >
                          {visibleExpanded ? <FolderOpen size={16} /> : <Folder size={16} />}
                          <span className="project-row__copy">
                            <strong>{project.displayName}</strong>
                            <small>{project.folderName || projectStatusLabel(project.scanStatus)}</small>
                          </span>
                          <span className={cn("project-status-dot", `project-status-dot--${project.scanStatus}`)} aria-label={projectStatusLabel(project.scanStatus)} />
                        </button>
                      )}
                      {!editing && (
                        <button
                          type="button"
                          className="project-row__more"
                          onClick={(event) => toggleMenu({ kind: "project", id: project.id }, event.currentTarget)}
                          aria-label={`管理项目 ${project.displayName}`}
                          aria-expanded={menuTarget?.kind === "project" && menuTarget.id === project.id}
                          aria-haspopup="menu"
                        >
                          <Ellipsis size={15} />
                        </button>
                      )}
                    </div>
                    {visibleExpanded && (
                      <div className="project-thread-list" role="group" aria-label={`${project.displayName} 的任务`}>
                        {childThreads.map((thread) => renderThread(thread, true))}
                        {!childThreads.length && !query && (
                          <button type="button" className="project-thread-empty" onClick={() => createProjectThread(project.id)}>
                            <Plus size={13} /> 新建任务
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}

              {!visible.projectGroups.length && !query && (
                <button type="button" className="project-empty" onClick={onOpenProject} disabled={projectAction === "open"}>
                  <FolderPlus size={17} />
                  <span><strong>打开文件夹</strong><small>把数据文件夹作为一个项目</small></span>
                </button>
              )}
            </div>
          )}
        </section>

        {visible.recent.length > 0 && (
          <section className="thread-group thread-group--recent" aria-labelledby="sidebar-recent-title">
            <div className="sidebar-section-heading">
              <h2 id="sidebar-recent-title" aria-label="最近">
                <button
                  type="button"
                  className="sidebar-section-heading__toggle"
                  onClick={() => setRecentSectionExpanded((current) => !current)}
                  aria-label={recentSectionVisible ? "收起最近" : "展开最近"}
                  aria-expanded={recentSectionVisible}
                  aria-controls="sidebar-recent-content"
                >
                  <span>最近</span>
                  <ChevronRight size={12} aria-hidden="true" />
                </button>
              </h2>
            </div>
            {recentSectionVisible && (
              <div id="sidebar-recent-content">
                {visible.recent.map((thread) => renderThread(thread))}
              </div>
            )}
          </section>
        )}

        {!visible.projectGroups.length && !visible.recent.length && query && (
          <div className="thread-list__empty"><Search size={18} /><span>没有匹配的项目或任务</span></div>
        )}
      </div>

      <div className="sidebar__footer">
        <button className="runtime-card" type="button" onClick={onRefreshRuntime} title="重新检测 Agent 服务" aria-label="重新检测 Agent 服务">
          <span className={cn("connection-dot", `connection-dot--${connection}`)} />
          <span className="runtime-card__copy">
            <strong>{runtime.agentName}</strong>
            <small>
              {connection === "online"
                ? runtime.agentReady === false
                  ? `需配置 ${runtime.credentialEnv || "模型凭据"}`
                  : runtime.dispatcherReady === false
                    ? "调度器未就绪"
                    : runtime.model
                : runtime.status === "offline" ? "离线演示模式" : "服务连接中断"}
            </small>
          </span>
          <RefreshCw size={14} aria-hidden="true" />
        </button>
      </div>

      {(menuThread || menuProject) && menuPosition && typeof document !== "undefined" && createPortal(
        <div
          ref={menuRef}
          id="sidebar-actions-menu"
          className={cn("thread-menu", menuProject && "project-menu")}
          role="menu"
          aria-label={menuProject ? `管理项目 ${menuProject.displayName}` : `管理 ${menuThread!.title}`}
          style={menuPosition}
        >
          {menuThread ? (
            <>
              <button type="button" role="menuitem" onClick={() => beginThreadRename(menuThread)}><Pencil size={14} /> 重命名</button>
              <button
                type="button"
                role="menuitem"
                className="danger"
                onClick={() => {
                  deletePreviousFocusRef.current = menuTriggerRef.current;
                  closeMenu();
                  setDeleteCandidate(menuThread);
                }}
              >
                <Trash2 size={14} /> 删除
              </button>
            </>
          ) : menuProject ? (
            <>
              <button type="button" role="menuitem" disabled={menuProjectBusy} onClick={() => { closeMenu(); createProjectThread(menuProject.id); }}><SquarePen size={14} /> 新建任务</button>
              <button type="button" role="menuitem" disabled={menuProjectBusy || menuProject.scanStatus === "scanning"} onClick={() => { closeMenu(); onRescanProject?.(menuProject.id); }}><RefreshCw size={14} /> 重新扫描数据</button>
              <button type="button" role="menuitem" disabled={menuProjectBusy} onClick={() => { closeMenu(); onRevealProject?.(menuProject.id); }}><FolderOpen size={14} /> 在 Finder 中显示</button>
              {menuProject.scanStatus === "missing" && (
                <button type="button" role="menuitem" disabled={menuProjectBusy} onClick={() => { closeMenu(); onRelocateProject?.(menuProject.id); }}><FolderPlus size={14} /> 重新定位文件夹</button>
              )}
              <button type="button" role="menuitem" disabled={menuProjectBusy} onClick={() => beginProjectRename(menuProject)}><Pencil size={14} /> 重命名项目</button>
              <button type="button" role="menuitem" className="danger" disabled={menuProjectBusy} onClick={() => { closeMenu(); onArchiveProject?.(menuProject.id); }}><X size={14} /> 从侧栏移除</button>
            </>
          ) : null}
        </div>,
        document.body,
      )}

      {deleteCandidate && typeof document !== "undefined" && createPortal(
        <div className="confirm-scrim" role="presentation" onMouseDown={() => setDeleteCandidate(null)}>
          <section
            ref={deleteDialogRef}
            className="confirm-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-thread-title"
            aria-describedby="delete-thread-description"
            onMouseDown={(event) => event.stopPropagation()}
          >
            <div className="confirm-dialog__icon"><Trash2 size={18} /></div>
            <h2 id="delete-thread-title">删除这个任务？</h2>
            <p id="delete-thread-description">“{deleteCandidate.title}”及其运行记录、附件和产物都会被永久删除，无法恢复。</p>
            <div className="confirm-dialog__actions">
              <button className="button button--secondary" type="button" onClick={() => setDeleteCandidate(null)}>取消</button>
              <button
                className="button button--ghost-danger"
                type="button"
                onClick={() => {
                  onDelete(deleteCandidate.id);
                  setDeleteCandidate(null);
                }}
              >
                <Trash2 size={14} /> 永久删除
              </button>
            </div>
          </section>
        </div>,
        document.body,
      )}
    </aside>
  );
}
