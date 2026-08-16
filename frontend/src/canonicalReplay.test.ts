import { describe, expect, it } from "vitest";
import {
  dedupeCanonicalEvents,
  projectCanonicalTurn,
  replayCanonicalTurn,
} from "./canonicalReplay";
import type { CanonicalEvent } from "./types";

const turn = {
  id: "turn_1",
  thread_id: "thread_1",
  status: "in_progress",
  created_at: "2026-08-14T00:00:00Z",
  updated_at: "2026-08-14T00:00:01Z",
};

const attempts = [
  {
    id: "run_2",
    thread_id: "thread_1",
    turn_id: "turn_1",
    status: "completed",
    attempt_ordinal: 2,
    created_at: "2026-08-14T00:00:02Z",
  },
  {
    id: "run_1",
    thread_id: "thread_1",
    turn_id: "turn_1",
    status: "failed",
    attempt_ordinal: 1,
    created_at: "2026-08-14T00:00:01Z",
  },
];

function event(input: Partial<CanonicalEvent> & Pick<CanonicalEvent, "id" | "sequence" | "runId" | "type">): CanonicalEvent {
  return {
    schemaVersion: 1,
    threadId: "thread_1",
    turnId: "turn_1",
    createdAt: `2026-08-14T00:00:${String(input.sequence).padStart(2, "0")}Z`,
    payload: {},
    ...input,
  };
}

describe("canonical replay", () => {
  it("replays by Attempt ordinal and per-Run sequence without mutating input", () => {
    const events = [
      event({ id: 22, sequence: 2, runId: "run_2", type: "run/completed" }),
      event({ id: 12, sequence: 2, runId: "run_1", type: "run/failed" }),
      event({ id: 21, sequence: 1, runId: "run_2", type: "run/created" }),
      event({ id: 11, sequence: 1, runId: "run_1", type: "run/created" }),
    ];
    const originalIds = events.map((item) => item.id);

    const projection = projectCanonicalTurn({ turn, attempts, events });

    expect(projection?.attempts.map((attempt) => attempt.attemptOrdinal)).toEqual([1, 2]);
    expect(projection?.events.map((item) => item.id)).toEqual([11, 12, 21, 22]);
    expect(projection?.eventsByAttempt.run_1.map((item) => item.sequence)).toEqual([1, 2]);
    expect(events.map((item) => item.id)).toEqual(originalIds);
  });

  it("keeps retry Attempts under one Turn and isolates their Items", () => {
    const projection = replayCanonicalTurn({
      turn,
      attempts,
      items: [
        {
          id: "item_tool_1",
          thread_id: "thread_1",
          turn_id: "turn_1",
          run_id: "run_1",
          type: "tool_call",
          external_id: "call_1",
          status: "failed",
          payload: { name: "search" },
          created_at: "2026-08-14T00:00:01Z",
        },
        {
          id: "item_tool_2",
          thread_id: "thread_1",
          turn_id: "turn_1",
          run_id: "run_2",
          type: "tool_call",
          external_id: "call_2",
          status: "completed",
          payload: { name: "search" },
          created_at: "2026-08-14T00:00:02Z",
        },
      ],
    });

    expect(projection?.turn.id).toBe("turn_1");
    expect(projection?.latestAttempt?.id).toBe("run_2");
    expect(projection?.itemsByAttempt.run_1.map((item) => item.id)).toEqual(["item_tool_1"]);
    expect(projection?.itemsByAttempt.run_2.map((item) => item.id)).toEqual(["item_tool_2"]);
    expect(projection?.items.map((item) => item.id)).toEqual(["item_tool_1", "item_tool_2"]);
  });

  it("materializes one approval Item and settles it from requested/resolved Events", () => {
    const projection = projectCanonicalTurn({
      turn,
      attempts: [attempts[0]],
      events: [
        event({
          id: 31,
          sequence: 2,
          runId: "run_2",
          itemId: "item_approval_1",
          type: "approval/resolved",
          payload: { approval_id: "approval_1", status: "approved" },
        }),
        event({
          id: 30,
          sequence: 1,
          runId: "run_2",
          itemId: "item_approval_1",
          type: "approval/requested",
          payload: {
            approval: {
              id: "approval_1",
              tool_name: "file_write",
              reason: "需要确认",
            },
          },
        }),
      ],
    });

    const approval = projection?.itemsByAttempt.run_2[0];
    expect(approval).toMatchObject({
      id: "item_approval_1",
      type: "approval_request",
      status: "approved",
      eventIds: [30, 31],
    });
    expect(approval?.payload).toMatchObject({
      id: "approval_1",
      tool_name: "file_write",
      reason: "需要确认",
    });
  });

  it("deduplicates reconnect delivery by Event.id and does not duplicate deltas", () => {
    const requested = event({
      id: "evt_1",
      sequence: 1,
      runId: "run_1",
      itemId: "item_agent_1",
      type: "item/agentMessage/delta",
      payload: { item_type: "agent_message", delta: "A" },
    });
    const completed = event({
      id: "evt_2",
      sequence: 2,
      runId: "run_1",
      itemId: "item_agent_1",
      type: "item/completed",
      payload: {
        item: {
          id: "item_agent_1",
          type: "agent_message",
          status: "completed",
          payload: { content: "AB" },
        },
      },
    });
    const projection = projectCanonicalTurn({
      turn,
      attempts: [attempts[1]],
      events: [completed, requested, requested, completed],
    });

    expect(dedupeCanonicalEvents([completed, requested, requested, completed], new Map([["run_1", 1]])).map((item) => item.id))
      .toEqual(["evt_1", "evt_2"]);
    expect(projection?.events.map((item) => item.id)).toEqual(["evt_1", "evt_2"]);
    expect(projection?.itemsByAttempt.run_1[0]).toMatchObject({
      id: "item_agent_1",
      status: "completed",
      payload: { content: "AB" },
      eventIds: ["evt_1", "evt_2"],
    });
  });
});
