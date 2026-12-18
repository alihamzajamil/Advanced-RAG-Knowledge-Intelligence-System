import { createContext, useContext } from "react";

import type { useTurnStream } from "./useTurnStream";

export type TurnStream = ReturnType<typeof useTurnStream>;

export const TurnStreamContext = createContext<TurnStream | null>(null);

export function useTurnStreamContext(): TurnStream {
  const stream = useContext(TurnStreamContext);
  if (!stream) throw new Error("useTurnStreamContext needs a TurnStreamProvider");
  return stream;
}
