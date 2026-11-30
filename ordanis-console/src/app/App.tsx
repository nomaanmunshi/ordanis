import { lazy, Suspense, useCallback, useEffect, useState } from 'react'
import { AnimatePresence, useReducedMotion } from 'framer-motion'
import { Navigate, Route, Routes } from 'react-router-dom'
import MarketingLayout from '../layouts/MarketingLayout'
import ConsoleLayout from '../layouts/ConsoleLayout'
import { StartupLoader } from '../components/StartupLoader'

const LandingPage = lazy(() => import('../pages/LandingPage'))
const OverviewPage = lazy(() => import('../pages/OverviewPage'))
const WorkflowsPage = lazy(() => import('../pages/WorkflowsPage'))
const WorkflowBuilderPage = lazy(() => import('../pages/WorkflowBuilderPage'))
const WorkflowDetailPage = lazy(() => import('../pages/WorkflowDetailPage'))
const ExecutionsPage = lazy(() => import('../pages/ExecutionsPage'))
const ExecutionDetailPage = lazy(() => import('../pages/ExecutionDetailPage'))
const WorkersPage = lazy(() => import('../pages/WorkersPage'))
const SchedulesPage = lazy(() => import('../pages/SchedulesPage'))
const FailuresPage = lazy(() => import('../pages/FailuresPage'))
const AuditPage = lazy(() => import('../pages/AuditPage'))
const CredentialsPage = lazy(() => import('../pages/CredentialsPage'))
const SettingsPage = lazy(() => import('../pages/SettingsPage'))
const NotFoundPage = lazy(() => import('../pages/NotFoundPage'))

export default function App() {
  const reducedMotion = useReducedMotion()
  const [introComplete, setIntroComplete] = useState(false)
  const [routeReady, setRouteReady] = useState(false)
  const onReady = useCallback(() => setRouteReady(true), [])
  const booting = !introComplete || !routeReady

  useEffect(() => {
    const timer = window.setTimeout(() => setIntroComplete(true), reducedMotion ? 150 : 2000)
    return () => window.clearTimeout(timer)
  }, [reducedMotion])

  useEffect(() => {
    if (!booting) return
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => { document.body.style.overflow = previousOverflow }
  }, [booting])

  return <>
    <div inert={booting} aria-hidden={booting ? true : undefined}>
      <Suspense fallback={booting ? null : <StartupLoader compact />}>
        <ReadyRoutes onReady={onReady} />
      </Suspense>
    </div>
    <AnimatePresence>{booting && <StartupLoader key="startup" />}</AnimatePresence>
  </>
}

// This effect runs only once the initial route has resolved its lazy imports.
function ReadyRoutes({ onReady }: { onReady: () => void }) {
  useEffect(onReady, [onReady])

  return <Routes>
    <Route element={<MarketingLayout/>}><Route index element={<LandingPage/>}/></Route>
    <Route path="/console" element={<ConsoleLayout/>}>
      <Route index element={<OverviewPage/>}/>
      <Route path="workflows" element={<WorkflowsPage/>}/>
      <Route path="workflows/new" element={<WorkflowBuilderPage/>}/>
      <Route path="workflows/:workflowId" element={<WorkflowDetailPage/>}/>
      <Route path="executions" element={<ExecutionsPage/>}/>
      <Route path="executions/:runId" element={<ExecutionDetailPage/>}/>
      <Route path="workers" element={<WorkersPage/>}/>
      <Route path="schedules" element={<SchedulesPage/>}/>
      <Route path="failures" element={<FailuresPage/>}/>
      <Route path="audit" element={<AuditPage/>}/>
      <Route path="credentials" element={<CredentialsPage/>}/>
      <Route path="settings" element={<SettingsPage/>}/>
    </Route>
    <Route path="/dashboard" element={<Navigate to="/console" replace/>}/>
    <Route path="*" element={<NotFoundPage/>}/>
  </Routes>
}
