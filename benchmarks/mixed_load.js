import http from "k6/http";
import { check } from "k6";
import exec from "k6/execution";

const url = __ENV.BASE_URL || "http://127.0.0.1:8025";
const duration = __ENV.DURATION || "90s";
const holdOffset = Number(__ENV.HOLD_OFFSET || 0);
const searches = [
  {},
  { patterns: ["98765XXXXX"] },
  { patterns: ["XXXXX12345"] },
  { patterns: ["XXXXX00000"] },
  { patterns: ["X9X9X9X9X9X"] },
  { patterns: ["XX9XXXXXXX"] },
  { patterns: ["XXXXXXXXXXXX"], sort: "pattern" },
  { patterns: ["0000000000"], scope: "full" },
  { patterns: ["X0XXXXXXXX", "X1XXXXXXXX"], availability: "all", sort: "availability" },
  { minimum: "1234000000", maximum: "1234999999", sort: "number_desc" },
];

const json = { headers: { "Content-Type": "application/json" } };

export const options = {
  scenarios: {
    search: {
      executor: "constant-arrival-rate",
      exec: "search",
      rate: 100,
      timeUnit: "1s",
      duration,
      preAllocatedVUs: 24,
      maxVUs: 128,
    },
    hold: {
      executor: "constant-arrival-rate",
      exec: "hold",
      rate: 60,
      timeUnit: "1s",
      duration,
      preAllocatedVUs: 12,
      maxVUs: 128,
    },
  },
  thresholds: {
    checks: ["rate==1"],
    dropped_iterations: ["count==0"],
    http_req_failed: ["rate==0"],
    "http_req_duration{operation:search}": ["p(95)>=0"],
    "http_req_duration{operation:hold}": ["p(95)>=0"],
  },
  summaryTrendStats: ["avg", "med", "p(95)", "p(99)", "max"],
};

export function setup() {
  if (!Number.isInteger(holdOffset) || holdOffset < 0 || holdOffset % 20 !== 0) {
    throw new Error("HOLD_OFFSET must be a nonnegative multiple of 20");
  }
  const health = http.get(url + "/health");
  if (health.status !== 200 || health.json("inventory_size") !== 9000000) {
    throw new Error("This benchmark expects the nine-million-row synthetic catalog");
  }
  const session = http.post(url + "/sessions");
  if (session.status !== 201) throw new Error("Could not start a demo session");
  const queryMix = [...searches];
  for (const query of [searches[0], searches[5], searches[6]]) {
    const page = http.post(url + "/search", JSON.stringify(query), json);
    if (page.status !== 200) throw new Error("Could not prepare a cursor");
    const cursor = page.json("next_cursor");
    if (cursor) queryMix.push({ ...query, cursor });
  }
  return { token: session.json("token"), queryMix };
}

export function search(data) {
  const query = data.queryMix[exec.scenario.iterationInTest % data.queryMix.length];
  const response = http.post(url + "/search", JSON.stringify(query), {
    ...json,
    tags: { operation: "search" },
  });
  check(response, { "search succeeds": (result) => result.status === 200 });
}

export function hold(data) {
  const iteration = exec.scenario.iterationInTest;
  // The synthetic importer marks one in each block of twenty IDs unavailable.
  const id = holdOffset + 2 + Math.floor(iteration / 19) * 20 + iteration % 19;
  if (id > 3000000) exec.test.abort("HOLD_OFFSET exceeds the ten-digit section");
  const response = http.post(url + "/numbers/" + id + "/hold", null, {
    headers: { Authorization: "Bearer " + data.token, "Idempotency-Key": "load-" + iteration },
    tags: { operation: "hold", name: "POST /numbers/:id/hold" },
  });
  check(response, { "hold succeeds": (result) => result.status === 200 });
}
