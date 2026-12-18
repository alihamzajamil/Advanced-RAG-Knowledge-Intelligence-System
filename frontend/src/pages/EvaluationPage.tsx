import { FlaskConical, Trash2, X } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { describeError } from "../api/client";
import {
  isActive,
  useDatasets,
  useEvaluations,
  usePresets,
  useRunAction,
  useStartEvaluation,
} from "../api/evaluation";
import { RunProgress, RunStatusBadge } from "../components/evaluation/RunStatus";
import { Button, ConfirmDialog, EmptyState, ErrorNote, PageHeader, Spinner } from "../components/ui";
import { formatDuration, formatRelative, plural } from "../lib/format";
import { DEFAULT_PRESET, presetFile, presetScope } from "../lib/presets";

export function EvaluationPage() {
  const runs = useEvaluations();
  const presets = usePresets();
  const datasets = useDatasets();
  const start = useStartEvaluation();
  const action = useRunAction();
  const navigate = useNavigate();
  const [chosen, setChosen] = useState("");
  const [deleting, setDeleting] = useState<string | null>(null);

  const items = presets.data ?? [];
  // Default to the quickest preset, so a first click doesn't start a half-hour run.
  const selected =
    items.find((p) => presetFile(p) === chosen) ??
    items.find((p) => presetFile(p) === DEFAULT_PRESET) ??
    items[0];
  const scope = selected ? presetScope(selected) : null;
  const dataset = datasets.data?.find(
    (d) => selected && d.file.endsWith(selected.config.dataset.split("/").pop() ?? ""),
  );
  const busy = runs.data?.items.some((r) => isActive(r.status)) ?? false;

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Evaluation"
        description="Measure retrieval and answer quality on a labelled dataset, in isolated indexes that leave your knowledge bases untouched."
      />
      <div className="flex-1 space-y-6 overflow-y-auto px-4 py-6 md:px-8">
        <section
          className="max-w-4xl rounded-lg border border-zinc-200 bg-white p-4"
          aria-label="Start an evaluation"
        >
          <h2 className="font-semibold text-zinc-900">New run</h2>
          {presets.isPending && <Spinner />}
          {presets.isError && <ErrorNote>{describeError(presets.error)}</ErrorNote>}
          {selected && scope && (
            <div className="mt-3 flex flex-wrap items-end gap-3">
              <div className="min-w-56">
                <label htmlFor="preset" className="mb-1 block text-[12px] font-medium text-zinc-600">
                  Preset
                </label>
                <select
                  id="preset"
                  value={presetFile(selected)}
                  onChange={(event) => {
                    setChosen(event.target.value);
                  }}
                  className="h-8 w-full rounded-md border border-zinc-200 bg-white px-2 text-[13px]"
                >
                  {items.map((p) => (
                    <option key={p.file} value={presetFile(p)}>
                      {p.config.name}
                    </option>
                  ))}
                </select>
              </div>
              <Button
                variant="primary"
                loading={start.isPending}
                disabled={busy}
                onClick={() => {
                  start.mutate(presetFile(selected), {
                    onSuccess: (run) => {
                      void navigate(`/evaluation/${run.id}`);
                    },
                  });
                }}
              >
                Run evaluation
              </Button>
              <div className="basis-full text-[12.5px] text-zinc-600">
                <p>{selected.config.description}</p>
                <p className="mt-1 text-zinc-500">
                  {dataset
                    ? `${dataset.name}: ${plural(dataset.questions, "question")} (${dataset.answerable} answerable) · `
                    : ""}
                  {scope.retrieval > 0 && plural(scope.retrieval, "retrieval variant")}
                  {scope.retrieval > 0 && scope.answers > 0 && " · "}
                  {scope.answers > 0 && `${plural(scope.answers, "answer variant")} (needs llama-server)`}
                </p>
                {busy && (
                  <p className="mt-1 text-amber-800">
                    One run at a time: wait for the current run to finish.
                  </p>
                )}
              </div>
            </div>
          )}
          {start.isError && (
            <div className="mt-3">
              <ErrorNote>{describeError(start.error)}</ErrorNote>
            </div>
          )}
        </section>

        {runs.isError && <ErrorNote>{describeError(runs.error)}</ErrorNote>}
        {runs.data?.items.length === 0 && (
          <EmptyState icon={<FlaskConical className="size-6" />} title="No evaluation runs yet">
            Start with the smoke preset: about a minute and a half on this machine.
          </EmptyState>
        )}
        {runs.data && runs.data.items.length > 0 && (
          <div className="max-w-5xl overflow-x-auto rounded-lg border border-zinc-200 bg-white">
            <table className="w-full text-left">
              <thead className="border-b border-zinc-200 bg-zinc-50 text-[12px] text-zinc-500">
                <tr>
                  <th className="px-4 py-2 font-medium">Run</th>
                  <th className="px-4 py-2 font-medium">Status</th>
                  <th className="px-4 py-2 font-medium">Started</th>
                  <th className="px-4 py-2 font-medium">Duration</th>
                  <th className="px-4 py-2" />
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100">
                {runs.data.items.map((run) => (
                  <tr key={run.id} className="align-top">
                    <td className="px-4 py-3">
                      <Link
                        to={`/evaluation/${run.id}`}
                        className="font-medium text-zinc-900 hover:underline"
                      >
                        {run.name}
                      </Link>
                      {run.error && <p className="mt-0.5 text-[12px] text-red-700">{run.error}</p>}
                    </td>
                    <td className="px-4 py-3">
                      <RunStatusBadge status={run.status} />
                      <RunProgress run={run} />
                    </td>
                    <td className="px-4 py-3 text-[12px] text-zinc-500">
                      {formatRelative(run.started_at ?? run.created_at)}
                    </td>
                    <td className="px-4 py-3 text-[12px] text-zinc-600 tabular-nums">
                      {run.started_at && run.finished_at
                        ? formatDuration(
                            new Date(run.finished_at).getTime() - new Date(run.started_at).getTime(),
                          )
                        : "–"}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex justify-end gap-1">
                        {isActive(run.status) ? (
                          <Button
                            size="sm"
                            variant="ghost"
                            aria-label={`Cancel ${run.name}`}
                            onClick={() => {
                              action.mutate({ id: run.id, action: "cancel" });
                            }}
                          >
                            <X className="size-3.5" /> Cancel
                          </Button>
                        ) : (
                          <Button
                            size="sm"
                            variant="ghost"
                            aria-label={`Delete ${run.name}`}
                            onClick={() => {
                              setDeleting(run.id);
                            }}
                          >
                            <Trash2 className="size-3.5" />
                          </Button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      <ConfirmDialog
        open={deleting !== null}
        title="Delete this evaluation run?"
        confirmLabel="Delete run"
        busy={action.isPending}
        onCancel={() => {
          setDeleting(null);
        }}
        onConfirm={() => {
          if (deleting)
            action.mutate(
              { id: deleting, action: "delete" },
              {
                onSuccess: () => {
                  setDeleting(null);
                },
              },
            );
        }}
      >
        Its stored results are permanently deleted.
      </ConfirmDialog>
    </div>
  );
}
