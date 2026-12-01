import { useEffect, useState } from 'react'
import { apiRequest } from './api.js'
import './Payments.css'

function PaymentBadge({ status }) {
  return <span className={"payment-badge payment-" + String(status || 'created').toLowerCase()}>{status || 'CREATED'}</span>
}

function farmerMappingStatus(profile) {
  if (!profile) return 'Not submitted'
  if (profile.status === 'ACTIVE' && profile.ownership_verified && profile.credentials_configured) return 'Approved'
  if (profile.status === 'REJECTED') return 'Rejected'
  if (profile.status === 'SUSPENDED') return 'Suspended'
  return 'Pending verification'
}

function PaymentLine({ payment, onRefresh, busy }) {
  const genuineSandbox = payment.gateway_environment === 'SANDBOX' && payment.gateway_sandbox_mode === 'provider'
  const simulator = payment.gateway_environment === 'SANDBOX' && payment.gateway_sandbox_mode === 'simulator'
  return <article className="payment-card">
    <div className="payment-card-head">
      <div><strong>Allocation #{payment.allocation_id}</strong><small>{simulator ? 'Internal simulator · simulated only' : (payment.gateway_payment_provider || 'Gateway') + ' · ' + (genuineSandbox ? 'Genuine provider sandbox' : payment.gateway_environment === 'SANDBOX' ? 'Sandbox' : 'Live')}</small></div>
      <PaymentBadge status={payment.status} />
    </div>
    <div className="payment-facts"><span>Amount <strong>₹{payment.expected_amount} {payment.currency}</strong></span><span>Gateway order <strong>{payment.gateway_order_reference || 'Awaiting confirmation'}</strong></span>{payment.provider_transaction_reference && <span>Transaction reference <strong>{payment.provider_transaction_reference}</strong></span>}</div>
    <div className="payment-actions">
      {payment.checkout_url && ['CREATED', 'PENDING', 'UNDER_REVIEW'].includes(payment.status) && <a className="button button-primary" href={payment.checkout_url} target="_blank" rel="noreferrer">Continue to gateway checkout ↗</a>}
      {['CREATED', 'PENDING', 'UNDER_REVIEW'].includes(payment.status) && <button className="button button-outline" disabled={busy === payment.id} onClick={() => onRefresh(payment)}>{busy === payment.id ? 'Checking…' : 'Refresh status'}</button>}
      {(genuineSandbox || simulator) && <small className="sandbox-note">Sandbox payment. This is not a real transfer.</small>}
    </div>
  </article>
}

