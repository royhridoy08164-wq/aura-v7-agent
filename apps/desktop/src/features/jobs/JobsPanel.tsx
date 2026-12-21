import { useCallback, useEffect, useState } from 'react'
import type { ApprovalView, CommandResult, Transport } from '../../lib/ipc'
import './jobs.css'

/** v8.0 phase 3 — the job ledger panel (কাজের খতিয়ান).
 *
 * Every job the runtime ran leaves an account (tasks table), and this panel is
 * how the user reads it: what was planned, what ran, what is missing. Resume is
 * the honest path only — a `resume_job:<id>` UserCommand, so the R2 approval
 * card is asked for like any other risky action; nothing runs from a button
 * without it. */

interface JobSummary {
  job_id: string
  state: string
  goal: string
  steps: number
  done: number
  started_at?: number | null
  ended_at?: number | null
  error_code?: string | null
}

interface JobStep {
  verb: string
  args?: Record<string, unknown>
  why?: string
  verdict?: string
  riskClass?: string
  status?: string
}

interface JobDetail {
  job_id: string
  state?: string
  goal?: string
  started_at?: number | null
  ended_at?: number | null
  error_code?: string | null
  found: boolean
  steps?: number | JobStep[]
  actions?: { verb: string; verdict?: string | null; created_at?: number }[]
}

interface LedgerResult {
  jobs?: JobSummary[]
  count?: number
  job_id?: string
  found?: boolean
  steps?: JobStep[]
  actions?: JobDetail['actions']
  state?: string
  error_code?: string | null
  started_at?: number | null
  ended_at?: number | null
  resumed?: { index: number; verb: string; status: string; alternative?: string }[]
  completed?: boolean
}

const STATE_LABEL: Record<string, string> = {
  completed: 'সম্পন্ন', failed: 'ব্যর্থ', executing: 'চলছে',
  awaiting_approval: 'অনুমতির অপেক্ষায়', cancelled: 'বাতিল', paused: 'থামানো',
}

function stateChip(state: string) {
  const kind = state === 'completed' ? 'good' : state === 'failed' ? 'bad' : 'warn'
  return <span className={`jobs-chip ${kind}`}>{STATE_LABEL[state] ?? state}</span>
}

function fmt(sec?: number | null) {
  if (!sec) return '—'
  try { return new Date(sec * 1000).toLocaleString('bn-BD', { hour12: false }) } catch { return '—' }
}

