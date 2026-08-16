import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Composer } from "./Composer";

afterEach(cleanup);

describe("Composer interactions", () => {
  it("submits through automatic Skill routing without a manual mode control", () => {
    const onSubmit = vi.fn();
    render(<Composer activeRun={null} onSubmit={onSubmit} onStop={vi.fn()} />);

    expect(screen.queryByRole("button", { name: /运行模式/ })).toBeNull();
    fireEvent.change(screen.getByRole("textbox", { name: "任务输入" }), {
      target: { value: "检索复购率规则" },
    });
    fireEvent.click(screen.getByRole("button", { name: "发送任务" }));

    expect(onSubmit).toHaveBeenCalledWith({
      content: "检索复购率规则",
      attachments: [],
    });
  });

  it("opens an actionable approval-protection explanation", () => {
    render(<Composer activeRun={null} onSubmit={vi.fn()} onStop={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "查看审批保护说明" }));

    expect(screen.getByRole("dialog", { name: "审批保护说明" })).toHaveTextContent("高风险操作会暂停");
    fireEvent.click(screen.getByRole("button", { name: "知道了" }));
    expect(screen.queryByRole("dialog", { name: "审批保护说明" })).toBeNull();
  });

  it("opens the file picker and validates attachment limits before submit", () => {
    const { container } = render(<Composer activeRun={null} onSubmit={vi.fn()} onStop={vi.fn()} />);
    const input = container.querySelector<HTMLInputElement>('input[type="file"]');
    expect(input).not.toBeNull();
    const click = vi.spyOn(input!, "click").mockImplementation(() => undefined);

    fireEvent.click(screen.getByRole("button", { name: "添加上下文文件" }));
    expect(click).toHaveBeenCalledTimes(1);

    const oversized = new File(["data"], "large.csv", { type: "text/csv" });
    Object.defineProperty(oversized, "size", { value: 10 * 1024 * 1024 + 1 });
    fireEvent.change(input!, { target: { files: [oversized] } });

    expect(screen.getByRole("alert")).toHaveTextContent("超过 10 MB");
    expect(screen.queryByText("large.csv")).toBeNull();
  });
});
