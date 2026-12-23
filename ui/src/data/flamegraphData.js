import { sampleProfile, demoProfileMeta } from "./sampleProfile.js";

export const REQUIRED_FOLDED_STACK = `main;process_request;fetch_data 40
main;process_request;database_query 25
main;process_request;validate_data 15
main;background_worker;process_task 20`;

export const ASYNC_FOLDED_STACK = `main;handle_request;await_database 30
main;handle_request;await_cache 12
main;handle_request;serialize_response 8
main;handle_request;validate_request 10
main;background_worker;consume_queue;parse_payload 25
main;background_worker;consume_queue;write_result 15
main;startup;load_config 5
main;startup;open_connections 5`;

export const DEEP_FOLDED_STACK = `main;handle_request;authorize;check_permission;load_roles;fetch_permissions 30
main;handle_request;authorize;check_permission;load_roles;cache_roles 10
main;handle_request;authorize;check_permission;validate_token 8
main;handle_request;parse_body;decode_json;parse_fields 25
main;handle_request;parse_body;decode_json;parse_fields;coerce_types 7
main;handle_request;render_template;select_template 12
main;handle_request;render_template;render_values;escape_html 8`;

export const EMPTY_FOLDED_STACK = "";

export const INVALID_FOLDED_STACK = `main;process_request;missing_count
main;background_worker;process_task 20`;

function accumulate(node) {
  let total = node.self;
  for (const child of node.children) {
    total += accumulate(child);
  }
  node.value = total;
  return total;
}

export function foldedStackToFlamegraph(folded) {
  if (typeof folded !== "string") {
    throw new Error("Folded stack data must be a string.");
  }

  const lines = folded.split(/\r?\n/);
  const nodesByPath = new Map();
  const roots = [];
  let sawData = false;

  lines.forEach((rawLine, index) => {
    const line = rawLine.trim();
    if (!line) {
      return;
    }

    const match = line.match(/^(.*?)\s+(\S+)\s*$/);
    if (!match) {
      throw new Error(
        `Invalid folded stack on line ${index + 1}: expected "<frames> <samples>", got "${line}".`
      );
    }

    const frames = match[1]
      .split(";")
      .map((frame) => frame.trim())
      .filter(Boolean);

    if (frames.length === 0) {
      throw new Error(`Invalid folded stack on line ${index + 1}: missing function frames.`);
    }

    const countToken = match[2];
    if (!/^\d+$/.test(countToken)) {
      throw new Error(
        `Invalid folded stack on line ${index + 1}: invalid sample count "${countToken}", expected a non-negative integer.`
      );
    }

    const samples = Number(countToken);
    if (!Number.isSafeInteger(samples) || samples < 0) {
      throw new Error(
        `Invalid sample count "${match[2]}" on line ${index + 1}: expected a non-negative integer.`
      );
    }

    sawData = true;

    frames.forEach((frame, frameIndex) => {
      const path = frames.slice(0, frameIndex + 1).join("\u0000");
      let node = nodesByPath.get(path);

      if (!node) {
        node = { name: frame, self: 0, children: [] };
        nodesByPath.set(path, node);
        if (frameIndex === 0) {
          roots.push(node);
        } else {
          const parentPath = frames.slice(0, frameIndex).join("\u0000");
          const parent = nodesByPath.get(parentPath);
          parent.children.push(node);
        }
      }

      if (frameIndex === frames.length - 1) {
        node.self += samples;
      }
    });
  });

  if (!sawData) {
    return null;
  }

  if (roots.length === 1) {
    accumulate(roots[0]);
    return roots[0];
  }

  const virtualRoot = { name: "(all frames)", self: 0, children: roots };
  accumulate(virtualRoot);
  return virtualRoot;
}

function validateNode(node, path, ancestors) {
  if (!node || typeof node !== "object" || Array.isArray(node)) {
    return `${path} must be an object.`;
  }

  if (ancestors.has(node)) {
    return `${path} contains a cycle.`;
  }

  const nextAncestors = new Set(ancestors);
  nextAncestors.add(node);

  if (typeof node.name !== "string" || node.name.trim() === "") {
    return `${path} is missing a non-empty "name".`;
  }

  if (typeof node.value !== "number" || !Number.isFinite(node.value) || node.value < 0) {
    return `${path} has an invalid "value" (expected a finite number greater than or equal to 0).`;
  }

  if (node.children !== undefined) {
    if (!Array.isArray(node.children)) {
      return `${path} "children" must be an array.`;
    }

    let childrenValue = 0;
    for (let i = 0; i < node.children.length; i += 1) {
      const childError = validateNode(
        node.children[i],
        `${path}.children[${i}]`,
        nextAncestors
      );
      if (childError) {
        return childError;
      }
      childrenValue += node.children[i].value;
    }

    if (childrenValue > node.value) {
      return `${path} value (${node.value}) is smaller than the sum of its children (${childrenValue}); ` +
        "d3-flame-graph expects cumulative values (or set selfValue(true) for self values).";
    }
  }

  return null;
}

