// Writing requirements saved for one document: what a turn may carry.
import type { SubmittedContext, WritingSpecDto } from "../protocol.ts";

/**
 * The part of a document's requirements a new turn sends: the author's saved
 * text while it is enabled. Requirements changed outside Writing, damaged or
 * paused ones are left out, and the turn says so.
 */
export function writingForSubmission(spec: WritingSpecDto | null): SubmittedContext["writingSpec"] {
  if (spec === null || spec.status !== "saved" || spec.enabled !== true || spec.text === null || spec.version === null) {
    return undefined;
  }
  return { path: spec.path, version: spec.version, text: spec.text };
}
