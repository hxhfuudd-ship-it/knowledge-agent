import { describe, expect, it } from "vitest";
import type { AgentEvent } from "./types";
import { projectRunSteps } from "./runSteps";

describe("projectRunSteps", () => {
  it("replays an ordered durable event log deterministically", () => {
    const events: AgentEvent[] = [
      { id: "10", type: "skill.selected", data: { name: "doc_qa" } },
      { id: "11", type: "tool.started", data: { id: "call_1", name: "rag_search" } },
      { id: "12", type: "tool.completed", data: { id: "call_1", name: "rag_search" } },
      { id: "13", type: "message.delta", data: { delta: "回答" } },
      { id: "14", type: "run.completed", data: { status: "completed" } },
    ];

    const firstReplay = projectRunSteps(events);
    const secondReplay = projectRunSteps(structuredClone(events));

    expect(secondReplay).toEqual(firstReplay);
    expect(firstReplay.map((step) => step.label)).toEqual([
      "使用 Skill: doc_qa",
      "rag_search",
      "回复消息",
      "运行完成",
    ]);
    expect(firstReplay[1]).toMatchObject({
      id: "event:11::tool:id%3Acall_1",
      status: "completed",
      eventIds: ["11", "12"],
    });
    expect(firstReplay[2]).toMatchObject({
      status: "completed",
      eventIds: ["13", "14"],
    });
  });

  it("returns no activity when there is no durable event log", () => {
    expect(projectRunSteps([])).toEqual([]);
  });

  it("shows the canonical Skill name when the event keeps a compatibility alias", () => {
    const steps = projectRunSteps([
      {
        id: "canonical-1",
        type: "skill.selected",
        data: { name: "sql_expert", canonical_name: "query-data" },
      },
    ]);

    expect(steps[0]).toMatchObject({
      label: "使用 Skill: query-data",
      detail: "已匹配并加载 query-data",
    });
  });

  it("does not surface the current Veyrin identity step as activity", () => {
    expect(projectRunSteps([
      {
        id: "agent-step",
        type: "run.step",
        data: { step: { id: "agent", label: "Agent: Veyrin", status: "completed" } },
      },
    ])).toEqual([]);
  });
});
