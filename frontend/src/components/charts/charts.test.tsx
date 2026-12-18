import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { BarList } from "./BarList";
import { ColumnChart } from "./ColumnChart";
import { LineChart } from "./LineChart";

const ms = (v: number) => `${String(Math.round(v))} ms`;

describe("LineChart", () => {
  it("steps through values with the keyboard and lists every series", async () => {
    const user = userEvent.setup();
    render(
      <LineChart
        title="Latency"
        x={["09:00", "10:00", "11:00"]}
        series={[
          { name: "p50", values: [100, null, 300] },
          { name: "p95", values: [200, null, 900] },
        ]}
        format={ms}
      />,
    );
    // End labels name each series at its last value.
    expect(screen.getByText("p95 900 ms")).toBeInTheDocument();

    await user.click(screen.getByRole("img", { name: /Latency/ }));
    await user.keyboard("{ArrowRight}");
    const tip = screen.getByRole("status");
    expect(tip).toHaveTextContent("09:00");
    expect(tip).toHaveTextContent("100 msp50");
    expect(tip).toHaveTextContent("200 msp95");

    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("status")).toHaveTextContent("–p50");
    await user.keyboard("{ArrowRight}{ArrowRight}");
    expect(screen.getByRole("status")).toHaveTextContent("11:00");
  });
});

describe("ColumnChart", () => {
  it("shows a column's value and detail on hover and focus", () => {
    render(
      <ColumnChart
        title="Requests"
        x={["09:00", "10:00"]}
        values={[0, 4]}
        integer
        format={(v) => String(v)}
        detail={(i) => (i === 1 ? "1 failed" : null)}
      />,
    );
    const column = screen.getByRole("img", { name: "10:00: 4, 1 failed" });
    fireEvent.pointerEnter(column);
    expect(screen.getByRole("status")).toHaveTextContent("10:004");
    fireEvent.pointerLeave(column);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    // Count axes step by whole numbers.
    expect(screen.getAllByText(/^[0-4]$/).map((t) => t.textContent)).toEqual(["0", "1", "2", "3", "4"]);
  });
});

describe("BarList", () => {
  it("scales bars to a fixed maximum and prints one number per bar", () => {
    render(
      <BarList
        caption="Stage durations"
        max={200}
        format={ms}
        rows={[
          { key: "a", label: "retrieval", value: 100 },
          { key: "b", label: "context", value: null },
        ]}
      />,
    );
    expect(screen.getByRole("rowheader", { name: "retrieval" }).nextElementSibling?.innerHTML).toContain(
      "width: 50%",
    );
    expect(screen.getByText("–")).toBeInTheDocument();
  });
});
