import { describe, expect, it } from "vitest";
import { formatThreadPreview, hasTechnicalErrorDetail, humanizeAgentError, safeArtifactHref, safeExternalHref } from "./utils";

describe("safe links", () => {
  it("rejects executable and local file URLs", () => {
    expect(safeExternalHref("javascript:alert(1)")).toBeUndefined();
    expect(safeExternalHref("file:///tmp/private.txt")).toBeUndefined();
    expect(safeArtifactHref("javascript:alert(1)")).toBeUndefined();
    expect(safeArtifactHref("//evil.example/file")).toBeUndefined();
  });

  it("allows web sources and safe artifact downloads", () => {
    expect(safeExternalHref("https://example.com/source")).toBe("https://example.com/source");
    expect(safeArtifactHref("/api/artifacts/art_1")).toBe("/api/artifacts/art_1");
    expect(safeArtifactHref("blob:https://example.com/id")).toBe("blob:https://example.com/id");
  });
});

describe("agent errors", () => {
  it("turns provider connection internals into a recoverable message", () => {
    const raw = "litellm.InternalServerError: OpenAIException - Connection error.";
    expect(humanizeAgentError(raw)).toBe("模型连接失败，请检查网络、代理和模型服务地址后重试。");
    expect(hasTechnicalErrorDetail(raw)).toBe(true);
  });

  it("keeps an already useful error unchanged", () => {
    expect(humanizeAgentError("数据库连接失败")).toBe("数据库连接失败");
    expect(hasTechnicalErrorDetail("数据库连接失败")).toBe(false);
  });

  it("turns legacy cancellation text into a clear action", () => {
    expect(humanizeAgentError("Cancelled by user")).toBe("本次运行已由你停止。你可以修改任务后重新发送，或直接重试本次运行。");
    expect(hasTechnicalErrorDetail("Cancelled by user")).toBe(false);
  });

  it("does not mistake normal answer text for an API credential error", () => {
    expect(formatThreadPreview("我查看了 **data_dictionary.py**，网络搜索当前未配置 API Key。\n后续正文"))
      .toBe("我查看了 data_dictionary.py，网络搜索当前未配置 API Key。");
    expect(formatThreadPreview("运行失败：litellm.InternalServerError - Connection error"))
      .toBe("模型连接失败，请检查网络、代理和模型服务地址后重试。");
  });
});
