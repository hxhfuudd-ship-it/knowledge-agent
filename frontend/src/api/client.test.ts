import { afterEach, describe, expect, it, vi } from "vitest";
import { api, parseSseBlock } from "./client";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Agent API client", () => {
  it("opens Projects and creates Project-owned Threads with snake_case payloads", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const body = init?.body ? JSON.parse(String(init.body)) : {};
      if (path.endsWith("/projects/open")) {
        return new Response(JSON.stringify({
          project: {
            id: "prj_1",
            display_name: "Olist",
            folder_name: "olist",
            root_path: body.root_path,
            scan_status: "scanning",
            created_at: "2026-08-15T00:00:00Z",
            updated_at: "2026-08-15T00:00:00Z",
          },
        }), { status: 201, headers: { "Content-Type": "application/json" } });
      }
      return new Response(JSON.stringify({
        thread: {
          id: "thr_1",
          title: body.title,
          project_id: body.project_id,
          created_at: "2026-08-15T00:00:00Z",
          updated_at: "2026-08-15T00:00:00Z",
        },
      }), { status: 201, headers: { "Content-Type": "application/json" } });
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.openProject("/data/olist")).resolves.toMatchObject({ id: "prj_1", rootPath: "/data/olist" });
    await expect(api.createThread("销售趋势", "prj_1")).resolves.toMatchObject({ projectId: "prj_1" });

    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({ root_path: "/data/olist" });
    expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({ title: "销售趋势", project_id: "prj_1" });
  });

  it("normalizes health into an explicit configuration state", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      status: "ok",
      agent_ready: false,
      provider: "anthropic",
      model: "claude-test",
      credential_env: "ANTHROPIC_API_KEY",
      setup_hint: "配置 API Key",
    }), { status: 200, headers: { "Content-Type": "application/json" } }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.getHealth()).resolves.toMatchObject({
      status: "degraded",
      agentReady: false,
      credentialEnv: "ANTHROPIC_API_KEY",
      setupHint: "配置 API Key",
    });
  });

  it("exposes a degraded dispatcher without pretending the agent is ready", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      status: "degraded",
      agent_ready: true,
      dispatcher_ready: false,
      dispatcher_status: "degraded",
      queued_runs: 1,
    }), { status: 200, headers: { "Content-Type": "application/json" } }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.getHealth()).resolves.toMatchObject({
      status: "degraded",
      agentReady: true,
      dispatcherReady: false,
      dispatcherStatus: "degraded",
      queuedRuns: 1,
    });
  });

  it("normalizes the read-only Skill capability catalog", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      items: [
        {
          name: "doc-qa",
          display_name: "知识库问答",
          short_description: "基于可信文档回答",
          default_prompt: "先检索业务规则并标注来源。",
          plugin: null,
        },
        {
          name: "query-data",
          display_name: "查询数据",
          short_description: "使用只读 SQL 回答精确问题",
          default_prompt: "使用 $query-data 查询各部门员工人数。",
          plugin: "data-analyst",
        },
      ],
    }), { status: 200, headers: { "Content-Type": "application/json" } }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.listSkills()).resolves.toEqual([
      {
        name: "doc-qa",
        displayName: "知识库问答",
        shortDescription: "基于可信文档回答",
        defaultPrompt: "先检索业务规则并标注来源。",
        plugin: null,
      },
      {
        name: "query-data",
        displayName: "查询数据",
        shortDescription: "使用只读 SQL 回答精确问题",
        defaultPrompt: "使用 $query-data 查询各部门员工人数。",
        plugin: "data-analyst",
      },
    ]);
    expect(fetchMock).toHaveBeenCalledWith("/api/skills", expect.objectContaining({
      headers: expect.objectContaining({ Accept: "application/json" }),
    }));
  });

  it("parses named SSE events with durable ids", () => {
    const event = parseSseBlock(
      'id: 42\nevent: message.delta\ndata: {"payload":{"delta":"你好"}}\n',
    );

    expect(event).toMatchObject({
      id: "42",
      type: "message.delta",
      data: { payload: { delta: "你好" } },
    });
  });

  it("resumes an SSE stream from the durable cursor", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(
      'id: 42\nevent: run.completed\ndata: {"id":42,"run_id":"run_1","type":"run.completed","payload":{"status":"completed"}}\n\n',
      { status: 200, headers: { "Content-Type": "text/event-stream" } },
    ));
    vi.stubGlobal("fetch", fetchMock);

    const events = [];
    for await (const event of api.runEvents("run_1", undefined, "41")) events.push(event);

    expect(events).toHaveLength(1);
    expect(events[0]).toMatchObject({ id: "42", type: "run.completed" });
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain("/runs/run_1/events?stream=true&after=41");
    expect(new Headers(init?.headers).get("Last-Event-ID")).toBe("41");
  });

  it("parses SSE boundaries when CRLF pairs are split across network chunks", async () => {
    const encoder = new TextEncoder();
    const chunks = [
      "id: 1\r",
      "\nevent: message.delta\r",
      '\ndata: {"payload":{"delta":"A"}}\r',
      "\n\r",
      "\n",
      "id: 2\r",
      "\nevent: run.completed\r",
      '\ndata: {"payload":{"status":"completed"}}\r',
      "\n\r",
      "\n",
    ];
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
        controller.close();
      },
    });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(body, {
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
    })));

    const events = [];
    for await (const event of api.runEvents("run_1")) events.push(event);

    expect(events.map((event) => [event.id, event.type])).toEqual([
      ["1", "message.delta"],
      ["2", "run.completed"],
    ]);
  });

  it("loads every page of durable run events", async () => {
    const firstPage = Array.from({ length: 5_000 }, (_, index) => ({
      id: index + 1,
      run_id: "run_1",
      type: "message.delta",
      payload: { delta: "x" },
    }));
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      const after = Number(url.searchParams.get("after"));
      const items = after === 0
        ? firstPage
        : [{ id: 5_001, run_id: "run_1", type: "run.completed", payload: { status: "completed" } }];
      return new Response(JSON.stringify({ items }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const events = await api.listRunEvents("run_1");

    expect(events).toHaveLength(5_001);
    expect(events.at(-1)).toMatchObject({ id: "5001", type: "run.completed" });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(String(fetchMock.mock.calls[1][0])).toContain("after=5000");
  });

  it("sends the actual local attachment content instead of metadata only", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const requestBody = JSON.parse(String(init?.body));
      return new Response(
        JSON.stringify({
          id: "msg_1",
          thread_id: "thr_1",
          role: "user",
          content: requestBody.content,
          created_at: "2026-08-09T00:00:00Z",
        }),
        { status: 201, headers: { "Content-Type": "application/json" } },
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    const file = new File(["region,gmv\nEast,12\n"], "sales.csv", { type: "text/csv" });
    await api.createMessage("thr_1", "分析附件", [
      { id: "file_1", file, name: file.name, size: file.size },
    ]);

    const init = fetchMock.mock.calls[0][1];
    const body = JSON.parse(String(init?.body));
    expect(body.attachments[0]).toMatchObject({
      id: "file_1",
      name: "sales.csv",
      size: file.size,
      type: "text/csv",
    });
    expect(atob(body.attachments[0].content_base64)).toBe("region,gmv\nEast,12\n");
  });

  it("starts a run with exactly one input source", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const requestBody = JSON.parse(String(init?.body));
      return new Response(
        JSON.stringify({
          id: "run_1",
          thread_id: "thr_1",
          status: "queued",
          created_at: "2026-08-09T00:00:00Z",
          request_body: requestBody,
        }),
        { status: 202, headers: { "Content-Type": "application/json" } },
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    await api.createRun("thr_1", { messageId: "msg_1" });

    const body = JSON.parse(String(fetchMock.mock.calls[0][1]?.body));
    expect(body).toMatchObject({ message_id: "msg_1", attachments: [] });
    expect(body).not.toHaveProperty("approved_tools");
    expect(body).not.toHaveProperty("input");
  });

  it("starts an inline run atomically with its attachment and input message", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const requestBody = JSON.parse(String(init?.body));
      return new Response(
        JSON.stringify({
          id: "run_inline",
          thread_id: "thr_1",
          status: "queued",
          created_at: "2026-08-09T00:00:00Z",
          input_message: {
            id: "msg_inline",
            thread_id: "thr_1",
            role: "user",
            content: requestBody.input,
            created_at: "2026-08-09T00:00:00Z",
          },
        }),
        { status: 202, headers: { "Content-Type": "application/json" } },
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    const file = new File(["a,b\n1,2\n"], "inline.csv", { type: "text/csv" });

    const started = await api.startRun("thr_1", "分析附件", [
      { id: "file_inline", file, name: file.name, size: file.size },
    ]);

    expect(started.run.id).toBe("run_inline");
    expect(started.message).toMatchObject({ id: "msg_inline", content: "分析附件" });
    const body = JSON.parse(String(fetchMock.mock.calls[0][1]?.body));
    expect(body.input).toBe("分析附件");
    expect(atob(body.attachments[0].content_base64)).toBe("a,b\n1,2\n");
    expect(body).not.toHaveProperty("approved_tools");
  });

  it("starts and reads the canonical Turn/Attempt/Item/Event contracts", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path.endsWith("/turns")) {
        return new Response(JSON.stringify({
          turn: {
            id: "turn_1",
            thread_id: "thr_1",
            status: "queued",
            created_at: "2026-08-14T00:00:00Z",
            updated_at: "2026-08-14T00:00:00Z",
          },
          run: {
            id: "run_1",
            thread_id: "thr_1",
            turn_id: "turn_1",
            status: "queued",
            attempt_ordinal: 1,
            resume_count: 0,
            created_at: "2026-08-14T00:00:00Z",
          },
          input_message: {
            id: "msg_1",
            thread_id: "thr_1",
            role: "user",
            content: "hello",
            created_at: "2026-08-14T00:00:00Z",
          },
        }), { status: 202, headers: { "Content-Type": "application/json" } });
      }
      if (path.includes("/events?")) {
        return new Response(JSON.stringify({ items: [{
          id: 1,
          sequence: 1,
          schema_version: 2,
          thread_id: "thr_1",
          turn_id: "turn_1",
          run_id: "run_1",
          type: "run/created",
          payload: { status: "queued" },
          created_at: "2026-08-14T00:00:00Z",
        }] }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return new Response(JSON.stringify({ items: [{
        id: "item_1",
        thread_id: "thr_1",
        turn_id: "turn_1",
        run_id: "run_1",
        type: "user_message",
        status: "completed",
        payload: { content: "hello" },
        created_at: "2026-08-14T00:00:00Z",
      }] }), { status: 200, headers: { "Content-Type": "application/json" } });
    });
    vi.stubGlobal("fetch", fetchMock);

    const started = await api.startTurn("thr_1", "hello");
    const events = await api.listCanonicalEvents("run_1");
    const items = await api.listRunItems("run_1");
    expect(started.turn.id).toBe("turn_1");
    expect(started.run.attemptOrdinal).toBe(1);
    expect(events[0]).toMatchObject({ type: "run/created", sequence: 1 });
    expect(items[0]).toMatchObject({ id: "item_1", type: "user_message" });
    expect(String(fetchMock.mock.calls[0][0])).toContain("/threads/thr_1/turns");
  });

  it("downloads a backend artifact through the resolved API base", async () => {
    const fetchMock = vi.fn(async () => new Response("chart-bytes", { status: 200 }));
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const createObjectURL = vi.fn(() => "blob:artifact-download");
    const revokeObjectURL = vi.fn();
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: createObjectURL });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: revokeObjectURL });
    vi.stubGlobal("fetch", fetchMock);

    await api.downloadArtifact({
      id: "art_1",
      title: "sales.png",
      type: "chart",
      url: "/api/artifacts/art_1/download",
    });

    expect(fetchMock).toHaveBeenCalledWith("/api/artifacts/art_1/download", {
      headers: { Accept: "application/octet-stream" },
    });
    expect(createObjectURL).toHaveBeenCalledOnce();
    expect(click).toHaveBeenCalledOnce();
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:artifact-download");
  });

  it("lists and reconciles durable Tool intents through the operator API", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path.includes("/tool-intents?")) {
        return new Response(JSON.stringify({ items: [{
          id: "intent_1",
          run_id: "run_1",
          tool_call_id: "call_1",
          tool_name: "send_email",
          state: "effect_unknown",
          needs_reconciliation: true,
        }] }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return new Response(JSON.stringify({
        id: "intent_1",
        run_id: "run_1",
        tool_call_id: "call_1",
        tool_name: "send_email",
        state: "settled",
        needs_reconciliation: false,
      }), { status: 200, headers: { "Content-Type": "application/json" } });
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.listToolIntents("run_1", "effect_unknown")).resolves.toMatchObject([
      { id: "intent_1", state: "effect_unknown", needsReconciliation: true },
    ]);
    await expect(api.reconcileToolIntent("intent_1", "not_applied", { note: "verified absent" }))
      .resolves.toMatchObject({ id: "intent_1", state: "settled" });

    const [url, init] = fetchMock.mock.calls[1];
    expect(String(url)).toContain("/tool-intents/intent_1/reconcile");
    expect(JSON.parse(String(init?.body))).toMatchObject({
      disposition: "not_applied",
      note: "verified absent",
    });
  });
});
