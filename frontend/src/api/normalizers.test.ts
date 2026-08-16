import { describe, expect, it } from "vitest";
import {
  normalizeArtifact,
  normalizeMessage,
  normalizeProject,
  normalizeProjectCatalog,
  normalizeRun,
  normalizeThread,
  normalizeToolIntent,
} from "./normalizers";

describe("Project normalization", () => {
  it("maps snake_case Project and Thread ownership fields", () => {
    expect(normalizeProject({
      id: "prj_1",
      display_name: "Olist 电商",
      folder_name: "olist",
      root_path: "/data/olist",
      active_revision_id: "rev_1",
      scan_status: "ready_with_warnings",
      file_count: 9,
      table_count: 8,
      row_count: 100_000,
      warning_count: 1,
      created_at: "2026-08-15T00:00:00Z",
      updated_at: "2026-08-15T00:01:00Z",
    })).toMatchObject({
      id: "prj_1",
      displayName: "Olist 电商",
      folderName: "olist",
      rootPath: "/data/olist",
      activeRevisionId: "rev_1",
      scanStatus: "ready_with_warnings",
      fileCount: 9,
      tableCount: 8,
      rowCount: 100_000,
      warningCount: 1,
    });
    expect(normalizeThread({
      id: "thr_1",
      title: "分析销售趋势",
      project_id: "prj_1",
      created_at: "2026-08-15T00:00:00Z",
      updated_at: "2026-08-15T00:00:00Z",
    }).projectId).toBe("prj_1");
  });

  it("normalizes catalog tables, profiles, files, and inferred relationships", () => {
    const catalog = normalizeProjectCatalog({
      project: {
        id: "prj_1",
        display_name: "Olist",
        folder_name: "olist",
        root_path: "/data/olist",
        scan_status: "ready",
        table_count: 1,
        created_at: "2026-08-15T00:00:00Z",
        updated_at: "2026-08-15T00:00:00Z",
      },
      revision: { id: "rev_1", project_id: "prj_1", status: "ready", engine: "duckdb" },
      tables: [{
        name: "orders",
        source_name: "orders.csv",
        row_count: 10,
        column_count: 2,
        columns: [
          {
            source_name: "order_id",
            sql_name: "order_id",
            type: "VARCHAR",
            profile: { null_rate: 0, approx_distinct_count: 10, min: "o1", max: "o9" },
          },
        ],
        primary_key_candidates: ["order_id"],
        preview: { columns: ["order_id"], rows: [["o1"]] },
      }],
      files: [{ relative_path: "orders.csv", format: "csv", import_status: "imported", table_name: "orders" }],
      relationships: [{
        left_table: "orders",
        left_column: "customer_id",
        right_table: "customers",
        right_column: "customer_id",
        confidence: 0.92,
        inferred: true,
      }],
    });

    expect(catalog.revision).toMatchObject({ id: "rev_1", engine: "duckdb" });
    expect(catalog.tables[0]).toMatchObject({
      name: "orders",
      sourceName: "orders.csv",
      rowCount: 10,
      primaryKeyCandidates: ["order_id"],
      preview: { rows: [["o1"]] },
    });
    expect(catalog.tables[0].columns[0]).toMatchObject({
      sourceName: "order_id",
      sqlName: "order_id",
      nullRate: 0,
      approximateDistinctCount: 10,
      min: "o1",
      max: "o9",
    });
    expect(catalog.relationships[0]).toMatchObject({ leftTable: "orders", rightTable: "customers", inferred: true });
  });
});

describe("normalizeRun", () => {
  it("keeps every approval and exposes the next pending approval", () => {
    const run = normalizeRun({
      id: "run_1",
      thread_id: "thread_1",
      status: "requires_action",
      created_at: "2026-08-09T00:00:00Z",
      approvals: [
        { id: "approval_1", run_id: "run_1", tool_name: "sql_query", status: "approved" },
        { id: "approval_2", run_id: "run_1", tool_name: "python_exec", status: "pending" },
      ],
    });

    expect(run.status).toBe("waiting_approval");
    expect(run.approvals).toHaveLength(2);
    expect(run.approval?.id).toBe("approval_2");
  });
});

describe("normalizeArtifact", () => {
  it("maps the backend kind field to the frontend artifact type", () => {
    expect(normalizeArtifact({
      id: "art_1",
      kind: "chart",
      name: "monthly_gmv.png",
      path: "data/charts/monthly_gmv.png",
    })).toMatchObject({
      id: "art_1",
      type: "chart",
      title: "monthly_gmv.png",
    });
  });
});

describe("normalizeToolIntent", () => {
  it("keeps effect_unknown intents actionable for recovery UI", () => {
    expect(normalizeToolIntent({
      id: "intent_1",
      run_id: "run_1",
      tool_call_id: "call_1",
      tool_name: "send_email",
      state: "effect_unknown",
      needs_reconciliation: true,
      arguments: { to: "ops@example.com" },
      error: "process terminated after external call",
    })).toMatchObject({
      id: "intent_1",
      runId: "run_1",
      toolName: "send_email",
      state: "effect_unknown",
      needsReconciliation: true,
      arguments: { to: "ops@example.com" },
    });
  });
});

describe("normalizeMessage", () => {
  it("preserves a durable terminal run status from message metadata", () => {
    expect(normalizeMessage({
      id: "message_1",
      thread_id: "thread_1",
      run_id: "run_1",
      role: "assistant",
      content: "本次运行已取消。",
      run_status: "cancelled",
      created_at: "2026-08-09T00:00:00Z",
    }).runStatus).toBe("cancelled");
  });
});
