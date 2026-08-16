import { useEffect, useRef, useState } from "react";
import {
  ArrowUp,
  FileText,
  LoaderCircle,
  Paperclip,
  ShieldCheck,
  Square,
  X,
} from "lucide-react";
import type { AgentRun, AttachmentInput, ComposerSubmit } from "../types";
import { cn, formatFileSize } from "../utils";

type ComposerPanel = "safety" | null;

const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024;
const MAX_TOTAL_ATTACHMENT_BYTES = 25 * 1024 * 1024;
const MAX_ATTACHMENTS = 6;
const ALLOWED_ATTACHMENT_SUFFIXES = new Set([".csv", ".json", ".md", ".pdf", ".txt"]);

interface ComposerProps {
  activeRun: AgentRun | null;
  runtimeReady?: boolean;
  runtimeSetupHint?: string;
  onSubmit: (input: ComposerSubmit) => void;
  onStop: (runId: string) => void;
}

export function Composer({ activeRun, runtimeReady = true, runtimeSetupHint, onSubmit, onStop }: ComposerProps) {
  const [value, setValue] = useState("");
  const [attachments, setAttachments] = useState<AttachmentInput[]>([]);
  const [focused, setFocused] = useState(false);
  const [panel, setPanel] = useState<ComposerPanel>(null);
  const [attachmentError, setAttachmentError] = useState<string | null>(null);
  const textAreaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const safetyButtonRef = useRef<HTMLButtonElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const composingRef = useRef(false);
  const unavailable = !activeRun && !runtimeReady;

  useEffect(() => {
    const textArea = textAreaRef.current;
    if (!textArea) return;
    textArea.style.height = "0px";
    textArea.style.height = `${Math.min(Math.max(textArea.scrollHeight, 28), 180)}px`;
  }, [value]);

  useEffect(() => {
    const focusComposer = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        textAreaRef.current?.focus();
      }
    };
    window.addEventListener("keydown", focusComposer);
    return () => window.removeEventListener("keydown", focusComposer);
  }, []);

  useEffect(() => {
    if (!panel) return undefined;
    const trigger = safetyButtonRef.current;
    const focusTimer = window.setTimeout(() => {
      popoverRef.current?.querySelector<HTMLButtonElement>("button")?.focus();
    }, 0);
    const closePanel = () => {
      setPanel(null);
      window.setTimeout(() => trigger?.focus(), 0);
    };
    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Node)) return;
      if (popoverRef.current?.contains(target) || trigger?.contains(target)) return;
      setPanel(null);
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      closePanel();
    };
    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [panel]);

  const submit = () => {
    const content = value.trim();
    if (!content || activeRun) return;
    onSubmit({ content, attachments });
    setValue("");
    setAttachments([]);
    setAttachmentError(null);
  };

  const onFiles = (files: FileList | null) => {
    if (!files) return;
    const selected = Array.from(files);
    let nextError: string | null = null;
    setAttachments((current) => {
      const next = [...current];
      for (const file of selected) {
        const suffix = file.name.includes(".") ? `.${file.name.split(".").pop()!.toLowerCase()}` : "";
        const id = `${file.name}-${file.lastModified}-${file.size}`;
        if (!ALLOWED_ATTACHMENT_SUFFIXES.has(suffix)) {
          nextError ||= `${file.name} 不是支持的文件类型`;
          continue;
        }
        if (!file.size) {
          nextError ||= `${file.name} 是空文件`;
          continue;
        }
        if (file.size > MAX_ATTACHMENT_BYTES) {
          nextError ||= `${file.name} 超过 10 MB`;
          continue;
        }
        if (next.some((item) => item.id === id)) continue;
        if (next.length >= MAX_ATTACHMENTS) {
          nextError ||= "每条任务最多添加 6 个文件";
          continue;
        }
        if (next.reduce((total, item) => total + item.size, 0) + file.size > MAX_TOTAL_ATTACHMENT_BYTES) {
          nextError ||= "附件总大小不能超过 25 MB";
          continue;
        }
        next.push({ id, file, name: file.name, size: file.size });
      }
      return next;
    });
    setAttachmentError(nextError);
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  return (
    <div className="composer-wrap">
      <div className={cn("composer", focused && "composer--focused", activeRun && "composer--running")}>
        {attachments.length > 0 && (
          <div className="composer-files">
            {attachments.map((attachment) => (
              <div className="composer-file" key={attachment.id}>
                <span>
                  <FileText size={15} />
                </span>
                <div>
                  <strong>{attachment.name}</strong>
                  <small>{formatFileSize(attachment.size)}</small>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setAttachments((current) => current.filter((item) => item.id !== attachment.id));
                    setAttachmentError(null);
                  }}
                  aria-label={`移除 ${attachment.name}`}
                >
                  <X size={13} />
                </button>
              </div>
            ))}
          </div>
        )}

        <textarea
          ref={textAreaRef}
          value={value}
          rows={1}
          placeholder={activeRun ? "Agent 正在运行，可以先停止当前任务…" : unavailable ? runtimeSetupHint || "配置模型凭据后即可运行…" : "给 Veyrin 一个任务…"}
          disabled={Boolean(activeRun) || unavailable}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          onCompositionStart={() => (composingRef.current = true)}
          onCompositionEnd={() => (composingRef.current = false)}
          onChange={(event) => setValue(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !composingRef.current) {
              event.preventDefault();
              submit();
            }
          }}
          aria-label="任务输入"
        />

        {panel === "safety" && (
          <div ref={popoverRef} id="composer-safety-info" className="composer-popover composer-popover--safety" role="dialog" aria-label="审批保护说明">
            <div className="composer-safety-info__icon"><ShieldCheck size={17} /></div>
            <strong>审批保护已开启</strong>
            <p>读取和检索可自动执行；运行本地代码、导入数据等高风险操作会暂停，并在执行前要求你确认。</p>
            <button
              type="button"
              onClick={() => {
                setPanel(null);
                window.setTimeout(() => safetyButtonRef.current?.focus(), 0);
              }}
            >
              知道了
            </button>
          </div>
        )}

        <div className="composer__toolbar">
          <div className="composer__tools">
            <input
              ref={fileInputRef}
              hidden
              multiple
              type="file"
              accept=".csv,.txt,.md,.pdf,.json"
              onChange={(event) => onFiles(event.target.files)}
            />
            <button
              type="button"
              className="composer-tool"
              onClick={() => fileInputRef.current?.click()}
              disabled={Boolean(activeRun) || unavailable}
              title="添加上下文文件"
              aria-label="添加上下文文件"
            >
              <Paperclip size={16} />
            </button>
            <button
              ref={safetyButtonRef}
              type="button"
              className={cn("composer-safety", panel === "safety" && "is-active")}
              onClick={() => setPanel((current) => current === "safety" ? null : "safety")}
              aria-label="查看审批保护说明"
              aria-expanded={panel === "safety"}
              aria-controls="composer-safety-info"
            >
              <ShieldCheck size={13} /> <span>审批保护</span>
            </button>
          </div>
          {activeRun ? (
            <button type="button" className="composer-submit composer-submit--stop" onClick={() => onStop(activeRun.id)} aria-label="停止运行">
              <Square size={13} fill="currentColor" />
            </button>
          ) : (
            <button
              type="button"
              className="composer-submit"
              onClick={submit}
              disabled={!value.trim() || unavailable}
              aria-label="发送任务"
              title={!value.trim() ? "输入任务后发送" : unavailable ? runtimeSetupHint || "Agent 尚未配置" : "发送任务"}
            >
              <ArrowUp size={18} />
            </button>
          )}
        </div>
        {activeRun && (
          <div className="composer-running-label">
            <LoaderCircle className="spin" size={13} /> Agent 正在工作，点击停止按钮可中断本次运行
          </div>
        )}
        {attachmentError && <div className="composer-attachment-error" role="alert">{attachmentError}</div>}
      </div>
      <p className="composer-disclaimer">Agent 可能出错。重要数据和执行操作请在确认后使用。</p>
    </div>
  );
}
