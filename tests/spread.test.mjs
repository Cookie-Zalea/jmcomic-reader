import test from "node:test";
import assert from "node:assert/strict";

import {
  buildUnits,
  unitIndexForPage,
  visualPages,
  singleSide,
} from "../web/spread.mjs";

test("cover alone, odd total", () => {
  assert.deepEqual(buildUnits(5, true), [[0], [1, 2], [3, 4]]);
});

test("cover alone, even total leaves a tail", () => {
  assert.deepEqual(buildUnits(6, true), [[0], [1, 2], [3, 4], [5]]);
});

test("no cover page pairs from the start", () => {
  assert.deepEqual(buildUnits(4, false), [[0, 1], [2, 3]]);
});

test("zero and one page", () => {
  assert.deepEqual(buildUnits(0, true), []);
  assert.deepEqual(buildUnits(1, true), [[0]]);
});

test("293 pages with a cover: last unit is a pair", () => {
  const units = buildUnits(293, true);
  assert.equal(units.length, 147);
  assert.deepEqual(units[0], [0]);
  assert.deepEqual(units.at(-1), [291, 292]);
});

test("unit lookup by page", () => {
  const units = buildUnits(7, true);
  assert.equal(unitIndexForPage(units, 0), 0);
  assert.equal(unitIndexForPage(units, 2), 1);
  assert.equal(unitIndexForPage(units, 6), 3);
});

test("rtl puts the earlier page on the right", () => {
  assert.deepEqual(visualPages([1, 2], "rtl", false), [2, 1]);
  assert.deepEqual(visualPages([1, 2], "ltr", false), [1, 2]);
  assert.deepEqual(visualPages([1, 2], "rtl", true), [1, 2]);
  assert.deepEqual(visualPages([1, 2], "ltr", true), [2, 1]);
});

test("single page hugs the binding side", () => {
  assert.equal(singleSide("rtl", false), "right");
  assert.equal(singleSide("ltr", false), "left");
  assert.equal(singleSide("rtl", true), "left");
  assert.equal(singleSide("ltr", true), "right");
});
