import test from "node:test";
import assert from "node:assert/strict";

import {
  REQUIRED_FOLDED_STACK,
  ASYNC_FOLDED_STACK,
  DEEP_FOLDED_STACK,
  INVALID_FOLDED_STACK,
  PROFILES,
  foldedStackToFlamegraph,
  normalizeFlamegraphData,
  getMaxDepth,
  getTotalSamples,
  getProfileById,
  getProfileInput
} from "./flamegraphData.js";

test("converts the required folded stack into a cumulative hierarchy", () => {
  const data = foldedStackToFlamegraph(REQUIRED_FOLDED_STACK);

  assert.equal(data.name, "main");
  assert.equal(data.value, 100);
  assert.equal(data.self, 0);

  const [processRequest, backgroundWorker] = data.children;
  assert.equal(processRequest.name, "process_request");
  assert.equal(processRequest.value, 80);
  assert.equal(processRequest.self, 0);

  assert.deepEqual(
    processRequest.children.map((child) => [child.name, child.value, child.self]),
    [
      ["fetch_data", 40, 40],
      ["database_query", 25, 25],
      ["validate_data", 15, 15]
    ]
  );

  assert.equal(backgroundWorker.name, "background_worker");
  assert.equal(backgroundWorker.value, 20);
  assert.equal(backgroundWorker.children[0].name, "process_task");
  assert.equal(backgroundWorker.children[0].value, 20);
  assert.equal(backgroundWorker.children[0].self, 20);
});

test("parses multiple sample profiles and preserves hierarchy and totals", () => {
  const asyncData = foldedStackToFlamegraph(ASYNC_FOLDED_STACK);
  assert.equal(asyncData.value, 110);
  assert.equal(getTotalSamples(asyncData), 110);

  const handleRequest = asyncData.children.find((child) => child.name === "handle_request");
  assert.equal(handleRequest.value, 60);
  assert.equal(
    handleRequest.children.find((child) => child.name === "await_database").value,
    30
  );

  const backgroundWorker = asyncData.children.find(
    (child) => child.name === "background_worker"
  );
  assert.equal(backgroundWorker.value, 40);
  const consumeQueue = backgroundWorker.children.find(
    (child) => child.name === "consume_queue"
  );
  assert.equal(consumeQueue.value, 40);
  assert.deepEqual(
    consumeQueue.children.map((child) => child.name),
    ["parse_payload", "write_result"]
  );

  const deepData = foldedStackToFlamegraph(DEEP_FOLDED_STACK);
  assert.equal(deepData.value, 100);
  assert.equal(getMaxDepth(deepData), 6);
  assert.equal(getTotalSamples(deepData), 100);
});

test("creates a synthetic root when folded data has multiple roots", () => {
  const data = foldedStackToFlamegraph("alpha;one 3\nbeta;two 4");

  assert.equal(data.name, "(all frames)");
  assert.equal(data.value, 7);
  assert.deepEqual(
    data.children.map((child) => [child.name, child.value]),
    [
      ["alpha", 3],
      ["beta", 4]
    ]
  );
});

test("returns null for empty folded data", () => {
  assert.equal(foldedStackToFlamegraph(""), null);
  assert.equal(foldedStackToFlamegraph("   \n\n"), null);
});

test("rejects malformed folded data with a line-numbered error", () => {
  assert.throws(
    () => foldedStackToFlamegraph("main;broken not_a_number"),
    /line 1.*sample count/i
  );

  assert.throws(
    () => foldedStackToFlamegraph("main;broken -5"),
    /line 1/
  );

  assert.throws(
    () => foldedStackToFlamegraph("main;broken"),
    /line 1/
  );
});

test("normalizes empty, valid, and invalid inputs", () => {
  assert.deepEqual(normalizeFlamegraphData(""), {
    ok: true,
    data: null,
    empty: true
  });

  const valid = normalizeFlamegraphData(REQUIRED_FOLDED_STACK);
  assert.equal(valid.ok, true);
  assert.equal(valid.empty, false);
  assert.equal(valid.data.value, 100);

  const invalid = normalizeFlamegraphData(INVALID_FOLDED_STACK);
  assert.equal(invalid.ok, false);
  assert.match(invalid.error, /line 1/);
});

test("validates object-shaped flamegraph data", () => {
  const valid = {
    name: "root",
    value: 10,
    children: [
      {
        name: "a",
        value: 6,
        children: [{ name: "x", value: 6 }]
      },
      { name: "b", value: 4 }
    ]
  };

  const normalized = normalizeFlamegraphData(valid);
  assert.equal(normalized.ok, true);
  assert.equal(normalized.data, valid);
  assert.equal(normalized.empty, false);
  assert.equal(getMaxDepth(valid), 3);
  assert.equal(getTotalSamples(valid), 10);

  const inconsistent = normalizeFlamegraphData({
    name: "root",
    value: 5,
    children: [{ name: "a", value: 6 }]
  });
  assert.equal(inconsistent.ok, false);
  assert.match(inconsistent.error, /smaller than the sum of its children/i);

  const missingName = normalizeFlamegraphData({ value: 1 });
  assert.equal(missingName.ok, false);
  assert.match(missingName.error, /name/i);

  const negative = normalizeFlamegraphData({
    name: "root",
    value: -1
  });
  assert.equal(negative.ok, false);
  assert.match(negative.error, /invalid "value"/i);

  const cycle = { name: "root", value: 1 };
  cycle.children = [cycle];
  const cyclic = normalizeFlamegraphData(cycle);
  assert.equal(cyclic.ok, false);
  assert.match(cyclic.error, /cycle/i);

  assert.equal(normalizeFlamegraphData([]).ok, false);
  assert.equal(normalizeFlamegraphData(42).ok, false);
});

test("ships profiles with the required sample as the default", () => {
  assert.equal(PROFILES[0].id, "request-path");
  assert.equal(getProfileById("request-path"), PROFILES[0]);
  assert.equal(getProfileById("does-not-exist"), PROFILES[0]);
  assert.equal(getProfileInput(PROFILES[0]), REQUIRED_FOLDED_STACK);

  const objectProfile = PROFILES.find((profile) => profile.id === "large-synthetic");
  assert.equal(getProfileInput(objectProfile), objectProfile.data);

  const emptyProfile = PROFILES.find((profile) => profile.id === "empty");
  assert.equal(normalizeFlamegraphData(getProfileInput(emptyProfile)).empty, true);

  const invalidProfile = PROFILES.find((profile) => profile.id === "invalid");
  assert.equal(normalizeFlamegraphData(getProfileInput(invalidProfile)).ok, false);
});