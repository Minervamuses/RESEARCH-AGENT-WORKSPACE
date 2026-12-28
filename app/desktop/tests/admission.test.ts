import assert from "node:assert/strict";
import test from "node:test";

import { isIdle, restartChoice, type WindowWork } from "../src/lib/admission.ts";

const nothing: WindowWork = { action: false, workspace: false, document: false, citation: false, approval: false, turn: false };

test("any one kind of work keeps the window from starting another", () => {
  assert.equal(isIdle(nothing), true);
  for (const kind of Object.keys(nothing)) assert.equal(isIdle({ ...nothing, [kind]: true }), false, kind);
});

test("Restart works whenever a backend exists and asks before it ends a turn", () => {
  const backend = { activeAction: null, backendExists: true, turnRunning: false };
  assert.equal(restartChoice(backend), "restart");
  assert.equal(restartChoice({ ...backend, turnRunning: true }), "confirm");
  assert.equal(restartChoice({ ...backend, activeAction: "diagnostics" }), "restart");
  assert.equal(restartChoice({ ...backend, activeAction: "diagnostics" }), "restart");
  assert.equal(restartChoice({ ...backend, backendExists: false }), "unavailable");
  for (const activeAction of ["start", "restart", "shutdown"] as const) {
    assert.equal(restartChoice({ ...backend, activeAction, turnRunning: true }), "unavailable");
  }
});
