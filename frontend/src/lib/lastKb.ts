const KEY = "rag.lastKnowledgeBase";

export function rememberKnowledgeBase(id: string): void {
  try {
    localStorage.setItem(KEY, id);
  } catch {
    // storage unavailable (private mode): not essential
  }
}

export function lastKnowledgeBase(): string | null {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}
