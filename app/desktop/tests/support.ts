import { packContext } from "../src/lib/packing.ts";
import type { SubmittedContext } from "../src/protocol.ts";

/** What the app freezes with a plain message: no document, no references. */
export const plainContext: SubmittedContext = {
  projectId: "project-1",
  rootPath: "/project",
  permissionMode: "ask",
  requestedThinkingMode: "normal",
  skillReferences: [],
  projectRules: { text: "", fingerprint: "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855" },
  references: [],
};

/** The same on the wire. */
export const packedPlainContext = packContext(plainContext);
