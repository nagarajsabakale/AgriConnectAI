import { useEffect, useRef, useState } from 'react'
import { apiRequest, mediaUrl, uploadRequest } from './api.js'
import MarketIntelligence from './MarketIntelligence.jsx'
import Rewards from './Rewards.jsx'
import Payments from './Payments.jsx'
import Transactions from './Transactions.jsx'
import Profile from './Profile.jsx'
import { appendTranscript, recognitionErrorMessage, selectSpeechVoice, speechLanguageTag } from './speech.js'

function readSavedSession() {
  if (typeof window !== 'undefined' && window.location.hash.startsWith('#reset=')) return null
  try {
    const value = JSON.parse(localStorage.getItem('agriconnect.session'))
    return value?.token && value?.user ? value : null
  } catch {
    return null
  }
}

function App() {
  const [session, setSession] = useState(readSavedSession)
  const [page, setPage] = useState('auth')
  const [selectedId, setSelectedId] = useState(null)
  const [notice, setNotice] = useState('')
  const [assistantMessages, setAssistantMessages] = useState(null)

  useEffect(() => {
    if (!session) {
      setPage('auth')
      return
    }
    setPage(session.user.role === 'BUYER' ? 'market' : session.user.role === 'FARMER' ? 'farmer' : 'payments')
  }, [session])

  function enter(nextSession) {
    localStorage.setItem('agriconnect.session', JSON.stringify(nextSession))
    setAssistantMessages(null)
    setNotice('')
    setSession(nextSession)
  }

  function logout(message = '') {
    localStorage.removeItem('agriconnect.session')
    setSession(null)
    setSelectedId(null)
    setAssistantMessages(null)
    setNotice(message)
  }

  function handleError(error) {
    if (error.status === 401) logout('Your session expired. Please sign in again.')
    else if (error.status === 403) setNotice(error.message || 'You do not have permission to do that.')
    else setNotice(error.message || 'Something went wrong. Please try again.')
  }

  function openDetails(id) {
    setSelectedId(id)
    setPage('detail')
    setNotice('')
  }

  return (
    <div className="app-shell">
      {session && <Topbar session={session} page={page} onNavigate={setPage} onLogout={() => logout()} />}
      {notice && <div className="global-notice" role="status">{notice}<button onClick={() => setNotice('')} aria-label="Dismiss">×</button></div>}
      {!session && <AuthScreen onAuthenticated={enter} onError={handleError} />}
      {session?.user.role === 'BUYER' && page === 'market' && (
        <Marketplace token={session.token} onView={openDetails} onError={handleError} />
      )}
      {session?.user.role === 'BUYER' && page === 'detail' && (
        <ListingDetail token={session.token} listingId={selectedId} onBack={() => setPage('market')} onError={handleError} />
      )}
      {session?.user.role === 'BUYER' && page === 'my-bids' && (
        <BuyerBids token={session.token} onError={handleError} />
      )}
      {session?.user.role === 'FARMER' && page === 'farmer' && (
        <FarmerHome token={session.token} onError={handleError} />
      )}
      {session?.user.role === 'FARMER' && page === 'rewards' && (
        <Rewards token={session.token} onError={handleError} />
      )}
      {session?.user.role === 'FARMER' && page === 'received-bids' && (
        <FarmerBids token={session.token} onError={handleError} />
      )}
      {session?.user.role === 'FARMER' && page === 'assistant' && (
        <AgriculturalAssistant token={session.token} messages={assistantMessages} onMessagesChange={setAssistantMessages} onError={handleError} />
      )}
      {session && page === 'payments' && (
        <Payments token={session.token} role={session.user.role} onError={handleError} />
      )}
      {session && page === 'transactions' && (
        <Transactions token={session.token} role={session.user.role} onError={handleError} />
      )}
      {session && page === 'profile' && session.user.role !== 'ADMIN' && (
        <Profile token={session.token} role={session.user.role} onError={handleError}
          onUserChanged={user => setSession(current => current ? { ...current, user } : current)}
          onPasswordChanged={() => logout('Password changed. Sign in again with your new password.')}
          onNavigate={setPage} />
      )}
      {session && page === 'market-intelligence' && (
        <MarketIntelligence token={session.token} role={session.user.role} onError={handleError} />
      )}
    </div>
  )
}

function Brand({ compact = false }) {
  return <div className={`brand ${compact ? 'brand-compact' : ''}`}><span className="brand-mark">A</span><span>AgriConnect<span className="brand-ai"> AI</span></span></div>
}

function Topbar({ session, page, onNavigate, onLogout }) {
  const buyer = session.user.role === 'BUYER'
  return (
    <header className="topbar">
      <button className="brand-button" onClick={() => onNavigate(buyer ? 'market' : session.user.role === 'FARMER' ? 'farmer' : 'payments')} aria-label="AgriConnect home"><Brand compact /></button>
      <nav className="top-nav" aria-label="Main navigation">
        {buyer && <button className={page === 'market' || page === 'detail' ? 'nav-active' : ''} onClick={() => onNavigate('market')}>Marketplace</button>}
        {buyer && <button className={page === 'my-bids' ? 'nav-active' : ''} onClick={() => onNavigate('my-bids')}>My bids</button>}
        {session.user.role === 'BUYER' && <button className={page === 'payments' ? 'nav-active' : ''} onClick={() => onNavigate('payments')}>Payments</button>}
        {session.user.role === 'FARMER' && <button className={page === 'farmer' ? 'nav-active' : ''} onClick={() => onNavigate('farmer')}>My produce</button>}
        {session.user.role === 'FARMER' && <button className={page === 'rewards' ? 'nav-active' : ''} onClick={() => onNavigate('rewards')}>Rewards</button>}
        {session.user.role === 'FARMER' && <button className={page === 'received-bids' ? 'nav-active' : ''} onClick={() => onNavigate('received-bids')}>Received bids</button>}
        {session.user.role === 'FARMER' && <button className={page === 'assistant' ? 'nav-active' : ''} onClick={() => onNavigate('assistant')}>AI assistant</button>}
        {session.user.role === 'FARMER' && <button className={page === 'payments' ? 'nav-active' : ''} onClick={() => onNavigate('payments')}>Payments</button>}
        {session.user.role === 'ADMIN' && <button className={page === 'payments' ? 'nav-active' : ''} onClick={() => onNavigate('payments')}>Payments & merchants</button>}
        <button className={page === 'transactions' ? 'nav-active' : ''} onClick={() => onNavigate('transactions')}>Transactions & invoices</button>
        {session.user.role !== 'ADMIN' && <button className={page === 'profile' ? 'nav-active' : ''} onClick={() => onNavigate('profile')}>My profile</button>}
        {session.user.role !== 'ADMIN' && <button className={page === 'market-intelligence' ? 'nav-active' : ''} onClick={() => onNavigate('market-intelligence')}>Market prices</button>}
        {session.user.role === 'ADMIN' && <button className={page === 'market-intelligence' ? 'nav-active' : ''} onClick={() => onNavigate('market-intelligence')}>Market data</button>}
      </nav>
      <div className="top-user"><div className="avatar">{session.user.full_name?.slice(0, 1).toUpperCase() || 'A'}</div><div className="user-label"><strong>{session.user.full_name}</strong><span>{session.user.role.toLowerCase()}</span></div><button className="text-button logout-button" onClick={onLogout}>Log out</button></div>
    </header>
  )
}

