import assert from "node:assert/strict";
import test from "node:test";

import { BackendClientError } from "../src/backend.ts";
import { createResearchStore } from "../src/lib/researchStore.ts";
import type { ResearchReport } from "../src/protocol.ts";

const report = (projectId: string, more: Partial<ResearchReport> = {}): ResearchReport =>
  ({ projectId, overview: "", updatedAt: null, skipped: [], pendingTurns: 0, edited: false, items: [], ...more });
const settle = () => new Promise<void>((resolve) => { setImmediate(resolve); });

class Backend {
  saved = new Map<string, ResearchReport>();
  sent: string[] = [];
  updates: { requestId: string; resolve: (value: ResearchReport) => void; reject: (error: unknown) => void }[] = [];
  cancelled = 0;
  researchStatusTracked = ({ projectId, refresh }: { projectId: string; refresh: boolean }) => {
    const requestId = `request-${this.sent.push(`${refresh ? "update" : "read"} ${projectId}`)}`;
    if (!refresh) return { requestId, result: Promise.resolve(this.saved.get(projectId) ?? report(projectId)) };
    return { requestId, result: new Promise<ResearchReport>((resolve, reject) => { this.updates.push({ requestId, resolve, reject }); }) };
  };
  researchCancel = async () => { this.cancelled += 1; return { status: "stopped" as const }; };
}

test("the first open updates new turns once; later opens only read", async () => {
  const backend = new Backend();
  backend.saved.set("p1", report("p1", { pendingTurns: 2 }));
  const store = createResearchStore(backend);
  void store.open("p1");
  await settle();
  assert.equal(store.getState().updating, true);
  assert.equal(store.getState().report?.pendingTurns, 2, "the saved report shows while the update runs");
  const [update] = backend.updates;
  assert.equal(store.receive(update.requestId, "stage.changed", { stage: "research", completed: 1, total: 3 }), true);
  assert.deepEqual(store.getState().progress, { completed: 1, total: 3 });
  assert.equal(store.receive("another-request", "stage.changed", { stage: "thinking" }), false);
  update.resolve(report("p1"));
  await settle();
  assert.deepEqual(store.getState(), { report: report("p1"), updating: false, progress: null, issue: null });

  await store.open("p1");
  assert.deepEqual(backend.sent, ["read p1", "update p1", "read p1"]);
});

test("nothing updates by itself without new turns or over a report edited by hand", async () => {
  const backend = new Backend();
  backend.saved.set("p2", report("p2", { pendingTurns: 4, edited: true }));
  const store = createResearchStore(backend);
  await store.open("p1");
  await store.open("p2");
  assert.deepEqual(backend.sent, ["read p1", "read p2"]);
  assert.equal(store.getState().report?.projectId, "p2");
});

test("a failed update says why and shows the part it saved", async () => {
  const backend = new Backend();
  const store = createResearchStore(backend);
  await store.open("p1");
  const update = store.update("p1");
  void store.update("p1");
  assert.equal(backend.updates.length, 1, "one update at a time");
  backend.saved.set("p1", report("p1", { overview: "first batch", pendingTurns: 1 }));
  backend.updates[0].reject(new BackendClientError({ code: "RESEARCH_FAILED", message: "The model timed out.", retryable: true, source: "business" }));
  await update;
  assert.deepEqual(store.getState(), {
    report: backend.saved.get("p1"), updating: false, progress: null, issue: "The model timed out.",
  });
});

test("an answer from before a restart or another project is dropped", async () => {
  const backend = new Backend();
  const store = createResearchStore(backend);
  await store.open("p1");
  const lost = store.update("p1");
  store.interrupt();
  assert.equal(store.getState().updating, false);
  assert.equal(store.receive(backend.updates[0].requestId, "stage.changed", { stage: "research", completed: 0, total: 1 }), false);
  await store.open("p2");
  const second = store.update("p2");
  backend.updates[0].reject(new Error("backend stopped"));
  await lost;
  assert.equal(store.getState().updating, true, "the old update does not end the new one");
  assert.equal(store.getState().issue, null);
  backend.updates[1].resolve(report("p2", { overview: "new" }));
  await second;
  assert.equal(store.getState().report?.overview, "new");
});

test("Cancel asks the backend and leaves the end to the update", async () => {
  const backend = new Backend();
  const store = createResearchStore(backend);
  await store.open("p1");
  const update = store.update("p1");
  store.cancel();
  assert.equal(backend.cancelled, 1);
  assert.equal(store.getState().updating, true);
  backend.updates[0].resolve(report("p1", { pendingTurns: 1 }));
  await update;
  assert.equal(store.getState().updating, false);
});
