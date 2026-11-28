import test from "node:test";
import assert from "node:assert/strict";
import { detectPriceMoves } from "../src/priceMoves.ts";

const points = [
  { date: "2026-11-16", close: 100 },
  { date: "2026-11-17", close: 105 },
  { date: "2026-11-18", close: 94.5 },
  { date: "2026-11-19", close: 96 },
];

test("flags both gains and losses, including the exact threshold", () => {
  const moves = detectPriceMoves(points, 5);
  assert.deepEqual(moves.map((move) => [move.date, move.change_pct]), [["2026-11-17", 5], ["2026-11-18", -10]]);
  assert.deepEqual(moves[1], { index: 2, date: "2026-11-18", from_date: "2026-11-17",
    from_close: 105, to_close: 94.5, change_pct: -10 });
});

test("uses the previous close, rather than the start of the lookback", () => {
  assert.deepEqual(detectPriceMoves(points, 9).map((move) => move.date), ["2026-11-18"]);
});

test("does not lose an exact fractional threshold to floating-point rounding", () => {
  const prices = [{ date: "2026-11-16", close: 110 }, { date: "2026-11-17", close: 110.11 }];
  assert.equal(detectPriceMoves(prices, 0.1).length, 1);
  assert.equal(detectPriceMoves(prices, 0.1001).length, 0);
});

test("changing the threshold reselects movements without changing the price data", () => {
  const before = structuredClone(points);
  assert.equal(detectPriceMoves(points, 11).length, 0);
  assert.equal(detectPriceMoves(points, 1).length, 3);
  assert.deepEqual(points, before);
});

test("keeps the actual interval when the closes are separated by a weekend", () => {
  const moves = detectPriceMoves([{ date: "2026-11-20", close: 100 }, { date: "2026-11-23", close: 90 }], 5);
  assert.equal(moves[0].from_date, "2026-11-20");
  assert.equal(moves[0].date, "2026-11-23");
  assert.equal(moves[0].change_pct, -10);
});

test("empty or invalid thresholds produce no movements", () => {
  for (const threshold of [0, -5, NaN, Infinity]) assert.deepEqual(detectPriceMoves(points, threshold), []);
  assert.deepEqual(detectPriceMoves([], 5), []);
  assert.deepEqual(detectPriceMoves(points.slice(0, 1), 5), []);
});

test("does not divide by zero or bridge an invalid price", () => {
  const broken = [{ date: "2026-11-16", close: 100 }, { date: "2026-11-17", close: 0 },
    { date: "2026-11-18", close: 120 }, { date: "2026-11-19", close: NaN }];
  assert.deepEqual(detectPriceMoves(broken, 5), []);
});
