import type { EmployeeSpend } from '@/lib/api'
import { CHART, bucketName, money, moneyExact } from './chartTheme'

/** Per-employee spend in the selected range, biggest spender first (admins only). */
export function EmployeesTable({ rows }: { rows: EmployeeSpend[] }) {
  if (rows.length === 0) {
    return <p className="text-sm text-[#404040]">No receipts in this range.</p>
  }
  const max = Math.max(...rows.map((r) => r.total))
  const num = { fontVariantNumeric: 'tabular-nums' } as const

  return (
    <div className="overflow-x-auto -mx-4 px-4">
      <table className="w-full min-w-[640px] text-sm">
        <thead>
          <tr className="text-xs text-[#737373] border-b border-[#262626]">
            <th className="text-left font-normal py-2 pr-3">Employee</th>
            <th className="text-right font-normal py-2 px-3">Receipts</th>
            <th className="text-left font-normal py-2 px-3 w-[32%]">Spend</th>
            <th className="text-right font-normal py-2 px-3">Avg receipt</th>
            <th className="text-right font-normal py-2 px-3">Flagged</th>
            <th className="text-right font-normal py-2 px-3">Rejected</th>
            <th className="text-right font-normal py-2 pl-3">Last receipt</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const flaggedPct = r.receipts ? Math.round((r.flagged / r.receipts) * 100) : 0
            return (
              <tr key={r.user_id} className="border-b border-[#1a1a1a] last:border-0">
                <td className="py-2.5 pr-3">
                  <p className="text-[#e5e5e5] truncate max-w-[200px]" title={r.name ?? r.user_id}>
                    {r.name ?? `Member ${r.user_id.slice(0, 8)}`}
                  </p>
                  {r.department && <p className="text-xs text-[#737373]">{r.department}</p>}
                </td>
                <td className="py-2.5 px-3 text-right text-[#a3a3a3]" style={num}>{r.receipts}</td>
                <td className="py-2.5 px-3">
                  <div className="flex items-center gap-2">
                    <div
                      className="h-1.5 shrink-0"
                      style={{
                        width: r.total > 0 ? `max(2px, calc(${r.total / max} * (100% - 5.5rem)))` : 0,
                        background: CHART.series1,
                        borderRadius: '0 3px 3px 0',
                      }}
                    />
                    <span className="text-[#e5e5e5]" style={num}>{money(r.total)}</span>
                  </div>
                </td>
                <td className="py-2.5 px-3 text-right text-[#a3a3a3]" style={num}>
                  {moneyExact(r.receipts ? r.total / r.receipts : 0)}
                </td>
                <td className="py-2.5 px-3 text-right text-[#a3a3a3]" style={num}>
                  {r.flagged} <span className="text-[#525252]">· {flaggedPct}%</span>
                </td>
                <td className="py-2.5 px-3 text-right text-[#a3a3a3]" style={num}>{r.rejected}</td>
                <td className="py-2.5 pl-3 text-right text-[#737373] whitespace-nowrap" style={num}>
                  {r.last_date ? bucketName(r.last_date, 'day') : '—'}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
