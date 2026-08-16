import { useEffect, useRef, useState } from "react";
import {
  ArrowDown,
  BarChart3,
  BookOpenText,
  Check,
  Copy,
  Database,
  FileBarChart,
  LoaderCircle,
  Sparkles,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type {
  AgentMessage,
  AgentRun,
  ApprovalRequest,
  SkillCapability,
  ToolIntent,
  ToolReconciliationDisposition,
} from "../types";
import { cn, hasTechnicalErrorDetail, humanizeAgentError } from "../utils";
import { BrandMark } from "./BrandMark";
import { RunActivity } from "./RunActivity";

interface ConversationProps {
  messages: AgentMessage[];
  runs: AgentRun[];
  booting: boolean;
  skills: SkillCapability[];
  onPrompt: (prompt: string) => void;
  onInspectRun: (runId: string) => void;
  onRetryRun: (runId: string) => void;
  onResolveApproval: (approval: ApprovalRequest, decision: "approve" | "always" | "reject") => Promise<void>;
  onReconcileToolIntent?: (intent: ToolIntent, disposition: ToolReconciliationDisposition) => Promise<void>;
}

const suggestions = [
  {
    icon: BookOpenText,
    eyebrow: "知识问答",
    title: "复购率是怎么计算的？",
    prompt: "先检索业务规则，告诉我复购率的准确计算口径，并标注来源。",
    tone: "violet",
  },
  {
    icon: Database,
    eyebrow: "SQL 分析",
    title: "各部门有多少员工？",
    prompt: "查询各部门员工人数和占比，并指出人数最多的部门。",
    tone: "blue",
  },
  {
    icon: BarChart3,
    eyebrow: "可视化",
    title: "画一张销售趋势图",
    prompt: "查询最近 6 个月销售额，生成趋势图并解释变化最大的月份。",
    tone: "green",
  },
  {
    icon: FileBarChart,
    eyebrow: "业务报告",
    title: "生成一份销售月报",
    prompt: "结合订单数据生成销售月报，包含核心指标、趋势、异常和行动建议。",
    tone: "orange",
  },
];

const suggestionIcons = [BookOpenText, Database, BarChart3, FileBarChart];
const suggestionTones = ["violet", "blue", "green", "orange"];
const homepageSkillOrder = ["doc-qa", "query-data", "visualize-data", "write-analysis-report"];

export function starterPrompt(skill: SkillCapability) {
  return skill.defaultPrompt
    .replace(/(?:使用|用|use|using)\s*\$[a-z0-9]+(?:-[a-z0-9]+)*\b\s*/gi, "")
    .replace(/\$[a-z0-9]+(?:-[a-z0-9]+)*\b\s*/gi, "")
    .trim();
}

function EmptyConversation({
  onPrompt,
  skills,
}: {
  onPrompt: (prompt: string) => void;
  skills: SkillCapability[];
}) {
  const byName = new Map(skills.map((skill) => [skill.name, skill]));
  const homepageSkills = homepageSkillOrder
    .map((name) => byName.get(name))
    .filter((skill): skill is SkillCapability => Boolean(skill));
  const cards = homepageSkills.length === homepageSkillOrder.length
    ? homepageSkills.map((skill, index) => ({
        icon: suggestionIcons[index % suggestionIcons.length],
        eyebrow: skill.displayName,
        title: skill.shortDescription,
        prompt: starterPrompt(skill),
        tone: suggestionTones[index % suggestionTones.length],
      }))
    : suggestions;
  return (
    <div className="empty-conversation">
      <div className="empty-conversation__hero">
        <div className="empty-conversation__eyebrow">
          <Sparkles size={13} /> Veyrin Workbench
        </div>
        <h1>今天想让 Veyrin 完成什么？</h1>
        <p>它会先理解任务，再选择 Skill、检索知识、调用工具，并把执行轨迹和产物留给你检查。</p>
      </div>
      <div className="suggestion-grid">
        {cards.map((suggestion) => {
          const Icon = suggestion.icon;
          return (
            <button type="button" className={`suggestion-card suggestion-card--${suggestion.tone}`} onClick={() => onPrompt(suggestion.prompt)} key={suggestion.title}>
              <span className="suggestion-card__icon">
                <Icon size={18} />
              </span>
              <span className="suggestion-card__eyebrow">{suggestion.eyebrow}</span>
              <strong>{suggestion.title}</strong>
              <small>点击开始运行</small>
            </button>
          );
        })}
      </div>
      <div className="capability-strip">
        <span>RAG 检索</span>
        <i />
        <span>SQL / Python</span>
        <i />
        <span>图表与报告</span>
        <i />
        <span>审批与 Trace</span>
      </div>
    </div>
  );
}

function LoadingConversation() {
  return (
    <div className="conversation-loading" aria-label="正在加载任务">
      <div className="skeleton skeleton--avatar" />
      <div>
        <div className="skeleton skeleton--line-lg" />
        <div className="skeleton skeleton--line-md" />
        <div className="skeleton skeleton--card" />
      </div>
    </div>
  );
}

function MessageActions({ content }: { content: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      if (!navigator.clipboard?.writeText) return;
      await navigator.clipboard.writeText(content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1_500);
    } catch {
      setCopied(false);
    }
  };
  return (
    <div className="message-actions">
      <button type="button" onClick={() => void copy()} title="复制回答" aria-label="复制回答">
        {copied ? <Check size={14} /> : <Copy size={14} />}
      </button>
    </div>
  );
}

