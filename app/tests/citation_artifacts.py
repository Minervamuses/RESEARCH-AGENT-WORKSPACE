"""Typed access to the save results a citation tool call leaves in its artifact."""

from skills.citation.types import (
    BibliographyLink, CanonicalIdentity, SaveAlternative, SaveBatchOutcome, SaveItemOutcome, SaveReceipt,
)


def saved_batch(artifact: dict) -> SaveBatchOutcome:
    def item(value: dict) -> SaveItemOutcome:
        receipt, link = value["receipt"], value["bibliography"]
        return SaveItemOutcome(
            value["request_index"], value["requested_label"], value["status"], value["reason_code"],
            receipt and SaveReceipt(**{**receipt, "canonical_identity": CanonicalIdentity(**receipt["canonical_identity"])}),
            tuple(SaveAlternative(**{**other, "authors": tuple(other["authors"])}) for other in value["alternatives"]),
            link and BibliographyLink(**link),
        )
    return SaveBatchOutcome(artifact["batch_id"], tuple(item(value) for value in artifact["items"]))
