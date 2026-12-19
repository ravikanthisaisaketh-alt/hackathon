import { Navigate, Route, Routes } from 'react-router-dom'
import Layout from '@/components/Layout'
import { Skeleton } from '@/components/ui/skeleton'
import { useAuth } from '@/lib/auth'
import Agents from '@/pages/Agents'
import Ask from '@/pages/Ask'
import Briefs from '@/pages/Briefs'
import DataPage from '@/pages/DataPage'
import DistrictPage from '@/pages/DistrictPage'
import HospitalsPage from '@/pages/Hospitals'
import Login from '@/pages/Login'
import OverviewPage from '@/pages/Overview'
import Reports from '@/pages/Reports'

function Protected() {
  const { user, loading } = useAuth()
  if (loading) return <div className="p-6"><Skeleton className="h-8 w-48" /></div>
  if (!user) return <Navigate to="/login" replace />
  return <Layout />
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route element={<Protected />}>
        <Route index element={<OverviewPage />} />
        <Route path="hospitals" element={<HospitalsPage />} />
        <Route path="districts/:id" element={<DistrictPage />} />
        <Route path="briefs" element={<Briefs />} />
        <Route path="ask" element={<Ask />} />
        <Route path="reports" element={<Reports />} />
        <Route path="agents" element={<Agents />} />
        <Route path="data" element={<DataPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
