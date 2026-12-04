/**
 * WHAT THE GENERATION RECEIVES FROM ATTACHED DOCUMENTS (FE-2 / OM-94).
 *
 * The server snapshots each attached document's full extracted text as its
 * own recorded source (`[source_id=document:N] RECORDED SOURCE`, backend
 * patient_context_snapshot.py; worker._candidate_source_texts) and checks its
 * patient-label lines as "Attached document, line N". The composer ALSO
 * appended the same text into the case history, so every attached document
 * reached the model twice; it sent only the LAST stored document_id, so an
 * earlier attachment's text arrived only as case history; and removing an
 * attachment left its text in the case history, counted toward the 900-word
 * limit and sent.
 *
 * Now a document is sent once, as the source it is: every ready attachment's
 * id, nothing appended to the case history. The doctor reads the extracted
 * text in the attachment's own row; removing the row removes the document.
 */
export type AttachmentLike = { state: string; documentId?: number };

/** Every stored document still listed, in the order attached, each once. */
export function attachedDocumentIds(items: readonly AttachmentLike[]): number[] {
  const ids: number[] = [];
  for (const item of items) {
    if (item.state === "ready" && typeof item.documentId === "number" && item.documentId > 0 && !ids.includes(item.documentId)) ids.push(item.documentId);
  }
  return ids;
}

/** The generation body's document fields: one document keeps the original
    single-id request (its idempotency fingerprint is unchanged); more send
    every id (GeneratePlanRequestDTO.document_ids, merged with document_id by
    the server's attached_document_ids). */
export function documentFields(ids: readonly number[]): { document_id: number | null; document_ids?: number[] } {
  return ids.length > 1 ? { document_id: ids[0], document_ids: [...ids] } : { document_id: ids[0] ?? null };
}
