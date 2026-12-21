import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import JobsPanel from './JobsPanel'
import type { Transport } from '../../lib/ipc'

interface Call { op: string; payload: Record<string, unknown> }

function jobsStub(): { transport: Transport; calls: Call[] } {
  const calls: Call[] = []
  const transport: Transport = {
    kind: 'mock',
    async call(op, payload) {
      calls.push({ op, payload })
      if (op === 'ToolInvoke' && payload.verb === 'list_jobs') {
        return { v: 7, id: 't', ok: true, result: {
          jobs: [{ job_id: 'job-1', state: 'failed', goal: 'open_url → click_element',
            steps: 3, done: 1, started_at: 1.0, ended_at: 2.0, error_code: 'E_TOOL_FAILED' }],
          count: 1 } } as never
      }
      if (op === 'ToolInvoke' && payload.verb === 'get_job') {
        return { v: 7, id: 't', ok: true, result: {
          job_id: 'job-1', found: true, state: 'failed',
          steps: [
            { verb: 'open_url', why: 'open', riskClass: 'R1', status: 'ok' },
            { verb: 'click_element', why: 'click', riskClass: 'R2' },
            { verb: 'take_screenshot', riskClass: 'R0' },
          ],
          actions: [{ verb: 'open_url', verdict: 'ALLOW', created_at: 1.0 }] } } as never
      }
      if (op === 'UserCommand') {
        return { v: 7, id: 't', ok: true, result: {
          task_id: 'task-9', state: 'awaiting_approval',
          approvals: [{ approval_id: 'ap-1', verb: 'resume_job', args: { job_id: 'job-1' },
            risk_class: 'R2', expires_at: 99 }] } } as never
      }
      if (op === 'ConfirmResult') {
        return { v: 7, id: 't', ok: true, result: {
          task_id: 'task-9', state: 'completed',
          results: [{ verb: 'resume_job', ok: true, data: {}, ms: 3, verified: true }] } } as never
      }
      return { v: 7, id: 't', ok: true, result: {} } as never
    },
  }
  return { transport, calls }
}

describe('JobsPanel — the ledger and the approval-gated resume', () => {
  it('lists jobs and opens a detail with per-step status', async () => {
    const stub = jobsStub()
    render(<JobsPanel transport={stub.transport} />)
    await waitFor(() => expect(screen.getByText(/open_url → click_element/)).toBeTruthy())
    fireEvent.click(screen.getByText(/open_url → click_element/))
    await waitFor(() => expect(screen.getByText('job-1')).toBeTruthy())
    expect(screen.getByText('✓ সম্পন্ন')).toBeTruthy()
    expect(screen.getAllByText('· বাকি')).toHaveLength(2)
  })

  it('resume goes through UserCommand and NEVER skips the approval card', async () => {
    const stub = jobsStub()
    render(<JobsPanel transport={stub.transport} />)
    await waitFor(() => expect(screen.getByText(/open_url → click_element/)).toBeTruthy())
    fireEvent.click(screen.getByText(/open_url → click_element/))
    await waitFor(() => expect(screen.getByRole('button', { name: /বাকি ধাপগুলো চালাও/ })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /বাকি ধাপগুলো চালাও/ }))
    await waitFor(() => expect(screen.getByText(/অনুমতি লাগবে/)).toBeTruthy())
    // the button alone did not execute anything risky
    expect(stub.calls.some(c => c.op === 'ConfirmResult')).toBe(false)
    expect(stub.calls.find(c => c.op === 'UserCommand')?.payload.text).toBe('resume_job:job-1')
    fireEvent.click(screen.getByRole('button', { name: 'অনুমতি দাও' }))
    await waitFor(() => expect(stub.calls.some(c => c.op === 'ConfirmResult')).toBe(true))
    const confirm = stub.calls.find(c => c.op === 'ConfirmResult')
    expect(confirm?.payload.decision).toBe('approve')
    expect(confirm?.payload.approval_id).toBe('ap-1')
  })

  it('shows an honest error when the runtime is down instead of pretending', async () => {
    const transport: Transport = {
      kind: 'mock',
      async call() { return { v: 7, id: 't', ok: false, error: { code: 'E_OFFLINE', message: 'রানটাইম বন্ধ' } } as never },
    }
    render(<JobsPanel transport={transport} />)
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('রানটাইম বন্ধ'))
  })
})
