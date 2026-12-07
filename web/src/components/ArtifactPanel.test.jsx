import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import ArtifactPanel from './ArtifactPanel.jsx'
import { renderWith } from '../test-utils.jsx'

const sha = 'c'.repeat(40)
const artifacts = [
  { tag: `deploy-web-${sha}`, title: 'web cccccccccccc', commit_sha: sha, sha256: 'd'.repeat(64),
    published_at: '2026-12-05T10:01:00Z', published_by: 'miguel', size: 2621440, live: true },
  { tag: 'v1.2.0', title: 'v1.2.0', commit_sha: null, sha256: 'e'.repeat(64),
    published_at: '2026-12-04T10:01:00Z', published_by: null, size: 900, live: false },
  { tag: 'v1.1.0', title: 'v1.1.0', commit_sha: null, sha256: null,
    published_at: null, published_by: null, size: 0, live: false },
]

function setup(payload = {}, language = 'en') {
  const call = vi.fn(async (path, opts) => opts?.method === 'POST'
    ? { deploy_id: 'f'.repeat(32), status: 'queued' }
    : { repository: 'acme/shop', artifacts, frozen: false, busy: false, ...payload })
  const changed = vi.fn()
  renderWith(<ArtifactPanel name="web" call={call} onChanged={changed} />, { language })
  return { call, changed }
}

describe('ArtifactPanel', () => {
  it('lists published artifacts and marks the live one', async () => {
    const { call } = setup()
    await screen.findByText('cccccccccccc')
    expect(screen.getByText('acme/shop')).toBeInTheDocument()
    expect(screen.getByText('Live')).toBeInTheDocument()
    expect(screen.getByText('by miguel')).toBeInTheDocument()
    expect(screen.getByText('2.5 MB')).toBeInTheDocument()
    expect(screen.getByText('v1.2.0')).toBeInTheDocument()
    expect(call).toHaveBeenCalledTimes(1)
    expect(call).toHaveBeenCalledWith('/admin/apps/web/artifacts')
  })

  it('deploys the chosen release after confirmation', async () => {
    const { call, changed } = setup()
    await screen.findByText('cccccccccccc')
    fireEvent.click(screen.getAllByRole('button', { name: 'Deploy' })[1])
    expect(call).toHaveBeenCalledTimes(1)
    const dialog = screen.getByRole('alertdialog')
    expect(within(dialog).getByText('Deploy v1.2.0 to web?')).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Deploy' }))
    await waitFor(() => expect(call).toHaveBeenCalledWith('/admin/apps/web/artifacts/deploy', {
      method: 'POST', body: JSON.stringify({ tag: 'v1.2.0' }),
    }))
    await screen.findByText('Deploy queued. Follow it in recent activity.')
    expect(changed).toHaveBeenCalled()
  })

  it('sends the commit when the build is in the app release', async () => {
    const build = { ...artifacts[0], tag: 'deploy-web', live: false }
    const { call } = setup({ artifacts: [build, { ...build, commit_sha: 'e'.repeat(40) }] })
    await screen.findByText('cccccccccccc')
    expect(screen.queryByText('deploy-web')).not.toBeInTheDocument()
    fireEvent.click(screen.getAllByRole('button', { name: 'Deploy' })[1])
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Deploy' }))
    await waitFor(() => expect(call).toHaveBeenCalledWith('/admin/apps/web/artifacts/deploy', {
      method: 'POST', body: JSON.stringify({ tag: 'deploy-web', commit_sha: 'e'.repeat(40) }),
    }))
  })

  it('does not offer an artifact GitHub has no checksum for', async () => {
    setup()
    await screen.findByText('cccccccccccc')
    expect(screen.getAllByRole('button', { name: 'Deploy' })[2]).toBeDisabled()
    expect(screen.getByText(/no checksum/)).toBeInTheDocument()
  })

  it('locks deploys while the app is frozen', async () => {
    setup({ frozen: true })
    await screen.findByText('This app is frozen. Unfreeze it to deploy.')
    for (const button of screen.getAllByRole('button', { name: 'Deploy' })) expect(button).toBeDisabled()
  })

  it('asks GitHub again only on Refresh and shows the publish command', async () => {
    const { call } = setup({ artifacts: [] })
    await screen.findByText(/No published artifact found/)
    expect(screen.getByText('python3 scripts/deployd_release.py web')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))
    await waitFor(() => expect(call).toHaveBeenCalledTimes(2))
  })

  it('shows the GitHub error and keeps the publish command', async () => {
    const call = vi.fn(async () => { throw new Error('GitHub answered HTTP 404; check the app\'s GitHub token') })
    renderWith(<ArtifactPanel name="web" call={call} onChanged={() => {}} />)
    await screen.findByText(/check the app's GitHub token/)
    expect(screen.getByText('python3 scripts/deployd_release.py web')).toBeInTheDocument()
  })

  it('renders in Spanish', async () => {
    setup({}, 'es')
    await screen.findByText('cccccccccccc')
    expect(screen.getByText('En vivo')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Desplegar' })).toHaveLength(3)
  })
})
