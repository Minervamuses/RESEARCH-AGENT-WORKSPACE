import type { BackendActionName } from "../backend.ts";

/**
 * Everything this window can be waiting for. The backend runs one main
 * operation at a time; buttons and handlers both follow this one rule, so a
 * request that would be refused is not offered.
 */
export interface WindowWork {
  /** Start, restart, shut down, diagnostics or creating a conversation. */
  action: boolean;
  workspace: boolean;
  document: boolean;
  /** Adding, removing, exporting, or changing the style of citations. */
  citation: boolean;
  approval: boolean;
  /** A turn runs, or its Stop has not finished. */
  turn: boolean;
}

export function isIdle(work: WindowWork): boolean {
  return !Object.values(work).some(Boolean);
}

export type RestartChoice = "unavailable" | "restart" | "confirm";

/** Restart is the way out of anything that hangs, so only another start or stop blocks it. */
export function restartChoice(input: {
  activeAction: BackendActionName | null;
  /** The process exists, or it crashed and can be replaced. */
  backendExists: boolean;
  turnRunning: boolean;
}): RestartChoice {
  const changing = input.activeAction === "start" || input.activeAction === "restart" || input.activeAction === "shutdown";
  if (changing || !input.backendExists) return "unavailable";
  return input.turnRunning ? "confirm" : "restart";
}

export const RESTART_QUESTION = "Restart the backend and stop the running turn?\n\nThe turn is saved as interrupted and can be sent again.";
