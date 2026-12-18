import { clsx } from "clsx";
import { Menu } from "lucide-react";
import { lazy, Suspense, useEffect, useState } from "react";
import { Navigate, Outlet, Route, Routes, useParams } from "react-router";

import { useKnowledgeBases } from "./api/queries";
import { Sidebar } from "./components/Sidebar";
import { EmptyState, Spinner } from "./components/ui";
import { TurnStreamProvider } from "./hooks/TurnStreamProvider";
import { lastKnowledgeBase, rememberKnowledgeBase } from "./lib/lastKb";
import { ChatPage } from "./pages/ChatPage";
import { DocumentsPage } from "./pages/DocumentsPage";
import { KnowledgeBasesPage } from "./pages/KnowledgeBasesPage";

// The analysis pages (charts, comparisons) load on first visit, so the chat and documents
// path does not download them.
const SearchPage = lazy(() => import("./pages/SearchPage").then((m) => ({ default: m.SearchPage })));
const ChunkingPage = lazy(() => import("./pages/ChunkingPage").then((m) => ({ default: m.ChunkingPage })));
const EvaluationPage = lazy(() =>
  import("./pages/EvaluationPage").then((m) => ({ default: m.EvaluationPage })),
);
const EvaluationRunPage = lazy(() =>
  import("./pages/EvaluationRunPage").then((m) => ({ default: m.EvaluationRunPage })),
);
const PerformancePage = lazy(() =>
  import("./pages/PerformancePage").then((m) => ({ default: m.PerformancePage })),
);
const SettingsPage = lazy(() => import("./pages/SettingsPage").then((m) => ({ default: m.SettingsPage })));

function Shell() {
  // Below md the sidebar is a menu that slides in; choosing a link or knowledge base closes it.
  const [menuOpen, setMenuOpen] = useState(false);
  return (
    <TurnStreamProvider>
      <div className="flex h-full">
        {menuOpen && (
          <div
            className="fixed inset-0 z-30 bg-zinc-900/20 md:hidden"
            aria-hidden
            onClick={() => {
              setMenuOpen(false);
            }}
          />
        )}
        <div
          id="app-menu"
          className={clsx(
            "fixed inset-y-0 left-0 z-40 bg-zinc-50 shadow-xl md:static md:flex md:shadow-none",
            menuOpen ? "flex" : "hidden",
          )}
          onClickCapture={(event) => {
            if ((event.target as HTMLElement).closest("a")) setMenuOpen(false);
          }}
          onChange={() => {
            setMenuOpen(false);
          }}
        >
          <Sidebar />
        </div>
        <main className="flex min-w-0 flex-1 flex-col">
          <div className="flex h-11 shrink-0 items-center gap-2 border-b border-zinc-200 bg-white px-3 md:hidden">
            <button
              type="button"
              onClick={() => {
                setMenuOpen(true);
              }}
              aria-label="Open menu"
              aria-expanded={menuOpen}
              aria-controls="app-menu"
              className="rounded p-1.5 text-zinc-600 hover:bg-zinc-100"
            >
              <Menu className="size-4" />
            </button>
            <span className="text-[13px] font-semibold">Knowledge Intelligence</span>
          </div>
          <div className="min-h-0 flex-1">
            <Suspense
              fallback={
                <div className="p-8">
                  <Spinner />
                </div>
              }
            >
              <Outlet />
            </Suspense>
          </div>
        </main>
      </div>
    </TurnStreamProvider>
  );
}

/** Routes under /kb/:kbId: remember the knowledge base, or say it no longer exists. */
function KnowledgeBaseScope() {
  const { kbId = "" } = useParams();
  const knowledgeBases = useKnowledgeBases();
  const exists = knowledgeBases.data?.some((kb) => kb.id === kbId);
  useEffect(() => {
    if (exists) rememberKnowledgeBase(kbId);
  }, [exists, kbId]);
  if (knowledgeBases.isSuccess && !exists) {
    return (
      <EmptyState title="Knowledge base not found">
        It may have been deleted. Choose another one in the sidebar.
      </EmptyState>
    );
  }
  return <Outlet />;
}

/** Start where the user left off, else at the first knowledge base, else at the list. */
function Home() {
  const knowledgeBases = useKnowledgeBases();
  if (knowledgeBases.isPending) {
    return (
      <div className="p-8">
        <Spinner />
      </div>
    );
  }
  const items = knowledgeBases.data ?? [];
  const last = lastKnowledgeBase();
  const target = items.find((kb) => kb.id === last) ?? items[0];
  return <Navigate to={target ? `/kb/${target.id}/chat` : "/knowledge-bases"} replace />;
}

export function App() {
  return (
    <Routes>
      <Route element={<Shell />}>
        <Route index element={<Home />} />
        <Route path="knowledge-bases" element={<KnowledgeBasesPage />} />
        <Route path="kb/:kbId" element={<KnowledgeBaseScope />}>
          <Route index element={<Navigate to="chat" replace />} />
          <Route path="chat" element={<ChatPage />} />
          <Route path="chat/:conversationId" element={<ChatPage />} />
          <Route path="documents" element={<DocumentsPage />} />
          <Route path="search" element={<SearchPage />} />
          <Route path="chunking" element={<ChunkingPage />} />
        </Route>
        <Route path="evaluation" element={<EvaluationPage />} />
        <Route path="evaluation/:runId" element={<EvaluationRunPage />} />
        <Route path="performance" element={<PerformancePage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="*" element={<EmptyState title="Page not found" />} />
      </Route>
    </Routes>
  );
}
