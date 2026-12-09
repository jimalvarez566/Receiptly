import { useState } from 'react'
import { CHART } from './chartTheme'

export interface BarRow {
  key: string
  label: string
  value: number
  display: string // the value as printed at the bar's tip
  detail?: string // shown on hover and focus
  color?: string
}

/**
 * Horizontal bars from one baseline, one row per category, largest first as
 * given. Every value is printed at its bar's tip; hover or focus adds detail.
 */
export function BarList({ rows, label }: { rows: BarRow[]; label: string }) {
  const [active, setActive] = useState<string | null>(null)
  const max = Math.max(0, ...rows.map((r) => r.value))

  return (
    <ul className="space-y-2.5" aria-label={label}>
      {rows.map((row) => {
        const share = max > 0 ? row.value / max : 0
        const on = active === row.key
        return (
          <li
            key={row.key}
            tabIndex={0}
            className="relative outline-none rounded focus-visible:ring-1 focus-visible:ring-[#404040] -mx-1 px-1 py-0.5"
            onPointerEnter={() => setActive(row.key)}
            onPointerLeave={() => setActive(null)}
            onFocus={() => setActive(row.key)}
            onBlur={() => setActive(null)}
            aria-label={`${row.label}: ${row.display}${row.detail ? `, ${row.detail}` : ''}`}
          >
            <p className="text-xs text-[#e5e5e5] mb-1 truncate">{row.label}</p>
            {/* The bar leaves room for its value, which sits at the tip */}
            <div className="flex items-center gap-2">
              <div
                className="h-2.5 shrink-0 transition-opacity"
                style={{
                  width: row.value > 0 ? `max(2px, calc(${share} * (100% - 6rem)))` : 0,
                  background: row.color ?? CHART.series1,
                  borderRadius: '0 4px 4px 0',
                  opacity: active && !on ? 0.55 : 1,
                }}
              />
              <span className="text-xs text-[#a3a3a3]" style={{ fontVariantNumeric: 'tabular-nums' }}>
                {row.display}
              </span>
            </div>
            {on && row.detail && (
              <div
                role="status"
                className="pointer-events-none absolute right-0 -top-7 z-10 whitespace-nowrap rounded border border-[#262626] bg-[#0a0a0a] px-2 py-1 text-[11px] text-[#a3a3a3] shadow-lg"
              >
                {row.detail}
              </div>
            )}
          </li>
        )
      })}
    </ul>
  )
}
