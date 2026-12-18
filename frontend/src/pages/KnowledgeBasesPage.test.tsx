import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { knowledgeBase } from "../test/fixtures";
import { jsonResponse, mockApi } from "../test/mockApi";
import { renderApp } from "../test/render";

const emptyLists = {
  "GET /knowledge-bases/kb2/documents": () => jsonResponse([]),
  "GET /knowledge-bases/kb2/conversations": () =>
    jsonResponse({ items: [], total: 0, limit: 100, offset: 0 }),
};

describe("KnowledgeBasesPage", () => {
  it("sends a first-time user to create a knowledge base", async () => {
    mockApi({ "GET /knowledge-bases": () => jsonResponse([]) });
    renderApp("/");
    expect(await screen.findByText("No knowledge bases yet")).toBeInTheDocument();
  });

  it("creates a knowledge base and opens its documents", async () => {
    let items = [knowledgeBase()];
    const api = mockApi({
      ...emptyLists,
      "GET /knowledge-bases": () => jsonResponse(items),
      "POST /knowledge-bases": () => {
        const created = knowledgeBase({ id: "kb2", name: "Contracts", document_count: 0 });
        items = [...items, created];
        return jsonResponse(created, 201);
      },
    });
    const user = userEvent.setup();
    renderApp("/knowledge-bases");

    await user.type(await screen.findByLabelText("Name"), "  Contracts ");
    await user.click(screen.getByRole("button", { name: "Create" }));

    expect(await screen.findByText("Contracts · Documents")).toBeInTheDocument();
    expect(api.calls.find((c) => c.method === "POST")?.body).toEqual({ name: "Contracts", description: "" });
  });

  it("shows the server's validation message", async () => {
    mockApi({
      "GET /knowledge-bases": () => jsonResponse([knowledgeBase()]),
      "POST /knowledge-bases": () =>
        jsonResponse(
          { error: { code: "kb_name_taken", message: "A knowledge base named “Handbook” already exists" } },
          409,
        ),
    });
    const user = userEvent.setup();
    renderApp("/knowledge-bases");
    await user.type(await screen.findByLabelText("Name"), "Handbook");
    await user.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already exists");
  });

  it("returns to the last used knowledge base", async () => {
    localStorage.setItem("rag.lastKnowledgeBase", "kb2");
    mockApi({
      ...emptyLists,
      "GET /knowledge-bases": () =>
        jsonResponse([knowledgeBase(), knowledgeBase({ id: "kb2", name: "Contracts" })]),
    });
    renderApp("/");
    expect(await screen.findByText("in Contracts")).toBeInTheDocument();
  });

  it("deletes a knowledge base after confirmation", async () => {
    let items = [knowledgeBase()];
    mockApi({
      "GET /knowledge-bases": () => jsonResponse(items),
      "DELETE /knowledge-bases/kb1": () => {
        items = [];
        return new Response(null, { status: 204 });
      },
    });
    const user = userEvent.setup();
    renderApp("/knowledge-bases");
    await user.click(await screen.findByRole("button", { name: "Delete Handbook" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("1 document");
    await user.click(screen.getByRole("button", { name: "Delete knowledge base" }));
    expect(await screen.findByText("No knowledge bases yet")).toBeInTheDocument();
  });

  it("renames a knowledge base", async () => {
    let items = [knowledgeBase()];
    mockApi({
      "GET /knowledge-bases": () => jsonResponse(items),
      "PATCH /knowledge-bases/kb1": ({ body }) => {
        items = [knowledgeBase({ name: (body as { name: string }).name })];
        return jsonResponse(items[0]);
      },
    });
    const user = userEvent.setup();
    renderApp("/knowledge-bases");
    await user.click(await screen.findByRole("button", { name: "Rename Handbook" }));
    const input = screen.getByRole("textbox", { name: "Knowledge base name" });
    await user.clear(input);
    await user.type(input, "Staff handbook{Enter}");
    expect(await screen.findByRole("link", { name: "Staff handbook" })).toBeInTheDocument();
  });
});
