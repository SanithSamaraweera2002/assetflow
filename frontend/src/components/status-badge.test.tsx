import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { StatusBadge } from "@/components/status-badge";

describe("StatusBadge", () => {
  it("renders a humanized label", () => {
    render(<StatusBadge value="in_progress" />);
    expect(screen.getByText("In progress")).toBeInTheDocument();
  });
  it("falls back to neutral for unknown values", () => {
    render(<StatusBadge value="mystery" />);
    expect(screen.getByText("Mystery")).toBeInTheDocument();
  });
});
