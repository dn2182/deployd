import { useCallback, useEffect, useRef, useState } from 'react'
import { PackageOpen } from 'lucide-react'
import { copyText } from '../lib/clipboard.js'
import { useT } from '../i18n/index.js'
import { ConfirmDialog } from './ConfirmDialog.jsx'
import DeployKey from './DeployKey.jsx'
import When from './When.jsx'
import { Button, EmptyState, ErrorMessage, Help, MiniBadge, Notice, Skeleton } from './ui.jsx'

const size = (bytes) => bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} kB`

// GitHub is asked only when the tab opens or on Refresh, never on the shared
// timer: a busy page must not spend the token's request quota.
export default function ArtifactPanel({ name, call, onChanged }) {
  const t = useT()
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(true)
  const [pending, setPending] = useState(false)
  const [notice, setNotice] = useState('')
  const [copied, setCopied] = useState(false)
  const requestId = useRef(0)
  const base = `/admin/apps/${encodeURIComponent(name)}/artifacts`
  const command = `python3 scripts/deployd_release.py ${name}`

  const load = useCallback(async () => {
    const id = ++requestId.current
    setLoading(true)
    try {
      const result = await call(base)
      if (id !== requestId.current) return
      setData(result)
      setError(null)
    } catch (err) {
      if (id !== requestId.current) return
      setError(err.message)
    } finally {
      if (id === requestId.current) setLoading(false)
    }
  }, [base, call])

  useEffect(() => {
    const first = setTimeout(load, 0)
    return () => clearTimeout(first)
  }, [load])

  // The app's own release holds many builds, so the commit goes along to pick one.
  const deploy = async ({ tag, commit_sha }) => {
    setPending(true)
    setNotice('')
    try {
      await call(`${base}/deploy`, { method: 'POST', body: JSON.stringify(commit_sha ? { tag, commit_sha } : { tag }) })
      setNotice(t('artifacts.queued'))
      setError(null)
      onChanged()
    } finally {
      setPending(false)
    }
  }

  const copyCommand = async () => {
    const ok = await copyText(command)
    setCopied(ok)
    if (ok) setTimeout(() => setCopied(false), 2000)
  }

  const locked = pending || loading || data?.frozen
  return (
    <section className="flex flex-col gap-4" aria-label={t('artifacts.label', { name })}>
      <Help>{t('artifacts.intro')}</Help>
      {error && <ErrorMessage compact>{error}</ErrorMessage>}
      {notice && <Notice>{notice}</Notice>}
      {data?.frozen && <Notice>{t('artifacts.frozen')}</Notice>}
      <div className="flex flex-wrap items-center gap-2.5">
        <Button size="small" disabled={pending || loading} onClick={load}>{t('activity.refresh')}</Button>
        {data && <span className="break-all font-mono text-[11px] text-muted">{data.repository}</span>}
      </div>
      {!data && !error && <Skeleton lines={3} label={t('artifacts.loading')} />}
      {data && (data.artifacts.length > 0 ? (
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {data.artifacts.map((artifact) => {
            const commit = artifact.commit_sha?.slice(0, 12)
            const label = commit || artifact.tag
            return <li key={`${artifact.tag}:${artifact.commit_sha ?? ''}`} className="flex flex-col gap-2 rounded-card border border-border-subtle bg-surface-soft p-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex min-w-0 flex-col gap-1 text-xs">
                <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1">
                  <code className="font-mono font-semibold text-text-strong" title={artifact.tag}>{label}</code>
                  {commit && !artifact.tag.endsWith(artifact.commit_sha) && artifact.tag !== `deploy-${name}` && <small className="break-all font-mono text-muted-soft">{artifact.tag}</small>}
                  {artifact.live && <MiniBadge>{t('artifacts.live')}</MiniBadge>}
                </div>
                <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-muted">
                  {artifact.published_at && <When value={artifact.published_at} />}
                  {artifact.published_by && <span>{t('artifacts.by', { user: artifact.published_by })}</span>}
                  {artifact.size > 0 && <span className="tabular-nums">{size(artifact.size)}</span>}
                </div>
                {!artifact.sha256 && <span className="text-warning">{t('artifacts.no_checksum')}</span>}
              </div>
              <div className="shrink-0">
                <ConfirmDialog
                  trigger={<Button size="small" variant="primary" disabled={locked || !artifact.sha256}>{t('artifacts.deploy')}</Button>}
                  title={t('artifacts.deploy_title', { name, commit: label })}
                  description={t('artifacts.deploy_description')}
                  confirmLabel={t('artifacts.deploy')}
                  onConfirm={() => deploy(artifact)}
                />
              </div>
            </li>
          })}
        </ul>
      ) : <EmptyState icon={<PackageOpen size={22} />} className="py-5">{t('artifacts.empty')}</EmptyState>)}
      <div className="flex flex-col gap-2 border-t border-border-subtle pt-4">
        <Help>{t('artifacts.publish_help')}</Help>
        <div className="flex flex-wrap items-center gap-2.5">
          <code className="break-all rounded bg-surface-soft px-2 py-1 font-mono text-[11px] text-text-strong">{command}</code>
          <Button size="small" onClick={copyCommand}>{t(copied ? 'app.copied' : 'app.copy')}</Button>
        </div>
      </div>
      <div className="border-t border-border-subtle pt-4">
        <DeployKey name={name} call={call} deployUrl={data?.deploy_url} />
      </div>
    </section>
  )
}
