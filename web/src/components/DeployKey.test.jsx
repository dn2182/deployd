import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import DeployKey from './DeployKey.jsx'
import { RoleProvider } from '../hooks/useRole.js'
import { renderWith } from '../test-utils.jsx'

const secret = `dk_${'a'.repeat(16)}_${'s'.repeat(43)}`
const info = { key_id: `dk_${'a'.repeat(16)}`, created_at: '2026-12-07T10:00:00Z', last_used_at: null }

function setup({ key = null, admin = false, deployUrl = 'https://deploy1.example.com', language = 'en' } = {}) {
  const call = vi.fn(async (path, opts) => {
    if (opts?.method === 'POST') return { ...info, secret }
    if (opts?.method === 'DELETE') return { deleted: true }
    return { available: true, key }
  })
  renderWith(
    <RoleProvider value={{ admin, username: admin ? null : 'miguel' }}>
      <DeployKey name="web" call={call} deployUrl={deployUrl} />
    </RoleProvider>,
    { language },
  )
  return call
}

describe('DeployKey', () => {
  it('creates a key and shows the lines for the env file once', async () => {
    const call = setup()
    fireEvent.click(await screen.findByRole('button', { name: 'Create my deploy key' }))
    await screen.findByText(/shown only now/)
    expect(call).toHaveBeenCalledWith('/admin/me/deploy-key', { method: 'POST' })
    expect(screen.getByText(/DEPLOYD_SECRET/).textContent).toBe(`DEPLOYD_URL_NODE1=https://deploy1.example.com\nDEPLOYD_SECRET_NODE1=${secret}`)
    fireEvent.change(screen.getByLabelText(/Name for this server/), { target: { value: 'web-2!' } })
    expect(screen.getByText(/DEPLOYD_SECRET/).textContent).toContain(`DEPLOYD_SECRET_WEB_2=${secret}`)
  })

  it('shows an existing key without its secret and replaces it after confirmation', async () => {
    const call = setup({ key: info })
    await screen.findByText(/Never used\./)
    expect(screen.queryByText(/DEPLOYD_SECRET/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Replace key' }))
    expect(call).toHaveBeenCalledTimes(1)
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Replace key' }))
    await screen.findByText(/shown only now/)
  })

  it('deletes the key after confirmation', async () => {
    const call = setup({ key: info })
    fireEvent.click(await screen.findByRole('button', { name: 'Delete key' }))
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete key' }))
    await waitFor(() => expect(call).toHaveBeenCalledWith('/admin/me/deploy-key', { method: 'DELETE' }))
    await screen.findByRole('button', { name: 'Create my deploy key' })
  })

  it('uses a placeholder when the app has no public address', async () => {
    setup({ deployUrl: null })
    fireEvent.click(await screen.findByRole('button', { name: 'Create my deploy key' }))
    await screen.findByText(/DEPLOYD_URL_NODE1=https:\/\/this-server-public-address/)
  })

  it('asks nothing of the server for the administrator', () => {
    const call = setup({ admin: true })
    expect(screen.getByText(/create a member account for yourself/)).toBeInTheDocument()
    expect(call).not.toHaveBeenCalled()
  })

  it('renders in Spanish', async () => {
    setup({ language: 'es' })
    await screen.findByRole('button', { name: 'Crear mi deploy key' })
  })
})
