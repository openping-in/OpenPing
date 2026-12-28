import assert from "node:assert/strict"
import test from "node:test"

import { amount } from "../src/lib/price.ts"

test("reads the number out of a price in any style", () => {
  for (const [price, expected] of [["₹1,499.00", "1499.00"], ["1.499,00 €", "1499.00"], ["$9.99", "9.99"], ["¥1,500", "1500"],
    ["1 499,00 kr", "1499.00"], ["₹12,34,567.50", "1234567.50"], ["Rs. 499", "499"], ["499 INR", "499"], ["", ""]])
    assert.equal(amount(price), expected, price)
})
