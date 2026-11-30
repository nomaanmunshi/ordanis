import { motion, useReducedMotion } from 'framer-motion'
import { useId } from 'react'
import { OrdanisMark } from './Brand'
import './StartupLoader.css'

export function StartupLoader({ compact = false }: { compact?: boolean }) {
  const reducedMotion = useReducedMotion()
  const lightId = useId()

  if (compact) {
    return <div className="ordanis-loader compact" role="status" aria-label="Loading Ordanis">
      <OrdanisMark className="loader-mark" />
    </div>
  }

  return (
    <motion.div
      className="ordanis-intro"
      role="status"
      aria-label="Preparing Ordanis"
      initial={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: reducedMotion ? .15 : .45, ease: [.22, 1, .36, 1] }}
    >
      <motion.svg
        className="intro-wordmark"
        viewBox="0 0 1000 240"
        aria-hidden="true"
        focusable="false"
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        transition={{ duration: reducedMotion ? 0 : .3 }}
      >
        <defs>
          <radialGradient id={lightId} gradientUnits="userSpaceOnUse" cx="-220" cy="120" r="220">
            <stop offset="0" stopColor="#F0DAB2" />
            <stop offset=".3" stopColor="var(--brand)" stopOpacity=".95" />
            <stop offset=".65" stopColor="var(--brand)" stopOpacity=".45" />
            <stop offset="1" stopColor="var(--brand)" stopOpacity="0" />
            {!reducedMotion && <animate attributeName="cx" from="-220" to="1220" begin=".16s" dur="1.65s" fill="freeze" />}
          </radialGradient>
        </defs>
        <text className="intro-wordmark-outline" x="500" y="198" textAnchor="middle" textLength="960" lengthAdjust="spacingAndGlyphs">ORDANIS</text>
        <text className="intro-wordmark-light" x="500" y="198" textAnchor="middle" textLength="960" lengthAdjust="spacingAndGlyphs" fill={reducedMotion ? 'var(--brand)' : `url(#${lightId})`}>ORDANIS</text>
      </motion.svg>
    </motion.div>
  )
}
