import { Library, Pencil, Trash2 } from "lucide-react";
import { type SyntheticEvent, useState } from "react";
import { Link, useNavigate } from "react-router";

import { describeError } from "../api/client";
import {
  useCreateKnowledgeBase,
  useDeleteKnowledgeBase,
  useKnowledgeBases,
  useRenameKnowledgeBase,
} from "../api/queries";
import type { KnowledgeBase } from "../api/types";
import {
  Badge,
  Button,
  ConfirmDialog,
  EmptyState,
  ErrorNote,
  PageHeader,
  Spinner,
  TextInput,
} from "../components/ui";
import { formatRelative, plural } from "../lib/format";

export function KnowledgeBasesPage() {
  const knowledgeBases = useKnowledgeBases();
  const create = useCreateKnowledgeBase();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");

  const submit = (event: SyntheticEvent) => {
    event.preventDefault();
    if (!name.trim()) return;
    create.mutate(
      { name: name.trim(), description: description.trim() },
      {
        onSuccess: (kb) => {
          setName("");
          setDescription("");
          void navigate(`/kb/${kb.id}/documents`);
        },
      },
    );
  };

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Knowledge bases"
        description="Each knowledge base has its own documents, index and conversations."
      />
      <div className="flex-1 overflow-y-auto px-4 py-6 md:px-8">
        <form
          onSubmit={submit}
          className="mb-6 flex max-w-3xl flex-wrap items-end gap-2 rounded-lg border border-zinc-200 bg-white p-4"
          aria-label="Create a knowledge base"
        >
          <div className="min-w-48 flex-1">
            <label htmlFor="kb-name" className="mb-1 block text-[12px] font-medium text-zinc-600">
              Name
            </label>
            <TextInput
              id="kb-name"
              value={name}
              maxLength={200}
              placeholder="e.g. HR policies"
              onChange={(event) => {
                setName(event.target.value);
              }}
            />
          </div>
          <div className="min-w-64 flex-[2]">
            <label htmlFor="kb-description" className="mb-1 block text-[12px] font-medium text-zinc-600">
              Description <span className="font-normal text-zinc-400">(optional)</span>
            </label>
            <TextInput
              id="kb-description"
              value={description}
              maxLength={2000}
              onChange={(event) => {
                setDescription(event.target.value);
              }}
            />
          </div>
          <Button type="submit" variant="primary" loading={create.isPending} disabled={!name.trim()}>
            Create
          </Button>
          {create.isError && (
            <div className="w-full">
              <ErrorNote>{describeError(create.error)}</ErrorNote>
            </div>
          )}
        </form>

        {knowledgeBases.isPending && <Spinner />}
        {knowledgeBases.isError && <ErrorNote>{describeError(knowledgeBases.error)}</ErrorNote>}
        {knowledgeBases.data?.length === 0 && (
          <EmptyState icon={<Library className="size-6" />} title="No knowledge bases yet">
            Create one above, then upload PDF, DOCX, TXT or Markdown files to it.
          </EmptyState>
        )}
        {knowledgeBases.data && knowledgeBases.data.length > 0 && (
          <div className="max-w-5xl overflow-x-auto rounded-lg border border-zinc-200 bg-white">
            <table className="w-full text-left">
              <thead className="border-b border-zinc-200 bg-zinc-50 text-[12px] text-zinc-500">
                <tr>
                  <th className="px-4 py-2 font-medium">Name</th>
                  <th className="px-4 py-2 font-medium">Documents</th>
                  <th className="px-4 py-2 font-medium">Chunks</th>
                  <th className="px-4 py-2 font-medium">Chunking</th>
                  <th className="px-4 py-2 font-medium">Updated</th>
                  <th className="px-4 py-2" />
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100">
                {knowledgeBases.data.map((kb) => (
                  <KnowledgeBaseRow key={kb.id} kb={kb} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

function KnowledgeBaseRow({ kb }: { kb: KnowledgeBase }) {
  const rename = useRenameKnowledgeBase();
  const remove = useDeleteKnowledgeBase();
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(kb.name);
  const [confirming, setConfirming] = useState(false);

  return (
    <tr className="align-top">
      <td className="px-4 py-3">
        {editing ? (
          <form
            className="flex gap-1.5"
            onSubmit={(event) => {
              event.preventDefault();
              if (name.trim())
                rename.mutate(
                  { id: kb.id, name: name.trim() },
                  {
                    onSuccess: () => {
                      setEditing(false);
                    },
                  },
                );
            }}
          >
            <TextInput
              autoFocus
              aria-label="Knowledge base name"
              value={name}
              maxLength={200}
              onChange={(event) => {
                setName(event.target.value);
              }}
              onKeyDown={(event) => {
                if (event.key === "Escape") setEditing(false);
              }}
            />
            <Button type="submit" size="sm" loading={rename.isPending}>
              Save
            </Button>
          </form>
        ) : (
          <>
            <Link to={`/kb/${kb.id}/chat`} className="font-medium text-zinc-900 hover:underline">
              {kb.name}
            </Link>
            {kb.description && <p className="text-[12px] text-zinc-500">{kb.description}</p>}
          </>
        )}
        {rename.isError && <p className="mt-1 text-[12px] text-red-700">{describeError(rename.error)}</p>}
      </td>
      <td className="px-4 py-3 text-zinc-700">
        <Link to={`/kb/${kb.id}/documents`} className="hover:underline">
          {kb.document_count}
        </Link>
        {kb.stale_document_count > 0 && (
          <span className="ml-2">
            <Badge tone="amber">{kb.stale_document_count} stale</Badge>
          </span>
        )}
      </td>
      <td className="px-4 py-3 text-zinc-700">{kb.indexed_chunk_count?.toLocaleString("en") ?? "–"}</td>
      <td className="px-4 py-3 text-[12px] text-zinc-600">
        {kb.chunking.strategy},{" "}
        {plural(kb.chunking.chunk_size, kb.chunking.size_unit === "tokens" ? "token" : "word")}
        {kb.chunking_is_default && <span className="text-zinc-400"> (default)</span>}
      </td>
      <td className="px-4 py-3 text-[12px] text-zinc-500">{formatRelative(kb.updated_at)}</td>
      <td className="px-4 py-3">
        <div className="flex justify-end gap-1">
          <Button
            size="sm"
            variant="ghost"
            aria-label={`Rename ${kb.name}`}
            onClick={() => {
              setName(kb.name);
              setEditing(true);
            }}
          >
            <Pencil className="size-3.5" />
          </Button>
          <Button
            size="sm"
            variant="ghost"
            aria-label={`Delete ${kb.name}`}
            onClick={() => {
              setConfirming(true);
            }}
          >
            <Trash2 className="size-3.5" />
          </Button>
        </div>
        <ConfirmDialog
          open={confirming}
          title={`Delete “${kb.name}”?`}
          confirmLabel="Delete knowledge base"
          busy={remove.isPending}
          onCancel={() => {
            setConfirming(false);
          }}
          onConfirm={() => {
            remove.mutate(kb.id, {
              onSuccess: () => {
                setConfirming(false);
              },
            });
          }}
        >
          Its {plural(kb.document_count, "document")}, their stored files, index entries and all conversations
          will be permanently deleted.
          {remove.isError && <p className="mt-2 text-red-700">{describeError(remove.error)}</p>}
        </ConfirmDialog>
      </td>
    </tr>
  );
}