export function normalizeFlamegraphData(input) {
  if (input === undefined || input === null) {
    return { ok: true, data: null, empty: true };
  }

  if (typeof input === "string") {
    const trimmed = input.trim();
    if (trimmed === "") {
      return { ok: true, data: null, empty: true };
    }

    try {
      const data = foldedStackToFlamegraph(input);
      if (!data) {
        return { ok: true, data: null, empty: true };
      }
      return { ok: true, data, empty: false };
    } catch (error) {
      return { ok: false, error: error.message };
    }
  }

  if (Array.isArray(input)) {
    return {
      ok: false,
      error: "Expected a single flamegraph root object, not an array."
    };
  }

  if (typeof input !== "object") {
    return { ok: false, error: "Expected a flamegraph object or folded-stack string." };
  }

  const error = validateNode(input, "root", new Set());
  if (error) {
    return { ok: false, error };
  }

  if (input.value === 0) {
    return { ok: true, data: input, empty: true };
  }

  return { ok: true, data: input, empty: false };
}

export function getMaxDepth(data) {
  if (!data || typeof data !== "object") {
    return 0;
  }

  let maxDepth = 1;
  const walk = (node, depth) => {
    maxDepth = Math.max(maxDepth, depth);
    if (Array.isArray(node.children)) {
      for (const child of node.children) {
        walk(child, depth + 1);
      }
    }
  };

  walk(data, 1);
  return maxDepth;
}

export function getTotalSamples(data) {
  return data && typeof data.value === "number" ? data.value : 0;
}

const requiredMeta = {
  process: "tachyonpulse-demo:4242",
  sampledAt: "2026-12-23T12:43:00Z",
  windowSeconds: 5,
  totalSamples: 100,
  threadCount: 2,
  activeTasks: 3,
  cpuUsagePercent: 18.4,
  note:
    "Illustrative folded-stack sample supplied for this task. Not live telemetry and not a real measurement."
};

const asyncMeta = {
  process: "tachyonpulse-demo:4243",
  sampledAt: "2026-12-23T12:45:00Z",
  windowSeconds: 8,
  totalSamples: 110,
  threadCount: 4,
  activeTasks: 18,
  cpuUsagePercent: 24.1,
  note:
    "Illustrative async I/O sample. Not live telemetry and not a real measurement."
};

const deepMeta = {
  process: "tachyonpulse-demo:4244",
  sampledAt: "2026-12-23T12:47:00Z",
  windowSeconds: 6,
  totalSamples: 100,
  threadCount: 1,
  activeTasks: 12,
  cpuUsagePercent: 31.7,
  note:
    "Illustrative deep-call-stack sample used for zoom and navigation checks. Not a real measurement."
};

const emptyMeta = {
  process: "tachyonpulse-demo:0000",
  sampledAt: "2026-12-23T12:48:00Z",
  windowSeconds: 0,
  totalSamples: 0,
  threadCount: 0,
  activeTasks: 0,
  cpuUsagePercent: 0,
  note: "Validation fixture: no samples were captured."
};

const invalidMeta = {
  process: "tachyonpulse-demo:0001",
  sampledAt: "2026-12-23T12:49:00Z",
  windowSeconds: 0,
  totalSamples: 0,
  threadCount: 0,
  activeTasks: 0,
  cpuUsagePercent: 0,
  note: "Validation fixture: malformed folded-stack data."
};

export const PROFILES = [
  {
    id: "request-path",
    label: "Request path (required sample)",
    shortLabel: "Request path",
    description:
      "Illustrative folded-stack sample supplied for this task: 100 samples across fetch_data, database_query, validate_data, and process_task. Not live telemetry or a real measurement.",
    kind: "folded",
    folded: REQUIRED_FOLDED_STACK,
    meta: requiredMeta,
    validation: false
  },
  {
    id: "async-heavy",
    label: "Async-heavy sample",
    shortLabel: "Async-heavy",
    description:
      "Illustrative async I/O mix with database/cache waits, response serialization, and a background queue consumer. Not live telemetry or a real measurement.",
    kind: "folded",
    folded: ASYNC_FOLDED_STACK,
    meta: asyncMeta,
    validation: false
  },
  {
    id: "deep-nesting",
    label: "Deep nesting sample",
    shortLabel: "Deep nesting",
    description:
      "Six-level call path used to exercise zoom, breadcrumbs, and nested navigation. Illustrative data, not a real measurement.",
    kind: "folded",
    folded: DEEP_FOLDED_STACK,
    meta: deepMeta,
    validation: false
  },
  {
    id: "large-synthetic",
    label: "Large synthetic hierarchy",
    shortLabel: "Large synthetic",
    description:
      "Existing hierarchical demo profile with 27 frames and 12,480 samples; exercises object-shaped data. Illustrative synthetic data, not a real measurement.",
    kind: "object",
    data: sampleProfile,
    meta: demoProfileMeta,
    validation: false
  },
  {
    id: "empty",
    label: "Empty profile (validation)",
    shortLabel: "Empty (validation)",
    description:
      "Validation fixture: an empty folded stack should display the empty state instead of a chart.",
    kind: "folded",
    folded: EMPTY_FOLDED_STACK,
    meta: emptyMeta,
    validation: true
  },
  {
    id: "invalid",
    label: "Invalid profile (validation)",
    shortLabel: "Invalid (validation)",
    description:
      "Validation fixture: a missing sample count should display a clear validation error.",
    kind: "folded",
    folded: INVALID_FOLDED_STACK,
    meta: invalidMeta,
    validation: true
  }
];

export function getProfileById(id) {
  return PROFILES.find((profile) => profile.id === id) ?? PROFILES[0];
}

export function getProfileInput(profile) {
  return profile.kind === "object" ? profile.data : profile.folded;
}