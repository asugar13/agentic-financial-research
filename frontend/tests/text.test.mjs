import test from "node:test";
import assert from "node:assert/strict";
import { count, sentences } from "../src/watchlist.ts";

test("splits an answer into one sentence per line", () => {
  assert.deepEqual(sentences("Pfizer rose 4%. The move was sector-wide. Analysts upgraded it."),
    ["Pfizer rose 4%.", "The move was sector-wide.", "Analysts upgraded it."]);
});

test("does not split after months, initials or abbreviations", () => {
  assert.deepEqual(sentences("On Nov. 24 the shares rose. U.S. officials pressed the board. Tesla, Inc. said nothing."),
    ["On Nov. 24 the shares rose.", "U.S. officials pressed the board.", "Tesla, Inc. said nothing."]);
});

test("keeps decimals and a single sentence intact", () => {
  assert.deepEqual(sentences("It closed at $28.46, up 3.9%."), ["It closed at $28.46, up 3.9%."]);
  assert.deepEqual(sentences(""), []);
});

test("counts read correctly in the singular and plural", () => {
  assert.equal(count(1, "significant move"), "1 significant move");
  assert.equal(count(3, "news event"), "3 news events");
  assert.equal(count(0, "event"), "0 events");
});
