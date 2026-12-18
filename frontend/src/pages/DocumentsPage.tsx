import { AlertCircle, FileText, RotateCw, Trash2 } from "lucide-react";
import { useState } from "react";
import { useParams } from "react-router";

import { ApiError, describeError } from "../api/client";
import { useDocumentAction, useDocuments, useKnowledgeBases, useUploadDocuments } from "../api/queries";
import type { DocumentRead, RejectedFile } from "../api/types";
import { UploadDropzone } from "../components/UploadDropzone";
import {
  Badge,
  Button,
  ConfirmDialog,
  EmptyState,
  ErrorNote,
  PageHeader,
  Spinner,
  type Tone,
} from "../components/ui";
import { formatBytes, formatMs, formatRelative } from "../lib/format";

const STATUS: Record<DocumentRead["status"], { tone: Tone; label: string }> = {
  queued: { tone: "neutral", label: "Queued" },
  processing: { tone: "blue", label: "Processing" },
  ready: { tone: "green", label: "Ready" },
  failed: { tone: "red", label: "Failed" },
};

export function DocumentsPage() {
  const { kbId = "" } = useParams();
  const knowledgeBase = useKnowledgeBases().data?.find((kb) => kb.id === kbId);
  const documents = useDocuments(kbId);
  const upload = useUploadDocuments(kbId);
  const [rejected, setRejected] = useState<RejectedFile[]>([]);

  const onFiles = (files: File[]) => {
    setRejected([]);
    upload.mutate(files, {
      onSuccess: (result) => {
        setRejected(result.rejected);
      },
      onError: (error) => {
        // Every file rejected: the API answers 422 with the per-file reasons in `details`.
        if (error instanceof ApiError && error.code === "no_valid_files" && Array.isArray(error.details)) {
          setRejected(error.details as RejectedFile[]);
        }
      },
    });
  };

  const rows = documents.data ?? [];
  const processing = rows.filter((d) => d.status === "queued" || d.status === "processing").length;

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title={knowledgeBase ? `${knowledgeBase.name} · Documents` : "Documents"}
        description={
          processing > 0
            ? `${processing} of ${rows.length} processing…`
            : `${rows.length} document${rows.length === 1 ? "" : "s"}`
        }
      />
      <div className="flex-1 space-y-5 overflow-y-auto px-4 py-6 md:px-8">
        <div className="max-w-5xl space-y-2">
          <UploadDropzone disabled={upload.isPending} onFiles={onFiles} />
          {upload.isPending && (
            <p className="flex items-center gap-2 text-[12px] text-zinc-500">
              <Spinner className="size-3.5" /> Uploading…
            </p>
          )}
          {upload.isError && rejected.length === 0 && <ErrorNote>{describeError(upload.error)}</ErrorNote>}
          {rejected.length > 0 && (
            <ErrorNote>
              <p className="font-medium">
                {rejected.length} file{rejected.length === 1 ? " was" : "s were"} not accepted:
              </p>
              <ul className="mt-1 list-disc pl-5">
                {rejected.map((file) => (
                  <li key={file.filename}>
                    <span className="font-medium">{file.filename}</span>: {file.message}
                  </li>
                ))}
              </ul>
            </ErrorNote>
          )}
        </div>

        {documents.isPending && <Spinner />}
        {documents.isError && <ErrorNote>{describeError(documents.error)}</ErrorNote>}
        {documents.isSuccess && rows.length === 0 && (
          <EmptyState icon={<FileText className="size-6" />} title="No documents yet">
            Uploaded files are extracted, chunked and indexed in the background.
          </EmptyState>
        )}
        {rows.length > 0 && (
          <div className="max-w-5xl overflow-x-auto rounded-lg border border-zinc-200 bg-white">
            <table className="w-full text-left">
              <thead className="border-b border-zinc-200 bg-zinc-50 text-[12px] text-zinc-500">
                <tr>
                  <th className="px-4 py-2 font-medium">File</th>
                  <th className="px-4 py-2 font-medium">Status</th>
                  <th className="hidden px-4 py-2 font-medium lg:table-cell">Pages</th>
                  <th className="px-4 py-2 font-medium">Chunks</th>
                  <th className="px-4 py-2 font-medium">Processing</th>
                  <th className="hidden px-4 py-2 font-medium lg:table-cell">Uploaded</th>
                  <th className="px-4 py-2" />
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100">
                {rows.map((document) => (
                  <DocumentRow key={document.id} kbId={kbId} document={document} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

function DocumentRow({ kbId, document }: { kbId: string; document: DocumentRead }) {
  const action = useDocumentAction(kbId);
  const [confirming, setConfirming] = useState(false);
  const status = STATUS[document.status];
  const busy = document.status === "queued" || document.status === "processing";

  return (
    <tr className="align-top">
      <td className="max-w-80 px-4 py-3">
        <p className="truncate font-medium text-zinc-900" title={document.filename}>
          {document.filename}
        </p>
        <p className="text-[12px] text-zinc-500">
          {document.format.toUpperCase()} · {formatBytes(document.size_bytes)}
          {document.title && document.title !== document.filename && <> · {document.title}</>}
        </p>
        {document.status === "failed" && document.error_message && (
          <p className="mt-1 flex items-start gap-1 text-[12px] text-red-700">
            <AlertCircle className="mt-0.5 size-3.5 shrink-0" aria-hidden />
            {document.error_message}
          </p>
        )}
      </td>
      <td className="px-4 py-3">
        <Badge tone={status.tone}>
          {busy && <span className="size-1.5 animate-pulse rounded-full bg-current" aria-hidden />}
          {status.label}
        </Badge>
      </td>
      <td className="hidden px-4 py-3 text-zinc-700 lg:table-cell">{document.page_count ?? "–"}</td>
      <td className="px-4 py-3 text-zinc-700">{document.chunk_count ?? "–"}</td>
      <td className="px-4 py-3 text-zinc-700">{formatMs(document.processing_ms)}</td>
      <td className="hidden px-4 py-3 text-[12px] text-zinc-500 lg:table-cell">
        {formatRelative(document.created_at)}
      </td>
      <td className="px-4 py-3">
        <div className="flex justify-end gap-1">
          <Button
            size="sm"
            variant="ghost"
            disabled={busy || action.isPending}
            aria-label={`Reprocess ${document.filename}`}
            title="Reprocess"
            onClick={() => {
              action.mutate({ id: document.id, action: "reprocess" });
            }}
          >
            <RotateCw className="size-3.5" />
          </Button>
          <Button
            size="sm"
            variant="ghost"
            aria-label={`Delete ${document.filename}`}
            title="Delete"
            onClick={() => {
              setConfirming(true);
            }}
          >
            <Trash2 className="size-3.5" />
          </Button>
        </div>
        {action.isError && (
          <p className="mt-1 text-right text-[12px] text-red-700">{describeError(action.error)}</p>
        )}
        <ConfirmDialog
          open={confirming}
          title={`Delete ${document.filename}?`}
          confirmLabel="Delete document"
          busy={action.isPending}
          onCancel={() => {
            setConfirming(false);
          }}
          onConfirm={() => {
            action.mutate(
              { id: document.id, action: "delete" },
              {
                onSuccess: () => {
                  setConfirming(false);
                },
              },
            );
          }}
        >
          The file, its chunks and its index entries will be permanently deleted. Answers already given keep
          their quoted sources.
        </ConfirmDialog>
      </td>
    </tr>
  );
}
