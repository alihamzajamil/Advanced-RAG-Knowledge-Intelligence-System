import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { Conversation } from "../api/types";
import { conversation, document, knowledgeBase } from "../test/fixtures";
import { jsonResponse, mockApi } from "../test/mockApi";
import { renderApp } from "../test/render";

function setup() {
  let items: Conversation[] = [conversation()];
  const api = mockApi({
    "GET /knowledge-bases": () =>
      jsonResponse([knowledgeBase(), knowledgeBase({ id: "kb2", name: "Contracts" })]),
    "GET /knowledge-bases/kb1/documents": () => jsonResponse([document()]),
    "GET /knowledge-bases/kb1/conversations": () =>
      jsonResponse({ items, total: items.length, limit: 100, offset: 0 }),
    "GET /conversations/c1": () => jsonResponse(conversation([])),
    "PATCH /conversations/c1": ({ body }) => {
      items = [{ ...conversation(), title: (body as { title: string }).title }];
      return jsonResponse(items[0]);
    },
    "DELETE /conversations/c1": () => {
      items = [];
      return new Response(null, { status: 204 });
    },
    "GET /knowledge-bases/kb2/documents": () => jsonResponse([]),
    "GET /knowledge-bases/kb2/conversations": () =>
      jsonResponse({ items: [], total: 0, limit: 100, offset: 0 }),
  });
  return api;
}

describe("Sidebar", () => {
  it("links a knowledge base's tools and the system pages", async () => {
    setup();
    renderApp("/kb/kb1/chat");
    const workspace = await screen.findByRole("navigation", { name: "Workspace" });
    expect(within(workspace).getByRole("link", { name: "Search" })).toHaveAttribute("href", "/kb/kb1/search");
    expect(within(workspace).getByRole("link", { name: "Chunking" })).toHaveAttribute(
      "href",
      "/kb/kb1/chunking",
    );
    const system = screen.getByRole("navigation", { name: "System" });
    expect(
      within(system)
        .getAllByRole("link")
        .map((l) => l.getAttribute("href")),
    ).toEqual(["/evaluation", "/performance", "/settings"]);
  });

  it("renames a conversation", async () => {
    const api = setup();
    const user = userEvent.setup();
    renderApp("/kb/kb1/chat/c1");
    const list = await screen.findByRole("region", { name: "Conversations" });

    await user.click(await within(list).findByRole("button", { name: "Rename How much leave?" }));
    const input = screen.getByRole("textbox", { name: "Conversation title" });
    await user.clear(input);
    await user.type(input, "Leave policy{Enter}");

    expect(await within(list).findByText("Leave policy")).toBeInTheDocument();
    expect(api.calls.find((c) => c.method === "PATCH")?.body).toEqual({ title: "Leave policy" });
  });

  it("deletes the open conversation and returns to a new chat", async () => {
    setup();
    const user = userEvent.setup();
    renderApp("/kb/kb1/chat/c1");
    const list = await screen.findByRole("region", { name: "Conversations" });

    await user.click(await within(list).findByRole("button", { name: "Delete How much leave?" }));
    await user.click(screen.getByRole("button", { name: "Delete" }));

    expect(await screen.findByText("New conversation")).toBeInTheDocument();
    expect(await within(list).findByText("No conversations yet")).toBeInTheDocument();
  });

  it("keeps the last knowledge base in view on the list page", async () => {
    setup();
    localStorage.setItem("rag.lastKnowledgeBase", "kb1");
    renderApp("/knowledge-bases");
    expect(await screen.findByRole("link", { name: "Chat" })).toHaveAttribute("href", "/kb/kb1/chat");
    expect(screen.getByLabelText("Knowledge base")).toHaveValue("kb1");
  });

  it("switches knowledge base", async () => {
    setup();
    const user = userEvent.setup();
    renderApp("/kb/kb1/chat");
    await screen.findByText("in Handbook");
    await user.selectOptions(screen.getByLabelText("Knowledge base"), "kb2");
    expect(await screen.findByText("in Contracts")).toBeInTheDocument();
  });
});

describe("Menu on a narrow screen", () => {
  it("opens, and closes when a link is chosen", async () => {
    setup();
    const user = userEvent.setup();
    renderApp("/kb/kb1/chat");
    const open = await screen.findByRole("button", { name: "Open menu" });
    await user.click(open);
    expect(open).toHaveAttribute("aria-expanded", "true");
    await user.click(screen.getByRole("link", { name: "Documents" }));
    expect(open).toHaveAttribute("aria-expanded", "false");
    expect(await screen.findByText("Handbook · Documents")).toBeInTheDocument();
  });
});
