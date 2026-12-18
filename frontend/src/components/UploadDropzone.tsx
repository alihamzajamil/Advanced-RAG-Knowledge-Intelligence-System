import { clsx } from "clsx";
import { Upload } from "lucide-react";
import { type DragEvent, useRef, useState } from "react";

const ACCEPTED = [".pdf", ".docx", ".txt", ".md", ".markdown"];

export function UploadDropzone({
  disabled,
  onFiles,
}: {
  disabled?: boolean;
  onFiles: (files: File[]) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);

  const drop = (event: DragEvent) => {
    event.preventDefault();
    setOver(false);
    if (disabled) return;
    const files = Array.from(event.dataTransfer.files);
    if (files.length) onFiles(files);
  };

  return (
    <div
      onDragOver={(event) => {
        event.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => {
        setOver(false);
      }}
      onDrop={drop}
      className={clsx(
        "flex flex-col items-center justify-center rounded-lg border border-dashed px-6 py-8 text-center transition-colors",
        over ? "border-zinc-500 bg-zinc-100" : "border-zinc-300 bg-white",
      )}
    >
      <Upload className="mb-2 size-5 text-zinc-400" aria-hidden />
      <p className="text-[13px] text-zinc-700">
        Drop files here, or{" "}
        <button
          type="button"
          disabled={disabled}
          onClick={() => input.current?.click()}
          className="font-medium text-zinc-900 underline underline-offset-2 disabled:text-zinc-400"
        >
          choose files
        </button>
      </p>
      <p className="mt-1 text-[12px] text-zinc-400">PDF, DOCX, TXT or Markdown · several at once</p>
      <input
        ref={input}
        type="file"
        multiple
        accept={ACCEPTED.join(",")}
        className="hidden"
        data-testid="file-input"
        onChange={(event) => {
          const files = Array.from(event.target.files ?? []);
          event.target.value = "";
          if (files.length) onFiles(files);
        }}
      />
    </div>
  );
}
