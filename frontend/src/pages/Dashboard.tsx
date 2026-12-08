import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '@/lib/api'
import type { ReceiptStats } from '@/lib/api'

export function Dashboard() {
  const navigate = useNavigate()
  const [stats, setStats] = useState<ReceiptStats | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api
      .getReceiptStats()
      .then(setStats)
      .catch((err) => setError(err instanceof Error ? err.message : 'Failed to load'))
      .finally(() => setLoading(false))
  }, [])

  return (
    <div className="p-4 md:p-8 max-w-4xl">
      <div className="mb-6">
        <h1 className="text-base font-semibold text-white">Dashboard</h1>
        <p className="text-xs text-[#737373] mt-0.5">Overview of submitted receipts</p>
      </div>

      {loading ? (
        <p className="text-sm text-[#737373]">Loading…</p>
      ) : error ? (
        <p className="text-sm text-red-400">{error}</p>
      ) : stats ? (
        <div className="space-y-6">
          {/* Volume */}
          <div>
            <p className="text-xs text-[#404040] uppercase tracking-wider mb-2">Volume</p>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <Card
                label="Total"
                value={stats.total}
                onClick={() => navigate('/receipts')}
              />
              <Card
                label="Pending review"
                value={stats.by_status.pending + stats.by_status.flagged}
                onClick={() => navigate('/receipts?status=flagged')}
              />
              <Card label="Approved" value={stats.by_status.approved} onClick={() => navigate('/receipts?status=approved')} />
              <Card label="Rejected" value={stats.by_status.rejected} onClick={() => navigate('/receipts?status=rejected')} />
            </div>
          </div>

          {/* Risk breakdown */}
          <div>
            <p className="text-xs text-[#404040] uppercase tracking-wider mb-2">Risk Levels</p>
            <div className="grid grid-cols-3 gap-3">
              <Card
                label="High risk"
                value={stats.by_risk.high}
                accent="red"
                onClick={() => navigate('/receipts')}
              />
              <Card
                label="Medium risk"
                value={stats.by_risk.medium}
                accent="yellow"
                onClick={() => navigate('/receipts')}
              />
              <Card
                label="Low risk"
                value={stats.by_risk.low}
                accent="green"
                onClick={() => navigate('/receipts')}
              />
            </div>
          </div>

          <div className="grid gap-3 lg:grid-cols-2">
            <WeeklyChart weekly={stats.weekly} />
            <FlagChart counts={stats.flag_types} />
          </div>
        </div>
      ) : null}
    </div>
  )
}

const money = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' })

// '2026-12-07' -> '12/7', without time-zone conversion.
const shortDate = (iso: string) => `${Number(iso.slice(5, 7))}/${Number(iso.slice(8, 10))}`

function WeeklyChart({ weekly }: { weekly: ReceiptStats['weekly'] }) {
  const max = Math.max(1, ...weekly.map((w) => w.count))
  const count = weekly.reduce((sum, w) => sum + w.count, 0)
  const amount = weekly.reduce((sum, w) => sum + w.amount, 0)
  return (
    <section className="border border-[#262626] rounded p-4 bg-[#111111]">
      <h2 className="text-sm text-[#e5e5e5]">Receipts uploaded per week</h2>
      <p className="text-xs text-[#737373] mt-0.5 mb-4">
        Last 12 weeks: {count} receipts, {money.format(amount)}
      </p>
      <ul className="flex items-end gap-1 h-36">
        {weekly.map((w) => {
          const label = `Week of ${shortDate(w.week_start)}: ${w.count} receipts, ${money.format(w.amount)}`
          return (
            <li key={w.week_start} title={label} aria-label={label} className="flex-1 h-full flex flex-col justify-end items-center">
              {w.count > 0 && <span className="mono text-[10px] text-[#737373]">{w.count}</span>}
              <div className="w-full rounded-t bg-[#e5e5e5]" style={{ height: `${(w.count / max) * 85}%` }} />
            </li>
          )
        })}
      </ul>
      <div className="flex justify-between mt-1 mono text-[10px] text-[#737373] border-t border-[#262626] pt-1">
        <span>{shortDate(weekly[0].week_start)}</span>
        <span>{shortDate(weekly[weekly.length - 1].week_start)}</span>
      </div>
    </section>
  )
}

const FLAG_LABELS = {
  duplicate: 'Duplicate image',
  policy_violation: 'Policy violation',
  anomaly: 'Unusual pattern',
} as const

function FlagChart({ counts }: { counts: ReceiptStats['flag_types'] }) {
  const keys = Object.keys(FLAG_LABELS) as (keyof typeof FLAG_LABELS)[]
  const max = Math.max(1, ...keys.map((k) => counts[k]))
  return (
    <section className="border border-[#262626] rounded p-4 bg-[#111111]">
      <h2 className="text-sm text-[#e5e5e5]">Flags by type</h2>
      <p className="text-xs text-[#737373] mt-0.5 mb-4">All receipts, excluding shadow flags</p>
      <ul className="space-y-3">
        {keys.map((k) => (
          <li key={k}>
            <div className="flex justify-between text-xs mb-1">
              <span className="text-[#e5e5e5]">{FLAG_LABELS[k]}</span>
              <span className="mono text-[#737373]">{counts[k]}</span>
            </div>
            <div className="h-2 rounded bg-[#1a1a1a]">
              <div className="h-2 rounded bg-yellow-400" style={{ width: `${(counts[k] / max) * 100}%` }} />
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}

function Card({
  label,
  value,
  accent,
  onClick,
}: {
  label: string
  value: number
  accent?: 'red' | 'yellow' | 'green'
  onClick?: () => void
}) {
  const accentStyle =
    accent === 'red'
      ? 'text-red-400'
      : accent === 'yellow'
        ? 'text-yellow-400'
        : accent === 'green'
          ? 'text-green-400'
          : 'text-white'

  return (
    <button
      onClick={onClick}
      className="text-left border border-[#262626] rounded p-4 bg-[#111111] hover:bg-[#161616] hover:border-[#404040] transition-colors w-full"
    >
      <p className={`mono text-2xl font-semibold ${accentStyle}`}>{value}</p>
      <p className="text-xs text-[#737373] mt-1">{label}</p>
    </button>
  )
}
