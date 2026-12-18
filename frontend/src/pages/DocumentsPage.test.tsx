import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { document, knowledgeBase } from "../test/fixtures";
import { jsonResponse, mockApi } from "../test/mockApi";
import { renderApp } from "../test/render";

describe("DocumentsPage", () => {
  it("lists documents with their status and errors", async () => {
    mockApi({
      "GET /knowledge-bases": () => jsonResponse([knowledgeBase()]),
      "GET /knowledge-bases/kb1/conversations": () =>
        jsonResponse({ items: [], total: 0, limit: 100, offset: 0 }),
      "GET /knowledge-bases/kb1/documents": () =>
        jsonResponse([
          document(),
          document({
            id: "d2",
            filename: "scan.pdf",
            status: "failed",
            processing_ms: null,
            error_message: "The PDF has no extractable text",
          }),
        ]),
    });
    renderApp("/kb/kb1/documents");
    expect(await screen.findByText("policy.pdf")).toBeInTheDocument();
    expect(screen.getByText("Ready")).toBeInTheDocument();
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(screen.getByText("The PDF has no extractable text")).toBeInTheDocument();
    expect(screen.getByText("1.03 s")).toBeInTheDocument();
  });

  it("uploads files and lists the ones the server rejected", async () => {
    let documents = [] as ReturnType<typeof document>[];
    const api = mockApi({
      "GET /knowledge-bases": () => jsonResponse([knowledgeBase()]),
      "GET /knowledge-bases/kb1/conversations": () =>
        jsonResponse({ items: [], total: 0, limit: 100, offset: 0 }),
      "GET /knowledge-bases/kb1/documents": () => jsonResponse(documents),
      "POST /knowledge-bases/kb1/documents": () => {
        documents = [document({ status: "queued", processing_ms: null, chunk_count: null })];
        return jsonResponse(
          {
            documents,
            rejected: [
              { filename: "photo.png", code: "unsupported_file_type", message: "Unsupported file type" },
            ],
          },
          202,
        );
      },
    });
    const user = userEvent.setup({ applyAccept: false });
    renderApp("/kb/kb1/documents");

    await screen.findByText("No documents yet");
    await user.upload(screen.getByTestId("file-input"), [
      new File(["%PDF"], "policy.pdf", { type: "application/pdf" }),
      new File(["x"], "photo.png", { type: "image/png" }),
    ]);

    expect(await screen.findByText(/1 file was not accepted/)).toBeInTheDocument();
    expect(screen.getByText("photo.png")).toBeInTheDocument();
    expect(await screen.findByText("Queued")).toBeInTheDocument();
    const upload = api.calls.find((c) => c.method === "POST");
    expect(upload?.body).toBeInstanceOf(FormData);
    expect((upload?.body as FormData).getAll("files")).toHaveLength(2);
  });

  it("explains why every file was rejected", async () => {
    mockApi({
      "GET /knowledge-bases": () => jsonResponse([knowledgeBase()]),
      "GET /knowledge-bases/kb1/conversations": () =>
        jsonResponse({ items: [], total: 0, limit: 100, offset: 0 }),
      "GET /knowledge-bases/kb1/documents": () => jsonResponse([]),
      "POST /knowledge-bases/kb1/documents": () =>
        jsonResponse(
          {
            error: {
              code: "no_valid_files",
              message: "None of the uploaded files could be accepted.",
              details: [
                {
                  filename: "diagram.png",
                  code: "unsupported_file_type",
                  message: "Unsupported file type '.png'",
                },
              ],
            },
          },
          422,
        ),
    });
    const user = userEvent.setup({ applyAccept: false });
    renderApp("/kb/kb1/documents");
    await screen.findByText("No documents yet");
    await user.upload(
      screen.getByTestId("file-input"),
      new File(["x"], "diagram.png", { type: "image/png" }),
    );
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("1 file was not accepted");
    expect(alert).toHaveTextContent("diagram.png: Unsupported file type '.png'");
  });

  it("deletes a document after confirmation", async () => {
    let documents = [document()];
    const api = mockApi({
      "GET /knowledge-bases": () => jsonResponse([knowledgeBase()]),
      "GET /knowledge-bases/kb1/conversations": () =>
        jsonResponse({ items: [], total: 0, limit: 100, offset: 0 }),
      "GET /knowledge-bases/kb1/documents": () => jsonResponse(documents),
      "DELETE /documents/doc1": () => {
        documents = [];
        return new Response(null, { status: 204 });
      },
    });
    const user = userEvent.setup();
    renderApp("/kb/kb1/documents");

    await user.click(await screen.findByRole("button", { name: "Delete policy.pdf" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(api.calls.some((c) => c.method === "DELETE")).toBe(false);

    await user.click(screen.getByRole("button", { name: "Delete policy.pdf" }));
    await user.click(screen.getByRole("button", { name: "Delete document" }));
    expect(await screen.findByText("No documents yet")).toBeInTheDocument();
  });
});
