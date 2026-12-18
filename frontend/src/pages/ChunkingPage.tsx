import { clsx } from "clsx";
import { Plus, Scissors, X } from "lucide-react";
import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import {
  type ChunkingConfig,
  MAX_CONFIGS,
  STRATEGIES,
  type Strategy,
  useApplyChunking,
  useCompareChunking,
  usePreviewChunking,
} from "../api/chunking";
import { describeError } from "../api/client";
import { useDocuments, useKnowledgeBases } from "../api/queries";
import { Badge, Button, ConfirmDialog, EmptyState, ErrorNote, PageHeader } from "../components/ui";
import {
  DEFAULT_CHUNKING,
  STAT_COLUMNS,
  bestOf,
  configLabel,
  defaultConfigs,
  sameConfig,
} from "../lib/chunking";
import { formatPages } from "../lib/format";

function NumberField({
  label,
  value,
  min,
  max,
  onChange,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  onChange: (v: number) => void;
}) {
  return (
    <label className="flex flex-col text-[11px] text-zinc-500">
      {label}
      <input
        type="number"
        value={value}
        min={min}
        max={max}
        onChange={(event) => {
          const v = Number(event.target.value);
          if (Number.isFinite(v)) onChange(v);
        }}
        className="mt-0.5 h-7 w-20 rounded-md border border-zinc-200 bg-white px-1.5 text-[12.5px] text-zinc-900 tabular-nums"
      />
    </label>
  );
}

