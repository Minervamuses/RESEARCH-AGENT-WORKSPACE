// The research status of the opened project. An update runs beside other work and never blocks it.
import type { Api } from "../api.ts";
import type { JsonObject, ResearchReport } from "../protocol.ts";
import { workspaceError } from "./errors.ts";
import { createStore, type Store } from "./store.ts";

export interface ResearchState {
  report: ResearchReport | null;
  updating: boolean;
  progress: { completed: number; total: number } | null;
  issue: string | null;
}

export interface ResearchStore extends Store<ResearchState> {
  /** Show the saved report; the first time a project opens, also update it when turns are new. */
  open: (projectId: string) => Promise<void>;
  update: (projectId: string) => Promise<void>;
  cancel: () => void;
  /** Take a progress event of the running update; returns whether it was one. */
  receive: (requestId: string, event: string, data: JsonObject) => boolean;
  /** The backend that ran the update is gone. */
  interrupt: () => void;
}

export function createResearchStore(api: Pick<Api, "researchStatusTracked" | "researchCancel">): ResearchStore {
  const store = createStore<ResearchState>({ report: null, updating: false, progress: null, issue: null });
  const opened = new Set<string>();
  let running: { requestId: string } | null = null;
  // Changes with the project and the backend, so an answer meant for an earlier one is dropped.
  let binding = 0;

  const read = (projectId: string) => api.researchStatusTracked({ projectId, refresh: false }).result;

  /** Run *work* and report its failure, both only while this project stays open. */
  const during = async (projectId: string, work: (show: (report: ResearchReport) => boolean) => Promise<void>) => {
    const started = binding;
    const show = (report: ResearchReport) => {
      if (binding !== started) return false;
      store.update({ report });
      return true;
    };
    store.update({ issue: null });
    try {
      await work(show);
    } catch (error) {
      if (binding !== started) return;
      store.update({ issue: workspaceError(error).message });
      // A failed update keeps the batches it finished.
      const saved = await read(projectId).catch(() => null);
      if (saved !== null) show(saved);
    }
  };

  const runUpdate = async (projectId: string, show: (report: ResearchReport) => boolean) => {
    if (running !== null) return;
    const { requestId, result } = api.researchStatusTracked({ projectId, refresh: true });
    const run = running = { requestId };
    store.update({ updating: true });
    try {
      show(await result);
    } finally {
      if (running === run) {
        running = null;
        store.update({ updating: false, progress: null });
      }
    }
  };

  return {
    getState: store.getState,
    subscribe: store.subscribe,
    open: (projectId) => {
      binding += 1;
      if (store.getState().report?.projectId !== projectId) store.update({ report: null });
      return during(projectId, async (show) => {
        // Counted across backend restarts, even if the automatic update fails.
        const first = !opened.has(projectId);
        opened.add(projectId);
        const saved = await read(projectId);
        if (show(saved) && first && saved.pendingTurns > 0 && !saved.edited) await runUpdate(projectId, show);
      });
    },
    update: (projectId) => during(projectId, (show) => runUpdate(projectId, show)),
    cancel: () => {
      // The update itself answers with what it had saved.
      void api.researchCancel().catch((error: unknown) => store.update({ issue: workspaceError(error).message }));
    },
    receive: (requestId, event, { stage, completed, total }) => {
      if (running?.requestId !== requestId) return false;
      if (event === "stage.changed" && stage === "research" && typeof completed === "number" && typeof total === "number" &&
          completed >= 0 && completed < total) store.update({ progress: { completed, total } });
      return true;
    },
    interrupt: () => {
      binding += 1;
      running = null;
      store.update({ updating: false, progress: null });
    },
  };
}
