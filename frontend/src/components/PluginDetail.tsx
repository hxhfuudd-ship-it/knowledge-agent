import {
  ArrowLeft,
  Blocks,
  CheckCircle2,
  LoaderCircle,
  Power,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import type { PluginSummary } from "../types";

interface PluginDetailProps {
  plugin: PluginSummary | null;
  loading: boolean;
  busyKey: string | null;
  onClose: () => void;
  onEnable: (plugin: PluginSummary) => Promise<void>;
  onDisable: (plugin: PluginSummary) => Promise<void>;
  onUninstall: (plugin: PluginSummary) => Promise<void>;
}

export function PluginDetail({
  plugin,
  loading,
  busyKey,
  onClose,
  onEnable,
  onDisable,
  onUninstall,
}: PluginDetailProps) {
  if (!plugin) return null;
  const mutating = Boolean(busyKey?.startsWith(`${plugin.name}:`));

  return (
    <div className="plugin-detail-scrim" role="presentation" onMouseDown={onClose}>
      <article
        className="plugin-detail"
        role="dialog"
        aria-modal="true"
        aria-labelledby="plugin-detail-title"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header className="plugin-detail__header">
          <button type="button" className="icon-button plugin-detail__back" onClick={onClose} aria-label="返回插件列表">
            <ArrowLeft size={18} />
          </button>
          <span>插件详情</span>
          <button type="button" className="icon-button" onClick={onClose} aria-label="关闭插件详情">
            <X size={18} />
          </button>
        </header>

        <div className="plugin-detail__body">
          <div className="plugin-detail__hero">
            <span className="plugin-detail__icon" aria-hidden="true">
              {plugin.displayName.trim().slice(0, 2).toUpperCase() || "P"}
            </span>
            <div>
              <div className="plugin-detail__eyebrow">
                {plugin.builtIn ? "Veyrin 内置" : plugin.marketplace || "个人插件"}
              </div>
              <h2 id="plugin-detail-title">{plugin.displayName}</h2>
              <p>{plugin.description}</p>
            </div>
          </div>

          <dl className="plugin-detail__facts">
            <div><dt>名称</dt><dd>{plugin.name}</dd></div>
            <div><dt>版本</dt><dd>{plugin.version}</dd></div>
            <div><dt>开发者</dt><dd>{plugin.developer || "未声明"}</dd></div>
            <div><dt>状态</dt><dd>{plugin.enabled ? "已启用" : "已停用"}</dd></div>
          </dl>

          <section className="plugin-detail__section">
            <div className="plugin-detail__section-title">
              <Blocks size={16} />
              <h3>包含的 Skills</h3>
              <span>{plugin.skills?.length ?? plugin.skillCount}</span>
            </div>
            {loading ? (
              <div className="plugin-detail__loading"><LoaderCircle className="spin" size={18} /> 正在读取插件内容</div>
            ) : plugin.skills?.length ? (
              <div className="plugin-skill-list">
                {plugin.skills.map((skill) => (
                  <div className="plugin-skill" key={skill.name}>
                    <span className="plugin-skill__icon"><Wrench size={15} /></span>
                    <div>
                      <strong>{skill.displayName}</strong>
                      <code>{skill.name}</code>
                      <p>{skill.shortDescription || skill.description}</p>
                      {!!skill.allowedTools?.length && (
                        <span className="plugin-skill__tools">工具：{skill.allowedTools.join("、")}</span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="plugin-detail__empty">这个插件没有声明可加载的 Skill。</div>
            )}
          </section>
        </div>

        <footer className="plugin-detail__actions">
          <span className="plugin-detail__status">
            <CheckCircle2 size={14} />
            {plugin.enabled ? "新任务可以自动使用此插件中的 Skills" : "新任务不会加载此插件"}
          </span>
          <div>
            {plugin.uninstallable && (
              <button
                type="button"
                className="button button--ghost-danger"
                disabled={mutating}
                onClick={() => void onUninstall(plugin)}
              >
                <Trash2 size={14} /> 卸载
              </button>
            )}
            <button
              type="button"
              className={plugin.enabled ? "button button--secondary" : "button button--primary"}
              disabled={mutating}
              onClick={() => void (plugin.enabled ? onDisable(plugin) : onEnable(plugin))}
            >
              {mutating ? <LoaderCircle className="spin" size={14} /> : <Power size={14} />}
              {plugin.enabled ? "停用" : "启用"}
            </button>
          </div>
        </footer>
      </article>
    </div>
  );
}
