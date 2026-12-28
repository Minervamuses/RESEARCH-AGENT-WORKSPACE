"""The packed form of a submitted context: each long text once on the wire."""

import json

import pytest

from desktop_support import submitted_context
from agent.conversations import ConversationValidationError
from agent.conversations.packing import TextTable, pack_context, pack_prompt, unpack_context, unpack_prompt
from agent.desktop.protocol import PROTOCOL_DIR, ProtocolError, parse_line

SHARED = json.loads((PROTOCOL_DIR / "packed_context.json").read_text(encoding="utf-8"))


def test_packing_and_unpacking_match_the_app():
    assert pack_context(SHARED["context"]) == SHARED["packed"]
    assert unpack_context(SHARED["packed"]) == SHARED["context"]


@pytest.mark.parametrize("ref", [-1, 1, True, "0", None])
def test_a_reference_outside_the_texts_is_refused(ref):
    packed = pack_context(submitted_context())
    packed["projectRules"]["textRef"] = ref
    with pytest.raises(ConversationValidationError, match="textRef"):
        unpack_context(packed)


def _request_line(text: str, context: dict) -> str:
    return json.dumps({
        "protocolVersion": 1, "messageType": "request", "requestId": "123e4567-e89b-42d3-a456-426614174000",
        "method": "session.turn", "params": {
            "text": text, "turnId": "123e4567e89b42d3a456426614174001", "retry": False, "submittedContext": pack_context(context),
        },
    }, ensure_ascii=False)


def test_twenty_references_into_a_long_document_carry_its_text_once():
    source = "第一段\n" + "字" * 100_000
    snapshot = {
        "rootPath": "/project", "path": "/project/a.md", "editorRevision": 1,
        "sourceText": source, "diskFingerprint": "a" * 64,
    }
    context = submitted_context(documentContext=snapshot)
    context["references"] = [{
        "referenceId": f"r{index}", "kind": "document", "text": "第一段", "document": {
            "snapshot": {**snapshot, "rangeStartUtf16": 0, "rangeEndUtf16": 3}, "startLine": 1, "endLine": 1,
        },
    } for index in range(20)]
    line = _request_line("改短", context)
    assert line.count("字" * 1000) * 1000 == 100_000
    message = parse_line(line)
    assert unpack_context(message["params"]["submittedContext"]) == context
    with pytest.raises(ProtocolError, match="1 MiB input limit"):
        parse_line(_request_line("字" * 300_000, context))


def test_a_stored_prompt_comes_back_character_by_character():
    long = 'a"\\\n🙂\u2028' * 60
    longer = long + "尾段"  # Contains the other document.
    snapshot = {"rootPath": "/project", "path": "/project/a.md", "editorRevision": 1, "diskFingerprint": "a" * 64}
    context = submitted_context(documentContext={**snapshot, "sourceText": long})
    context["references"] = [{"document": {"snapshot": {**snapshot, "sourceText": longer}}}]
    quoted, quoted_longer = (json.dumps(text, ensure_ascii=False)[1:-1] for text in (long, longer))
    for prompt, copies in (
        ("沒有引用文件", 0), (quoted, 1), (quoted + quoted, 2), (f"前{quoted_longer}中{quoted}後", 2), (long, 0), ("", 0),
    ):
        table = TextTable()
        stored = json.loads(json.dumps(pack_prompt(prompt, context, table)))
        assert unpack_prompt(stored, table.texts) == prompt
        assert (sum(isinstance(piece, int) for piece in stored) if copies else stored == prompt) == (copies or True)
