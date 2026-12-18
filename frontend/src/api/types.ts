/** Friendly names for the generated OpenAPI types (src/api/schema.d.ts, `npm run api:types`). */
import type { components } from "./schema";

type Schemas = components["schemas"];

export type KnowledgeBase = Schemas["KnowledgeBaseRead"];
export type KnowledgeBaseCreate = Schemas["KnowledgeBaseCreate"];
export type DocumentRead = Schemas["DocumentRead"];
export type DocumentStatus = Schemas["DocumentStatus"];
export type UploadResponse = Schemas["UploadResponse"];
export type RejectedFile = Schemas["RejectedFile"];
export type Conversation = Schemas["ConversationRead"];
export type ConversationList = Schemas["ConversationList"];
export type ConversationDetail = Schemas["ConversationDetail"];
export type MessageRead = Schemas["MessageRead"];
export type MessageCreate = Schemas["MessageCreate"];
export type AnswerResponse = Schemas["AnswerResponse"];
export type TurnResponse = Schemas["TurnResponse"];
export type Source = Schemas["SourceRead"];
export type Grounding = Schemas["GroundingRead"];
export type RetrievalSummary = Schemas["RetrievalSummary"];
export type Rewrite = Schemas["RewriteRead"];

/** The API's error body: `{"error": {code, message, request_id, details}}`. */
export interface ErrorBody {
  error: { code: string; message: string; request_id?: string | null; details?: unknown };
}

/** Events of a streamed conversation turn (POST /conversations/{id}/messages, stream: true). */
export type TurnEvent =
  | {
      event: "turn";
      data: {
        conversation_id: string;
        user_message_id: string;
        assistant_message_id: string;
        rewrite: Rewrite;
      };
    }
  | { event: "sources"; data: { sources: Source[]; retrieval: RetrievalSummary } }
  | { event: "token"; data: { text: string } }
  | { event: "done"; data: TurnResponse }
  | { event: "error"; data: ErrorBody };
