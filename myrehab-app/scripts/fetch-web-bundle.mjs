import { createWriteStream } from "node:fs";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import extract from "extract-zip";

const artifactUrl = process.env.MYREHAB_FRONTEND_ARTIFACT_URL?.trim();
if (!artifactUrl) throw new Error("MYREHAB_FRONTEND_ARTIFACT_URL is required");

const parsedUrl = new URL(artifactUrl);
if (parsedUrl.protocol !== "https:") throw new Error("Frontend artifact URL must use HTTPS");

const workspace = await mkdtemp(path.join(tmpdir(), "myrehab-web-"));
const archive = path.join(workspace, "frontend.zip");
const destination = path.resolve("www");

try {
  const response = await fetch(parsedUrl, { redirect: "error" });
  if (!response.ok || !response.body) {
    throw new Error(`Artifact download failed with HTTP ${response.status}`);
  }
  await pipeline(Readable.fromWeb(response.body), createWriteStream(archive));
  await rm(destination, { recursive: true, force: true });
  await mkdir(destination, { recursive: true });
  await extract(archive, { dir: destination });
  console.log(`Frontend artifact extracted to ${destination}`);
} finally {
  await rm(workspace, { recursive: true, force: true });
}