export default function Payments({ token, role, onError }) {
  const [allocations, setAllocations] = useState([])
  const [payments, setPayments] = useState([])
  const [profiles, setProfiles] = useState([])
  const [profile, setProfile] = useState(null)
  const [reference, setReference] = useState('')
  const [busy, setBusy] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  async function load() {
    setLoading(true)
    setError('')
    try {
      if (role === 'BUYER') {
        const data = await apiRequest('/payments/allocations/eligible', { token })
        setAllocations(data.items || [])
      } else if (role === 'FARMER') {
        const [history, ownProfile] = await Promise.all([
          apiRequest('/payments', { token }),
          apiRequest('/payments/merchant-profile', { token }).catch(reason => reason.status === 404 ? null : Promise.reject(reason)),
        ])
        setPayments(history.items || [])
        setProfile(ownProfile?.merchant_profile || null)
        setReference(ownProfile?.merchant_profile?.gateway_merchant_reference || '')
      } else {
        const [history, mappingList] = await Promise.all([
          apiRequest('/payments', { token }),
          apiRequest('/payments/admin/merchant-profiles', { token }),
        ])
        setPayments(history.items || [])
        setProfiles(mappingList.items || [])
      }
    } catch (reason) {
      setError(reason.message || 'Payment information could not be loaded.')
      if (reason.status === 401 || reason.status === 403) onError(reason)
    } finally { setLoading(false) }
  }

  useEffect(() => { load() }, [token, role])

  async function initiate(allocation) {
    setBusy(allocation.allocation_id)
    setError('')
    setNotice('')
    try {
      const result = await apiRequest('/payments/allocations/' + allocation.allocation_id, { token, body: {} })
      const item = result.payment
      setAllocations(current => current.map(row => row.allocation_id === allocation.allocation_id ? { ...row, payment: item } : row))
      setNotice('Payment order is ready. The gateway will verify its status after checkout.')
    } catch (reason) {
      setError(reason.message || 'Payment could not be started.')
      if (reason.data?.payment) setAllocations(current => current.map(row => row.allocation_id === allocation.allocation_id ? { ...row, payment: reason.data.payment } : row))
      if (reason.status === 401 || reason.status === 403) onError(reason)
    } finally { setBusy(null) }
  }

  async function refresh(payment) {
    setBusy(payment.id)
    setError('')
    try {
      const result = await apiRequest('/payments/' + payment.id + '/refresh', { token, body: {} })
      const fresh = result.payment
      if (role === 'BUYER') setAllocations(current => current.map(row => row.payment?.id === fresh.id ? { ...row, payment: fresh } : row))
      else setPayments(current => current.map(row => row.id === fresh.id ? fresh : row))
    } catch (reason) {
      setError(reason.message || 'Payment status could not be refreshed.')
      if (reason.status === 401 || reason.status === 403) onError(reason)
    } finally { setBusy(null) }
  }

  async function saveReference(event) {
    event.preventDefault()
    setBusy('profile')
    setError('')
    try {
      const data = await apiRequest('/payments/merchant-profile', { token, body: { gateway_merchant_reference: reference.trim() } })
      setProfile(data.merchant_profile)
      setNotice('Merchant reference submitted. It remains unavailable until an administrator approves the mapping and verifies the settlement owner.')
      await load()
    } catch (reason) { setError(reason.message || 'Merchant reference could not be saved.') }
    finally { setBusy(null) }
  }

  async function review(event, item) {
    event.preventDefault()
    const formElement = event.currentTarget
    const form = new FormData(formElement)
    const verifyOwnership = form.get('ownership_verified') === 'on'
    setBusy(item.id)
    setError('')
    setNotice('')
    try {
      const payload = { status: verifyOwnership ? 'ACTIVE' : form.get('status'), environment: form.get('environment') }
      if (verifyOwnership) {
        payload.ownership_verified = true
        const apiKey = form.get('gateway_api_key')
        const apiSecret = form.get('gateway_api_secret')
        const webhookSecret = form.get('gateway_webhook_secret')
        if (apiKey || apiSecret) {
          payload.gateway_api_key = apiKey
          payload.gateway_api_secret = apiSecret
        }
        if (webhookSecret) payload.gateway_webhook_secret = webhookSecret
      }
      await apiRequest('/payments/admin/merchant-profiles/' + item.id, { token, method: 'PATCH', body: payload })
      formElement.reset()
      setNotice('Review saved. Credentials are not shown again.')
      await load()
    } catch (reason) {
      setError(reason.message || 'Merchant review could not be saved.')
      if (reason.status === 401 || reason.status === 403) onError(reason)
    } finally { setBusy(null) }
  }

  return <main className="page-wrap payment-workspace">
    <section className="market-hero payment-hero"><div><span className="eyebrow">AgriConnect payments</span><h1>{role === 'BUYER' ? <>Pay for an accepted<br /><em>farmer allocation.</em></> : role === 'FARMER' ? <>Your trade payments<br /><em>and merchant setup.</em></> : <>Farmer merchant<br /><em>review and activity.</em></>}</h1><p>Payments are collected by the farmer’s independently verified gateway merchant. AgriConnect does not hold pooled funds.</p></div><div className="payment-seal">₹<small>direct<br />to farmer</small></div></section>
    <section className="payment-section">
      <div className="payment-section-heading"><div><span className="eyebrow">{role === 'ADMIN' ? 'Administrator' : 'Payment workspace'}</span><h2>{role === 'BUYER' ? 'Accepted allocations' : role === 'FARMER' ? 'Payment history' : 'Merchant mappings'}</h2></div><button className="button button-outline" onClick={load} disabled={loading}>Refresh</button></div>
      {error && <div className="inline-error" role="alert">{error}</div>}
      {notice && <div className="payment-notice" role="status">{notice}</div>}
      {role === 'FARMER' && <article className="payment-card merchant-card">
        <h3>Farmer gateway merchant mapping</h3>
        <p>Enter the merchant reference issued for your own gateway account. An administrator checks the settlement owner outside AgriConnect before approval. Do not enter provider passwords, API keys, or API secrets here.</p>
        <p className="merchant-state">Mapping status: <strong className={`mapping-status mapping-${farmerMappingStatus(profile).toLowerCase().replaceAll(' ', '-')}`}>{farmerMappingStatus(profile)}</strong>{profile && <> · Environment: {profile.environment}</>}</p>
        <form className="merchant-reference-form" onSubmit={saveReference}><label htmlFor="gateway-merchant-reference">Gateway merchant reference<input id="gateway-merchant-reference" value={reference} onChange={event => setReference(event.target.value)} maxLength="64" minLength="1" pattern="[A-Za-z0-9_-]{1,64}" required autoComplete="off" placeholder="For example: farmer_merchant_123" aria-describedby="merchant-reference-help" /></label><small id="merchant-reference-help">Use 1–64 letters, numbers, underscores, or hyphens. Submitting or replacing the reference restarts administrator review.</small><button className="button button-primary" disabled={busy === 'profile' || !reference.trim()}>{busy === 'profile' ? 'Submitting…' : profile ? 'Submit for review' : 'Submit merchant reference'}</button></form>
      </article>}
      {loading ? <div className="payment-empty">Loading payment information…</div> : role === 'BUYER' ? allocations.length ? <div className="payment-list">{allocations.map(item => item.payment
        ? <PaymentLine key={item.allocation_id} payment={item.payment} onRefresh={refresh} busy={busy} />
        : <article className="payment-card allocation-card" key={item.allocation_id}><div className="payment-card-head"><div><strong>{item.crop_name} · allocation #{item.allocation_id}</strong><small>{item.accepted_quantity} {item.quantity_unit} at ₹{item.price_per_unit} / {item.quantity_unit}</small></div><strong>₹{item.total_amount}</strong></div><p>Payment goes directly to the farmer’s verified merchant account.</p><button className="button button-primary" disabled={busy === item.allocation_id} onClick={() => initiate(item)}>{busy === item.allocation_id ? 'Preparing checkout…' : 'Start payment'}</button></article>)}</div> : <div className="payment-empty"><h3>No accepted allocations yet</h3><p>Payments appear here after a farmer accepts one of your bids.</p></div>
        : role === 'FARMER' ? payments.length ? <div className="payment-list">{payments.map(item => <PaymentLine key={item.id} payment={item} onRefresh={refresh} busy={busy} />)}</div> : <div className="payment-empty"><h3>No payments yet</h3><p>Payments linked to your accepted allocations will appear here.</p></div>
        : profiles.length ? <div className="payment-list">{profiles.map(item => <article className="payment-card admin-merchant-card" key={item.id}><div className="payment-card-head"><div><strong>Farmer #{item.farmer_id} · {item.gateway_merchant_reference}</strong><small>{item.environment} · {item.credentials_configured ? 'Credentials stored' : 'Credentials missing'} · Ownership {item.ownership_verified ? 'verified' : 'not verified'}</small></div><PaymentBadge status={item.status} /></div><form className="admin-review-form" onSubmit={event => review(event, item)}><label>Environment<select name="environment" defaultValue={item.environment}><option>SANDBOX</option><option>LIVE</option></select></label><label>Next state<select name="status" defaultValue="SUSPENDED"><option>ACTIVE</option><option>SUSPENDED</option><option>REJECTED</option></select></label><label className="full-width">Gateway API key<input name="gateway_api_key" autoComplete="off" /></label><label className="full-width">Gateway API secret<input name="gateway_api_secret" type="password" autoComplete="new-password" /></label><label className="full-width">Gateway webhook secret (optional; gateway API secret fallback)<input name="gateway_webhook_secret" type="password" autoComplete="new-password" /></label><label className="ownership-check"><input type="checkbox" name="ownership_verified" /> I verified this merchant’s ownership and settlement arrangement outside the application.</label><button className="button button-primary" disabled={busy === item.id}>{busy === item.id ? 'Saving…' : 'Save review'}</button></form></article>)}</div> : <div className="payment-empty"><h3>No merchant mappings submitted</h3><p>Farmer references will appear here for administrator review.</p></div>}
      {role === 'ADMIN' && <section className="payment-history-admin"><h2>Platform payment activity</h2>{payments.length ? <div className="payment-list">{payments.map(item => <PaymentLine key={item.id} payment={item} onRefresh={refresh} busy={busy} />)}</div> : <p>No payment activity yet.</p>}</section>}
    </section>
  </main>
}
