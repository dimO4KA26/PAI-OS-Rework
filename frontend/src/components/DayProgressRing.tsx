import { motion, useReducedMotion } from 'framer-motion'

interface DayProgressRingProps {
  ratio: number
  percent: number
  size?: number
  strokeWidth?: number
}

/**
 * Circular day completion ring.
 * Smoothly draws its strokeDashoffset with a spring on first reveal (ref Bevel 1485750447).
 */
export function DayProgressRing({
  ratio,
  percent,
  size = 88,
  strokeWidth = 8,
}: DayProgressRingProps) {
  const shouldReduceMotion = useReducedMotion()
  const clamped = Math.max(0, Math.min(1, Number.isFinite(ratio) ? ratio : 0))
  const radius = (size - strokeWidth) / 2
  const circumference = 2 * Math.PI * radius
  const targetOffset = circumference * (1 - clamped)

  return (
    <div
      className="relative flex items-center justify-center"
      style={{ width: size, height: size }}
    >
      <svg
        width={size}
        height={size}
        viewBox={`0 0 ${size} ${size}`}
        className="-rotate-90"
        aria-hidden="true"
      >
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke="#232832"
          strokeWidth={strokeWidth}
        />
        {clamped > 0 && (
          <motion.circle
            cx={size / 2}
            cy={size / 2}
            r={radius}
            fill="none"
            stroke="#34D399"
            strokeWidth={strokeWidth}
            strokeLinecap="round"
            strokeDasharray={circumference}
            initial={
              shouldReduceMotion
                ? { strokeDashoffset: targetOffset }
                : { strokeDashoffset: circumference }
            }
            animate={{ strokeDashoffset: targetOffset }}
            transition={
              shouldReduceMotion
                ? { duration: 0 }
                : { type: 'spring', stiffness: 110, damping: 22, mass: 0.9 }
            }
          />
        )}
      </svg>

      <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
        <span className="num text-lg font-semibold leading-none text-[#F3F4F6]">
          {percent}%
        </span>
      </div>
    </div>
  )
}
