import { Fragment, type ReactNode } from 'react'

/** Tiny safe renderer: **bold**, "- " bullets, paragraphs. Never uses innerHTML. */
export function Md({ text }: { text: string }) {
  const inline = (s: string): ReactNode[] => s.split(/(\*\*[^*]+\*\*)/g).map((p, i) => (p.startsWith('**') && p.endsWith('**') ? <b key={i}>{p.slice(2, -2)}</b> : <Fragment key={i}>{p}</Fragment>))
  const out: ReactNode[] = []
  let list: string[] = []
  const flush = () => { if (list.length) { out.push(<ul key={`l${out.length}`} className="my-1 list-disc space-y-0.5 pl-5">{list.map((l, i) => <li key={i}>{inline(l)}</li>)}</ul>); list = [] } }
  text.split('\n').forEach((line) => {
    const m = line.match(/^\s*(?:[-*]|\d+\.)\s+(.*)$/)
    if (m) list.push(m[1]); else { flush(); if (line.trim()) out.push(<p key={`p${out.length}`} className="my-1">{inline(line)}</p>) }
  })
  flush()
  return <>{out}</>
}
