import { useMemo, useRef, useState } from "react";
import {
  Archive,
  ChevronDown,
  FolderOpen,
  Github,
  LoaderCircle,
  Plus,
  RefreshCw,
  Search,
  Settings2,
  X,
} from "lucide-react";
import type { PluginMarketplace, PluginSummary } from "../types";
import { cn } from "../utils";
import { PluginCard } from "./PluginCard";
import { PluginDetail } from "./PluginDetail";

interface PluginCenterProps {
  plugins: PluginSummary[];
  marketplaces: PluginMarketplace[];
  selectedPlugin: PluginSummary | null;
  loading: boolean;
  detailLoading: boolean;
  busyKey: string | null;
  error: string | null;
  onRefresh: () => Promise<void>;
  onSelect: (plugin: PluginSummary) => Promise<void>;
  onCloseDetail: () => void;
  onInstall: (source: string) => Promise<void>;
  onEnable: (plugin: PluginSummary) => Promise<void>;
  onDisable: (plugin: PluginSummary) => Promise<void>;
  onUninstall: (plugin: PluginSummary) => Promise<void>;
  onClearError: () => void;
}

type CatalogTab = "personal" | "public";

export function PluginCenter({
  plugins,
  marketplaces,
  selectedPlugin,
  loading,
  detailLoading,
  busyKey,
  error,
  onRefresh,
  onSelect,
  onCloseDetail,
  onInstall,
  onEnable,
  onDisable,
  onUninstall,
  onClearError,
}: PluginCenterProps) {
  const [query, setQuery] = useState("");
  const [tab, setTab] = useState<CatalogTab>("personal");
  const [addOpen, setAddOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [source, setSource] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  const installed = useMemo(() => plugins.filter((plugin) => plugin.installed), [plugins]);
  const filtered = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    if (tab === "public") return [];
    return plugins.filter((plugin) => {
      if (!needle) return true;
      return [
        plugin.name,
        plugin.displayName,
        plugin.description,
        plugin.shortDescription,
        plugin.category,
        plugin.developer,
        ...(plugin.skills?.map((skill) => `${skill.name} ${skill.displayName}`) || []),
      ].filter(Boolean).join(" ").toLocaleLowerCase().includes(needle);
    });
  }, [plugins, query, tab]);

  const chooseLocal = async (kind: "directory" | "zip") => {
    const picked = await window.knowledgeAgentDesktop?.selectPluginSource?.(kind);
    if (!picked) return;
    setSource(picked);
    await onInstall(picked);
    setAddOpen(false);
    setSource("");
  };

  const submitSource = async () => {
    const value = source.trim();
    if (!value) {
      inputRef.current?.focus();
      return;
    }
    await onInstall(value);
    setAddOpen(false);
    setSource("");
  };

  return (
    <section className="plugin-center" aria-label="插件中心">
      <header className="plugin-center__topbar">
        <h1>Plugins</h1>
        <div className="plugin-center__actions">
          <button type="button" className="plugin-toolbar-button" onClick={() => void onRefresh()} disabled={loading}>
            <RefreshCw className={cn(loading && "spin")} size={15} />
            <span>刷新</span>
          </button>
          <button type="button" className="plugin-toolbar-button" onClick={() => setSettingsOpen(true)}>
            <Settings2 size={15} />
            <span>设置</span>
          </button>
          <button type="button" className="plugin-toolbar-button plugin-toolbar-button--primary" onClick={() => setAddOpen(true)}>
            <Plus size={15} />
            <span>添加</span>
            <ChevronDown size={13} />
          </button>
        </div>
      </header>

      <div className="plugin-center__scroll">
        <div className="plugin-center__content">
          <div className="plugin-center__intro">
            <p>为 Veyrin 添加可自动使用的能力</p>
            <label className="plugin-search">
              <Search size={17} aria-hidden="true" />
              <input
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="搜索插件"
                aria-label="搜索插件"
              />
              {query && (
                <button type="button" onClick={() => setQuery("")} aria-label="清空插件搜索">
                  <X size={14} />
                </button>
              )}
            </label>
          </div>

          <section className="installed-plugins" aria-labelledby="installed-plugins-title">
            <div className="plugin-section-heading">
              <h2 id="installed-plugins-title">已安装</h2>
              <span>{installed.length}</span>
            </div>
            {installed.length ? (
              <div className="installed-plugin-strip">
                {installed.map((plugin) => (
                  <button type="button" key={plugin.id} onClick={() => void onSelect(plugin)} aria-label={`查看 ${plugin.displayName}`}>
                    <span>{plugin.displayName.trim().slice(0, 2).toUpperCase() || "P"}</span>
                    <small>{plugin.displayName}</small>
                    <i className={cn("installed-plugin-strip__state", plugin.enabled && "is-enabled")} aria-hidden="true" />
                  </button>
                ))}
              </div>
            ) : (
              <div className="plugin-empty plugin-empty--compact">还没有已安装的插件。</div>
            )}
          </section>

          <div className="plugin-catalog-tabs" role="tablist" aria-label="插件来源">
            <button type="button" role="tab" aria-selected={tab === "public"} onClick={() => setTab("public")}>公开</button>
            <button type="button" role="tab" aria-selected={tab === "personal"} onClick={() => setTab("personal")}>个人</button>
          </div>

          <section className="plugin-catalog" aria-live="polite">
            <div className="plugin-section-heading">
              <div>
                <h2>{tab === "public" ? "公开插件" : "你的插件"}</h2>
                <p>{tab === "public" ? "来自已添加 Marketplace 的插件" : "内置与自行导入的插件"}</p>
              </div>
              {loading && <LoaderCircle className="spin" size={17} aria-label="正在加载插件" />}
            </div>
            {filtered.length ? (
              <div className="plugin-grid">
                {filtered.map((plugin) => <PluginCard key={plugin.id} plugin={plugin} onOpen={(item) => void onSelect(item)} />)}
              </div>
            ) : (
              <div className="plugin-empty">
                {query ? (
                  <><Search size={20} /><strong>没有匹配的插件</strong><span>换个名称或 Skill 再试试。</span></>
                ) : tab === "public" ? (
                  <><Archive size={20} /><strong>还没有公开 Marketplace</strong><span>点击右上角“添加”，可以导入兼容的 GitHub Plugin。</span></>
                ) : (
                  <><Archive size={20} /><strong>还没有个人插件</strong><span>导入本地目录、ZIP 或兼容的 GitHub 仓库。</span></>
                )}
              </div>
            )}
          </section>
        </div>
      </div>

      <PluginDetail
        plugin={selectedPlugin}
        loading={detailLoading}
        busyKey={busyKey}
        onClose={onCloseDetail}
        onEnable={onEnable}
        onDisable={onDisable}
        onUninstall={onUninstall}
      />

      {addOpen && (
        <div className="plugin-modal-scrim" role="presentation" onMouseDown={() => setAddOpen(false)}>
          <section className="plugin-modal" role="dialog" aria-modal="true" aria-labelledby="add-plugin-title" onMouseDown={(event) => event.stopPropagation()}>
            <header><div><h2 id="add-plugin-title">添加 Plugin</h2><p>导入包含 .codex-plugin/plugin.json 的兼容插件。</p></div><button type="button" className="icon-button" onClick={() => setAddOpen(false)} aria-label="关闭添加插件"><X size={18} /></button></header>
            <div className="plugin-source-options">
              <button type="button" onClick={() => inputRef.current?.focus()}><Github size={18} /><span><strong>GitHub 仓库</strong><small>粘贴公开仓库 URL</small></span></button>
              <button type="button" onClick={() => void chooseLocal("directory")} disabled={!window.knowledgeAgentDesktop?.selectPluginSource}><FolderOpen size={18} /><span><strong>本地目录</strong><small>选择一个 Plugin 文件夹</small></span></button>
              <button type="button" onClick={() => void chooseLocal("zip")} disabled={!window.knowledgeAgentDesktop?.selectPluginSource}><Archive size={18} /><span><strong>ZIP 文件</strong><small>导入一个打包的 Plugin</small></span></button>
            </div>
            <label className="plugin-source-input">
              <span>GitHub URL 或本地路径</span>
              <input ref={inputRef} value={source} onChange={(event) => setSource(event.target.value)} placeholder="https://github.com/owner/plugin 或 /path/to/plugin" onKeyDown={(event) => { if (event.key === "Enter") void submitSource(); }} />
            </label>
            <footer><button type="button" className="button button--secondary" onClick={() => setAddOpen(false)}>取消</button><button type="button" className="button button--primary" disabled={!source.trim() || busyKey === "install"} onClick={() => void submitSource()}>{busyKey === "install" && <LoaderCircle className="spin" size={14} />}导入</button></footer>
          </section>
        </div>
      )}

      {settingsOpen && (
        <div className="plugin-modal-scrim" role="presentation" onMouseDown={() => setSettingsOpen(false)}>
          <section className="plugin-modal" role="dialog" aria-modal="true" aria-labelledby="plugin-settings-title" onMouseDown={(event) => event.stopPropagation()}>
            <header><div><h2 id="plugin-settings-title">Plugin 设置</h2><p>查看已配置的 Marketplace 来源。</p></div><button type="button" className="icon-button" onClick={() => setSettingsOpen(false)} aria-label="关闭插件设置"><X size={18} /></button></header>
            {marketplaces.length ? <div className="marketplace-list">{marketplaces.map((marketplace) => <div key={marketplace.name}><span><strong>{marketplace.displayName}</strong><small>{marketplace.source}</small></span><em>{marketplace.enabled ? "已启用" : "已停用"}</em></div>)}</div> : <div className="plugin-empty plugin-empty--modal"><Settings2 size={20} /><strong>暂无 Marketplace</strong><span>当前只展示真实的内置和个人插件，不会填充演示卡片。</span></div>}
            <footer><button type="button" className="button button--primary" onClick={() => setSettingsOpen(false)}>完成</button></footer>
          </section>
        </div>
      )}

      {error && (
        <div className="plugin-inline-error" role="alert">
          <span>{error}</span><button type="button" onClick={onClearError} aria-label="关闭插件错误"><X size={14} /></button>
        </div>
      )}
    </section>
  );
}
