import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import MemoryGraph, { buildGraph } from './MemoryGraph'
import type { MemoryItem, Transport } from '../../lib/ipc'

const ITEMS: MemoryItem[] = [
  { id: 'm1', kind: 'fact', text: 'AURA project deadline ডিসেম্বর', created_at: 1, provenance: 'user_explicit', consent_at: 1 },
  { id: 'm2', kind: 'project', text: 'AURA installer release plan', created_at: 2, provenance: 'user_explicit', consent_at: 2 },
  { id: 'm3', kind: 'preference', text: 'বাংলায় উত্তর পছন্দ করি', created_at: 3, provenance: 'user_explicit', consent_at: 3 },
  { id: 'm4', kind: 'other', text: 'পুরোনো নোট', created_at: 4, provenance: 'legacy', consent_at: null },
]

function graphStub(items: MemoryItem[] = ITEMS): { transport: Transport } {
  const transport: Transport = {
    kind: 'mock',
    async call() { return { v: 7, id: 't', ok: true, result: { items } } as never },
  }
  return { transport }
}

describe('MemoryGraph — deterministic living network', () => {
  it('places one node per memory and links memories that share a real word', () => {
    const g = buildGraph(ITEMS)
    expect(g.nodes).toHaveLength(4)
    expect(g.hubs).toHaveLength(4)
    // m1 & m2 share "aura" → exactly one strong edge; nothing else qualifies
    const strong = g.edges.filter(e => e.strong)
    expect(strong).toHaveLength(1)
    // every node hangs off its kind hub
    expect(g.edges.filter(e => !e.strong)).toHaveLength(4)
    // same input, same picture — coordinates are pure functions of the data
    expect(buildGraph(ITEMS).nodes.map(n => [n.x, n.y])).toEqual(g.nodes.map(n => [n.x, n.y]))
  })

  it('renders the map and opens a memory on click', async () => {
    const stub = graphStub()
    render(<MemoryGraph transport={stub.transport} />)
    await waitFor(() => expect(screen.getByText(/প্রতিটি বিন্দু একটি স্মৃতি/)).toBeTruthy())
    expect(screen.getByText('4 স্মৃতি · 1 যুক্তি')).toBeTruthy()
    fireEvent.click(screen.getAllByRole('button')[0] as HTMLElement)
    await waitFor(() => expect(screen.getByText(/ডিসেম্বর/)).toBeTruthy())
  })

  it('says honestly when there is no memory yet', async () => {
    const stub = graphStub([])
    render(<MemoryGraph transport={stub.transport} />)
    await waitFor(() => expect(screen.getByText(/এখনো কোনো স্মৃতি নেই/)).toBeTruthy())
  })

  it('dims non-matching nodes when searching', async () => {
    const stub = graphStub()
    render(<MemoryGraph transport={stub.transport} />)
    await waitFor(() => expect(screen.getByLabelText('মানচিত্রে খোঁজো')).toBeTruthy())
    fireEvent.change(screen.getByLabelText('মানচিত্রে খোঁজো'), { target: { value: 'বাংলায়' } })
    const dimmed = document.querySelectorAll('.mg-node.dim')
    const matched = document.querySelectorAll('.mg-node.match')
    expect(matched).toHaveLength(1)
    expect(dimmed).toHaveLength(3)
  })
})
