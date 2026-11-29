import { useCallback, useEffect, useRef, useState } from 'react'
import { useT } from '../i18n/index.js'
import { ConfirmDialog } from './ConfirmDialog.jsx'
import { Button, ErrorMessage, Help, Notice, Skeleton } from './ui.jsx'

export default function WebsiteConnection({ name, call, onChanged, revision = 0, service = false }) {
  const t = useT()
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [pending, setPending] = useState(false)
  const [loading, setLoading] = useState(false)
  const requestId = useRef(0)
  const base = `/admin/apps/${encodeURIComponent(name)}/website`

  // Reloads triggered by the shared refresh are silent: controls stay enabled and
  // what is shown is only replaced once the new answer arrives.
  const load = useCallback(async (silent) => {
    const id = ++requestId.current
    if (silent !== true) setLoading(true)
    try {
      const result = await call(base)
      if (id !== requestId.current) return
      setData(result)
      setError(null)
    } catch (err) {
      if (id !== requestId.current) return
      setData(null)
      setError(err.message)
    } finally {
      if (id === requestId.current) setLoading(false)
    }
  }, [base, call])

  useEffect(() => {
    const timer = setTimeout(() => load(true), 0)
    return () => clearTimeout(timer)
  }, [load, revision])

  const operate = async (operation) => {
    setPending(true)
    try {
      await call(`${base}/${operation}`, { method: 'POST', body: JSON.stringify({ confirm: name }) })
      setData({ status: 'busy' })
      setError(null)
      onChanged()
    } finally {
      setPending(false)
    }
  }
  const connect = () => operate('connect')
  const repair = () => operate('repair')

  return (
    <section className="flex flex-col gap-3" aria-label={t(service ? 'setup.site_path' : 'website.title')}>
      <Help>{t(service ? 'website.service_help' : 'website.help')}</Help>
      {error && <ErrorMessage compact>{error}</ErrorMessage>}
      {!data && !error && <Skeleton lines={2} label={t('releases.loading')} />}
      {data && <Notice>{t(service && data.status !== 'busy' ? `website.service_${data.status}` : `website.${data.status}`)}</Notice>}
      {!service && data?.status === 'connected' && !data.backup && <Help>{t('website.existing_link')}</Help>}
      <div className="flex flex-wrap gap-2">
        {service && data?.status === 'ready' && <ConfirmDialog
          trigger={<Button variant="primary" disabled={pending}>{t('website.link')}</Button>}
          title={t('website.link_title')}
          description={t('website.link_description')}
          confirmationValue={name}
          confirmationLabel={t('website.confirm_name', { name })}
          confirmLabel={t('website.link')}
          onConfirm={connect}
        />}
        {!service && ['ready', 'recovery', 'reconnect'].includes(data?.status) && <ConfirmDialog
          trigger={<Button variant="primary" disabled={pending}>{t('website.connect')}</Button>}
          title={t('website.confirm_title')}
          description={t(data.status === 'reconnect' ? 'website.reconnect_description' : 'website.confirm_description')}
          confirmationValue={name}
          confirmationLabel={t('website.confirm_name', { name })}
          confirmLabel={t('website.connect')}
          onConfirm={connect}
        />}
        {!service && data?.status === 'replaced' && <ConfirmDialog
          trigger={<Button variant="primary" disabled={pending}>{t('website.repair')}</Button>}
          title={t('website.repair_title')}
          description={t('website.repair_description')}
          confirmationValue={name}
          confirmationLabel={t('website.confirm_name', { name })}
          confirmLabel={t('website.repair')}
          onConfirm={repair}
        />}
        <Button disabled={pending || loading} onClick={load}>{t('website.refresh')}</Button>
      </div>
    </section>
  )
}
