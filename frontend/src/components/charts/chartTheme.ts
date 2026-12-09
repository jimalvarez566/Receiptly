// Chart colors and number formats, shared by the dashboard charts.
//
// Series hues are the dark-mode steps of the reference categorical palette,
// validated as a pair against the card surface (#111111): lightness band,
// chroma, color-blind separation and 3:1 contrast all pass. Slot order is
// fixed: total spend is always series 1, flagged spend always series 2.
// Text never wears a series color; it uses the ink tokens below.

export const CHART = {
  surface: '#111111',
  series1: '#3987e5', // blue: total spend, bars
  series2: '#d95926', // orange: flagged spend
  unknown: '#525252', // a bar for "no category": known-unknown, not a series
  grid: '#1f1f1f',
  axis: '#333333',
  ink: '#e5e5e5',
  inkSecondary: '#a3a3a3',
  inkMuted: '#737373',
} as const

const whole = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 })
const cents = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' })
const compact = new Intl.NumberFormat('en-US', {
  style: 'currency', currency: 'USD', notation: 'compact', maximumFractionDigits: 1,
})

/** $43,563 for totals; cents only under $100, where they matter. */
export function money(value: number): string {
  return Math.abs(value) < 100 ? cents.format(value) : whole.format(value)
}

/** Exact amount, for tooltips and tables. */
export function moneyExact(value: number): string {
  return cents.format(value)
}

/** Axis ticks: in full under $10,000, compact on an axis that reaches it. */
export function axisMoney(value: number, axisMax: number): string {
  return axisMax >= 10_000 ? compact.format(value) : whole.format(value)
}

/** Round tick values from 0 to a clean maximum at or above ``max``. */
export function niceTicks(max: number, count = 4): number[] {
  if (max <= 0) return [0, 1]
  const rough = max / count
  const magnitude = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * magnitude).find((s) => s >= rough) ?? 10 * magnitude
  const ticks: number[] = []
  for (let v = 0; v < max + step * 0.999; v += step) ticks.push(Math.round(v * 100) / 100)
  return ticks
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

// Dates arrive as YYYY-MM-DD; read them as calendar dates, no time zone.
function parts(iso: string) {
  return { y: Number(iso.slice(0, 4)), m: Number(iso.slice(5, 7)) - 1, d: Number(iso.slice(8, 10)) }
}

/** Short axis label for a bucket. */
export function bucketTick(iso: string, bucket: 'day' | 'week' | 'month', withYear = false): string {
  const { y, m, d } = parts(iso)
  if (bucket === 'month') return withYear || m === 0 ? `${MONTHS[m]} '${String(y).slice(2)}` : MONTHS[m]
  return `${MONTHS[m]} ${d}`
}

/** Full name of a bucket, for tooltips and the table. */
export function bucketName(iso: string, bucket: 'day' | 'week' | 'month'): string {
  const { y, m, d } = parts(iso)
  if (bucket === 'month') return `${MONTHS[m]} ${y}`
  if (bucket === 'week') return `Week of ${MONTHS[m]} ${d}, ${y}`
  return `${MONTHS[m]} ${d}, ${y}`
}
