import { describe, expect, it } from "vitest";
import type { AgentMessage } from "../types";
import { mergeMessages } from "./useAgentWorkspace";

describe("mergeMessages", () => {
  it("replaces the optimistic assistant placeholder with the durable message for the same run", () => {
    const optimistic: AgentMessage = {
      id: "message-assistant-local",
      threadId: "thread_1",
      runId: "run_1",
      role: "assistant",
      content: "",
      createdAt: "2026-08-09T00:00:00Z",
      streaming: true,
    };
    const durable: AgentMessage = {
      id: "msg_durable",
      threadId: "thread_1",
      runId: "run_1",
      role: "assistant",
      content: "最终回答",
      createdAt: "2026-08-09T00:00:01Z",
    };

    expect(mergeMessages([optimistic], [durable])).toEqual([
      expect.objectContaining({
        id: "msg_durable",
        runId: "run_1",
        content: "最终回答",
        streaming: false,
      }),
    ]);
  });
});
