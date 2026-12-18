import { ArrowLeft, Download } from "lucide-react";
import { Link, useParams } from "react-router";

import { API_BASE, describeError } from "../api/client";
import { isActive, resultOf, useEvaluation, useRunAction } from "../api/evaluation";
import { AnswerResults } from "../components/evaluation/AnswerResults";
import { AnswerQuestions, RetrievalQuestions } from "../components/evaluation/QuestionDetail";
import { RetrievalResults } from "../components/evaluation/RetrievalResults";
import { RunProgress, RunStatusBadge } from "../components/evaluation/RunStatus";
import { Button, EmptyState, ErrorNote, PageHeader, Spinner } from "../components/ui";
import { formatDuration } from "../lib/format";

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-[11px] font-medium text-zinc-500 uppercase">{label}</dt>
      <dd className="mt-0.5 text-[13px] text-zinc-900 tabular-nums">{children}</dd>
    </div>
  );
}

export function EvaluationRunPage() {
  const { runId = "" } = useParams();
  const run = useEvaluation(runId);
  const action = useRunAction();
  const result = resultOf(run.data);

  if (run.isPending) {
    return (
      <div className="p-8">
        <Spinner />
      </div>
    );
  }
  if (run.isError) {
    return (
      <div className="p-8">
        <ErrorNote>{describeError(run.error)}</ErrorNote>
      </div>
    );
  }
  const data = run.data;
  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title={data.name}
        description={
          <span className="flex items-center gap-2">
            <RunStatusBadge status={data.status} />
            {result?.description}
          </span>
        }
        actions={
          <>
            <Link
              to="/evaluation"
              className="flex items-center gap-1 text-[13px] whitespace-nowrap text-zinc-600 hover:text-zinc-900"
            >
              <ArrowLeft className="size-3.5" /> All runs
            </Link>
            {isActive(data.status) && (
              <Button
                size="sm"
                variant="secondary"
                loading={action.isPending}
                onClick={() => {
                  action.mutate({ id: data.id, action: "cancel" });
                }}
              >
                Cancel run
              </Button>
            )}
            {data.status === "completed" && (
              <a
                href={`${API_BASE}/evaluations/${data.id}/report`}
                download={`${data.name}.md`}
                className="flex h-7 items-center gap-1 rounded-md border border-zinc-200 bg-white px-2.5 text-xs text-zinc-700 hover:bg-zinc-50"
              >
                <Download className="size-3.5" /> Report
              </a>
            )}
          </>
        }
      />
      <div className="flex-1 space-y-8 overflow-y-auto px-4 py-6 md:px-8">
        {isActive(data.status) && (
          <div className="max-w-xl">
            <p className="text-[13px] text-zinc-600">
              {data.status === "queued"
                ? "Waiting to start…"
                : "Running. Results appear when every variant has finished."}
            </p>
            <RunProgress run={data} />
          </div>
        )}
        {data.error && <ErrorNote>{data.error}</ErrorNote>}
        {!isActive(data.status) && !result && !data.error && <EmptyState title="This run has no results" />}
        {result && (
          <>
            <dl className="grid max-w-4xl grid-cols-2 gap-4 sm:grid-cols-4">
              <Fact label="Dataset">{result.dataset.name}</Fact>
              <Fact label="Questions">
                {result.dataset.questions} ({result.dataset.answerable} answerable)
              </Fact>
              <Fact label="Duration">{formatDuration(result.duration_s * 1000)}</Fact>
              <Fact label="Machine">
                {String(result.environment.system ?? "")} {String(result.environment.machine ?? "")},{" "}
                {String(result.environment.cpu_count ?? "?")} CPUs
              </Fact>
            </dl>
            {result.retrieval.length > 0 && <RetrievalResults entries={result.retrieval} />}
            {result.answers.length > 0 && <AnswerResults entries={result.answers} />}
            {result.retrieval.length > 0 && <RetrievalQuestions entries={result.retrieval} />}
            {result.answers.length > 0 && <AnswerQuestions entries={result.answers} />}
          </>
        )}
      </div>
    </div>
  );
}
