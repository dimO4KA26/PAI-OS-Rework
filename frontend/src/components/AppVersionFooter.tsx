import { useHealthQuery } from '../api/queries'
import { resolveAppVersionDisplay } from '../lib/version'

export function AppVersionFooter() {
  const healthQuery = useHealthQuery()

  const display = resolveAppVersionDisplay(
    healthQuery.data,
    {
      version: __APP_VERSION__,
      sha: __BUILD_SHA__,
      date: __BUILD_DATE__ || null,
    },
  )

  return (
    <footer className="pt-2 pb-1 text-center">
      <p className="text-[11px] text-[#9CA3AF]/75">
        PAI OS{' '}
        <span className="num text-[#9CA3AF]">{display.label}</span>
        {display.source === 'backend' && (
          <span className="ml-1.5 text-[#34D399]/70">· api</span>
        )}
      </p>
    </footer>
  )
}
