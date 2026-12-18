import { ArrowUp } from "lucide-react";
import { type SyntheticEvent, useState } from "react";

export const MAX_QUESTION_CHARS = 2000;

export function Composer({
  disabled,
  inputDisabled = false,
  placeholder,
  onSubmit,
}: {
  disabled: boolean;
  /** Also lock the text box (sending is impossible, not just busy). */
  inputDisabled?: boolean;
  placeholder: string;
  onSubmit: (question: string) => void;
}) {
  const [value, setValue] = useState("");
  const question = value.trim();

  const submit = (event?: SyntheticEvent) => {
    event?.preventDefault();
    if (!question || disabled) return;
    onSubmit(question);
    setValue("");
  };

  return (
    <form onSubmit={submit} className="relative" aria-label="Ask a question">
      <textarea
        value={value}
        disabled={inputDisabled}
        rows={2}
        maxLength={MAX_QUESTION_CHARS}
        placeholder={placeholder}
        aria-label="Question"
        onChange={(event) => {
          setValue(event.target.value);
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault();
            submit();
          }
        }}
        className="block [field-sizing:content] max-h-48 min-h-[60px] w-full resize-none rounded-lg border border-zinc-300 bg-white py-2.5 pr-12 pl-3.5 shadow-xs placeholder:text-zinc-400 focus:border-zinc-500 focus:outline-none disabled:bg-zinc-100"
      />
      <button
        type="submit"
        disabled={!question || disabled}
        aria-label="Send question"
        className="absolute right-2 bottom-2 flex size-8 items-center justify-center rounded-md bg-zinc-900 text-white hover:bg-zinc-800 disabled:bg-zinc-200 disabled:text-zinc-400"
      >
        <ArrowUp className="size-4" />
      </button>
    </form>
  );
}
