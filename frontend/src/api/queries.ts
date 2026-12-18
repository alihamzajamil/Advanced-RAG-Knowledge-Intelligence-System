import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { json, request } from "./client";
import type {
  ConversationDetail,
  ConversationList,
  DocumentRead,
  KnowledgeBase,
  KnowledgeBaseCreate,
  UploadResponse,
} from "./types";

export const keys = {
  knowledgeBases: ["knowledge-bases"] as const,
  documents: (kbId: string) => ["knowledge-bases", kbId, "documents"] as const,
  conversations: (kbId: string) => ["knowledge-bases", kbId, "conversations"] as const,
  conversation: (id: string) => ["conversations", id] as const,
};

/** While any document is queued or processing, poll its knowledge base for progress. */
export const PROCESSING_POLL_MS = 1500;

export function isProcessing(document: DocumentRead): boolean {
  return document.status === "queued" || document.status === "processing";
}

// --- knowledge bases ---------------------------------------------------------------------------

export function useKnowledgeBases() {
  return useQuery({
    queryKey: keys.knowledgeBases,
    queryFn: () => request<KnowledgeBase[]>("/knowledge-bases"),
  });
}

export function useCreateKnowledgeBase() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: KnowledgeBaseCreate) => request<KnowledgeBase>("/knowledge-bases", json("POST", body)),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.knowledgeBases }),
  });
}

export function useRenameKnowledgeBase() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, name }: { id: string; name: string }) =>
      request<KnowledgeBase>(`/knowledge-bases/${id}`, json("PATCH", { name })),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.knowledgeBases }),
  });
}

export function useDeleteKnowledgeBase() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => request<undefined>(`/knowledge-bases/${id}`, { method: "DELETE" }),
    onSuccess: (_, id) => {
      client.removeQueries({ queryKey: ["knowledge-bases", id] });
      return client.invalidateQueries({ queryKey: keys.knowledgeBases });
    },
  });
}

// --- documents ---------------------------------------------------------------------------------

export function useDocuments(kbId: string) {
  return useQuery({
    queryKey: keys.documents(kbId),
    queryFn: () => request<DocumentRead[]>(`/knowledge-bases/${kbId}/documents`),
    refetchInterval: (query) => (query.state.data?.some(isProcessing) ? PROCESSING_POLL_MS : false),
  });
}

export function useUploadDocuments(kbId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (files: File[]) => {
      const form = new FormData();
      for (const file of files) form.append("files", file, file.name);
      return request<UploadResponse>(`/knowledge-bases/${kbId}/documents`, {
        method: "POST",
        body: form,
      });
    },
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: keys.documents(kbId) }),
        client.invalidateQueries({ queryKey: keys.knowledgeBases }),
      ]),
  });
}

export function useDocumentAction(kbId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, action }: { id: string; action: "delete" | "reprocess" }) =>
      action === "delete"
        ? request<undefined>(`/documents/${id}`, { method: "DELETE" })
        : request<DocumentRead>(`/documents/${id}/reprocess`, { method: "POST" }),
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: keys.documents(kbId) }),
        client.invalidateQueries({ queryKey: keys.knowledgeBases }),
      ]),
  });
}

// --- conversations -----------------------------------------------------------------------------

export function useConversations(kbId: string) {
  return useQuery({
    queryKey: keys.conversations(kbId),
    queryFn: () => request<ConversationList>(`/knowledge-bases/${kbId}/conversations?limit=100`),
  });
}

export function useConversation(id: string | undefined) {
  return useQuery({
    queryKey: keys.conversation(id ?? ""),
    queryFn: () => request<ConversationDetail>(`/conversations/${id ?? ""}`),
    enabled: id !== undefined,
  });
}

export function useRenameConversation(kbId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) =>
      request(`/conversations/${id}`, json("PATCH", { title })),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.conversations(kbId) }),
  });
}

export function useDeleteConversation(kbId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => request<undefined>(`/conversations/${id}`, { method: "DELETE" }),
    onSuccess: (_, id) => {
      client.removeQueries({ queryKey: keys.conversation(id) });
      return client.invalidateQueries({ queryKey: keys.conversations(kbId) });
    },
  });
}
