import test from "node:test";
import assert from "node:assert/strict";
import { detectPriceMoves, flaggedMoves, moveId, portfolioValues } from "../src/priceMoves.ts";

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

const holdings = [
  { ticker: "AAA", name: "Alpha Inc.", prices: [
    { date: "2026-11-16", close: 100 }, { date: "2026-11-17", close: 80 }, { date: "2026-11-18", close: 81 },
  ] },
  { ticker: "BBB", name: "Beta Corp.", prices: [
    { date: "2026-11-16", close: 50 }, { date: "2026-11-17", close: 50 }, { date: "2026-11-18", close: 56 },
  ] },
  { ticker: "CCC", name: "Not held", prices: [{ date: "2026-11-16", close: 10 }, { date: "2026-11-18", close: 9 }] },
];
const shares = { AAA: 1, BBB: 2 };

test("values the portfolio only on days every holding traded", () => {
  assert.deepEqual(portfolioValues(holdings, shares), [
    { date: "2026-11-16", value: 200 }, { date: "2026-11-17", value: 180 }, { date: "2026-11-18", value: 193 },
  ]);
  assert.deepEqual(portfolioValues(holdings, {}), []);
});

test("flags stock and portfolio moves, largest first, and caps how many are investigated", () => {
  const moves = flaggedMoves(holdings, shares, 5);
  assert.deepEqual(moves.map((move) => [move.ticker, move.move_date, Math.round(move.change_pct)]),
    [["AAA", "2026-11-17", -20], ["BBB", "2026-11-18", 12], [null, "2026-11-17", -10], ["CCC", "2026-11-18", -10],
      [null, "2026-11-18", 7]]);
  assert.equal(moves[0].name, "Alpha Inc.");
  assert.equal(moves[2].name, null);
  assert.equal(flaggedMoves(holdings, shares, 5, 2).length, 2);
  assert.deepEqual(flaggedMoves(holdings, shares, 50), []);
});

test("identifies a move by what was searched, so the portfolio never collides with a ticker", () => {
  assert.equal(moveId(null, "2026-11-16", "2026-11-17"), "PORTFOLIO|2026-11-16|2026-11-17");
  assert.notEqual(moveId("AAA", "2026-11-16", "2026-11-17"), moveId("AAA", "2026-11-17", "2026-11-18"));
});
