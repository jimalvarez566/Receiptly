import { useState } from 'react'
import type { SpendPoint } from '@/lib/api'
import { CHART, axisMoney, bucketName, bucketTick, money, moneyExact, niceTicks } from './chartTheme'
import { useWidth } from './useWidth'

type Bucket = 'day' | 'week' | 'month'

const PLOT_HEIGHT = 200
const M = { top: 14, right: 76, bottom: 26, left: 56 } // bottom is the x-axis band
const SERIES = [
  { key: 'total', label: 'Total spend', color: CHART.series1 },
  { key: 'flagged', label: 'Flagged spend', color: CHART.series2 },
] as const

/**
 * Spend over time: total spend and spend on flagged receipts, one line each
 * on one money axis. Hover or arrow keys show every series at a period; the
 * table view lists them all.
 */
export function SpendLineChart({ points, bucket }: { points: SpendPoint[]; bucket: Bucket }) {
  const [wrapRef, width] = useWidth<HTMLDivElement>()
  const [active, setActive] = useState<number | null>(null)
  const [showTable, setShowTable] = useState(false)

  const n = points.length
  const plotW = Math.max(0, width - M.left - M.right)
  const ticks = niceTicks(Math.max(0, ...points.map((p) => p.total)))
  const yMax = ticks[ticks.length - 1]
  const x = (i: number) => M.left + (n === 1 ? plotW / 2 : (i * plotW) / (n - 1))
  const y = (v: number) => M.top + PLOT_HEIGHT - (v / yMax) * PLOT_HEIGHT
  const line = (key: 'total' | 'flagged') =>
    points.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(p[key]).toFixed(1)}`).join('')

  // X labels anchored on the latest period, evenly spaced back from it
  const step = Math.max(1, Math.ceil(n / Math.max(1, Math.floor(plotW / 70))))
  const labelled = points.map((_, i) => (n - 1 - i) % step === 0)
  const firstLabel = labelled.indexOf(true)

  // End labels; the flagged one gives way if the two would collide
  const last = points[n - 1]
  const endTotalY = y(last.total)
  const endFlaggedY = y(last.flagged)
  const showFlaggedEnd = last.flagged > 0 && Math.abs(endTotalY - endFlaggedY) >= 14

  const pick = (clientX: number, rect: DOMRect) => {
    const rel = (clientX - rect.left - M.left) / Math.max(1, plotW)
    setActive(Math.min(n - 1, Math.max(0, Math.round(rel * (n - 1)))))
  }

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault()
      const delta = e.key === 'ArrowLeft' ? -1 : 1
      setActive((a) => Math.min(n - 1, Math.max(0, (a ?? n - 1) + delta)))
    } else if (e.key === 'Escape') {
      setActive(null)
    }
  }

  // The range ends today, so the latest period isn't over yet
  const periodName = (i: number) => bucketName(points[i].start, bucket) + (i === n - 1 ? ' (so far)' : '')

  const tip = active != null ? points[active] : null
  const tipLeft = active != null ? x(active) : 0
  const flip = tipLeft > width - 190

  return (
    <div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 mb-3" aria-hidden="true">
        {SERIES.map((s) => (
          <span key={s.key} className="flex items-center gap-1.5 text-xs text-[#a3a3a3]">
            <span className="inline-block w-3 h-0.5 rounded" style={{ background: s.color }} />
            {s.label}
          </span>
        ))}
      </div>

      <div
        ref={wrapRef}
        className="relative outline-none focus-visible:ring-1 focus-visible:ring-[#404040] rounded"
        style={{ height: PLOT_HEIGHT + M.top + M.bottom }}
        tabIndex={0}
        role="group"
        aria-label={`Spend over time, ${bucketName(points[0].start, bucket)} to ${bucketName(last.start, bucket)}. Use left and right arrows to read each period.`}
        onKeyDown={onKey}
        onFocus={() => setActive((a) => a ?? n - 1)}
        onBlur={() => setActive(null)}
      >
        {width > 0 && (
          <svg width={width} height={PLOT_HEIGHT + M.top + M.bottom} className="block">
            {ticks.map((t) => (
              <g key={t}>
                <line
                  x1={M.left} x2={M.left + plotW} y1={y(t)} y2={y(t)}
                  stroke={t === 0 ? CHART.axis : CHART.grid} strokeWidth={1} shapeRendering="crispEdges"
                />
                <text
                  x={M.left - 8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11}
                  fill={CHART.inkMuted} style={{ fontVariantNumeric: 'tabular-nums' }}
                >
                  {axisMoney(t, yMax)}
                </text>
              </g>
            ))}

            {points.map((p, i) =>
              labelled[i] ? (
                <text
                  key={p.start} x={x(i)} y={M.top + PLOT_HEIGHT + 18} fontSize={11} fill={CHART.inkMuted}
                  textAnchor={n === 1 ? 'middle' : i === 0 ? 'start' : i === n - 1 ? 'end' : 'middle'}
                >
                  {bucketTick(p.start, bucket, i === firstLabel)}
                </text>
              ) : null,
            )}

            {n > 1 && (
              <>
                <path
                  d={`${line('total')}L${x(n - 1)},${y(0)}L${x(0)},${y(0)}Z`}
                  fill={CHART.series1} fillOpacity={0.1}
                />
                <path d={line('total')} fill="none" stroke={CHART.series1} strokeWidth={2}
                  strokeLinejoin="round" strokeLinecap="round" />
                <path d={line('flagged')} fill="none" stroke={CHART.series2} strokeWidth={2}
                  strokeLinejoin="round" strokeLinecap="round" />
              </>
            )}

            {active != null && (
              <line
                x1={x(active)} x2={x(active)} y1={M.top} y2={M.top + PLOT_HEIGHT}
                stroke={CHART.inkMuted} strokeWidth={1} shapeRendering="crispEdges"
              />
            )}

            {/* End dots (or the active period's), ringed in the surface color */}
            {SERIES.map((s) => {
              const i = active ?? n - 1
              const v = points[i][s.key]
              return (
                <circle key={s.key} cx={x(i)} cy={y(v)} r={4} fill={s.color}
                  stroke={CHART.surface} strokeWidth={2} />
              )
            })}

            <text x={x(n - 1) + 10} y={endTotalY} dy="0.32em" fontSize={12} fill={CHART.ink}
              style={{ fontVariantNumeric: 'tabular-nums' }}>
              {money(last.total)}
            </text>
            {showFlaggedEnd && (
              <text x={x(n - 1) + 10} y={endFlaggedY} dy="0.32em" fontSize={12} fill={CHART.inkSecondary}
                style={{ fontVariantNumeric: 'tabular-nums' }}>
                {money(last.flagged)}
              </text>
            )}

            {/* Hit area: the whole plot, so the pointer only has to be near a period */}
            <rect
              x={M.left - 8} y={M.top} width={plotW + 16} height={PLOT_HEIGHT} fill="transparent"
              onPointerMove={(e) => pick(e.clientX, e.currentTarget.ownerSVGElement!.getBoundingClientRect())}
              onPointerDown={(e) => pick(e.clientX, e.currentTarget.ownerSVGElement!.getBoundingClientRect())}
              onPointerLeave={() => setActive(null)}
            />
          </svg>
        )}

        {tip && (
          <div
            className="pointer-events-none absolute z-10 whitespace-nowrap rounded border border-[#262626] bg-[#0a0a0a] px-3 py-2 shadow-lg"
            style={{
              top: M.top,
              // Anchor the near edge, so the box sizes to its text, not to the space left
              ...(flip ? { right: width - tipLeft + 12 } : { left: tipLeft + 12 }),
              minWidth: 168,
            }}
            role="status"
          >
            <p className="text-[11px] text-[#737373] mb-1.5">{periodName(active!)}</p>
            {SERIES.map((s) => (
              <p key={s.key} className="flex items-center gap-2 text-xs leading-5">
                <span className="inline-block w-3 h-0.5 rounded shrink-0" style={{ background: s.color }} />
                <span className="font-semibold text-[#e5e5e5]" style={{ fontVariantNumeric: 'tabular-nums' }}>
                  {moneyExact(tip[s.key])}
                </span>
                <span className="text-[#a3a3a3]">{s.label.toLowerCase()}</span>
              </p>
            ))}
            <p className="text-[11px] text-[#737373] mt-1">
              {tip.count} receipt{tip.count === 1 ? '' : 's'}
            </p>
          </div>
        )}
      </div>

      <button
        onClick={() => setShowTable((v) => !v)}
        className="mt-2 text-[11px] text-[#737373] underline underline-offset-2 hover:text-[#e5e5e5]"
      >
        {showTable ? 'Hide table' : 'Show as table'}
      </button>
      {showTable && (
        <div className="mt-2 max-h-64 overflow-y-auto border border-[#1f1f1f] rounded">
          <table className="w-full text-xs">
            <thead className="sticky top-0 bg-[#111111] text-[#737373]">
              <tr>
                <th className="text-left font-normal px-3 py-1.5">Period</th>
                <th className="text-right font-normal px-3 py-1.5">Total</th>
                <th className="text-right font-normal px-3 py-1.5">Flagged</th>
                <th className="text-right font-normal px-3 py-1.5">Receipts</th>
              </tr>
            </thead>
            <tbody style={{ fontVariantNumeric: 'tabular-nums' }}>
              {points.map((p, i) => (
                <tr key={p.start} className="border-t border-[#1a1a1a] text-[#e5e5e5]">
                  <td className="px-3 py-1.5 text-[#a3a3a3]">{periodName(i)}</td>
                  <td className="px-3 py-1.5 text-right">{moneyExact(p.total)}</td>
                  <td className="px-3 py-1.5 text-right">{moneyExact(p.flagged)}</td>
                  <td className="px-3 py-1.5 text-right">{p.count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
