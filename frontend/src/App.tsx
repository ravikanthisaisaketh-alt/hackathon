import { Navigate, Route, Routes } from 'react-router-dom'
import Layout from '@/components/Layout'
import { Skeleton } from '@/components/ui/skeleton'
import { useAuth } from '@/lib/auth'
import Accuracy from '@/pages/Accuracy'
import Agents from '@/pages/Agents'
import Allocation from '@/pages/Allocation'
import Ask from '@/pages/Ask'
import Briefs from '@/pages/Briefs'
import Community from '@/pages/Community'
import DataPage from '@/pages/DataPage'
import DistrictPage from '@/pages/DistrictPage'
import Field from '@/pages/Field'
import HospitalsPage from '@/pages/Hospitals'
import Login from '@/pages/Login'
import OverviewPage from '@/pages/Overview'
import ReportHazard from '@/pages/ReportHazard'
import Reports from '@/pages/Reports'
import Scenarios from '@/pages/Scenarios'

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
      <Route path="/report" element={<ReportHazard />} />
      <Route element={<Protected />}>
        <Route index element={<OverviewPage />} />
        <Route path="hospitals" element={<HospitalsPage />} />
        <Route path="districts/:id" element={<DistrictPage />} />
        <Route path="briefs" element={<Briefs />} />
        <Route path="community" element={<Community />} />
        <Route path="field" element={<Field />} />
        <Route path="allocation" element={<Allocation />} />
        <Route path="scenarios" element={<Scenarios />} />
        <Route path="accuracy" element={<Accuracy />} />
        <Route path="ask" element={<Ask />} />
        <Route path="reports" element={<Reports />} />
        <Route path="agents" element={<Agents />} />
        <Route path="data" element={<DataPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
