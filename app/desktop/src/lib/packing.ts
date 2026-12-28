import type { PackedSubmittedContext, SubmittedContext } from "../protocol.ts";

// On the wire a document snapshot points into `texts`, which holds each different
// text once; in the app it carries its full text. This is the TypeScript half of
// agent/conversations/packing.py, tested with the same fixture.

export function packContext(context: SubmittedContext): PackedSubmittedContext {
  const refs = new Map<string, number>();
  const ref = (text: string): number => {
    if (!refs.has(text)) refs.set(text, refs.size);
    return refs.get(text)!;
  };
  const pack = <T extends { sourceText: string }>({ sourceText, ...rest }: T) => ({ ...rest, textRef: ref(sourceText) });
  const { projectRules, documentContext, references, ...rest } = context;
  return {
    ...rest,
    projectRules: { fingerprint: projectRules.fingerprint, textRef: ref(projectRules.text) },
    ...(documentContext === undefined ? {} : { documentContext: pack(documentContext) }),
    references: references.map((item) => item.kind === "chat" ? item
      : { ...item, document: { ...item.document, snapshot: pack(item.document.snapshot) } }),
    texts: [...refs.keys()],
  };
}

export function unpackContext({ texts, ...context }: PackedSubmittedContext): SubmittedContext {
  const unpack = <T extends { textRef: number }>({ textRef, ...rest }: T) => ({ ...rest, sourceText: texts[textRef] });
  const { projectRules, documentContext, references, ...rest } = context;
  return {
    ...rest,
    projectRules: { fingerprint: projectRules.fingerprint, text: texts[projectRules.textRef] },
    ...(documentContext === undefined ? {} : { documentContext: unpack(documentContext) }),
    references: references.map((item) => item.kind === "chat" ? item
      : { ...item, document: { ...item.document, snapshot: unpack(item.document.snapshot) } }),
  };
}
