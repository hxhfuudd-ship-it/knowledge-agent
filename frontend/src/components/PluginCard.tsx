import { Blocks, Check, ChevronRight } from "lucide-react";
import type { PluginSummary } from "../types";

interface PluginCardProps {
  plugin: PluginSummary;
  onOpen: (plugin: PluginSummary) => void;
}

function initials(plugin: PluginSummary) {
  return plugin.displayName.trim().slice(0, 2).toUpperCase() || "P";
}

export function PluginCard({ plugin, onOpen }: PluginCardProps) {
  return (
    <button
      type="button"
      className="plugin-card"
      onClick={() => onOpen(plugin)}
      aria-label={`查看插件 ${plugin.displayName}`}
    >
      <span className="plugin-card__icon" aria-hidden="true">
        <span>{initials(plugin)}</span>
      </span>
      <span className="plugin-card__content">
        <span className="plugin-card__title-row">
          <strong>{plugin.displayName}</strong>
          {plugin.installed && (
            <span className="plugin-card__installed">
              <Check size={12} /> 已安装
            </span>
          )}
        </span>
        <span className="plugin-card__description">
          {plugin.shortDescription || plugin.description}
        </span>
        <span className="plugin-card__meta">
          <span>{plugin.skillCount} 个 Skills</span>
          <span>{plugin.builtIn ? "内置" : plugin.marketplace || "个人"}</span>
        </span>
      </span>
      <span className="plugin-card__chevron" aria-hidden="true">
        {plugin.enabled ? <Blocks size={15} /> : <ChevronRight size={16} />}
      </span>
    </button>
  );
}
