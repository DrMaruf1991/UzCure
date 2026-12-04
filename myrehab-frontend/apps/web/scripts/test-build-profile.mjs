import assert from "node:assert/strict";

import { BUILD_PROFILES, getBuildDirectory } from "./build-profile.mjs";

assert.deepEqual(Object.keys(BUILD_PROFILES).sort(), ["", "/next-pilot"]);
assert.equal(getBuildDirectory(""), ".next");
assert.equal(getBuildDirectory("/next-pilot"), ".next-next-pilot");
assert.throws(() => getBuildDirectory("/next_pilot"), /Unsupported NEXT_PUBLIC_BASE_PATH/);
assert.throws(() => getBuildDirectory("/---"), /Unsupported NEXT_PUBLIC_BASE_PATH/);
assert.throws(() => getBuildDirectory(".."), /Unsupported NEXT_PUBLIC_BASE_PATH/);
