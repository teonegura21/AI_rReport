import { render, screen, within } from "@testing-library/react";
import { expect, test } from "vitest";

import { App, VIEWS } from "./App";

test("the shell names every view of the cockpit, and when it arrives", () => {
  render(<App />);
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Alfred");
  const items = within(screen.getByRole("list", { name: "Views" })).getAllByRole("listitem");
  expect(items.map((item) => item.textContent)).toEqual(
    VIEWS.map((view) => `${view.name}: ${view.purpose} (arrives in ${view.arrives})`),
  );
});

test("each view is named once", () => {
  expect(new Set(VIEWS.map((view) => view.name)).size).toBe(VIEWS.length);
});
