/** The number in a price as Meta writes it: "₹1,499.00" and "1.499,00 €" are both "1499.00". The last
 * mark is a decimal point unless exactly three digits follow it, as in "¥1,500". */
export function amount(price: string): string {
  const digits = /\d[\d.,\s]*/.exec(price)?.[0].replace(/\s/g, "").replace(/[.,]$/, "") ?? ""
  const decimal = /[.,](\d{1,2})$/.exec(digits)
  const whole = (decimal ? digits.slice(0, decimal.index) : digits).replace(/[.,]/g, "")
  return decimal ? `${whole}.${decimal[1]}` : whole
}
