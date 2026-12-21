import { useCallback, useEffect, useMemo, useState } from 'react'
import type { MemoryItem, MemoryManageResult, Transport } from '../../lib/ipc'
import './graph.css'

/** v8.0 phase 3 — the memory map (স্মৃতি-মানচিত্র): the user's memories drawn as
 * a living network, the Maya comparison item the user liked.
 *
 * Deterministic on purpose: hubs per kind at fixed angles, nodes spread around
 * their hub in list order, and an edge only where two memories actually share a
 * word (3+ chars). No force simulation, no randomness — the same memories always
 * draw the same picture, so it is testable and calm to look at. Nothing here
 * writes memory; it reads `MemoryManage list` exactly like MemoryExplorer. */

const KINDS: { id: MemoryItem['kind']; label: string; angle: number }[] = [
  { id: 'fact', label: 'তথ্য', angle: -Math.PI / 2 },
  { id: 'preference', label: 'পছন্দ', angle: 0 },
  { id: 'project', label: 'প্রকল্প', angle: Math.PI / 2 },
  { id: 'other', label: 'অন্যান্য', angle: Math.PI },
]

const STOP = new Set(['the', 'and', 'for', 'with', 'this', 'that', 'from', 'are', 'was',
  'এবং', 'করে', 'এই', 'সেই', 'আমি', 'আমার', 'তার', 'জন্য', 'হয়', 'হবে', 'করতে', 'করা'])

function tokens(text: string): Set<string> {
  return new Set((text || '').toLowerCase().split(/[^\p{L}\p{N}]+/u)
    .filter(w => w.length >= 3 && !STOP.has(w)))
}

export function buildGraph(items: MemoryItem[]) {
  const cx = 320, cy = 210, hubR = 118
  const nodes = items.map((item, i) => {
    const kind = KINDS.find(k => k.id === item.kind) ?? KINDS[3]!
    const siblings = items.filter(x => x.kind === item.kind)
    const idx = siblings.indexOf(item)
    const row = Math.floor(idx / 4), col = idx % 4
    const spread = 0.9 - row * 0.22
    const angle = kind.angle + (col - 1.5) * spread
    const radius = hubR + 46 + row * 40
    return { id: item.id, kind: item.kind, item,
      x: cx + Math.cos(angle) * radius, y: cy + Math.sin(angle) * radius }
  })
  const hubs = KINDS.map(k => ({
    ...k, x: cx + Math.cos(k.angle) * hubR, y: cy + Math.sin(k.angle) * hubR,
    count: items.filter(i => i.kind === k.id).length,
  }))
  const edges: { a: string; b: string; strong: boolean }[] = []
  for (const n of nodes) {
    const hub = hubs.find(h => h.id === n.kind)!
    edges.push({ a: n.id, b: `hub-${hub.id}`, strong: false })
  }
  for (let i = 0; i < nodes.length; i++) {
    for (let j = i + 1; j < nodes.length; j++) {
      const ni = nodes[i]!, nj = nodes[j]!
      const ta = tokens(ni.item.text), tb = tokens(nj.item.text)
      for (const w of ta) if (tb.has(w)) { edges.push({ a: ni.id, b: nj.id, strong: true }); break }
    }
  }
  return { nodes, hubs, edges }
}