export default function JobsPanel({ transport }: { transport: Transport }) {
  const [jobs, setJobs] = useState<JobSummary[]>([])
  const [selected, setSelected] = useState<string | null>(null)
  const [detail, setDetail] = useState<LedgerResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [approval, setApproval] = useState<ApprovalView | null>(null)
  const [resumeOut, setResumeOut] = useState<LedgerResult | null>(null)

  const load = useCallback(async () => {
    setBusy(true); setError(null)
    const r = await transport.call<LedgerResult>('ToolInvoke', { verb: 'list_jobs', args: { limit: 20 } })
    setBusy(false)
    if (!r.ok) { setError(r.error?.message ?? 'খতিয়ান লোড করা যায়নি (রানটাইম বন্ধ থাকলে safe mode)'); return }
    setJobs(r.result?.jobs ?? [])
  }, [transport])

  useEffect(() => { void load() }, [load])

  const openDetail = useCallback(async (jobId: string) => {
    setSelected(jobId); setDetail(null); setResumeOut(null); setApproval(null)
    setBusy(true); setError(null)
    const r = await transport.call<LedgerResult>('ToolInvoke', { verb: 'get_job', args: { job_id: jobId } })
    setBusy(false)
    if (!r.ok) { setError(r.error?.message ?? 'কাজের বিবরণ পাওয়া যায়নি'); return }
    setDetail(r.result ?? null)
  }, [transport])

  async function resume() {
    if (!selected || busy) return
    setBusy(true); setError(null); setResumeOut(null); setApproval(null)
    const r = await transport.call<CommandResult>('UserCommand', { text: `resume_job:${selected}`, lang: 'bn' })
    setBusy(false)
    if (!r.ok) { setError(r.error?.message ?? 'resume_job পাঠানো যায়নি'); return }
    const first = r.result?.approvals?.[0]
    if (first) { setApproval(first); return }           // R2: the card decides, not the button
    setResumeOut((r.result as unknown as LedgerResult) ?? null)
    await openDetail(selected)
  }

  async function decide(decision: 'approve' | 'reject') {
    if (!approval || busy) return
    setBusy(true); setError(null)
    const r = await transport.call<CommandResult>('ConfirmResult',
      { approval_id: approval.approval_id, decision })
    setBusy(false)
    setApproval(null)
    if (!r.ok) { setError(r.error?.message ?? 'সিদ্ধান্ত পাঠানো যায়নি'); return }
    if (decision === 'approve') {
      setResumeOut((r.result as unknown as LedgerResult) ?? null)
      if (selected) await openDetail(selected)
    }
    await load()
  }

  const steps: JobStep[] = Array.isArray(detail?.steps) ? (detail!.steps as JobStep[]) : []
  const unfinished = steps.some(st => !st.status || st.status === 'failed')

  return (
    <section className="jobs-panel" aria-label="কাজের খতিয়ান">
      <header className="jobs-head">
        <div>
          <p className="jobs-eyebrow">JOB LEDGER</p>
          <h2>কাজের খতিয়ান</h2>
          <p className="jobs-sub">প্রতিটি কাজ হিসাব রেখে যায় — অসমাপ্ত কাজ ফিরে নেওয়া যায়।</p>
        </div>
        <button type="button" className="jobs-refresh" onClick={() => void load()} disabled={busy}>
          ↻ রিফ্রেশ
        </button>
      </header>

      {error && <p className="jobs-error" role="alert">{error}</p>}

      <div className="jobs-body">
        <ul className="jobs-list" aria-label="কাজের তালিকা">
          {jobs.length === 0 && !busy && (
            <li className="jobs-empty">এখনো কোনো কাজ হয়নি। একটি কাজ চালালে এখানে তার হিসাব থাকবে।</li>
          )}
          {jobs.map(j => (
            <li key={j.job_id}>
              <button type="button"
                className={`jobs-row ${selected === j.job_id ? 'active' : ''}`}
                onClick={() => void openDetail(j.job_id)}>
                <span className="jobs-row-goal">{j.goal || j.job_id}</span>
                <span className="jobs-row-meta">
                  {stateChip(j.state)}
                  <span className="jobs-fraction">{j.done}/{j.steps} ধাপ</span>
                </span>
              </button>
            </li>
          ))}
        </ul>

        <div className="jobs-detail">
          {!detail && <p className="jobs-empty">একটি কাজ বেছে দেখো — তার প্রতিটি ধাপ ও ফল এখানে আসবে।</p>}
          {detail && (
            <>
              <header className="jobs-detail-head">
                <div>
                  <h3>{detail.job_id}</h3>
                  <p className="jobs-detail-meta">
                    {stateChip(detail.state ?? '')} · শুরু: {fmt(detail.started_at)} · শেষ: {fmt(detail.ended_at)}
                    {detail.error_code ? ` · ${detail.error_code}` : ''}
                  </p>
                </div>
                {unfinished && (
                  <button type="button" className="jobs-resume" onClick={() => void resume()} disabled={busy}>
                    ▶ বাকি ধাপগুলো চালাও
                  </button>
                )}
              </header>

              {approval && (
                <div className="jobs-approval" role="alertdialog" aria-label="অনুমতি চাওয়া হচ্ছে">
                  <p><b>অনুমতি লাগবে:</b> {approval.verb} — স্বয়ংক্রিয়ভাবে চলবে না।</p>
                  <div className="jobs-approval-actions">
                    <button type="button" className="jobs-approve" onClick={() => void decide('approve')}>অনুমতি দাও</button>
                    <button type="button" className="jobs-reject" onClick={() => void decide('reject')}>বাতিল</button>
                  </div>
                </div>
              )}

              {resumeOut && (
                <p className="jobs-resume-out">
                  ফলাফল: {(resumeOut.resumed ?? []).map(r => `${r.verb} → ${r.status}${r.alternative ? ` (${r.alternative})` : ''}`).join(' · ') || 'কিছু চলেনি'}
                  {resumeOut.completed ? ' · সম্পন্ন' : ' · আংশিক'}
                </p>
              )}

              <table className="jobs-steps">
                <thead><tr><th>#</th><th>ধাপ</th><th>ঝুঁকি</th><th>অবস্থা</th></tr></thead>
                <tbody>
                  {steps.map((st, i) => (
                    <tr key={`${st.verb}-${i}`}>
                      <td>{i + 1}</td>
                      <td><code>{st.verb}</code>{st.why ? <span className="jobs-why"> — {st.why}</span> : null}</td>
                      <td>{st.riskClass ?? st.verdict ?? '—'}</td>
                      <td>{st.status === 'ok' ? '✓ সম্পন্ন'
                        : st.status === 'alternative_ok' ? '✓ বিকল্প পথে'
                          : st.status === 'failed' ? '✗ ব্যর্থ' : '· বাকি'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>

              {(detail.actions ?? []).length > 0 && (
                <>
                  <h4 className="jobs-sub-head">যেসব পদক্ষেপ চলেছে</h4>
                  <ul className="jobs-actions">
                    {(detail.actions ?? []).map((a, i) => (
                      <li key={i}><code>{a.verb}</code> · {a.verdict ?? '—'} · {fmt(a.created_at)}</li>
                    ))}
                  </ul>
                </>
              )}
            </>
          )}
        </div>
      </div>
    </section>
  )
}
