import { useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '@/lib/api'
import type { ReceiptStats, StatsRange } from '@/lib/api'
import { useRole } from '@/auth/tenantContext'
import { BarList } from '@/components/charts/BarList'
import { CHART, money } from '@/components/charts/chartTheme'
import { EmployeesTable } from '@/components/charts/EmployeesTable'
import { SpendLineChart } from '@/components/charts/SpendLineChart'

const RANGES: { key: StatsRange; label: string }[] = [
  { key: '30d', label: '30 days' },
  { key: '90d', label: '90 days' },
  { key: '12m', label: '12 months' },
  { key: 'all', label: 'All time' },
]

const FLAG_LABELS = {
  duplicate: 'Duplicate',
  policy_violation: 'Policy violation',
  anomaly: 'Unusual pattern',
} as const

type Loaded = { range: StatsRange; stats: ReceiptStats | null; error: string | null }

export function Dashboard() {
  const navigate = useNavigate()
  const { isAdmin } = useRole()
  const [params, setParams] = useSearchParams()
  const asked = params.get('range')
  const range: StatsRange = RANGES.some((r) => r.key === asked) ? (asked as StatsRange) : 'all'

  // Keyed to the range it was loaded for; a mismatch means a load is in flight,
  // during which the previous numbers stay on screen, dimmed.
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const loading = loaded?.range !== range
  const stats = loaded?.stats ?? null

  useEffect(() => {
    let cancelled = false
    api
      .getReceiptStats(range)
      .then((s) => !cancelled && setLoaded({ range, stats: s, error: null }))
      .catch((err) =>
        !cancelled &&
        setLoaded((prev) => ({
          range,
          stats: prev?.stats ?? null,
          error: err instanceof Error ? err.message : 'Failed to load',
        })),
      )
    return () => {
      cancelled = true
    }
  }, [range])

  const setRange = (key: StatsRange) =>
    setParams((p) => {
      const next = new URLSearchParams(p)
      if (key === 'all') next.delete('range')
      else next.set('range', key)
      return next
    }, { replace: true })

  return (
    <div className="p-4 md:p-8 max-w-5xl">
      <div className="mb-6">
        <h1 className="text-base font-semibold text-white">Dashboard</h1>
        <p className="text-xs text-[#737373] mt-0.5">
          {isAdmin ? 'Spending and fraud signals across your business' : 'Your receipts and spending'}
        </p>
      </div>

      {!stats ? (
        loaded?.error ? (
          <p className="text-sm text-red-400">{loaded.error}</p>
        ) : (
          <p className="text-sm text-[#737373]">Loading…</p>
        )
      ) : (
        <div className="space-y-6">
          {/* Where things stand now, whatever the range */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Card label="Needs review" value={stats.by_status.pending + stats.by_status.flagged}
              onClick={() => navigate('/receipts?status=flagged')} />
            <Card label="High risk" value={stats.by_risk.high} accent="red" onClick={() => navigate('/receipts')} />
            <Card label="Approved" value={stats.by_status.approved} onClick={() => navigate('/receipts?status=approved')} />
            <Card label="Rejected" value={stats.by_status.rejected} onClick={() => navigate('/receipts?status=rejected')} />
          </div>

          {/* One range for everything below */}
          <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[#1a1a1a]">
            <span className="text-xs text-[#737373] mr-1">Showing</span>
            <div className="flex rounded border border-[#262626] p-0.5" role="group" aria-label="Date range">
              {RANGES.map((r) => (
                <button
                  key={r.key}
                  onClick={() => setRange(r.key)}
                  aria-pressed={range === r.key}
                  className={`text-xs px-2.5 py-1 rounded transition-colors ${
                    range === r.key ? 'bg-[#1f1f1f] text-white' : 'text-[#737373] hover:text-[#e5e5e5]'
                  }`}
                >
                  {r.label}
                </button>
              ))}
            </div>
            {loaded?.error && loaded.range === range && (
              <span className="text-xs text-red-400">{loaded.error}</span>
            )}
          </div>

          <div className={`space-y-3 transition-opacity ${loading ? 'opacity-50' : ''}`} aria-busy={loading}>
            <Panel
              title="Spend over time"
              subtitle={
                stats.summary.count === 0
                  ? 'No receipts in this range'
                  : `${money(stats.summary.total)} across ${stats.summary.count} receipts · ` +
                    `${money(stats.summary.flagged)} on flagged receipts ` +
                    `(${Math.round((stats.summary.flagged / (stats.summary.total || 1)) * 100)}%)`
              }
            >
              {stats.summary.count > 0 && (
                <SpendLineChart points={stats.spend.points} bucket={stats.spend.bucket} />
              )}
            </Panel>

            <div className="grid gap-3 lg:grid-cols-2">
              <Panel title="Spend by category" subtitle="By the receipt's expense category">
                {stats.by_category.length === 0 ? (
                  <p className="text-sm text-[#404040]">No receipts in this range.</p>
                ) : (
                  <BarList
                    label="Spend by category"
                    rows={stats.by_category.map((c) => ({
                      key: c.category ?? '(none)',
                      label: c.category ? c.category[0].toUpperCase() + c.category.slice(1) : 'Uncategorized',
                      value: c.total,
                      display: money(c.total),
                      detail: `${c.count} receipt${c.count === 1 ? '' : 's'} · ${Math.round(
                        (c.total / (stats.summary.total || 1)) * 100,
                      )}% of spend`,
                      color: c.category ? undefined : CHART.unknown,
                    }))}
                  />
                )}
              </Panel>
              <Panel title="Flags by type" subtitle="Scored flags; shadow-mode signals aren't counted">
                {Object.values(stats.flag_types).every((v) => v === 0) ? (
                  <p className="text-sm text-[#404040]">No flags in this range.</p>
                ) : (
                  <BarList
                    label="Flags by type"
                    rows={(Object.keys(FLAG_LABELS) as (keyof typeof FLAG_LABELS)[]).map((k) => ({
                      key: k,
                      label: FLAG_LABELS[k],
                      value: stats.flag_types[k],
                      display: String(stats.flag_types[k]),
                    }))}
                  />
                )}
              </Panel>
            </div>

            {isAdmin && stats.employees && (
              <Panel title="Employees" subtitle="Spend per employee in this range; flagged means at least one scored flag">
                <EmployeesTable rows={stats.employees} />
              </Panel>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

function Panel({ title, subtitle, children }: { title: string; subtitle?: string; children: React.ReactNode }) {
  return (
    <section className="border border-[#262626] rounded p-4 bg-[#111111]">
      <h2 className="text-sm text-[#e5e5e5]">{title}</h2>
      {subtitle && <p className="text-xs text-[#737373] mt-0.5 mb-4">{subtitle}</p>}
      {children}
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
  accent?: 'red'
  onClick?: () => void
}) {
  return (
    <button
      onClick={onClick}
      className="text-left border border-[#262626] rounded p-4 bg-[#111111] hover:bg-[#161616] hover:border-[#404040] transition-colors w-full"
    >
      <p className={`text-2xl font-semibold ${accent === 'red' ? 'text-red-400' : 'text-white'}`}>{value}</p>
      <p className="text-xs text-[#737373] mt-1">{label}</p>
    </button>
  )
}
