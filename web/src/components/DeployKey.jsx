import { useCallback, useEffect, useState } from 'react'
import { copyText } from '../lib/clipboard.js'
import { useRole } from '../hooks/useRole.js'
import { useT } from '../i18n/index.js'
import { ConfirmDialog } from './ConfirmDialog.jsx'
import When from './When.jsx'
import { Button, ErrorMessage, Field, Help, Notice, inputClass } from './ui.jsx'

const nodeName = (value) => value.toUpperCase().replace(/-/g, '_').replace(/[^A-Z0-9_]/g, '').slice(0, 30)

// A member's own key for deploying from their machine. The secret exists in the
// page only between creating it and leaving the tab; the server never shows it again.
export default function DeployKey({ name, call, deployUrl }) {
  const t = useT()
  const { admin } = useRole()
  const [key, setKey] = useState(undefined)
  const [secret, setSecret] = useState('')
  const [node, setNode] = useState('NODE1')
  const [error, setError] = useState(null)
  const [copied, setCopied] = useState(false)

  const load = useCallback(async () => {
    try {
      setKey((await call('/admin/me/deploy-key')).key)
      setError(null)
    } catch (err) {
      setError(err.message)
    }
  }, [call])

  useEffect(() => {
    if (admin) return undefined
    const first = setTimeout(load, 0)
    return () => clearTimeout(first)
  }, [admin, load])

  if (admin) return <Help>{t('deploy_key.owner')}</Help>

  const create = async () => {
    const created = await call('/admin/me/deploy-key', { method: 'POST' })
    setSecret(created.secret)
    setKey(created)
  }
  const remove = async () => {
    await call('/admin/me/deploy-key', { method: 'DELETE' })
    setSecret('')
    setKey(null)
  }
  const suffix = nodeName(node) || 'NODE1'
  const lines = `DEPLOYD_URL_${suffix}=${deployUrl || t('deploy_key.url_placeholder')}\nDEPLOYD_SECRET_${suffix}=${secret}`
  const copy = async () => {
    const ok = await copyText(lines)
    setCopied(ok)
    if (ok) setTimeout(() => setCopied(false), 2000)
  }

  return (
    <section className="flex flex-col gap-3" aria-label={t('deploy_key.title')}>
      <h3 className="m-0 text-sm font-semibold text-text-strong">{t('deploy_key.title')}</h3>
      <Help>{t('deploy_key.intro', { file: `.deployd/${name}.env` })}</Help>
      {error && <ErrorMessage compact>{error}</ErrorMessage>}
      {secret && (
        <div className="flex flex-col gap-3 rounded-card border border-border-subtle bg-surface-soft p-3">
          <Notice>{t('deploy_key.once', { file: `.deployd/${name}.env` })}</Notice>
          <Field label={t('deploy_key.node')} help={t('deploy_key.node_help')}>
            <input className={inputClass} value={node} onChange={(event) => setNode(nodeName(event.target.value))} />
          </Field>
          <pre className="m-0 overflow-auto rounded-card border border-border-subtle bg-input p-3 font-mono text-[11px] text-text-strong select-all">{lines}</pre>
          <div><Button size="small" onClick={copy}>{t(copied ? 'app.copied' : 'app.copy')}</Button></div>
        </div>
      )}
      {key && !secret && (
        <p className="m-0 text-xs text-muted">
          {t('deploy_key.created')} <When value={key.created_at} />
          {'. '}
          {key.last_used_at ? <>{t('deploy_key.used')} <When value={key.last_used_at} />.</> : t('deploy_key.never_used')}
        </p>
      )}
      {key !== undefined && (
        <div className="flex flex-wrap gap-2.5">
          {key ? (
            <>
              <ConfirmDialog
                trigger={<Button size="small">{t('deploy_key.replace')}</Button>}
                title={t('deploy_key.replace_title')}
                description={t('deploy_key.replace_description')}
                confirmLabel={t('deploy_key.replace')}
                onConfirm={create}
              />
              <ConfirmDialog
                trigger={<Button size="small" variant="danger">{t('deploy_key.delete')}</Button>}
                title={t('deploy_key.delete_title')}
                description={t('deploy_key.delete_description')}
                confirmLabel={t('deploy_key.delete')}
                destructive
                onConfirm={remove}
              />
            </>
          ) : <Button size="small" onClick={() => create().catch((err) => setError(err.message))}>{t('deploy_key.create')}</Button>}
        </div>
      )}
    </section>
  )
}
