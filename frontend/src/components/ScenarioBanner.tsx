import { useQuery } from '@tanstack/react-query'
import { FlaskConical } from 'lucide-react'
import { api } from '@/lib/api'
import type { Meta } from '@/lib/types'

export function useMeta() {
  return useQuery({ queryKey: ['meta'], queryFn: () => api.get<Meta>('/meta'), staleTime: 60_000 })
}

/** Shown on every page when the database carries a demo scenario, so simulated storylines are never mistaken for real events. */
export default function ScenarioBanner() {
  const { data } = useMeta()
  if (!data?.scenario) return null
  return (
    <div role="note" className="mb-5 flex items-start gap-3 rounded-2xl border border-amber-400/50 bg-amber-50 px-4 py-3 text-sm text-amber-950 dark:bg-amber-500/10 dark:text-amber-100">
      <FlaskConical className="mt-0.5 size-4 shrink-0" aria-hidden />
      <div><b>{data.scenario.name}.</b> <span className="opacity-80">{data.scenario.description} Nothing here is a real outbreak.</span></div>
    </div>
  )
}