export default function MemoryGraph({ transport }: { transport: Transport }) {
  const [items, setItems] = useState<MemoryItem[]>([])
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState<MemoryItem | null>(null)
  const [zoom, setZoom] = useState(1)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setError(null)
    const r = await transport.call<MemoryManageResult>('MemoryManage', { action: 'list' })
    if (!r.ok) { setError(r.error?.message ?? 'মেমোরি লোড করা যায়নি'); return }
    setItems(r.result?.items ?? [])
  }, [transport])

  useEffect(() => { void load() }, [load])

  const graph = useMemo(() => buildGraph(items), [items])
  const q = query.trim().toLowerCase()
  const match = useCallback((t: string) => !q || t.toLowerCase().includes(q), [q])

  return (
    <section className="memory-graph" aria-label="স্মৃতি-মানচিত্র">
      <header className="mg-head">
        <div>
          <p className="mg-eyebrow">MEMORY · LIVING NETWORK</p>
          <h2>স্মৃতি-মানচিত্র</h2>
          <p className="mg-sub">প্রতিটি বিন্দু একটি স্মৃতি — রেখা মানে কথা-জোড়া যুক্তি। ক্লিক করে পড়ো।</p>
        </div>
        <div className="mg-tools">
          <input value={query} onChange={e => setQuery(e.target.value)}
            placeholder="মানচিত্রে খোঁজো…" aria-label="মানচিত্রে খোঁজো" />
          <button type="button" onClick={() => setZoom(z => Math.max(0.7, +(z - 0.15).toFixed(2)))} aria-label="ছোট করো">−</button>
          <button type="button" onClick={() => setZoom(1)} aria-label="স্বাভাবিক">⟳</button>
          <button type="button" onClick={() => setZoom(z => Math.min(1.8, +(z + 0.15).toFixed(2)))} aria-label="বড় করো">+</button>
        </div>
      </header>

      {error && <p className="mg-error" role="alert">{error}</p>}
      {items.length === 0 && !error && (
        <p className="mg-empty">এখনো কোনো স্মৃতি নেই। বলো — “আমার পছন্দ মনে রাখো…”</p>
      )}

      {items.length > 0 && (
        <div className="mg-body">
          <svg className="mg-canvas" viewBox="0 0 640 420" role="img" aria-label="স্মৃতির নেটওয়ার্ক">
            <g transform={`translate(320 210) scale(${zoom}) translate(-320 -210)`}>
              {graph.edges.map((e, i) => {
                const a = e.a.startsWith('hub-') ? graph.hubs.find(h => `hub-${h.id}` === e.a)! : graph.nodes.find(n => n.id === e.a)!
                const b = e.b.startsWith('hub-') ? graph.hubs.find(h => `hub-${h.id}` === e.b)! : graph.nodes.find(n => n.id === e.b)!
                return <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y}
                  className={`mg-edge ${e.strong ? 'strong' : ''}`} />
              })}
              {graph.hubs.map(h => (
                <g key={h.id} className="mg-hub">
                  <circle cx={h.x} cy={h.y} r={16} />
                  <text x={h.x} y={h.y + 4}>{h.label}</text>
                </g>
              ))}
              {graph.nodes.map(n => (
                <g key={n.id}
                  className={`mg-node kind-${n.kind} ${selected?.id === n.id ? 'selected' : ''} ${match(n.item.text) ? 'match' : 'dim'}`}
                  onClick={() => setSelected(n.item)} role="button" tabIndex={0}
                  onKeyDown={e => { if (e.key === 'Enter') setSelected(n.item) }}>
                  <circle cx={n.x} cy={n.y} r={selected?.id === n.id ? 9 : 7} />
                  <title>{n.item.text.slice(0, 80)}</title>
                </g>
              ))}
            </g>
          </svg>

          <aside className="mg-side">
            <h3>স্মৃতি পড়ো</h3>
            {selected ? (
              <div className="mg-card">
                <p className="mg-card-kind">{KINDS.find(k => k.id === selected.kind)?.label ?? selected.kind}</p>
                <p className="mg-card-text">{selected.text}</p>
                <p className="mg-card-meta">{selected.provenance === 'user_explicit' ? 'নিজে বলেছিলে' : 'সংরক্ষিত'}
                  {selected.consent_at ? ' · সম্মতি দেওয়া হয়েছে' : ''}</p>
              </div>
            ) : <p className="mg-hint">যেকোনো বিন্দুতে ক্লিক করো।</p>}
            <ul className="mg-legend">
              {KINDS.map(k => (
                <li key={k.id} className={`mg-legend-item kind-${k.id}`}>
                  <span className="mg-dot" aria-hidden /> {k.label}
                  <span className="mg-count">{graph.hubs.find(h => h.id === k.id)?.count ?? 0}</span>
                </li>
              ))}
            </ul>
            <p className="mg-stats">{items.length} স্মৃতি · {graph.edges.filter(e => e.strong).length} যুক্তি</p>
            <button type="button" className="mg-refresh" onClick={() => void load()}>↻ রিফ্রেশ</button>
          </aside>
        </div>
      )}
    </section>
  )
}
