import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { createApi } from "../src/api.ts";
import { checkSubmissionSize } from "../src/lib/composer.ts";
import { packContext, unpackContext } from "../src/lib/packing.ts";
import type { JsonObject, PackedSubmittedContext, SubmittedContext } from "../src/protocol.ts";

const { context, packed } = JSON.parse(
  readFileSync(new URL("../protocol/v1/packed_context.json", import.meta.url), "utf8"),
) as { context: SubmittedContext; packed: PackedSubmittedContext };

test("packing gives the backend's form and unpacking gives the context back", () => {
  assert.deepEqual(packContext(context), packed);
  assert.deepEqual(unpackContext(packed), context);
});

test("the api packs what it sends and unpacks what it shows", async () => {
  const sent: JsonObject[] = [];
  const turn = { turnId: "t", userText: "q" };
  const api = createApi({
    requestTracked: (_method: string, params: JsonObject) => {
      sent.push(params);
      return { requestId: "r", result: Promise.resolve({ items: [{ ...turn, submittedContext: packed }, { ...turn, submittedContext: null }] }) };
    },
  } as never, async () => null as never);
  await api.sessionTurnTracked({ text: "q", turnId: "t", retry: false, submittedContext: context }).result;
  assert.deepEqual(sent[0].submittedContext, packed);
  const page = await api.sessionTranscript({ projectId: "p", sessionId: "s" });
  assert.deepEqual(page.items.map((item) => item.submittedContext), [context, null]);
});

test("twenty references into one long document count its text once", () => {
  const [reference] = context.references;
  assert.ok(reference.kind === "document" && context.documentContext !== undefined);
  const sourceText = "第一段🙂\r\n" + "字".repeat(100_000);
  const references = Array.from({ length: 20 }, (_, index) => ({
    ...reference, referenceId: `r${index}`,
    document: { ...reference.document, snapshot: { ...reference.document.snapshot, sourceText } },
  }));
  const long = { ...context, documentContext: { ...context.documentContext, sourceText }, references };
  assert.doesNotThrow(() => checkSubmissionSize("改短", long));
  assert.throws(() => checkSubmissionSize("字".repeat(300_000), long), /1 MiB input limit/);
});