function ConfigEditor({
  index,
  config,
  onChange,
  onRemove,
}: {
  index: number;
  config: ChunkingConfig;
  onChange: (c: ChunkingConfig) => void;
  onRemove?: () => void;
}) {
  const strategy = config.strategy;
  return (
    <fieldset className="flex flex-wrap items-end gap-3 rounded-md border border-zinc-200 bg-white px-3 py-2">
      <legend className="sr-only">Configuration {index + 1}</legend>
      <span className="w-4 pb-1.5 text-[12px] text-zinc-400 tabular-nums">{index + 1}</span>
      <label className="flex flex-col text-[11px] text-zinc-500">
        Strategy
        <select
          value={strategy}
          onChange={(event) => {
            onChange({ ...config, strategy: event.target.value as Strategy });
          }}
          className="mt-0.5 h-7 rounded-md border border-zinc-200 bg-white px-1.5 text-[12.5px] text-zinc-900"
          title={STRATEGIES.find((s) => s.value === strategy)?.help}
        >
          {STRATEGIES.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
      </label>
      <NumberField
        label="Size (tokens)"
        value={config.chunk_size}
        min={16}
        max={4096}
        onChange={(v) => {
          onChange({ ...config, chunk_size: v });
        }}
      />
      {(strategy === "fixed" || strategy === "recursive") && (
        <NumberField
          label="Overlap"
          value={config.chunk_overlap}
          min={0}
          max={2048}
          onChange={(v) => {
            onChange({ ...config, chunk_overlap: v });
          }}
        />
      )}
      {strategy === "semantic" && (
        <NumberField
          label="Breakpoint pct."
          value={config.semantic_breakpoint_percentile}
          min={1}
          max={99}
          onChange={(v) => {
            onChange({ ...config, semantic_breakpoint_percentile: v });
          }}
        />
      )}
      <span className="flex-1" />
      {onRemove && (
        <Button size="sm" variant="ghost" aria-label={`Remove configuration ${index + 1}`} onClick={onRemove}>
          <X className="size-3.5" />
        </Button>
      )}
    </fieldset>
  );
}

export function ChunkingPage() {
  const { kbId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const knowledgeBase = useKnowledgeBases().data?.find((kb) => kb.id === kbId);
  const documents = useDocuments(kbId);
  const ready = (documents.data ?? []).filter((d) => d.status === "ready");
  const documentId = params.get("document") ?? ready[0]?.id ?? "";
  const document = ready.find((d) => d.id === documentId);

  const [configs, setConfigs] = useState<ChunkingConfig[] | null>(null);
  const current = configs ?? defaultConfigs(knowledgeBase?.chunking);
  const compare = useCompareChunking(documentId);
  const preview = usePreviewChunking(documentId);
  const apply = useApplyChunking(kbId);
  const [previewIndex, setPreviewIndex] = useState<number | null>(null);
  const [applying, setApplying] = useState<ChunkingConfig | null>(null);

  const results = compare.data?.document_id === documentId ? compare.data.results : null;
  const stats = results?.map((r) => r.stats) ?? [];

  const update = (next: ChunkingConfig[]) => {
    setConfigs(next);
  };

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Chunking"
        description="Chunk one document several ways and compare the results. Nothing is stored until you apply a configuration."
      />
      <div className="flex-1 space-y-6 overflow-y-auto px-4 py-6 md:px-8">
        {documents.isSuccess && ready.length === 0 && (
          <EmptyState icon={<Scissors className="size-6" />} title="No processed documents">
            <Link to={`/kb/${kbId}/documents`} className="underline">
              Upload a document
            </Link>{" "}
            first; comparisons run on its extracted text.
          </EmptyState>
        )}
        {ready.length > 0 && (
          <>
            <div className="flex max-w-4xl flex-wrap items-end gap-3">
              <div className="min-w-64 flex-1">
                <label
                  htmlFor="chunk-document"
                  className="mb-1 block text-[11px] font-medium text-zinc-500 uppercase"
                >
                  Document
                </label>
                <select
                  id="chunk-document"
                  value={documentId}
                  onChange={(event) => {
                    setParams({ document: event.target.value });
                    setPreviewIndex(null);
                  }}
                  className="h-8 w-full rounded-md border border-zinc-200 bg-white px-2 text-[13px]"
                >
                  {ready.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.filename}
                    </option>
                  ))}
                </select>
              </div>
              {knowledgeBase && (
                <p className="pb-2 text-[12px] text-zinc-500">
                  Knowledge base uses{" "}
                  <span className="font-medium text-zinc-700">{configLabel(knowledgeBase.chunking)}</span>
                  {knowledgeBase.chunking_is_default && " (server default)"}
                </p>
              )}
            </div>

            <section aria-labelledby="configs" className="max-w-4xl space-y-2">
              <h2 id="configs" className="font-semibold text-zinc-900">
                Configurations
              </h2>
              {current.map((config, i) => (
                <ConfigEditor
                  key={i}
                  index={i}
                  config={config}
                  onChange={(c) => {
                    update(current.map((x, j) => (j === i ? c : x)));
                  }}
                  onRemove={
                    current.length > 1
                      ? () => {
                          update(current.filter((_, j) => j !== i));
                        }
                      : undefined
                  }
                />
              ))}
              <div className="flex gap-2">
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={current.length >= MAX_CONFIGS}
                  onClick={() => {
                    update([
                      ...current,
                      { ...(knowledgeBase?.chunking ?? DEFAULT_CHUNKING), strategy: "semantic" },
                    ]);
                  }}
                >
                  <Plus className="size-3.5" /> Add configuration
                </Button>
                <Button
                  variant="primary"
                  loading={compare.isPending}
                  onClick={() => {
                    setPreviewIndex(null);
                    compare.mutate(current);
                  }}
                >
                  Compare
                </Button>
              </div>
              {compare.isError && <ErrorNote>{describeError(compare.error)}</ErrorNote>}
            </section>
          </>
        )}

        {results && document && (
          <section aria-labelledby="comparison" className="space-y-2">
            <h2 id="comparison" className="font-semibold text-zinc-900">
              {document.filename}: {compare.data?.total_tokens.toLocaleString()} tokens
            </h2>
            <p className="text-[12px] text-zinc-500">
              Sizes are in embedding-model tokens. The better value is in bold where one direction is clearly
              better; structure-aware cuts and few mixed sections usually retrieve better, but only an
              evaluation run measures that.
            </p>
            <div className="overflow-x-auto rounded-lg border border-zinc-200 bg-white">
              <table className="w-full text-[12.5px] tabular-nums">
                <thead className="border-b border-zinc-200 bg-zinc-50 text-zinc-500">
                  <tr>
                    <th className="px-3 py-2 text-left font-medium">Configuration</th>
                    {STAT_COLUMNS.map((c) => (
                      <th
                        key={c.label}
                        className="px-3 py-2 text-right font-medium whitespace-nowrap"
                        title={c.help}
                      >
                        {c.label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-100">
                  {results.map((r, i) => {
                    const inUse = knowledgeBase ? sameConfig(r.config, knowledgeBase.chunking) : false;
                    return (
                      <tr key={i} className={clsx(previewIndex === i && "bg-sky-50/60")}>
                        <th
                          scope="row"
                          className="px-3 py-2 text-left font-normal whitespace-nowrap text-zinc-800"
                        >
                          {configLabel(r.config)} {inUse && <Badge tone="blue">in use</Badge>}
                          <div className="mt-1 flex gap-1">
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => {
                                setPreviewIndex(i);
                                preview.mutate(r.config);
                              }}
                            >
                              Preview
                            </Button>
                            {!inUse && (
                              <Button
                                size="sm"
                                variant="ghost"
                                onClick={() => {
                                  setApplying(r.config);
                                }}
                              >
                                Use
                              </Button>
                            )}
                          </div>
                        </th>
                        {STAT_COLUMNS.map((c) => {
                          const v = c.value(r.stats);
                          const best = bestOf(c, stats);
                          return (
                            <td
                              key={c.label}
                              className={clsx(
                                "px-3 py-2 text-right",
                                best === v ? "font-semibold text-zinc-900" : "text-zinc-600",
                              )}
                            >
                              {c.format(v)}
                            </td>
                          );
                        })}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {previewIndex !== null && (
          <section aria-labelledby="preview" className="max-w-4xl space-y-2">
            <h2 id="preview" className="font-semibold text-zinc-900">
              Preview{results?.[previewIndex] ? `: ${configLabel(results[previewIndex].config)}` : ""}
            </h2>
            {preview.isPending && <p className="text-[13px] text-zinc-500">Chunking…</p>}
            {preview.isError && <ErrorNote>{describeError(preview.error)}</ErrorNote>}
            {preview.data && (
              <>
                <ol className="space-y-2">
                  {preview.data.chunks.map((chunk) => {
                    const pages = formatPages(chunk.page_start, chunk.page_end);
                    return (
                      <li
                        key={chunk.ordinal}
                        className="rounded-md border border-zinc-200 bg-white px-3 py-2"
                      >
                        <p className="mb-1 flex flex-wrap gap-x-2 text-[11.5px] text-zinc-500 tabular-nums">
                          <span className="font-medium text-zinc-700">#{chunk.ordinal + 1}</span>
                          <span>{chunk.token_count} tokens</span>
                          {pages && <span>{pages}</span>}
                          {chunk.section_path.length > 0 && (
                            <span className="truncate">{chunk.section_path.join(" › ")}</span>
                          )}
                          {chunk.section_paths.length > 1 && (
                            <Badge tone="amber">{chunk.section_paths.length} sections</Badge>
                          )}
                        </p>
                        <p className="line-clamp-6 text-[12.5px] whitespace-pre-wrap text-zinc-700">
                          {chunk.text}
                        </p>
                      </li>
                    );
                  })}
                </ol>
                {preview.data.stats.chunk_count > preview.data.chunks.length && (
                  <p className="text-[12px] text-zinc-500">
                    First {preview.data.chunks.length} of {preview.data.stats.chunk_count} chunks.
                  </p>
                )}
              </>
            )}
          </section>
        )}
      </div>
      <ConfirmDialog
        open={applying !== null}
        title="Use this chunking for the knowledge base?"
        confirmLabel="Apply and reprocess"
        busy={apply.isPending}
        onCancel={() => {
          setApplying(null);
          apply.reset();
        }}
        onConfirm={() => {
          if (applying)
            apply.mutate(
              { config: applying, reprocess: true },
              {
                onSuccess: () => {
                  setApplying(null);
                },
              },
            );
        }}
      >
        {applying && (
          <>
            New uploads will use <span className="font-medium">{configLabel(applying)}</span>, and the{" "}
            {knowledgeBase?.document_count ?? 0} existing documents are re-chunked and re-embedded in the
            background. Answers may be slower until that finishes.
          </>
        )}
        {apply.isError && <span className="mt-2 block text-red-700">{describeError(apply.error)}</span>}
      </ConfirmDialog>
    </div>
  );
}
