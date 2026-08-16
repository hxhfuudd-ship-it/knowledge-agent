import type { ProjectScanStatus, RunStatus } from "./types";

export function cn(...values: Array<string | false | null | undefined>) {
  return values.filter(Boolean).join(" ");
}

export function formatRelativeTime(value: string, now = new Date()) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "刚刚";
  const seconds = Math.max(0, Math.round((now.getTime() - date.getTime()) / 1000));
  if (seconds < 60) return "刚刚";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days} 天前`;
  return new Intl.DateTimeFormat("zh-CN", { month: "short", day: "numeric" }).format(date);
}

export function formatDuration(durationMs?: number) {
  if (durationMs == null || Number.isNaN(durationMs)) return "—";
  if (durationMs < 1000) return `${Math.round(durationMs)} ms`;
  if (durationMs < 60_000) return `${(durationMs / 1000).toFixed(durationMs < 10_000 ? 1 : 0)} s`;
  return `${Math.floor(durationMs / 60_000)}m ${Math.round((durationMs % 60_000) / 1000)}s`;
}

export function formatFileSize(bytes?: number) {
  if (!bytes) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function formatCount(value: number) {
  return new Intl.NumberFormat("zh-CN", { notation: value >= 10_000 ? "compact" : "standard", maximumFractionDigits: 1 }).format(value);
}

export function projectStatusLabel(status?: ProjectScanStatus) {
  switch (status) {
    case "scanning":
      return "正在扫描";
    case "ready":
      return "已就绪";
    case "ready_with_warnings":
      return "已就绪，有警告";
    case "stale":
      return "数据有变更";
    case "empty":
      return "暂无数据表";
    case "missing":
      return "文件夹已移动";
    case "error":
      return "扫描失败";
    default:
      return "等待扫描";
  }
}

export function runStatusLabel(status?: RunStatus) {
  switch (status) {
    case "queued":
      return "等待执行";
    case "running":
      return "正在运行";
    case "waiting_approval":
      return "等待确认";
    case "completed":
      return "运行完成";
    case "failed":
      return "运行失败";
    case "cancelled":
      return "已停止";
    default:
      return "准备就绪";
  }
}

export function titleFromPrompt(prompt: string) {
  const compact = prompt.replace(/\s+/g, " ").trim();
  return compact.length > 26 ? `${compact.slice(0, 26)}…` : compact || "新任务";
}

export function safeJson(value: unknown) {
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

export function getErrorMessage(error: unknown) {
  if (error instanceof Error) return error.message;
  return typeof error === "string" ? error : "发生未知错误";
}

/**
 * Turn provider/library errors into copy that helps a person recover.
 * Keep the original string available to the caller for diagnostics; this is
 * only the user-facing summary shown in the conversation and run cards.
 */
export function humanizeAgentError(value?: string) {
  const raw = value?.trim() || "";
  const normalized = raw.toLowerCase();
  if (!raw) return "Agent 运行失败，请重试。";
  if (/connection error|connection refused|econn|network|fetch failed|dns|timed out|timeout|模型(?:服务)?连接失败|无法连接模型|模型连接中断/.test(normalized)) {
    return "模型连接失败，请检查网络、代理和模型服务地址后重试。";
  }
  if (/401|403|authentication|unauthorized|invalid api key|api key|凭据|密钥/.test(normalized)) {
    return "模型凭据无效，请检查 .env 中的 API Key 和 provider 配置。";
  }
  if (/429|rate limit|too many requests|限流|频率/.test(normalized)) {
    return "模型服务暂时限流，请稍等片刻后重试。";
  }
  if (/404|model.*not found|模型.*不存在|找不到模型/.test(normalized)) {
    return "模型或接口地址不存在，请检查模型名称和 Base URL。";
  }
  if (/content.?filter|moderation|safety/.test(normalized)) {
    return "模型服务拒绝了这次请求，请调整任务内容后重试。";
  }
  if (/cancel(?:led|ed)?\s+by\s+(?:the\s+)?user|用户(?:主动)?取消|本次运行已取消/.test(normalized)) {
    return "本次运行已由你停止。你可以修改任务后重新发送，或直接重试本次运行。";
  }
  return raw;
}

export function formatThreadPreview(value?: string) {
  const raw = value?.trim() || "";
  if (!raw) return "";
  const explicitFailure = /^(?:运行失败|任务失败|任务未启动|agent\s*(?:运行)?失败|litellm\.|openai(?:exception)?\b|error\s*[:：])/i.test(raw);
  if (explicitFailure) return humanizeAgentError(raw);
  const firstLine = raw.split(/\r?\n/).find((line) => line.trim()) || raw;
  return firstLine
    .replace(/\[([^\]]+)\]\([^\)]+\)/g, "$1")
    .replace(/[*`>#]/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

export function hasTechnicalErrorDetail(value?: string) {
  const raw = value?.trim() || "";
  if (/cancel(?:led|ed)?\s+by\s+(?:the\s+)?user|用户(?:主动)?取消|本次运行已取消/.test(raw.toLowerCase())) {
    return false;
  }
  return Boolean(raw && humanizeAgentError(raw) !== raw);
}

export function safeExternalHref(value?: string) {
  const href = value?.trim();
  return href && /^https?:\/\//i.test(href) ? href : undefined;
}

export function safeArtifactHref(value?: string) {
  const href = value?.trim();
  if (!href) return undefined;
  if (/^https?:\/\//i.test(href) || href.startsWith("blob:")) return href;
  return /^\/(?!\/)/.test(href) ? href : undefined;
}
