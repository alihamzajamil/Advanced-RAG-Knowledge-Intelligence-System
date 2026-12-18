import type {
  ConversationDetail,
  DocumentRead,
  KnowledgeBase,
  MessageRead,
  Source,
  TurnResponse,
} from "../api/types";

const NOW = "2026-12-17T10:00:00Z";

export function knowledgeBase(overrides: Partial<KnowledgeBase> = {}): KnowledgeBase {
  return {
    id: "kb1",
    name: "Handbook",
    description: null,
    chunking: {
      strategy: "recursive",
      size_unit: "tokens",
      chunk_size: 400,
      chunk_overlap: 60,
      min_chunk_size: 50,
      max_chunk_size: 800,
      semantic_breakpoint_percentile: 95,
      semantic_buffer_size: 1,
    },
    chunking_is_default: true,
    embedding_model: "bge-small-en-v1.5",
    document_count: 1,
    indexed_chunk_count: 12,
    stale_document_count: 0,
    created_at: NOW,
    updated_at: NOW,
    ...overrides,
  } as KnowledgeBase;
}

export function document(overrides: Partial<DocumentRead> = {}): DocumentRead {
  return {
    id: "doc1",
    knowledge_base_id: "kb1",
    filename: "policy.pdf",
    format: "pdf",
    status: "ready",
    size_bytes: 20480,
    sha256: "x",
    title: null,
    page_count: 3,
    char_count: 9000,
    chunk_count: 12,
    chunking_config: null,
    embedding_model: "bge-small-en-v1.5",
    processing_ms: 1030,
    processing_stats: null,
    warnings: [],
    error_code: null,
    error_message: null,
    created_at: NOW,
    updated_at: NOW,
    processed_at: NOW,
    ...overrides,
  };
}

export function source(number: number, overrides: Partial<Source> = {}): Source {
  return {
    number,
    cited: true,
    chunk_id: `chunk${number}`,
    document_id: "doc1",
    filename: "policy.pdf",
    title: null,
    section_path: ["Leave", "Annual leave"],
    page_start: 2,
    page_end: 2,
    char_start: 0,
    char_end: 100,
    text: `Passage ${number}: employees receive 25 days of annual leave.`,
    tokens: 20,
    score: 0.03,
    rerank_score: 0.91,
    ...overrides,
  };
}

export function turnResponse(overrides: Partial<TurnResponse> = {}): TurnResponse {
  return {
    question: "How much leave?",
    answer: "Employees receive 25 days of annual leave [Source 1].",
    status: "answered",
    refusal_reason: null,
    citations: [1],
    sources: [source(1), source(2, { cited: false, text: "Passage 2: unrelated." })],
    grounding: {
      status: "grounded",
      cited_sources: [1],
      invalid_citations: [],
      sentences: 1,
      uncited_sentences: [],
      unsupported_numbers: [],
      weakly_supported_sentences: [],
      lexical_support: 0.9,
    },
    verification: null,
    retrieval: {
      mode: "hybrid",
      reranked: true,
      embedding_model: "bge-small-en-v1.5",
      reranker_model: "ms-marco-MiniLM-L-6-v2",
      top_rerank_score: 0.91,
      candidates: { dense: 20, keyword: 20, fused: 30 },
      timings_ms: {},
      context_tokens: 40,
      skipped_duplicates: 0,
      skipped_over_budget: 0,
    },
    llm: {
      model: "qwen3-4b",
      prompt_tokens: 400,
      cached_prompt_tokens: 0,
      completion_tokens: 14,
      finish_reason: "stop",
      prompt_ms: 900,
      generation_ms: 1500,
    },
    timings_ms: { retrieval: 650, time_to_first_token: 300, generation: 1500, total: 2200 },
    warnings: [],
    conversation_id: "c1",
    user_message_id: "m1",
    assistant_message_id: "m2",
    rewrite: {
      original_question: "How much leave?",
      standalone_question: "How much leave?",
      rewritten: false,
      reason: "standalone",
      duration_ms: 0,
    },
    ...overrides,
  };
}

export function message(overrides: Partial<MessageRead>): MessageRead {
  return {
    id: "m",
    position: 0,
    role: "user",
    content: "",
    status: null,
    standalone_question: null,
    answer: null,
    created_at: NOW,
    ...overrides,
  };
}

export function conversation(messages: MessageRead[] = []): ConversationDetail {
  return {
    id: "c1",
    knowledge_base_id: "kb1",
    title: "How much leave?",
    message_count: messages.length,
    created_at: NOW,
    updated_at: NOW,
    messages,
  };
}
