import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { conversation, document, knowledgeBase, message, source, turnResponse } from "../test/fixtures";
import { jsonResponse, mockApi, sseResponse } from "../test/mockApi";
import { renderApp } from "../test/render";

const base = {
  "GET /knowledge-bases": () => jsonResponse([knowledgeBase()]),
  "GET /knowledge-bases/kb1/documents": () => jsonResponse([document()]),
  "GET /knowledge-bases/kb1/conversations": () =>
    jsonResponse({ items: [conversation()], total: 1, limit: 100, offset: 0 }),
};

function storedConversation() {
  const response = turnResponse();
  return conversation([
    message({ id: "m1", role: "user", content: "How much leave?", position: 0 }),
    message({
      id: "m2",
      role: "assistant",
      position: 1,
      status: "answered",
      content: response.answer,
      answer: response,
    }),
  ]);
}

describe("ChatPage", () => {
  it("shows a stored answer and opens the cited source", async () => {
    mockApi({ ...base, "GET /conversations/c1": () => jsonResponse(storedConversation()) });
    const user = userEvent.setup();
    renderApp("/kb/kb1/chat/c1");

    expect(await screen.findByText(/Employees receive 25 days of annual leave/)).toBeInTheDocument();
    expect(screen.getByText("Grounded")).toBeInTheDocument();
    expect(
      screen.getByText(/retrieval 650 ms · first token 300 ms · generation 1.50 s · total 2.20 s/),
    ).toBeInTheDocument();

    const panel = screen.getByRole("complementary", { name: "Sources panel" });
    expect(within(panel).getByText("1 cited of 2")).toBeInTheDocument();
    expect(within(panel).getByText("Given to the model, not cited")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Source 1" }));
    expect(screen.getByRole("button", { name: "Source 1" })).toHaveClass("bg-zinc-900");
    expect(within(panel).getAllByRole("button", { expanded: true })).toHaveLength(1);
  });

  it("starts a conversation and streams the answer into it", async () => {
    const response = turnResponse();
    let release: () => void = () => undefined;
    const hold = new Promise<void>((resolve) => {
      release = resolve;
    });
    let stored = conversation([]);
    const api = mockApi({
      ...base,
      "POST /knowledge-bases/kb1/conversations": () => jsonResponse(conversation([]), 201),
      "GET /conversations/c1": () => jsonResponse(stored),
      "POST /conversations/c1/messages": () =>
        sseResponse(
          [
            [
              "turn",
              {
                conversation_id: "c1",
                user_message_id: "m1",
                assistant_message_id: "m2",
                rewrite: response.rewrite,
              },
            ],
            ["sources", { sources: response.sources, retrieval: response.retrieval }],
            ["token", { text: "Employees receive " }],
          ],
          { hold },
        ),
    });
    const user = userEvent.setup();
    renderApp("/kb/kb1/chat");

    await user.type(await screen.findByRole("textbox", { name: "Question" }), "How much leave?{Enter}");

    expect(await screen.findByText("Employees receive")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send question" })).toBeDisabled();
    // Which sources the answer cites is only known once it is complete.
    expect(screen.queryByText("Given to the model, not cited")).not.toBeInTheDocument();
    expect(screen.queryByText(/cited of/)).not.toBeInTheDocument();
    expect(
      api.calls.find((c) => c.method === "POST" && c.path === "/conversations/c1/messages")?.body,
    ).toEqual({
      question: "How much leave?",
      stream: true,
    });

    // Another conversation cannot ask meanwhile, and says why.
    await user.click(screen.getByRole("link", { name: "New conversation" }));
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Another conversation is still being answered.",
    );
    expect(screen.getByRole("button", { name: "Send question" })).toBeDisabled();
    await user.click(screen.getByRole("link", { name: "Open it" }));
    expect(await screen.findByText("Employees receive")).toBeInTheDocument();

    stored = storedConversation();
    release();
    expect(await screen.findByText("Grounded")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Stop" })).not.toBeInTheDocument();
  });

  it("stops generating when asked", async () => {
    const api = mockApi({
      ...base,
      "GET /conversations/c1": () => jsonResponse(conversation([])),
      "POST /conversations/c1/messages": ({ signal }) =>
        sseResponse([["token", { text: "Partial answer" }]], { hold: new Promise(() => undefined), signal }),
    });
    const user = userEvent.setup();
    renderApp("/kb/kb1/chat/c1");
    await user.type(await screen.findByRole("textbox", { name: "Question" }), "q{Enter}");
    await screen.findByText("Partial answer");

    await user.click(screen.getByRole("button", { name: "Stop" }));

    expect(await screen.findByText("Stopped before the answer finished.")).toBeInTheDocument();
    expect(screen.getByText("Partial answer")).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Question" })).toBeEnabled();
    // The stored conversation is reloaded afterwards (the server records the answer as cancelled).
    const post = api.calls.findIndex((c) => c.method === "POST");
    await waitFor(() => {
      expect(api.calls.slice(post).some((c) => c.method === "GET" && c.path === "/conversations/c1")).toBe(
        true,
      );
    });
  });

  it("finishes with the done event's answer", async () => {
    const response = turnResponse({ answer: "Final text [Source 1]." });
    mockApi({
      ...base,
      "GET /conversations/c1": () => jsonResponse(conversation([])),
      "POST /conversations/c1/messages": () =>
        sseResponse([
          ["token", { text: "Draft" }],
          ["done", response],
        ]),
    });
    const user = userEvent.setup();
    renderApp("/kb/kb1/chat/c1");
    await user.type(await screen.findByRole("textbox", { name: "Question" }), "q{Enter}");
    expect(await screen.findByText("Final text")).toBeInTheDocument();
  });

  it("explains a refusal", async () => {
    const response = turnResponse({
      status: "refused",
      refusal_reason: "insufficient_evidence",
      answer: "",
      citations: [],
    });
    mockApi({
      ...base,
      "GET /conversations/c1": () =>
        jsonResponse(
          conversation([
            message({ id: "m1", role: "user", content: "Who won the 1998 cup?" }),
            message({ id: "m2", role: "assistant", status: "refused", answer: response }),
          ]),
        ),
    });
    renderApp("/kb/kb1/chat/c1");
    expect(await screen.findByText("Not enough evidence to answer")).toBeInTheDocument();
    expect(screen.getByText(/not relevant enough/)).toBeInTheDocument();
  });

  it("shows a stream error and a busy conversation", async () => {
    mockApi({
      ...base,
      "GET /conversations/c1": () => jsonResponse(conversation([])),
      "POST /conversations/c1/messages": () =>
        jsonResponse({ error: { code: "conversation_busy", message: "busy" } }, 409),
    });
    const user = userEvent.setup();
    renderApp("/kb/kb1/chat/c1");
    await user.type(await screen.findByRole("textbox", { name: "Question" }), "q{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This conversation is still answering a question.",
    );
  });

  it("reports an error event from the stream", async () => {
    mockApi({
      ...base,
      "GET /conversations/c1": () => jsonResponse(conversation([])),
      "POST /conversations/c1/messages": () =>
        sseResponse([
          ["error", { error: { code: "llm_unavailable", message: "The LLM server is unreachable" } }],
        ]),
    });
    const user = userEvent.setup();
    renderApp("/kb/kb1/chat/c1");
    await user.type(await screen.findByRole("textbox", { name: "Question" }), "q{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("The LLM server is unreachable");
  });

  it("marks citations of sources that do not exist", async () => {
    const response = turnResponse({ answer: "Claim [Source 7].", sources: [source(1)] });
    mockApi({
      ...base,
      "GET /conversations/c1": () =>
        jsonResponse(
          conversation([
            message({ id: "m1", role: "user", content: "q" }),
            message({
              id: "m2",
              role: "assistant",
              status: "answered",
              content: response.answer,
              answer: response,
            }),
          ]),
        ),
    });
    renderApp("/kb/kb1/chat/c1");
    expect(await screen.findByRole("button", { name: "Invalid citation 7" })).toBeDisabled();
  });

  it("explains answer warnings in words", async () => {
    const response = turnResponse({ warnings: ["instructions_removed_from_sources", "new_code"] });
    mockApi({
      ...base,
      "GET /conversations/c1": () =>
        jsonResponse(
          conversation([
            message({ id: "m1", role: "user", content: "q" }),
            message({
              id: "m2",
              role: "assistant",
              status: "answered",
              content: response.answer,
              answer: response,
            }),
          ]),
        ),
    });
    renderApp("/kb/kb1/chat/c1");
    expect(
      await screen.findByText(/Instruction-like text in a source was ignored \(possible prompt injection\)/),
    ).toBeInTheDocument();
    expect(screen.getByText(/new_code/)).toBeInTheDocument(); // unknown codes stay visible
  });

  it("asks for documents before questions", async () => {
    mockApi({ ...base, "GET /knowledge-bases/kb1/documents": () => jsonResponse([]) });
    renderApp("/kb/kb1/chat");
    expect(await screen.findByRole("link", { name: "Upload documents" })).toHaveAttribute(
      "href",
      "/kb/kb1/documents",
    );
    await waitFor(() => {
      expect(screen.getByRole("textbox", { name: "Question" })).toBeDisabled();
    });
  });
});

describe("ChatPage on a narrow screen", () => {
  it("opens the sources drawer from a citation and closes it", async () => {
    mockApi({ ...base, "GET /conversations/c1": () => jsonResponse(storedConversation()) });
    const user = userEvent.setup();
    renderApp("/kb/kb1/chat/c1");
    const toggle = await screen.findByRole("button", { name: "Sources" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    await user.click(await screen.findByRole("button", { name: "Source 1" }));
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("complementary", { name: "Sources panel" })).toHaveClass("fixed");

    await user.click(screen.getByRole("button", { name: "Close sources" }));
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("complementary", { name: "Sources panel" })).toHaveClass("hidden");
  });
});