function AuthScreen({ onAuthenticated, onError }) {
  const resetFromLink = typeof window !== 'undefined' && window.location.hash.startsWith('#reset=')
  const [mode, setMode] = useState(resetFromLink ? 'reset' : 'login')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [role, setRole] = useState('BUYER')
  const [resetToken, setResetToken] = useState(() => resetFromLink ? decodeURIComponent(window.location.hash.slice(7)) : '')

  async function submit(event) {
    event.preventDefault()
    const formElement = event.currentTarget
    setBusy(true)
    setMessage('')
    const form = new FormData(event.currentTarget)
    const email = form.get('email').trim()
    const password = form.get('password')
    try {
      if (mode === 'register') {
        await apiRequest('/auth/register', {
          body: {
            full_name: form.get('full_name').trim(),
            email,
            phone: form.get('phone').trim(),
            password,
            role,
          },
        })
      }
      const data = await apiRequest('/auth/login', { body: { email, password } })
      onAuthenticated({ token: data.access_token, user: data.user })
    } catch (error) {
      if (error.status === 401 || error.status === 400 || error.status === 403 || error.message.includes('Cannot reach')) setMessage(error.message)
      else onError(error)
    } finally {
      setBusy(false)
    }
  }

  async function requestReset(event) {
    event.preventDefault()
    setBusy(true)
    setMessage('')
    const email = new FormData(event.currentTarget).get('reset_email')
    try {
      const result = await apiRequest('/auth/password/forgot', { body: { email } })
      setMessage(result.message || 'If an account matches that email, password reset instructions will be sent.')
    } catch (error) {
      setMessage(error.message || 'Password reset is temporarily unavailable.')
    } finally { setBusy(false) }
  }

  async function submitReset(event) {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    const password = values.get('new_password')
    if (password !== values.get('confirm_password')) {
      setMessage('The new passwords do not match.')
      return
    }
    setBusy(true)
    setMessage('')
    try {
      const result = await apiRequest('/auth/password/reset', { body: { token: resetToken, new_password: password } })
      window.history.replaceState(null, '', window.location.pathname + window.location.search)
      setResetToken('')
      setMode('login')
      setMessage(result.message || 'Password reset complete. Sign in with your new password.')
    } catch (error) {
      setMessage(error.message || 'Reset link is invalid or expired. Request a new one.')
    } finally { setBusy(false) }
  }

  if (mode === 'forgot' || mode === 'reset') {
    return <main className="auth-layout">
      <section className="auth-story"><Brand /><div className="story-copy"><span className="eyebrow light">Account security</span><h1>Get back to your AgriConnect account.</h1><p>Password reset links expire and can only be used once.</p></div><div className="story-footer">Farmer first. Market connected.</div></section>
      <section className="auth-panel-wrap"><div className="auth-panel"><span className="eyebrow">{mode === 'reset' ? 'Choose a new password' : 'Reset your password'}</span><h2>{mode === 'reset' ? 'Set a new password' : 'Request a reset link'}</h2><p className="muted">{mode === 'reset' ? 'Use at least 12 characters with uppercase, lowercase, and a number.' : 'We will send instructions if the email matches an account.'}</p>
        {message && <div className={message.toLowerCase().includes('unavailable') || message.toLowerCase().includes('invalid') || message.toLowerCase().includes('do not match') || message.toLowerCase().includes('could not') ? 'inline-error' : 'payment-notice'} role="status">{message}</div>}
        {mode === 'forgot' ? <form className="form-stack" onSubmit={requestReset}><label>Email address<input name="reset_email" type="email" required autoComplete="email" placeholder="you@example.com" /></label><button className="button button-primary button-wide" disabled={busy}>{busy ? 'Sending…' : 'Send reset instructions'}</button></form> : resetToken ? <form className="form-stack" onSubmit={submitReset}><label>New password<input name="new_password" type="password" minLength="12" autoComplete="new-password" required /></label><label>Confirm new password<input name="confirm_password" type="password" minLength="12" autoComplete="new-password" required /></label><button className="button button-primary button-wide" disabled={busy}>{busy ? 'Updating…' : 'Reset password'}</button></form> : <div className="inline-error" role="alert">Reset link is missing. Request a new one.</div>}
        <button className="text-button" onClick={() => { window.history.replaceState(null, '', window.location.pathname + window.location.search); setMode('login'); setResetToken(''); setMessage('') }}>Back to sign in</button>
      </div></section>
    </main>
  }

  return (
    <main className="auth-layout">
      <section className="auth-story">
        <Brand />
        <div className="story-copy"><span className="eyebrow light">Direct trade. Stronger harvests.</span><h1>A better way to bring good produce to market.</h1><p>Connect with local buyers, compare produce and trade with confidence.</p><div className="story-note"><span className="story-sun">✳</span><span>Built around the people who grow our food.</span></div></div>
        <div className="story-footer">Farmer first. Market connected.</div>
      </section>
      <section className="auth-panel-wrap">
        <div className="auth-panel">
          <span className="eyebrow">Welcome to AgriConnect</span>
          <h2>{mode === 'login' ? 'Sign in to continue' : 'Create your account'}</h2>
          <p className="muted">{mode === 'login' ? 'Your marketplace is one step away.' : 'Join farmers and buyers trading directly.'}</p>
          <div className="auth-tabs"><button className={mode === 'login' ? 'selected' : ''} onClick={() => { setMode('login'); setMessage('') }}>Sign in</button><button className={mode === 'register' ? 'selected' : ''} onClick={() => { setMode('register'); setMessage('') }}>Create account</button></div>
          {message && <div className="inline-error" role="alert">{message}</div>}
          <form className="form-stack" onSubmit={submit}>
            {mode === 'register' && <label>Full name<input name="full_name" autoComplete="name" maxLength="120" required placeholder="Your name" /></label>}
            <label>Email address<input name="email" type="email" autoComplete="email" required placeholder="you@example.com" /></label>
            {mode === 'register' && <>
              <label>Phone number<input name="phone" type="tel" inputMode="numeric" pattern="[0-9]{10}" maxLength="10" required placeholder="10 digit mobile number" /></label>
              <label>I am joining as<select value={role} onChange={event => setRole(event.target.value)}><option value="BUYER">Buyer</option><option value="FARMER">Farmer</option></select></label>
            </>}
            <label>Password<input name="password" type="password" autoComplete={mode === 'login' ? 'current-password' : 'new-password'} minLength="8" required placeholder={mode === 'login' ? 'Your password' : 'At least 8 characters'} /></label>
            <button className="button button-primary button-wide" disabled={busy}>{busy ? 'Please wait…' : mode === 'login' ? 'Sign in' : 'Create account'} <span aria-hidden="true">→</span></button>
          </form>
          {mode === 'login' && <button className="text-button" onClick={() => { setMode('forgot'); setMessage('') }}>Forgot password?</button>}
          <p className="auth-footnote">By continuing, you agree to use AgriConnect responsibly and respect our farming community.</p>
        </div>
      </section>
    </main>
  )
}

