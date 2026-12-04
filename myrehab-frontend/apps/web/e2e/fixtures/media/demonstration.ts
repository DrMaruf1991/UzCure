/* A REAL DEMONSTRATION VIDEO, CHECKED IN.
 *
 * The media specs used to record a WebM in the page from a canvas
 * (MediaRecorder over canvas.captureStream). On headless Chrome 152 that
 * yields a 110-byte file with an EBML header and no frames, which the browser
 * refuses to open (PipelineStatus::DEMUXER_ERROR_COULD_NOT_OPEN), so the
 * preview never decoded, "Use this demonstration" stayed disabled, and the
 * Add-video tests failed on every build for a reason that had nothing to do
 * with the product (evidence/opus-2/probes/webm.mjs, 2026-09-17).
 *
 * demonstration-160x120.webm is 1,626 bytes of VP8, 160x120, ~1.6 s, recorded
 * once in headed Chrome 152 (evidence/opus-2/probes/make-webm.mjs) and
 * verified to decode in headless Chrome 152 (videoWidth 160, readyState 4;
 * evidence/opus-2/probes/decode-fixture.mjs). Synthetic colour frames only. */
import { readFileSync } from 'node:fs';
import path from 'node:path';

export function demonstrationWebm(): Buffer {
  return readFileSync(path.join(__dirname, 'demonstration-160x120.webm'));
}
