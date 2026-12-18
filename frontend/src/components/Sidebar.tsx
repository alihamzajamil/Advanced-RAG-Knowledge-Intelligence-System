import { clsx } from "clsx";
import {
  Activity,
  Check,
  FileText,
  FlaskConical,
  Library,
  MessageSquare,
  Pencil,
  Plus,
  Scissors,
  Search,
  Settings,
  Trash2,
  X,
} from "lucide-react";
import { useState } from "react";
import { Link, NavLink, useNavigate, useParams } from "react-router";

import {
  useConversations,
  useDeleteConversation,
  useKnowledgeBases,
  useRenameConversation,
} from "../api/queries";
import type { Conversation } from "../api/types";
import { formatRelative } from "../lib/format";
import { lastKnowledgeBase } from "../lib/lastKb";
import { ConfirmDialog } from "./ui";

const navItem = ({ isActive }: { isActive: boolean }) =>
  clsx(
    "flex h-8 items-center gap-2 rounded-md px-2 text-[13px] transition-colors",
    isActive
      ? "bg-zinc-200/70 font-medium text-zinc-900"
      : "text-zinc-600 hover:bg-zinc-200/50 hover:text-zinc-900",
  );

export function Sidebar() {
  const params = useParams();
  const navigate = useNavigate();
  const knowledgeBases = useKnowledgeBases();
  // Outside a knowledge base (e.g. the list page), keep showing the last one used.
  const last = lastKnowledgeBase();
  const kbId = params.kbId ?? knowledgeBases.data?.find((kb) => kb.id === last)?.id;

  return (
    <aside className="flex w-64 shrink-0 flex-col border-r border-zinc-200 bg-zinc-100/60">
      <div className="flex h-12 items-center gap-2 px-4">
        <div className="flex size-6 items-center justify-center rounded bg-zinc-900 text-[11px] font-bold text-white">
          R
        </div>
        <span className="text-[13px] font-semibold tracking-tight">Knowledge Intelligence</span>
      </div>

      <div className="px-3 pb-3">
        <label
          htmlFor="kb-select"
          className="mb-1 block px-1 text-[11px] font-medium text-zinc-500 uppercase"
        >
          Knowledge base
        </label>
        <select
          id="kb-select"
          value={kbId ?? ""}
          onChange={(event) => {
            if (event.target.value) void navigate(`/kb/${event.target.value}/chat`);
          }}
          className="h-8 w-full rounded-md border border-zinc-200 bg-white px-2 text-[13px] focus:border-zinc-400 focus:outline-none"
        >
          <option value="" disabled>
            {knowledgeBases.data?.length ? "Select…" : "None yet"}
          </option>
          {knowledgeBases.data?.map((kb) => (
            <option key={kb.id} value={kb.id}>
              {kb.name}
            </option>
          ))}
        </select>
      </div>

      <nav className="flex flex-col gap-0.5 px-3" aria-label="Workspace">
        {kbId && (
          <>
            <NavLink to={`/kb/${kbId}/chat`} className={navItem}>
              <MessageSquare className="size-4" aria-hidden /> Chat
            </NavLink>
            <NavLink to={`/kb/${kbId}/documents`} className={navItem}>
              <FileText className="size-4" aria-hidden /> Documents
            </NavLink>
            <NavLink to={`/kb/${kbId}/search`} className={navItem}>
              <Search className="size-4" aria-hidden /> Search
            </NavLink>
            <NavLink to={`/kb/${kbId}/chunking`} className={navItem}>
              <Scissors className="size-4" aria-hidden /> Chunking
            </NavLink>
          </>
        )}
        <NavLink to="/knowledge-bases" end className={navItem}>
          <Library className="size-4" aria-hidden /> Knowledge bases
        </NavLink>
      </nav>

      {kbId ? <ConversationList kbId={kbId} /> : <div className="flex-1" />}

      <nav className="flex flex-col gap-0.5 border-t border-zinc-200 px-3 py-3" aria-label="System">
        <NavLink to="/evaluation" className={navItem}>
          <FlaskConical className="size-4" aria-hidden /> Evaluation
        </NavLink>
        <NavLink to="/performance" className={navItem}>
          <Activity className="size-4" aria-hidden /> Performance
        </NavLink>
        <NavLink to="/settings" className={navItem}>
          <Settings className="size-4" aria-hidden /> Settings
        </NavLink>
      </nav>
    </aside>
  );
}

