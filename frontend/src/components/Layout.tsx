import { useState } from 'react'
import { NavLink, Link, Outlet } from 'react-router-dom'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { useAuth } from '@/auth/authContext'
import { useTenant, useRole } from '@/auth/tenantContext'
import logo from '@/assets/logo.png'

const links = [
  { to: '/', label: 'Dashboard', exact: true },
  { to: '/receipts', label: 'Receipts', exact: false },
  { to: '/upload', label: 'Upload', exact: false },
]

export function Layout() {
  const { user, signOut } = useAuth()
  const { memberships, activeTenantId, setActiveTenant } = useTenant()
  const { role, isAdmin } = useRole()
  // Phone-width menu; the sidebar is always shown from `md` up.
  const [menuOpen, setMenuOpen] = useState(false)
  const navLinks = isAdmin
    ? [
        ...links,
        { to: '/policies', label: 'Policies', exact: false },
        { to: '/team', label: 'Team', exact: false },
      ]
    : links

  return (
    <div className="flex flex-col md:flex-row h-dvh bg-[#0a0a0a] text-[#e5e5e5]">
      {/* Top bar (phones) */}
      <header className="md:hidden shrink-0 flex items-center justify-between px-4 py-2 border-b border-[#262626]">
        <Link to="/" onClick={() => setMenuOpen(false)}>
          <img src={logo} alt="Receiptly" className="h-10 w-auto mix-blend-screen" />
        </Link>
        <button
          onClick={() => setMenuOpen((open) => !open)}
          aria-expanded={menuOpen}
          className="text-sm px-3 py-2 rounded border border-[#262626]"
        >
          {menuOpen ? 'Close' : 'Menu'}
        </button>
      </header>

      {/* Sidebar */}
      <aside
        onClick={(e) => {
          if ((e.target as HTMLElement).closest('a')) setMenuOpen(false)
        }}
        className={`${menuOpen ? 'flex flex-1 overflow-auto' : 'hidden'} md:flex md:flex-none md:w-52 shrink-0 md:border-r border-[#262626] flex-col`}
      >
        <div className="hidden md:flex px-4 py-4 border-b border-[#262626] items-center">
          <NavLink to="/">
            <img src={logo} alt="Receiptly" className="h-20 w-auto mix-blend-screen" />
          </NavLink>
        </div>

        <div className="px-2 pt-2 flex flex-col gap-1">
          <select
            value={activeTenantId ?? ''}
            onChange={(e) => {
              setActiveTenant(Number(e.target.value))
              window.location.reload()
            }}
            className="w-full rounded border border-[#262626] bg-[#111111] px-2 py-1.5 text-xs text-[#e5e5e5] outline-none focus:border-[#404040]"
          >
            {memberships.map((m) => (
              <option key={m.tenant_id} value={m.tenant_id}>
                {m.name}
              </option>
            ))}
          </select>
          {role && (
            <p className="px-1 text-xs text-[#737373]">{role === 'admin' ? 'Admin' : 'Member'}</p>
          )}
          <Link
            to="/select-business"
            className="px-1 text-xs text-[#737373] hover:text-[#e5e5e5]"
          >
            ＋ New business
          </Link>
        </div>

        <nav className="flex flex-col gap-0.5 p-2 flex-1">
          {navLinks.map(({ to, label, exact }) => (
            <NavLink
              key={to}
              to={to}
              end={exact}
              className={({ isActive }) =>
                `px-3 py-2.5 rounded text-base transition-colors ${
                  isActive
                    ? 'bg-[#1a1a1a] text-white'
                    : 'text-[#737373] hover:text-[#e5e5e5] hover:bg-[#111111]'
                }`
              }
            >
              {label}
            </NavLink>
          ))}
        </nav>

        <div className="px-4 py-3 border-t border-[#262626] flex flex-col gap-1">
          <p className="truncate text-xs text-[#737373]" title={user?.email ?? ''}>
            {user?.email}
          </p>
          <button
            onClick={signOut}
            className="self-start text-xs text-[#737373] underline hover:text-[#e5e5e5]"
          >
            Sign out
          </button>
          <p className="text-xs text-[#404040]">CPSC 491 · v2.0</p>
        </div>
      </aside>

      {/* Main */}
      <main className={`${menuOpen ? 'hidden md:block' : ''} flex-1 min-h-0 overflow-auto`}>
        <ErrorBoundary>
          <Outlet />
        </ErrorBoundary>
      </main>
    </div>
  )
}
