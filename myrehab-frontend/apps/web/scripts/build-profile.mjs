export const BUILD_PROFILES = Object.freeze({
  "": ".next",
  "/next-pilot": ".next-next-pilot",
});

export function getBuildDirectory(basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "") {
  if (!Object.hasOwn(BUILD_PROFILES, basePath)) {
    throw new Error(`Unsupported NEXT_PUBLIC_BASE_PATH: ${JSON.stringify(basePath)}`);
  }
  return BUILD_PROFILES[basePath];
}