function ConversationList({ kbId }: { kbId: string }) {
  const conversations = useConversations(kbId);
  const items = conversations.data?.items ?? [];
  return (
    <section className="mt-5 flex min-h-0 flex-1 flex-col" aria-label="Conversations">
      <div className="flex items-center justify-between px-4 pb-1">
        <h2 className="text-[11px] font-medium text-zinc-500 uppercase">Conversations</h2>
        <Link
          to={`/kb/${kbId}/chat`}
          className="rounded p-1 text-zinc-500 hover:bg-zinc-200/60 hover:text-zinc-900"
          aria-label="New conversation"
          title="New conversation"
        >
          <Plus className="size-3.5" />
        </Link>
      </div>
      <ul className="min-h-0 flex-1 overflow-y-auto px-3 pb-3">
        {items.map((conversation) => (
          <ConversationItem key={conversation.id} kbId={kbId} conversation={conversation} />
        ))}
        {conversations.isSuccess && items.length === 0 && (
          <li className="px-2 py-1 text-[12px] text-zinc-400">No conversations yet</li>
        )}
      </ul>
    </section>
  );
}

function ConversationItem({ kbId, conversation }: { kbId: string; conversation: Conversation }) {
  const { conversationId } = useParams();
  const navigate = useNavigate();
  const rename = useRenameConversation(kbId);
  const remove = useDeleteConversation(kbId);
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(conversation.title);
  const [confirming, setConfirming] = useState(false);
  const active = conversationId === conversation.id;

  if (editing) {
    const save = () => {
      const value = title.trim();
      if (value && value !== conversation.title) rename.mutate({ id: conversation.id, title: value });
      setEditing(false);
    };
    return (
      <li className="flex items-center gap-1 py-0.5">
        <input
          autoFocus
          aria-label="Conversation title"
          value={title}
          maxLength={200}
          onChange={(event) => {
            setTitle(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") save();
            if (event.key === "Escape") setEditing(false);
          }}
          className="h-7 min-w-0 flex-1 rounded border border-zinc-300 bg-white px-1.5 text-[13px] focus:outline-none"
        />
        <button
          type="button"
          onClick={save}
          aria-label="Save title"
          className="p-1 text-zinc-600 hover:text-zinc-900"
        >
          <Check className="size-3.5" />
        </button>
        <button
          type="button"
          onClick={() => {
            setEditing(false);
          }}
          aria-label="Cancel rename"
          className="p-1 text-zinc-600 hover:text-zinc-900"
        >
          <X className="size-3.5" />
        </button>
      </li>
    );
  }

  return (
    <li className="group relative">
      <Link
        to={`/kb/${kbId}/chat/${conversation.id}`}
        className={clsx(
          "block rounded-md px-2 py-1.5 pr-14",
          active ? "bg-zinc-200/70" : "hover:bg-zinc-200/50",
        )}
        aria-current={active ? "page" : undefined}
      >
        <span className="block truncate text-[13px] text-zinc-800">{conversation.title}</span>
        <span className="block text-[11px] text-zinc-400">{formatRelative(conversation.updated_at)}</span>
      </Link>
      <div className="absolute top-1.5 right-1 hidden gap-0.5 group-focus-within:flex group-hover:flex">
        <button
          type="button"
          onClick={() => {
            setTitle(conversation.title);
            setEditing(true);
          }}
          className="rounded p-1 text-zinc-500 hover:bg-zinc-300/60 hover:text-zinc-900"
          aria-label={`Rename ${conversation.title}`}
        >
          <Pencil className="size-3" />
        </button>
        <button
          type="button"
          onClick={() => {
            setConfirming(true);
          }}
          className="rounded p-1 text-zinc-500 hover:bg-zinc-300/60 hover:text-red-700"
          aria-label={`Delete ${conversation.title}`}
        >
          <Trash2 className="size-3" />
        </button>
      </div>
      <ConfirmDialog
        open={confirming}
        title="Delete conversation?"
        confirmLabel="Delete"
        busy={remove.isPending}
        onCancel={() => {
          setConfirming(false);
        }}
        onConfirm={() => {
          remove.mutate(conversation.id, {
            onSuccess: () => {
              setConfirming(false);
              if (active) void navigate(`/kb/${kbId}/chat`);
            },
          });
        }}
      >
        “{conversation.title}” and its {conversation.message_count} messages will be permanently deleted.
      </ConfirmDialog>
    </li>
  );
}