function Marketplace({ token, onView, onError }) {
  const [filters, setFilters] = useState({ search: '', location: '', min_price: '', max_price: '', quality: '', sort: 'newest' })
  const [applied, setApplied] = useState(filters)
  const [page, setPage] = useState(1)
  const [result, setResult] = useState({ items: [], page: 1, pages: 0, total: 0, per_page: 12 })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    const query = new URLSearchParams({ page: String(page), per_page: '12' })
    Object.entries(applied).forEach(([key, value]) => { if (value) query.set(key, value) })
    setLoading(true)
    setError('')
    apiRequest(`/marketplace/listings?${query}`, { token, signal: controller.signal })
      .then(data => setResult(data))
      .catch(reason => {
        if (reason.name !== 'AbortError') {
          setError(reason.message)
          onError(reason)
        }
      })
      .finally(() => setLoading(false))
    return () => controller.abort()
  }, [applied, page, token])

  function applyFilters(event) {
    event.preventDefault()
    setPage(1)
    setApplied({ ...filters })
  }

  function clearFilters() {
    const blank = { search: '', location: '', min_price: '', max_price: '', quality: '', sort: 'newest' }
    setFilters(blank)
    setApplied(blank)
    setPage(1)
  }

  return (
    <main className="page-wrap">
      <section className="market-hero">
        <div><span className="eyebrow">The farmer's market, reimagined</span><h1>Fresh from the farm.<br /><em>Ready for your market.</em></h1><p>Explore available produce and connect directly with the people who grow it.</p></div>
        <div className="hero-stamp"><span>01</span><small>Discover<br />local produce</small><i>↗</i></div>
      </section>
      <section className="market-section">
        <div className="section-heading"><div><span className="eyebrow">Browse produce</span><h2>Marketplace <span className="count-pill">{loading ? '…' : result.total}</span></h2></div><span className="market-hint">Transparent listings · Direct from farmers</span></div>
        <form className="filter-panel" onSubmit={applyFilters}>
          <label className="search-field"><span className="sr-only">Search crop or variety</span><span className="field-icon">⌕</span><input value={filters.search} onChange={e => setFilters({ ...filters, search: e.target.value })} placeholder="Search crops or varieties" /></label>
          <label><span>Location</span><input value={filters.location} onChange={e => setFilters({ ...filters, location: e.target.value })} placeholder="City or region" /></label>
          <label><span>Min price (₹)</span><input type="number" min="0" step="0.01" value={filters.min_price} onChange={e => setFilters({ ...filters, min_price: e.target.value })} placeholder="Any" /></label>
          <label><span>Max price (₹)</span><input type="number" min="0" step="0.01" value={filters.max_price} onChange={e => setFilters({ ...filters, max_price: e.target.value })} placeholder="Any" /></label>
          <label><span>Quality</span><input value={filters.quality} onChange={e => setFilters({ ...filters, quality: e.target.value })} placeholder="Any grade" /></label>
          <label><span>Sort by</span><select value={filters.sort} onChange={e => setFilters({ ...filters, sort: e.target.value })}><option value="newest">Newest</option><option value="price_low">Price: low to high</option><option value="price_high">Price: high to low</option></select></label>
          <button className="button button-primary filter-submit">Find produce <span>→</span></button>
          <button type="button" className="button button-quiet clear-filters" onClick={clearFilters}>Clear</button>
        </form>
        {error && <div className="inline-error" role="alert">{error}</div>}
        {loading ? <LoadingState /> : result.items.length ? <>
          <div className="listing-grid">{result.items.map(item => <ListingCard key={item.id} listing={item} onView={() => onView(item.id)} />)}</div>
          <Pagination page={result.page} pages={result.pages} total={result.total} onPage={setPage} />
        </> : <div className="empty-state panel"><span className="empty-icon">⌕</span><h3>No produce found</h3><p>Try another crop or location, or clear your filters to see all available listings.</p><button className="button button-outline" onClick={clearFilters}>Clear filters</button></div>}
      </section>
      <footer className="page-footer"><Brand compact /><span>Connecting harvests to opportunity.</span></footer>
    </main>
  )
}

function ListingCard({ listing, onView }) {
  return (
    <article className="listing-card">
      <div className="card-image-wrap">{listing.image_url ? <img src={mediaUrl(listing.image_url)} alt={listing.crop_name} className="card-image" /> : <div className="image-placeholder"><span>✳</span><small>Fresh produce</small></div>}<span className="grade-badge">{listing.quality_grade || 'Quality listed'}</span></div>
      <div className="card-content"><div className="card-location"><span className="pin">⌖</span>{listing.location}</div><h3>{listing.crop_name}{listing.variety && <span className="variety"> · {listing.variety}</span>}</h3><div className="card-stats"><div><small>Expected price</small><strong>₹{listing.expected_price}<span> / {listing.quantity_unit}</span></strong></div><div><small>Available</small><strong>{listing.remaining_quantity}<span> {listing.quantity_unit}</span></strong></div></div><button className="button button-outline button-wide" onClick={onView}>View details <span>→</span></button></div>
    </article>
  )
}

function Pagination({ page, pages, total, onPage }) {
  if (pages <= 1) return <div className="result-count">Showing {total} {total === 1 ? 'listing' : 'listings'}</div>
  return <div className="pagination"><span>Page {page} of {pages} · {total} listings</span><div><button className="button button-outline" disabled={page <= 1} onClick={() => onPage(page - 1)}>← Previous</button><button className="button button-outline" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next →</button></div></div>
}

function LoadingState() {
  return <div className="listing-grid loading-grid" aria-label="Loading listings"><div className="skeleton-card" /><div className="skeleton-card" /><div className="skeleton-card" /></div>
}

function ListingDetail({ token, listingId, onBack, onError }) {
  const [listing, setListing] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [bids, setBids] = useState([])
  const [bidPrice, setBidPrice] = useState('')
  const [quantity, setQuantity] = useState('')
  const [bidMessage, setBidMessage] = useState('')
  const [bidBusy, setBidBusy] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    apiRequest(`/marketplace/listings/${listingId}`, { token, signal: controller.signal })
      .then(data => setListing(data.listing))
      .catch(reason => {
        if (reason.name !== 'AbortError') {
          setError(reason.message)
          onError(reason)
        }
      })
      .finally(() => setLoading(false))
    return () => controller.abort()
  }, [listingId, token])

  useEffect(() => {
    if (!listingId) return
    let active = true
    async function refreshBids() {
      try {
        const data = await apiRequest(`/bids/listing/${listingId}`, { token })
        if (active) setBids(data.bids || [])
      } catch (reason) { if (active && reason.status !== 404) onError(reason) }
    }
    refreshBids()
    const timer = window.setInterval(refreshBids, 5000)
    return () => { active = false; window.clearInterval(timer) }
  }, [listingId, token])

  async function placeBid(event) {
    event.preventDefault()
    setBidBusy(true); setBidMessage('')
    try {
      await apiRequest('/bids', { token, body: { listing_id: listingId, bid_price: bidPrice, requested_quantity: quantity } })
      setBidMessage('Your bid is active. Other buyers remain anonymous.')
      setBidPrice(''); setQuantity('')
      const data = await apiRequest(`/bids/listing/${listingId}`, { token })
      setBids(data.bids || [])
    } catch (reason) { setBidMessage(reason.message); if (reason.status >= 500) onError(reason) }
    finally { setBidBusy(false) }
  }

  if (loading) return <main className="page-wrap"><LoadingState /></main>
  if (error || !listing) return <main className="page-wrap"><div className="empty-state panel"><h2>Listing unavailable</h2><p>{error || 'This listing could not be found.'}</p><button className="button button-outline" onClick={onBack}>Back to marketplace</button></div></main>

  return (
    <main className="page-wrap detail-wrap">
      <button className="back-link" onClick={onBack}>← Back to marketplace</button>
      <div className="detail-layout">
        <div className="detail-photo">{listing.image_url ? <img src={mediaUrl(listing.image_url)} alt={listing.crop_name} /> : <div className="image-placeholder detail-placeholder"><span>✳</span><small>Fresh produce</small></div>}</div>
        <section className="detail-copy">
          <span className="eyebrow">Available produce · {listing.location}</span>
          <h1>{listing.crop_name}{listing.variety && <em> {listing.variety}</em>}</h1>
          <div className="detail-price">₹{listing.expected_price}<span> / {listing.quantity_unit}</span><small>Expected price</small></div>
          <p className="detail-description">{listing.description || 'A fresh listing from a local farmer.'}</p>
          <div className="detail-facts">
            <Fact label="Available quantity" value={`${listing.remaining_quantity} ${listing.quantity_unit}`} />
            <Fact label="Minimum acceptable" value={`₹${listing.minimum_price} / ${listing.quantity_unit}`} />
            <Fact label="Quality grade" value={listing.quality_grade || 'Not specified'} />
            <Fact label="Harvest date" value={listing.harvest_date || 'Not specified'} />
            <Fact label="Pickup location" value={listing.location} />
            <Fact label="Listing expires" value={new Date(listing.expiry_time).toLocaleString()} />
          </div>
          <div className="farmer-chip"><div className="avatar avatar-green">{listing.farmer_name?.slice(0, 1).toUpperCase() || 'F'}</div><div><small>Listed by</small><strong>{listing.farmer_name || 'Local farmer'}</strong></div><span className="verified-mark">✓</span></div>
          <form className="bid-form" onSubmit={placeBid}>
            <label>Your offer (₹ / {listing.quantity_unit})<input type="number" min={listing.minimum_price} step="0.01" required value={bidPrice} onChange={e => setBidPrice(e.target.value)} /></label>
            <label>Quantity ({listing.quantity_unit})<input type="number" min="0.001" max={listing.remaining_quantity} step="0.001" required value={quantity} onChange={e => setQuantity(e.target.value)} /></label>
            {bidPrice && quantity && <p>Offer value: ₹{(Number(bidPrice) * Number(quantity)).toFixed(2)}</p>}
            <button className="button button-primary button-wide" disabled={bidBusy}>{bidBusy ? 'Sending…' : 'Place bid'} <span>↗</span></button>
            {bidMessage && <div className={bidMessage.startsWith('Your bid') ? 'inline-success' : 'inline-error'} role="status">{bidMessage}</div>}
          </form>
          <section className="bid-feed"><div className="section-heading"><div><span className="eyebrow">Live offers · refreshes every 5 seconds</span><h2>Active bids</h2></div></div>
            {bids.filter(bid => bid.status === 'ACTIVE').length ? bids.filter(bid => bid.status === 'ACTIVE').map(bid => <div className="bid-feed-row" key={bid.id}><span>{bid.anonymous_buyer}</span><strong>₹{bid.bid_price} / {listing.quantity_unit}</strong><small>{bid.requested_quantity} {listing.quantity_unit}</small></div>) : <p className="muted">No active bids yet.</p>}
          </section>
        </section>
      </div>
    </main>
  )
}