function AssistantMessage({
  message,
  run,
  onInspect,
  onRetry,
  onResolveApproval,
  onReconcileToolIntent,
}: {
  message: AgentMessage;
  run?: AgentRun;
  onInspect: () => void;
  onRetry: () => void;
  onResolveApproval: (approval: ApprovalRequest, decision: "approve" | "always" | "reject") => Promise<void>;
  onReconcileToolIntent?: (intent: ToolIntent, disposition: ToolReconciliationDisposition) => Promise<void>;
}) {
  const waitingForFirstToken = message.streaming && !message.content;
  const errorText = message.error ? humanizeAgentError(message.error) : "";
  const displayContent = message.error && hasTechnicalErrorDetail(message.content)
    ? humanizeAgentError(message.content)
    : message.error && (!message.content || message.content === message.error)
      ? errorText
      : message.content;
  return (
    <article className="message message--assistant">
      <div className="message__avatar message__avatar--agent">
        <BrandMark size="sm" />
      </div>
      <div className="message__body">
        <div className="message__author-row">
          <strong>Veyrin</strong>
          {message.skill && <span className="message-skill">{message.skill}</span>}
        </div>
        {waitingForFirstToken ? (
          <div className="thinking-line">
            <LoaderCircle className="spin" size={15} />
            <span>正在理解任务并构建上下文</span>
            <i />
          </div>
        ) : (
          <div className={cn("message-markdown", message.error && "message-markdown--error")}>
            <ReactMarkdown
              remarkPlugins={[remarkGfm]}
              components={{
                a: ({ children, ...props }) => (
                  <a {...props} target="_blank" rel="noreferrer">
                    {children}
                  </a>
                ),
                table: ({ children }) => (
                  <div className="message-table-scroll">
                    <table>{children}</table>
                  </div>
                ),
              }}
            >
              {displayContent}
            </ReactMarkdown>
            {message.streaming && <span className="stream-cursor" />}
          </div>
        )}

        {run && (
          <RunActivity
            run={run}
            onInspect={onInspect}
            onRetry={onRetry}
            onResolveApproval={onResolveApproval}
            onReconcileToolIntent={onReconcileToolIntent}
          />
        )}

        {!message.streaming && message.content && (
          <MessageActions content={displayContent} />
        )}
      </div>
    </article>
  );
}

export function Conversation({
  messages,
  runs,
  booting,
  skills,
  onPrompt,
  onInspectRun,
  onRetryRun,
  onResolveApproval,
  onReconcileToolIntent,
}: ConversationProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const nearBottomRef = useRef(true);
  const [showJumpToLatest, setShowJumpToLatest] = useState(false);
  const lastContent = messages[messages.length - 1]?.content;
  const latestRun = runs[0];
  const activitySignature = latestRun
    ? `${latestRun.status}:${latestRun.toolCalls.map((tool) => `${tool.id}:${tool.status}`).join(",")}:${latestRun.toolIntents?.map((intent) => `${intent.id}:${intent.state}:${intent.needsReconciliation}`).join(",") || ""}:${latestRun.approvals.filter((approval) => approval.status === "pending").length}:${latestRun.steps.map((step) => `${step.id}:${step.status}:${step.label}:${step.detail || ""}`).join(",")}`
    : "idle";

  useEffect(() => {
    const scroller = scrollRef.current;
    if (!scroller) return;
    if (!nearBottomRef.current) {
      setShowJumpToLatest(Boolean(messages.length));
      return;
    }
    scroller.scrollTo({ top: scroller.scrollHeight, behavior: messages.some((message) => message.streaming) ? "auto" : "smooth" });
    setShowJumpToLatest(false);
  }, [messages.length, lastContent, activitySignature]);

  const jumpToLatest = () => {
    const scroller = scrollRef.current;
    if (!scroller) return;
    nearBottomRef.current = true;
    setShowJumpToLatest(false);
    scroller.scrollTo({ top: scroller.scrollHeight, behavior: "smooth" });
  };

  return (
    <div
      className="conversation"
      ref={scrollRef}
      onScroll={(event) => {
        const scroller = event.currentTarget;
        const nearBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 120;
        nearBottomRef.current = nearBottom;
        setShowJumpToLatest(!nearBottom && Boolean(messages.length));
      }}
    >
      <div className={cn("conversation__inner", !messages.length && "conversation__inner--empty")}>
        {booting ? (
          <LoadingConversation />
        ) : !messages.length ? (
          <EmptyConversation onPrompt={onPrompt} skills={skills} />
        ) : (
          messages.map((message) => {
            if (message.role === "user") {
              return (
                <article className="message message--user" key={message.id}>
                  <div className="message__body">
                    <div className="user-bubble">{message.content}</div>
                  </div>
                </article>
              );
            }
            if (message.role === "system") {
              return (
                <div className="system-message" key={message.id}>
                  {message.content}
                </div>
              );
            }
            const run = runs.find((candidate) => candidate.id === message.runId);
            return (
              <AssistantMessage
                message={message}
                run={run}
                onInspect={() => run && onInspectRun(run.id)}
                onRetry={() => run && onRetryRun(run.id)}
                onResolveApproval={onResolveApproval}
                onReconcileToolIntent={onReconcileToolIntent}
                key={message.id}
              />
            );
          })
        )}
      </div>
      {showJumpToLatest && (
        <button type="button" className="conversation-jump" onClick={jumpToLatest}>
          <ArrowDown size={14} /> 回到最新消息
        </button>
      )}
    </div>
  );
}
