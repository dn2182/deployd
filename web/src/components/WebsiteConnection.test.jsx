import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import WebsiteConnection from './WebsiteConnection.jsx'
import { renderWith } from '../test-utils.jsx'

describe('website connection', () => {
  it('requires typing the app name before queuing a live switch', async () => {
    const call = vi.fn().mockResolvedValue({ status: 'ready' })
    const onChanged = vi.fn()
    renderWith(<WebsiteConnection name="site" call={call} onChanged={onChanged} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Connect website' }))
    const dialog = screen.getByRole('alertdialog')
    const confirm = within(dialog).getByRole('button', { name: 'Connect website' })
    expect(confirm).toBeDisabled()
    expect(dialog).toHaveTextContent('b4deployd')
    fireEvent.change(within(dialog).getByLabelText('Type site to confirm'), { target: { value: 'site' } })
    fireEvent.click(confirm)
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1))
    expect(call).toHaveBeenCalledWith('/admin/apps/site/website/connect', {
      method: 'POST', body: JSON.stringify({ confirm: 'site' }),
    })
    expect(screen.getByRole('status')).toHaveTextContent('queued or running')
  })

  it('offers a service only to create a missing link, after typing the app name', async () => {
    const call = vi.fn().mockResolvedValue({ status: 'ready', backup: false })
    const onChanged = vi.fn()
    renderWith(<WebsiteConnection name="api" call={call} onChanged={onChanged} service />)
    expect(await screen.findByText(/Nothing exists at the local site path yet/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Connect website' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Create link' }))
    const dialog = screen.getByRole('alertdialog')
    expect(dialog).toHaveTextContent('Nothing is moved or replaced')
    const confirm = within(dialog).getByRole('button', { name: 'Create link' })
    expect(confirm).toBeDisabled()
    fireEvent.change(within(dialog).getByLabelText('Type api to confirm'), { target: { value: 'api' } })
    fireEvent.click(confirm)
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1))
    expect(call).toHaveBeenCalledWith('/admin/apps/api/website/connect', {
      method: 'POST', body: JSON.stringify({ confirm: 'api' }),
    })
  })

  it('shows a linked service without any action or backup note', async () => {
    const call = vi.fn().mockResolvedValue({ status: 'connected', backup: false })
    renderWith(<WebsiteConnection name="api" call={call} onChanged={vi.fn()} service />)
    expect(await screen.findByText(/Linked: the local site path points to the current release/)).toBeInTheDocument()
    expect(screen.queryByText(/b4deployd/)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Create link' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Fix connection' })).not.toBeInTheDocument()
  })

  it('does not offer to move an already linked website or invent a backup', async () => {
    const call = vi.fn().mockResolvedValue({ status: 'connected', backup: false })
    renderWith(<WebsiteConnection name="site" call={call} onChanged={vi.fn()} />)
    expect(await screen.findByText(/No b4deployd backup was created/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Connect website' })).not.toBeInTheDocument()
    expect(call).toHaveBeenCalledTimes(1)
  })

  it('shows preflight errors without offering a live switch', async () => {
    const call = vi.fn().mockRejectedValue(new Error('install the helper first'))
    renderWith(<WebsiteConnection name="site" call={call} onChanged={vi.fn()} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('install the helper first')
    expect(screen.queryByRole('button', { name: 'Connect website' })).not.toBeInTheDocument()
  })

  it('allows a manual status check while a connection is busy and clears old errors', async () => {
    const call = vi.fn().mockRejectedValueOnce(new Error('helper missing')).mockResolvedValue({ status: 'connected', backup: true })
    renderWith(<WebsiteConnection name="site" call={call} onChanged={vi.fn()} />)
    await screen.findByRole('alert')
    fireEvent.click(screen.getByRole('button', { name: 'Check connection' }))
    expect(await screen.findByText(/Connected: the local site path/)).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(call).toHaveBeenCalledTimes(2)
  })

  it('explains retained restored files before reconnecting', async () => {
    const call = vi.fn().mockResolvedValue({ status: 'reconnect', backup: true })
    renderWith(<WebsiteConnection name="site" call={call} onChanged={vi.fn()} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Connect website' }))
    expect(screen.getByRole('alertdialog')).toHaveTextContent('including any edits')
    expect(screen.getByRole('alertdialog')).toHaveTextContent('b4deployd backup is unchanged')
  })
})

describe('website repair', () => {
  it('offers Fix connection when the path was replaced and queues the repair', async () => {
    const call = vi.fn().mockResolvedValue({ status: 'replaced', backup: true })
    const onChanged = vi.fn()
    renderWith(<WebsiteConnection name="site" call={call} onChanged={onChanged} />)
    expect(await screen.findByText(/no longer points to current/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Connect website' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Fix connection' }))
    const dialog = screen.getByRole('alertdialog')
    expect(dialog).toHaveTextContent('nothing is deleted')
    fireEvent.change(within(dialog).getByLabelText('Type site to confirm'), { target: { value: 'site' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Fix connection' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1))
    expect(call).toHaveBeenCalledWith('/admin/apps/site/website/repair', {
      method: 'POST', body: JSON.stringify({ confirm: 'site' }),
    })
  })
})