function Fact({ label, value }) { return <div className="fact"><small>{label}</small><strong>{value}</strong></div> }

function localDateTimeAfter(days) {
  const value = new Date(Date.now() + days * 86400000)
  value.setMinutes(value.getMinutes() - value.getTimezoneOffset())
  return value.toISOString().slice(0, 16)
}

function FarmerHome({ token, onError }) {
  const [items, setItems] = useState([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  async function refresh() {
    setLoading(true)
    try {
      const data = await apiRequest('/listings/my', { token })
      setItems(data.listings || [])
      setError('')
    } catch (reason) {
      setError(reason.message)
      onError(reason)
    } finally { setLoading(false) }
  }

  useEffect(() => { refresh() }, [token])

  async function submit(event) {
    event.preventDefault()
    const formElement = event.currentTarget
    setBusy(true)
    setMessage('')
    setError('')
    const source = new FormData(formElement)
    const expiry = source.get('expiry_time')
    const body = new FormData()
    for (const field of ['crop_name', 'variety', 'description', 'total_quantity', 'quantity_unit', 'quality_grade', 'harvest_date', 'expected_price', 'minimum_price', 'location']) {
      const value = source.get(field)
      if (value !== null && value !== '') body.append(field, value)
    }
    body.append('expiry_time', new Date(expiry).toISOString())
    if (source.get('image')?.size) body.append('image', source.get('image'))
    try {
      await apiRequest('/listings', { token, body })
      formElement.reset()
      setMessage('Your crop listing is live in the marketplace.')
      await refresh()
    } catch (reason) {
      setError(reason.message)
      onError(reason)
    } finally { setBusy(false) }
  }

  return (
    <main className="page-wrap farmer-page">
      <section className="market-hero farmer-hero"><div><span className="eyebrow">Farmer workspace</span><h1>Your harvest,<br /><em>on your terms.</em></h1><p>Publish produce and keep track of what is available to buyers.</p></div><div className="hero-stamp"><span>02</span><small>Manage<br />your listings</small><i>↗</i></div></section>
      <section className="farmer-columns">
        <div className="panel form-panel"><div className="section-heading"><div><span className="eyebrow">Add produce</span><h2>Create a listing</h2></div></div>
          {message && <div className="inline-success" role="status">{message}</div>}{error && <div className="inline-error" role="alert">{error}</div>}
          <form className="farmer-form" onSubmit={submit}>
            <label>Crop name<input name="crop_name" required maxLength="100" placeholder="e.g. Tomato" /></label>
            <label>Variety <small>optional</small><input name="variety" maxLength="100" placeholder="e.g. Roma" /></label>
            <label className="form-span">Description <small>optional</small><textarea name="description" rows="3" placeholder="Tell buyers about your produce" /></label>
            <label>Quantity<input name="total_quantity" type="number" min="0.001" step="0.001" required placeholder="0" /></label>
            <label>Unit<select name="quantity_unit"><option value="kg">Kilograms (kg)</option><option value="quintal">Quintal</option><option value="ton">Ton</option><option value="g">Grams (g)</option><option value="piece">Piece</option></select></label>
            <label>Expected price (₹ / unit)<input name="expected_price" type="number" min="0.01" step="0.01" required placeholder="0.00" /></label>
            <label>Minimum price (₹ / unit)<input name="minimum_price" type="number" min="0.01" step="0.01" required placeholder="0.00" /></label>
            <label>Quality grade <small>optional</small><input name="quality_grade" maxLength="40" placeholder="e.g. A grade" /></label>
            <label>Harvest date <small>optional</small><input name="harvest_date" type="date" /></label>
            <label className="form-span">Farm or pickup location<input name="location" required maxLength="160" placeholder="Town, district or region" /></label>
            <label>Listing expiry<input name="expiry_time" type="datetime-local" required defaultValue={localDateTimeAfter(3)} /></label>
            <label>Crop image <small>optional · max 5 MB</small><input name="image" type="file" accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp" /></label>
            <button className="button button-primary form-span" disabled={busy}>{busy ? 'Publishing…' : 'Publish listing'} <span>→</span></button>
          </form>
        </div>
        <div className="farmer-list-column"><div className="section-heading"><div><span className="eyebrow">Your produce</span><h2>My listings <span className="count-pill">{items.length}</span></h2></div></div>
          {loading ? <LoadingState /> : error && !items.length ? <div className="empty-state panel"><p>{error}</p><button className="button button-outline" onClick={refresh}>Try again</button></div> : items.length ? <div className="farmer-list">{items.map(item => <FarmerListing key={item.id} item={item} token={token} onUpdated={refresh} onError={onError} />)}</div> : <div className="empty-state panel"><span className="empty-icon">✳</span><h3>Your listings will show here</h3><p>Publish your first crop to make it available to buyers.</p></div>}
        </div>
      </section>
    </main>
  )
}

function FarmerListing({ item, token, onUpdated, onError }) {
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [newImage, setNewImage] = useState(null)
  const [removeImage, setRemoveImage] = useState(false)
  const replacementPreview = useRef(null)
  useEffect(() => () => { if (replacementPreview.current) URL.revokeObjectURL(replacementPreview.current) }, [])
  function chooseReplacement(file) {
    if (replacementPreview.current) URL.revokeObjectURL(replacementPreview.current)
    replacementPreview.current = file ? URL.createObjectURL(file) : null
    setNewImage(file || null)
    if (file) setRemoveImage(false)
  }
  async function save(event) {
    event.preventDefault()
    setBusy(true); setError('')
    const fields = new FormData(event.currentTarget)
    const body = new FormData()
    for (const [key, value] of fields.entries()) {
      if (key !== 'image' && key !== 'remove_image') body.append(key, value)
    }
    if (newImage) body.append('image', newImage)
    if (removeImage) body.append('remove_image', 'true')
    try {
      await apiRequest(`/listings/${item.id}`, { token, method: 'PUT', body })
      chooseReplacement(null)
      setRemoveImage(false)
      setEditing(false)
      await onUpdated()
    } catch (reason) { setError(reason.message); onError(reason) }
    finally { setBusy(false) }
  }
  const editable = item.status === 'OPEN' && Number(item.accepted_quantity) === 0
  return <article className="farmer-listing">{item.image_url ? <img src={mediaUrl(item.image_url)} alt="" /> : <div className="mini-image">✳</div>}<div className="farmer-listing-main"><div className="farmer-listing-title"><strong>{item.crop_name}</strong><span className={`status-pill status-${item.status?.toLowerCase()}`}>{item.status?.replace('_', ' ')}</span></div><small>{item.location}</small><div className="farmer-quantities"><span>{item.remaining_quantity} {item.quantity_unit} available</span><span>₹{item.expected_price} / {item.quantity_unit}</span></div>
    {editable && <button className="button button-outline listing-edit-toggle" onClick={() => { setEditing(!editing); setError('') }}>{editing ? 'Close editor' : 'Edit listing'}</button>}
    {error && <div className="inline-error" role="alert">{error}</div>}
    {editing && <form className="listing-edit-form" onSubmit={save}>
      <div className="listing-image-editor form-span"><span>Listing image</span>{item.image_url && !removeImage && !newImage && <img className="listing-image-preview" src={mediaUrl(item.image_url)} alt={`${item.crop_name} listing`} />}{newImage && <img className="listing-image-preview" src={replacementPreview.current} alt="Selected replacement" />}<label>Choose a replacement image<input name="image" type="file" accept="image/jpeg,image/png,image/webp" onChange={event => chooseReplacement(event.target.files?.[0])} /></label>{item.image_url && <label className="listing-remove-image"><input name="remove_image" type="checkbox" checked={removeImage} onChange={event => { setRemoveImage(event.target.checked); if (event.target.checked) chooseReplacement(null) }} /> Remove current image</label>}<small>JPEG, PNG, or WEBP.</small></div>
      <label>Crop name<input name="crop_name" defaultValue={item.crop_name} maxLength="100" required /></label>
      <label>Variety<input name="variety" defaultValue={item.variety || ''} maxLength="100" /></label>
      <label className="form-span">Description<textarea name="description" defaultValue={item.description || ''} rows="2" /></label>
      <label>Total quantity<input name="total_quantity" type="number" min="0.001" step="0.001" defaultValue={item.total_quantity} required /></label>
      <label>Unit<select name="quantity_unit" defaultValue={item.quantity_unit}>{['kg','g','quintal','ton','piece'].map(unit => <option key={unit} value={unit}>{unit}</option>)}</select></label>
      <label>Expected price<input name="expected_price" type="number" min="0.01" step="0.01" defaultValue={item.expected_price} required /></label>
      <label>Minimum price<input name="minimum_price" type="number" min="0.01" step="0.01" defaultValue={item.minimum_price} required /></label>
      <label>Quality grade<input name="quality_grade" defaultValue={item.quality_grade || ''} maxLength="40" /></label>
      <label>Harvest date<input name="harvest_date" type="date" defaultValue={item.harvest_date || ''} /></label>
      <label className="form-span">Location<input name="location" defaultValue={item.location} maxLength="160" required /></label>
      <button className="button button-primary" disabled={busy}>{busy ? 'Saving…' : 'Save changes'}</button>
    </form>}
  </div></article>
}

function BuyerBids({ token, onError }) {
  const [bids, setBids] = useState([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(null)
  const [loading, setLoading] = useState(true)
  async function refresh() {
    try { const data = await apiRequest('/bids/buyer', { token }); setBids(data.bids || []); setError('') }
    catch (reason) { setError(reason.message); onError(reason) }
    finally { setLoading(false) }
  }
  useEffect(() => { refresh(); const timer = window.setInterval(refresh, 8000); return () => window.clearInterval(timer) }, [token])
  async function action(bid, action) {
    setBusy(bid.id)
    try {
      if (action === 'withdraw') await apiRequest(`/bids/${bid.id}/withdraw`, { token, method: 'PATCH' })
      else await apiRequest(`/bids/${bid.id}`, { token, method: 'PUT', body: action })
      await refresh()
    } catch (reason) { setError(reason.message); onError(reason) } finally { setBusy(null) }
  }
  return <main className="page-wrap"><section className="market-hero"><div><span className="eyebrow">Buyer workspace</span><h1>Your offers,<br /><em>in one place.</em></h1><p>Track bid decisions and revise an active offer while the listing is open.</p></div></section>
    <section className="market-section"><div className="section-heading"><div><span className="eyebrow">Offer history</span><h2>My bids <span className="count-pill">{bids.length}</span></h2></div><button className="button button-outline" onClick={refresh}>Refresh</button></div>
      {error && <div className="inline-error">{error}</div>}{loading ? <LoadingState /> : bids.length ? <div className="farmer-list">{bids.map(bid => <article className="farmer-listing bid-card" key={bid.id}><div className="mini-image">✳</div><div className="farmer-listing-main"><div className="farmer-listing-title"><strong>{bid.crop_name}</strong><span className={`status-pill status-${bid.status.toLowerCase()}`}>{bid.status}</span></div><small>₹{bid.bid_price} / {bid.quantity_unit} · {bid.requested_quantity} {bid.quantity_unit} · offer ₹{bid.offer_value}</small><small>Listing {bid.listing_status} · {bid.remaining_quantity} {bid.quantity_unit} remaining</small>{bid.allocation && <AllocationStatus allocation={bid.allocation} unit={bid.quantity_unit} />}{bid.status === 'ACTIVE' && <form className="inline-revise" onSubmit={e => { e.preventDefault(); const data = new FormData(e.currentTarget); action(bid, { bid_price: data.get('bid_price'), requested_quantity: data.get('requested_quantity') }) }}><input aria-label="Revised price" name="bid_price" type="number" min="0.01" step="0.01" defaultValue={bid.bid_price} required /><input aria-label="Revised quantity" name="requested_quantity" type="number" min="0.001" step="0.001" defaultValue={bid.requested_quantity} required /><button className="button button-outline" disabled={busy === bid.id}>Revise</button><button type="button" className="button button-quiet" disabled={busy === bid.id} onClick={() => action(bid, 'withdraw')}>Withdraw</button></form>}</div></article>)}</div> : <div className="empty-state panel"><h3>No bids yet</h3><p>Your offers will appear here after you place one on a listing.</p></div>}
    </section></main>
}

function FarmerBids({ token, onError }) {
  const [bids, setBids] = useState([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(null)
  const [loading, setLoading] = useState(true)
  const [confirmation, setConfirmation] = useState(null)
  const [cancellationReason, setCancellationReason] = useState('')
  async function refresh() { try { const data = await apiRequest('/bids/farmer', { token }); setBids(data.bids || []); setError('') } catch (reason) { setError(reason.message); onError(reason) } finally { setLoading(false) } }
  useEffect(() => { refresh(); const timer = window.setInterval(refresh, 8000); return () => window.clearInterval(timer) }, [token])
  async function decide(bid, decision, body) { setBusy(bid.id); try { await apiRequest(`/bids/${bid.id}/${decision}`, { token, method: 'PATCH', body }); await refresh() } catch (reason) { setError(reason.message); onError(reason) } finally { setBusy(null) } }
  async function cancelAllocation(bid) { setBusy(bid.id); try { await apiRequest(`/bids/allocations/${bid.allocation.id}/cancel`, { token, method: 'PATCH', body: { confirmed: true, reason: cancellationReason.trim() } }); setConfirmation(null); setCancellationReason(''); await refresh() } catch (reason) { setError(reason.message); onError(reason) } finally { setBusy(null) } }
  return <main className="page-wrap"><section className="market-hero farmer-hero"><div><span className="eyebrow">Farmer workspace</span><h1>Review each offer,<br /><em>choose your buyer.</em></h1><p>Accept whole bid quantities when they fit, or ask buyers to revise after inventory changes.</p></div></section>
    <section className="market-section"><div className="section-heading"><div><span className="eyebrow">On your listings</span><h2>Received bids <span className="count-pill">{bids.length}</span></h2></div><button className="button button-outline" onClick={refresh}>Refresh</button></div>
      {error && <div className="inline-error">{error}</div>}{loading ? <LoadingState /> : bids.length ? <div className="farmer-list">{bids.map(bid => <article className="farmer-listing bid-card" key={bid.id}><div className="mini-image">✳</div><div className="farmer-listing-main"><div className="farmer-listing-title"><strong>{bid.crop_name}</strong><span className={`status-pill status-${bid.status.toLowerCase()}`}>{bid.status}</span></div><small>{bid.buyer.full_name} · {bid.buyer.email} · {bid.buyer.phone}</small><small>₹{bid.bid_price} / {bid.quantity_unit} · {bid.requested_quantity} {bid.quantity_unit} · total ₹{bid.offer_value}</small><small>Listing: {bid.listing_status}, {bid.remaining_quantity} {bid.quantity_unit} remaining</small>{bid.status === 'ACTIVE' && <div className="bid-actions"><button className="button button-primary" disabled={busy === bid.id} onClick={() => { setCancellationReason(''); setConfirmation({ type: 'accept', bid }) }}>Accept & allocate</button><button className="button button-outline" disabled={busy === bid.id} onClick={() => decide(bid, 'reject')}>Reject</button></div>}{bid.allocation && <><AllocationStatus allocation={bid.allocation} unit={bid.quantity_unit} />{bid.allocation.status === 'ACTIVE' && !bid.allocation.payment_status && <button className="button button-outline allocation-cancel-action" disabled={busy === bid.id} onClick={() => { setCancellationReason(''); setConfirmation({ type: 'cancel', bid }) }}>Cancel unpaid allocation</button>}{bid.allocation.payment_status && <small className="allocation-payment-blocked">Payment is {bid.allocation.payment_status}. Allocation cancellation is blocked; payment issues require controlled resolution.</small>}</>}</div></article>)}</div> : <div className="empty-state panel"><h3>No bids received yet</h3><p>Offers on your listings will appear here.</p></div>}
      {confirmation && <div className="confirmation-backdrop"><section className="confirmation-dialog panel" role="dialog" aria-modal="true" aria-labelledby="bid-confirm-title"><span className="eyebrow">Final confirmation</span>{confirmation.type === 'accept' ? <><h2 id="bid-confirm-title">Accept this bid?</h2><p>This will reserve the quantity from your listing and create a trade allocation.</p><dl><dt>Crop</dt><dd>{confirmation.bid.crop_name}</dd><dt>Buyer</dt><dd>{confirmation.bid.buyer.full_name}</dd><dt>Quantity</dt><dd>{confirmation.bid.requested_quantity} {confirmation.bid.quantity_unit}</dd><dt>Agreed unit price</dt><dd>₹{confirmation.bid.bid_price} / {confirmation.bid.quantity_unit}</dd><dt>Total value</dt><dd>₹{confirmation.bid.offer_value}</dd></dl><div className="confirmation-actions"><button className="button button-outline" type="button" disabled={busy === confirmation.bid.id} onClick={() => setConfirmation(null)}>Review later</button><button className="button button-primary" type="button" disabled={busy === confirmation.bid.id} onClick={() => { const bid = confirmation.bid; setConfirmation(null); decide(bid, 'accept', { confirmed: true, confirmed_bid_price: bid.bid_price, confirmed_quantity: bid.requested_quantity }) }}>{busy === confirmation.bid.id ? 'Accepting…' : 'Confirm acceptance'}</button></div></> : <><h2 id="bid-confirm-title">Cancel this allocation?</h2><p>Only allocations with no payment attempt can be cancelled. This will restore the quantity and be recorded in the audit history.</p><AllocationStatus allocation={confirmation.bid.allocation} unit={confirmation.bid.quantity_unit} /><label className="confirmation-reason">Reason<textarea value={cancellationReason} onChange={event => setCancellationReason(event.target.value)} maxLength="500" rows="3" required /></label><div className="confirmation-actions"><button className="button button-outline" type="button" disabled={busy === confirmation.bid.id} onClick={() => setConfirmation(null)}>Keep allocation</button><button className="button button-primary" type="button" disabled={busy === confirmation.bid.id || !cancellationReason.trim()} onClick={() => cancelAllocation(confirmation.bid)}>{busy === confirmation.bid.id ? 'Cancelling…' : 'Confirm cancellation'}</button></div></>}</section></div>}
    </section></main>
}

function AllocationStatus({ allocation, unit }) {
  return <div className="allocation-status"><small>Allocation {allocation.status} · {allocation.accepted_quantity} {unit} · ₹{allocation.total_amount}</small>{allocation.payment_status && <small>Payment {allocation.payment_status}</small>}{allocation.cancellation_reason && <small>Cancelled: {allocation.cancellation_reason} · {allocation.remaining_quantity_after} {unit} returned</small>}</div>
}

const ASSISTANT_WELCOME = 'Namaste! I can help with general crop care, harvesting, post-harvest handling, and AgriConnect listings and bids. Share your crop, location, and growth stage when relevant. I do not have live weather or market-price data.'
const ASSISTANT_EXAMPLES = [
  'How should I care for tomato seedlings?',
  'What details should I include in a crop listing?',
  'How does partial quantity allocation work?',
  'What information helps diagnose leaf spots?',
]

function AgriculturalAssistant({ token, messages: savedMessages, onMessagesChange, onError }) {
  const [language, setLanguage] = useState('en')
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [attachments, setAttachments] = useState([])
  const [uploadProgress, setUploadProgress] = useState(null)
  const [cameraOpen, setCameraOpen] = useState(false)
  const [listening, setListening] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [transcriptPreview, setTranscriptPreview] = useState('')
  const [speechInputMessage, setSpeechInputMessage] = useState('')
  const [speechOutputMessage, setSpeechOutputMessage] = useState('')
  const [speakingIndex, setSpeakingIndex] = useState(null)
  const [voices, setVoices] = useState(() => (
    typeof window !== 'undefined' && window.speechSynthesis ? window.speechSynthesis.getVoices() : []
  ))
  const [voicesReady, setVoicesReady] = useState(() => voices.length > 0)
  const [speakableResponseIds, setSpeakableResponseIds] = useState(() => new Set())
  const bottomRef = useRef(null)
  const cameraVideoRef = useRef(null)
  const cameraStreamRef = useRef(null)
  const attachmentInputRef = useRef(null)
  const cameraFallbackInputRef = useRef(null)
  const attachmentUrlsRef = useRef(new Set())
  const recognitionRef = useRef(null)
  const recognitionHadFinalRef = useRef(false)
  const recognitionErroredRef = useRef(false)
  const recognitionStopRequestedRef = useRef(false)
  const utteranceRef = useRef(null)
  const voiceSequenceRef = useRef(0)
  const SpeechRecognitionApi = typeof window !== 'undefined'
    ? window.SpeechRecognition || window.webkitSpeechRecognition
    : null
  const speechSynthesisAvailable = typeof window !== 'undefined'
    && Boolean(window.speechSynthesis)
    && typeof window.SpeechSynthesisUtterance === 'function'
  const messages = savedMessages || [{ role: 'assistant', content: ASSISTANT_WELCOME }]

  useEffect(() => () => {
    attachmentUrlsRef.current.forEach(url => URL.revokeObjectURL(url))
    attachmentUrlsRef.current.clear()
    cameraStreamRef.current?.getTracks().forEach(track => track.stop())
  }, [token])

  function stopCamera() {
    cameraStreamRef.current?.getTracks().forEach(track => track.stop())
    cameraStreamRef.current = null
    setCameraOpen(false)
  }

  function addAttachmentFiles(files) {
    const next = [...attachments]
    const allowed = new Map([['.jpg', 'image/jpeg'], ['.jpeg', 'image/jpeg'], ['.png', 'image/png'], ['.webp', 'image/webp'], ['.pdf', 'application/pdf']])
    for (const file of Array.from(files || [])) {
      const extension = `.${file.name.split('.').pop().toLowerCase()}`
      if (!allowed.has(extension) || allowed.get(extension) !== file.type) { setError('Supported attachments: JPEG, PNG, WEBP images, or PDF documents.'); continue }
      if (file.size > 1536 * 1024) { setError('Each attachment must be 1.5 MB or smaller.'); continue }
      if (next.length >= 2 || next.reduce((total, item) => total + item.file.size, 0) + file.size > 3 * 1024 * 1024) { setError('Attach up to 2 files, with a combined size of 3 MB or less.'); continue }
      const previewUrl = URL.createObjectURL(file)
      attachmentUrlsRef.current.add(previewUrl)
      next.push({ file, previewUrl })
      setError('')
    }
    setAttachments(next)
  }

  function removeAttachment(index) {
    const removed = attachments[index]
    if (removed) {
      URL.revokeObjectURL(removed.previewUrl)
      attachmentUrlsRef.current.delete(removed.previewUrl)
    }
    setAttachments(current => current.filter((_, itemIndex) => itemIndex !== index))
  }

  async function openCamera() {
    if (!navigator.mediaDevices?.getUserMedia) {
      setError('Live camera capture is unavailable here. Use the device camera / photo file picker as a fallback.')
      cameraFallbackInputRef.current?.click()
      return
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: 'environment' } }, audio: false })
      cameraStreamRef.current = stream
      setCameraOpen(true)
      window.setTimeout(() => { if (cameraVideoRef.current) cameraVideoRef.current.srcObject = stream }, 0)
      setError('')
    } catch (reason) {
      setError(reason?.name === 'NotAllowedError' ? 'Camera permission was denied. You can still choose a photo or use the device camera / photo button.' : 'The camera could not be opened. You can still choose a photo or use the device camera / photo button.')
    }
  }

  function captureCameraFrame() {
    const video = cameraVideoRef.current
    if (!video?.videoWidth || !video?.videoHeight) { setError('The camera is not ready yet. Try again in a moment.'); return }
    const canvas = document.createElement('canvas')
    canvas.width = video.videoWidth
    canvas.height = video.videoHeight
    canvas.getContext('2d')?.drawImage(video, 0, 0)
    canvas.toBlob(blob => {
      if (!blob) { setError('The camera image could not be captured.'); return }
      const file = new File([blob], `camera-${Date.now()}.jpg`, { type: 'image/jpeg' })
      addAttachmentFiles([file])
      stopCamera()
    }, 'image/jpeg', 0.88)
  }

  useEffect(() => { bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }) }, [messages, busy])

  useEffect(() => {
    const synthesis = typeof window !== 'undefined' ? window.speechSynthesis : null
    if (!synthesis) return undefined
    const refreshVoices = () => {
      const nextVoices = synthesis.getVoices()
      setVoices(nextVoices)
      if (nextVoices.length > 0) setVoicesReady(true)
    }
    refreshVoices()
    const readyFallback = window.setTimeout(() => setVoicesReady(true), 1200)
    if (typeof synthesis.addEventListener === 'function') {
      synthesis.addEventListener('voiceschanged', refreshVoices)
      return () => {
        window.clearTimeout(readyFallback)
        synthesis.removeEventListener('voiceschanged', refreshVoices)
      }
    }
    const previousHandler = synthesis.onvoiceschanged
    const handler = (event) => {
      if (typeof previousHandler === 'function') previousHandler.call(synthesis, event)
      refreshVoices()
    }
    synthesis.onvoiceschanged = handler
    return () => {
      window.clearTimeout(readyFallback)
      if (synthesis.onvoiceschanged === handler) synthesis.onvoiceschanged = previousHandler || null
    }
  }, [])

  useEffect(() => () => {
    const recognition = recognitionRef.current
    if (recognition) {
      recognition.onresult = null
      recognition.onerror = null
      recognition.onend = null
      try { recognition.abort() } catch { /* The browser may have already ended the session. */ }
      recognitionRef.current = null
    }
    if (typeof window !== 'undefined' && window.speechSynthesis) window.speechSynthesis.cancel()
    utteranceRef.current = null
  }, [token])

  useEffect(() => {
    setSpeakableResponseIds(new Set())
  }, [token])

  function stopSpeech() {
    if (speechSynthesisAvailable) window.speechSynthesis.cancel()
    utteranceRef.current = null
    setSpeakingIndex(null)
  }

  function stopListening(languageChanged = false) {
    const recognition = recognitionRef.current
    if (!recognition) return
    recognitionStopRequestedRef.current = true
    setStopping(true)
    setTranscriptPreview('')
    if (languageChanged) setSpeechInputMessage('Listening stopped because the response language changed.')
    try {
      recognition.stop()
    } catch {
      recognitionRef.current = null
      setListening(false)
      setStopping(false)
    }
  }

  function cancelListening(languageChanged = false) {
    const recognition = recognitionRef.current
    if (!recognition) return
    recognitionStopRequestedRef.current = true
    setStopping(true)
    setTranscriptPreview('')
    if (languageChanged) setSpeechInputMessage('Listening stopped because the response language changed.')
    recognition.onresult = null
    recognition.onerror = null
    try {
      recognition.abort()
    } catch {
      recognitionRef.current = null
      recognition.onend = null
      setListening(false)
      setStopping(false)
      recognitionStopRequestedRef.current = false
    }
  }

  function startListening() {
    if (!SpeechRecognitionApi) {
      setSpeechInputMessage('Microphone input is not supported in this browser. You can still type your question.')
      return
    }
    if (recognitionRef.current || busy) return
    setSpeechInputMessage('')
    setTranscriptPreview('')
    recognitionHadFinalRef.current = false
    recognitionErroredRef.current = false
    recognitionStopRequestedRef.current = false

    let recognition
    try {
      recognition = new SpeechRecognitionApi()
    } catch {
      setSpeechInputMessage('This browser could not start speech recognition. You can still type your question.')
      return
    }
    recognition.lang = speechLanguageTag(language)
    recognition.continuous = false
    recognition.interimResults = true
    recognition.onresult = (event) => {
      let finalTranscript = ''
      let partialTranscript = ''
      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        const result = event.results[index]
        const text = result?.[0]?.transcript || ''
        if (result.isFinal) finalTranscript += text
        else partialTranscript += text
      }
      setTranscriptPreview(partialTranscript.trim())
      if (finalTranscript.trim()) {
        recognitionHadFinalRef.current = true
        setInput((current) => appendTranscript(current, finalTranscript))
      }
    }
    recognition.onerror = (event) => {
      if (event.error === 'aborted' && recognitionStopRequestedRef.current) return
      recognitionErroredRef.current = true
      setSpeechInputMessage(recognitionErrorMessage(event.error))
    }
    recognition.onend = () => {
      if (recognitionRef.current === recognition) recognitionRef.current = null
      setListening(false)
      setStopping(false)
      setTranscriptPreview('')
      if (!recognitionHadFinalRef.current && !recognitionErroredRef.current && !recognitionStopRequestedRef.current) {
        setSpeechInputMessage('No speech was recognized. Try again or type your question.')
      }
      recognitionStopRequestedRef.current = false
    }
    recognitionRef.current = recognition
    setListening(true)
    try {
      recognition.start()
    } catch (reason) {
      recognitionRef.current = null
      recognition.onresult = null
      recognition.onerror = null
      recognition.onend = null
      setListening(false)
      setSpeechInputMessage(reason?.name === 'NotAllowedError'
        ? recognitionErrorMessage('not-allowed')
        : recognitionErrorMessage('start-failed'))
    }
  }

  function changeLanguage(event) {
    const nextLanguage = event.target.value
    if (recognitionRef.current) cancelListening(true)
    stopSpeech()
    setSpeechOutputMessage('')
    setLanguage(nextLanguage)
  }

  function speakResponse(message, index) {
    if (!speechSynthesisAvailable) {
      setSpeechOutputMessage('Speech playback is not supported in this browser. The written response is still available.')
      return
    }
    stopSpeech()
    const preferredTag = speechLanguageTag(language)
    if (!voicesReady) {
      setSpeechOutputMessage('Device voices are still loading. Try playback again in a moment.')
      return
    }
    const voice = selectSpeechVoice(voices, preferredTag)
    if (!voice) {
      setSpeechOutputMessage(`No ${language === 'kn' ? 'Kannada' : language === 'hi' ? 'Hindi' : 'English'} voice is available on this device. The written response is still available.`)
      return
    }
    const utterance = new window.SpeechSynthesisUtterance(message)
    utterance.lang = preferredTag
    utterance.voice = voice
    utterance.onstart = () => {
      if (utteranceRef.current === utterance) setSpeakingIndex(index)
    }
    utterance.onend = () => {
      if (utteranceRef.current === utterance) {
        utteranceRef.current = null
        setSpeakingIndex(null)
      }
    }
    utterance.onerror = (event) => {
      if (utteranceRef.current !== utterance || event.error === 'canceled' || event.error === 'interrupted') return
      utteranceRef.current = null
      setSpeakingIndex(null)
      setSpeechOutputMessage('This device could not play the response aloud. The written response is still available.')
    }
    utteranceRef.current = utterance
    setSpeechOutputMessage('')
    try {
      window.speechSynthesis.speak(utterance)
    } catch {
      if (utteranceRef.current === utterance) {
        utteranceRef.current = null
        setSpeakingIndex(null)
        setSpeechOutputMessage('This device could not play the response aloud. The written response is still available.')
      }
    }
  }

  function newChat() {
    cancelListening()
    stopSpeech()
    setSpeakableResponseIds(new Set())
    setSpeechInputMessage('')
    setSpeechOutputMessage('')
    onMessagesChange([{ role: 'assistant', content: ASSISTANT_WELCOME }])
    setInput('')
    setError('')
  }

  async function send(event) {
    event.preventDefault()
    const message = input.trim()
    if (!message || busy) return
    const history = messages.slice(1).slice(-12).map(({ role, content }) => ({ role, content }))
    cancelListening()
    onMessagesChange([...messages, { role: 'user', content: message }])
    setInput('')
    setError('')
    setBusy(true)
    setUploadProgress(attachments.length ? 0 : null)
    try {
      let data
      if (attachments.length) {
        const body = new FormData()
        body.append('message', message)
        body.append('history', JSON.stringify(history))
        body.append('language', language)
        attachments.forEach(item => body.append('attachments', item.file))
        data = await uploadRequest('/assistant/chat', { token, body, onProgress: setUploadProgress })
      } else {
        data = await apiRequest('/assistant/chat', { token, body: { message, history, language } })
      }
      const voiceId = `${Date.now()}-${++voiceSequenceRef.current}`
      setSpeakableResponseIds((current) => new Set([...current, voiceId]))
      onMessagesChange(current => [...(current || [...messages, { role: 'user', content: message }]), { role: 'assistant', content: data.reply, voiceId }])
      attachments.forEach(item => { URL.revokeObjectURL(item.previewUrl); attachmentUrlsRef.current.delete(item.previewUrl) })
      setAttachments([])
    } catch (reason) {
      setError(reason.message || 'The assistant could not respond. Please try again.')
      if (reason.status === 401 || reason.status === 403) onError(reason)
    } finally { setBusy(false); setUploadProgress(null) }
  }

  return <main className="page-wrap assistant-page">
    <section className="market-hero assistant-hero"><div><span className="eyebrow">AgriConnect AI · Agricultural guidance</span><h1>Ask a practical question.<br /><em>Plan your next step.</em></h1><p>General guidance for crop care, harvest handling, listings, and bids.</p></div><div className="assistant-mark">✳</div></section>
    <section className="assistant-panel panel" aria-label="Agricultural assistant chat">
      <div className="assistant-toolbar"><div><span className="eyebrow">Your chat</span><strong>Ask the assistant</strong></div><div className="assistant-controls"><label>Response language<select value={language} onChange={changeLanguage} disabled={busy}><option value="en">English</option><option value="kn">ಕನ್ನಡ · Kannada</option><option value="hi">हिन्दी · Hindi</option></select></label><button className="button button-outline" onClick={newChat} disabled={busy}>New chat</button></div></div>
      <div className="assistant-messages" aria-live="polite" aria-busy={busy}>
        {messages.map((message, index) => <div className={`chat-row chat-${message.role}`} key={`${index}-${message.role}`}><span className="chat-avatar">{message.role === 'user' ? 'You' : 'AI'}</span><div className="chat-bubble"><small>{message.role === 'user' ? 'You' : 'AgriConnect Assistant'}</small><p>{message.content}</p>{message.role === 'assistant' && message.voiceId && speakableResponseIds.has(message.voiceId) && <button className="speech-playback-button" type="button" onClick={() => speakingIndex === index ? (stopSpeech(), setSpeechOutputMessage('Speech playback stopped.')) : speakResponse(message.content, index)} aria-label={speakingIndex === index ? 'Stop speaking this response' : 'Listen to this assistant response'} disabled={!speechSynthesisAvailable}>{speakingIndex === index ? '■ Stop speaking' : '🔊 Listen'}</button>}</div></div>)}
        {busy && <div className="chat-row chat-assistant"><span className="chat-avatar">AI</span><div className="chat-bubble"><small>AgriConnect Assistant</small><p className="typing-indicator">{uploadProgress === null ? 'Thinking…' : uploadProgress < 100 ? `Uploading attachments… ${uploadProgress}%` : 'Upload complete · Processing with Gemini…'}</p></div></div>}
        <div ref={bottomRef} />
      </div>
      {messages.length === 1 && <div className="assistant-examples"><span className="eyebrow">Try asking</span><div>{ASSISTANT_EXAMPLES.map(question => <button key={question} onClick={() => setInput(question)} disabled={busy}>{question}</button>)}</div></div>}
      {error && <div className="inline-error assistant-error" role="alert">{error}</div>}
      {attachments.length > 0 && <div className="assistant-attachments" aria-label="Selected attachments">{attachments.map((item, index) => <div className="assistant-attachment" key={item.previewUrl}>{item.file.type.startsWith('image/') ? <img src={item.previewUrl} alt={`Preview of ${item.file.name}`} /> : <div className="assistant-pdf-preview" aria-hidden="true">PDF</div>}<div><strong>{item.file.name}</strong><small>{(item.file.size / 1024).toFixed(0)} KB</small></div><button className="button button-quiet" type="button" onClick={() => removeAttachment(index)} disabled={busy}>Remove</button></div>)}</div>}
      {cameraOpen && <div className="assistant-camera"><video ref={cameraVideoRef} autoPlay playsInline muted aria-label="Live camera preview" /><div><button className="button button-primary" type="button" onClick={captureCameraFrame}>Capture photo</button><button className="button button-outline" type="button" onClick={stopCamera}>Close camera</button></div></div>}
      <form className="assistant-compose" onSubmit={send}><label className="sr-only" htmlFor="assistant-message">Your question</label><textarea id="assistant-message" value={input} onChange={event => setInput(event.target.value)} maxLength="2000" rows="3" placeholder="Ask about a crop, harvest, listing, or bid…" disabled={busy} /><div className="assistant-compose-footer"><small>{input.length}/2000 · Avoid sharing passwords or private account details.</small><div className="assistant-compose-actions"><input ref={attachmentInputRef} className="sr-only" type="file" accept="image/jpeg,image/png,image/webp,application/pdf" multiple onChange={event => { addAttachmentFiles(event.target.files); event.target.value = '' }} /><input ref={cameraFallbackInputRef} className="sr-only" type="file" accept="image/*" capture="environment" onChange={event => { addAttachmentFiles(event.target.files); event.target.value = '' }} /><button className="button button-outline" type="button" onClick={() => attachmentInputRef.current?.click()} disabled={busy || attachments.length >= 2}>📎 Choose image / document</button><button className="button button-outline" type="button" onClick={openCamera} disabled={busy || attachments.length >= 2}>📷 Camera</button><button className="button button-outline" type="button" onClick={() => cameraFallbackInputRef.current?.click()} disabled={busy || attachments.length >= 2}>Use device camera / photo</button><button className={`button button-outline microphone-button ${listening ? 'microphone-listening' : ''}`} type="button" onClick={listening ? () => stopListening() : startListening} disabled={!SpeechRecognitionApi || busy || stopping} aria-pressed={listening} aria-label={listening ? 'Stop microphone listening' : SpeechRecognitionApi ? 'Start microphone listening' : 'Microphone input unsupported in this browser'} title={SpeechRecognitionApi ? (listening ? 'Stop listening' : `Speak in ${speechLanguageTag(language)}`) : 'Voice input is unsupported in this browser'}>{stopping ? 'Stopping…' : listening ? '■ Stop listening' : '🎙 Speak'}</button><button className="button button-primary" disabled={busy || !input.trim()}>{busy ? 'Getting guidance…' : 'Send question'} <span>→</span></button></div></div><small className="assistant-attachment-help">Up to 2 files, 1.5 MB each: JPEG, PNG, WEBP, or PDF. Files are sent securely for this request and are not kept on the server. If live camera access is unavailable, choose the device camera / photo option.</small>{listening && <div className="speech-status" role="status">{stopping ? 'Stopping microphone…' : `Listening in {speechLanguageTag(language)}…`} {!stopping && transcriptPreview && <span>Recognizing: “{transcriptPreview}”</span>}</div>}{speechInputMessage && <div className="inline-error speech-message" role="status">{speechInputMessage}</div>}{speechOutputMessage && <div className="speech-status" role="status">{speechOutputMessage}</div>}{!SpeechRecognitionApi && <div className="speech-status" role="status">Microphone input is not supported in this browser. Text chat remains available.</div>}{!speechSynthesisAvailable && <div className="speech-status" role="status">Speech playback is not supported in this browser. Text chat remains available.</div>}</form>
      <p className="assistant-disclaimer">General information only. Advice can vary by location and crop conditions. For serious disease or pesticide decisions, consult a qualified local agricultural expert. No live market, scheme, or weather data is connected.</p>
    </section>
  </main>
}

export default App
