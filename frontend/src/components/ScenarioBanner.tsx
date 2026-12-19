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
    <div role="note" className="mb-4 flex items-start gap-2 rounded-lg border border-dashed border-foreground/30 bg-muted/60 px-3 py-2 text-sm">
      <FlaskConical className="mt-0.5 size-4 shrink-0" />
      <div><b>{data.scenario.name}.</b> <span className="text-muted-foreground">{data.scenario.description} Nothing here is a real outbreak.</span></div>
    </div>
  )
}
