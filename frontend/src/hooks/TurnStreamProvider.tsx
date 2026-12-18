import type { ReactNode } from "react";

import { TurnStreamContext } from "./turnStreamContext";
import { useTurnStream } from "./useTurnStream";

/** Holds the streaming turn above the routes, so it survives navigating to a new conversation. */
export function TurnStreamProvider({ children }: { children: ReactNode }) {
  const stream = useTurnStream();
  return <TurnStreamContext.Provider value={stream}>{children}</TurnStreamContext.Provider>;
}
