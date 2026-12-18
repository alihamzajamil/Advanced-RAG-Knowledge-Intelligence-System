import { CircleCheck, CircleX } from "lucide-react";

import { describeError } from "../api/client";
import { useServerConfig } from "../api/observability";
import { ErrorNote, PageHeader, Spinner } from "../components/ui";
import { SECTION_TITLES, display, envName, flatten } from "../lib/config";

function LlmStatus({ llm }: { llm: Record<string, unknown> }) {
  const reachable = llm.reachable === true;
  return (
    <div
      role="status"
      className="flex max-w-4xl items-start gap-2 rounded-lg border border-zinc-200 bg-white px-4 py-3 text-[13px]"
    >
      {reachable ? (
        <CircleCheck className="mt-0.5 size-4 shrink-0 text-emerald-700" aria-hidden />
      ) : (
        <CircleX className="mt-0.5 size-4 shrink-0 text-red-700" aria-hidden />
      )}
      <div>
        <p className="font-medium text-zinc-900">
          {reachable ? `llama-server is running: ${display(llm.model)}` : "llama-server is not reachable"}
        </p>
        <p className="text-zinc-500">
          {reachable
            ? `Context ${display(llm.context_size)} tokens · ${display(llm.slots)} slot(s) · ${display(llm.build)} · ${display(llm.base_url)}`
            : `Expected at ${display(llm.base_url)}. Search and evaluation of retrieval still work; to answer questions, start it with scripts/run_llama_server.sh.`}
        </p>
      </div>
    </div>
  );
}

export function SettingsPage() {
  const config = useServerConfig();
  const data = config.data;
  const models = (data?.models ?? {}) as Record<string, unknown>;
  const llm = (models.llm ?? {}) as Record<string, unknown>;

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Settings"
        description="The server's effective configuration. It is read from environment variables (or backend/.env) at start-up, so changes need a restart; chunking can also be set per knowledge base."
      />
      <div className="flex-1 space-y-6 overflow-y-auto px-4 py-6 md:px-8">
        {config.isPending && <Spinner />}
        {config.isError && <ErrorNote>{describeError(config.error)}</ErrorNote>}
        {data && (
          <>
            <LlmStatus llm={llm} />
            <div className="grid max-w-5xl gap-4 lg:grid-cols-2">
              {Object.entries(data).map(([section, value]) => {
                const rows = flatten(section === "models" ? { ...models, llm: undefined } : value).filter(
                  ([key]) => !key.startsWith("llm"),
                );
                return (
                  <section
                    key={section}
                    aria-labelledby={`settings-${section}`}
                    className="rounded-lg border border-zinc-200 bg-white"
                  >
                    <h2
                      id={`settings-${section}`}
                      className="border-b border-zinc-200 px-4 py-2 text-[13px] font-semibold text-zinc-900"
                    >
                      {SECTION_TITLES[section] ?? section}
                    </h2>
                    <dl className="divide-y divide-zinc-100 text-[12.5px]">
                      {rows.map(([key, v]) => {
                        const env = envName(section, key);
                        return (
                          <div key={key || section} className="flex items-baseline gap-3 px-4 py-1.5">
                            <dt className="min-w-0 flex-1 text-zinc-600" title={env ?? undefined}>
                              {(key || section).replaceAll("_", " ")}
                            </dt>
                            <dd className="max-w-[60%] text-right break-words text-zinc-900 tabular-nums">
                              {v}
                            </dd>
                          </div>
                        );
                      })}
                    </dl>
                  </section>
                );
              })}
            </div>
            <p className="max-w-4xl text-[12px] text-zinc-500">
              Hover a retrieval, generation, chunking or conversation setting for the environment variable
              that sets it. The full list is in .env.example.
            </p>
          </>
        )}
      </div>
    </div>
  );
}
