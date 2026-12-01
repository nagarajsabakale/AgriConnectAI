import { useEffect, useState } from 'react'
import { API_BASE, apiRequest } from './api.js'
import './Profile.css'

export default function Profile({ token, role, onError, onUserChanged, onPasswordChanged, onNavigate }) {
  const [profile, setProfile] = useState(null)
  const [completion, setCompletion] = useState(null)
  const [photoUrl, setPhotoUrl] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [passwordMessage, setPasswordMessage] = useState('')

  async function load() {
    setLoading(true)
    setError('')
    try {
      const data = await apiRequest('/auth/profile', { token })
      setProfile(data.user)
      setCompletion(data.completion)
      onUserChanged(data.user)
      if (data.user.profile_photo_url) {
        const response = await fetch(`${API_BASE}${data.user.profile_photo_url}`, { headers: { Authorization: `Bearer ${token}` } })
        if (!response.ok) throw new Error('Profile photo could not be loaded.')
        const next = URL.createObjectURL(await response.blob())
        setPhotoUrl(current => { if (current) URL.revokeObjectURL(current); return next })
      } else {
        setPhotoUrl(current => { if (current) URL.revokeObjectURL(current); return '' })
      }
    } catch (reason) {
      setError(reason.message || 'Profile could not be loaded.')
      if (reason.status === 401 || reason.status === 403) onError(reason)
    } finally { setLoading(false) }
  }

  useEffect(() => {
    load()
  }, [token, role])

  useEffect(() => () => { if (photoUrl) URL.revokeObjectURL(photoUrl) }, [photoUrl])

  async function saveProfile(event) {
    event.preventDefault()
    setBusy('profile')
    setError('')
    setNotice('')
    const form = new FormData(event.currentTarget)
    try {
      const data = await apiRequest('/auth/profile', { token, method: 'PATCH', body: {
        full_name: form.get('full_name').trim(), email: form.get('email').trim(), phone: form.get('phone').trim(),
      } })
      setProfile(data.user)
      setCompletion(data.completion)
      onUserChanged(data.user)
      setNotice('Your profile details were saved.')
    } catch (reason) {
      setError(reason.message || 'Profile could not be saved.')
      if (reason.status === 401 || reason.status === 403) onError(reason)
    } finally { setBusy('') }
  }

  async function savePhoto(event) {
    event.preventDefault()
    const formElement = event.currentTarget
    const file = formElement.elements.photo.files[0]
    if (!file) { setError('Choose a photo first.'); return }
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) { setError('Choose a JPEG, PNG, or WEBP photo.'); return }
    if (file.size > 2 * 1024 * 1024) { setError('Profile photo must be 2 MB or smaller.'); return }
    const form = new FormData()
    form.append('photo', file)
    setBusy('photo')
    setError('')
    setNotice('')
    try {
      const data = await apiRequest('/auth/profile/photo', { token, method: 'POST', body: form })
      setProfile(data.user)
      setCompletion(data.completion)
      onUserChanged(data.user)
      await loadPhoto()
      formElement.reset()
      setNotice('Profile photo updated.')
    } catch (reason) {
      setError(reason.message || 'Profile photo could not be updated.')
      if (reason.status === 401 || reason.status === 403) onError(reason)
    } finally { setBusy('') }
  }

  async function loadPhoto() {
    const response = await fetch(`${API_BASE}/auth/profile/photo`, { headers: { Authorization: `Bearer ${token}` } })
    if (!response.ok) return
    const next = URL.createObjectURL(await response.blob())
    setPhotoUrl(current => { if (current) URL.revokeObjectURL(current); return next })
  }

  async function removePhoto() {
    setBusy('photo')
    setError('')
    try {
      const data = await apiRequest('/auth/profile/photo', { token, method: 'DELETE' })
      setProfile(data.user)
      setCompletion(data.completion)
      onUserChanged(data.user)
      setPhotoUrl(current => { if (current) URL.revokeObjectURL(current); return '' })
      setNotice('Profile photo removed.')
    } catch (reason) { setError(reason.message || 'Profile photo could not be removed.') }
    finally { setBusy('') }
  }

  async function changePassword(event) {
    event.preventDefault()
    const formElement = event.currentTarget
    const form = new FormData(formElement)
    if (form.get('new_password') !== form.get('confirm_password')) {
      setPasswordMessage('New passwords do not match.')
      return
    }
    setBusy('password')
    setPasswordMessage('')
    setError('')
    try {
      const result = await apiRequest('/auth/password/change', { token, body: {
        current_password: form.get('current_password'), new_password: form.get('new_password'),
      } })
      setPasswordMessage(result.message || 'Password changed. Sign in again.')
      formElement.reset()
      window.setTimeout(onPasswordChanged, 700)
    } catch (reason) {
      setPasswordMessage(reason.message || 'Password could not be changed.')
      if (reason.status === 401 || reason.status === 403) onError(reason)
    } finally { setBusy('') }
  }

  if (loading && !profile) return <main className="page-wrap profile-workspace"><section className="profile-panel panel">Loading your profile…</section></main>

  return <main className="page-wrap profile-workspace">
    <section className="market-hero profile-hero"><div><span className="eyebrow">Account management · {role.toLowerCase()}</span><h1>Your profile,<br /><em>kept up to date.</em></h1><p>Manage your personal details, profile photo, and account security.</p></div><div className="profile-progress" aria-label={`Profile ${completion?.percentage ?? 0}% complete`}><strong>{completion?.percentage ?? 0}%</strong><span>complete</span></div></section>
    {error && <div className="inline-error" role="alert">{error}</div>}{notice && <div className="payment-notice" role="status">{notice}</div>}
    {completion && <section className="profile-panel panel"><div className="profile-section-title"><div><span className="eyebrow">Profile checklist</span><h2>Complete your profile</h2></div><strong>{completion.completed_items} of {completion.total_items} items</strong></div><div className="profile-progress-track"><span style={{ width: `${completion.percentage}%` }} /></div><ul className="completion-list">{completion.items.map(item => <li key={item.key} className={item.complete ? 'completion-done' : ''}><span aria-hidden="true">{item.complete ? '✓' : '○'}</span>{item.label}{item.key === 'payment_setup' && !item.complete && <button className="text-button" onClick={() => onNavigate('payments')}>Open payment setup</button>}</li>)}</ul>{role === 'FARMER' && <p className="profile-helper">A farmer payment setup counts only after an administrator approves the mapping and confirms ownership. Submitting a reference alone does not count.</p>}</section>}
    <div className="profile-grid">
      <section className="profile-panel panel"><div className="profile-section-title"><div><span className="eyebrow">Personal details</span><h2>Contact information</h2></div></div><form className="profile-form" onSubmit={saveProfile}>
        <label>Full name<input name="full_name" required minLength="1" maxLength="120" value={profile?.full_name || ''} onChange={event => setProfile(current => ({ ...current, full_name: event.target.value }))} autoComplete="name" /></label>
        <label>Email address<input name="email" type="email" required maxLength="254" value={profile?.email || ''} onChange={event => setProfile(current => ({ ...current, email: event.target.value }))} autoComplete="email" /></label>
        <label>Mobile number<input name="phone" type="tel" inputMode="numeric" pattern="[0-9]{10}" minLength="10" maxLength="10" required value={profile?.phone || ''} onChange={event => setProfile(current => ({ ...current, phone: event.target.value }))} autoComplete="tel" /><small>Enter exactly 10 digits.</small></label>
        <button className="button button-primary" disabled={busy === 'profile'}>{busy === 'profile' ? 'Saving…' : 'Save profile'}</button>
      </form></section>

      <section className="profile-panel panel"><div className="profile-section-title"><div><span className="eyebrow">Profile photo</span><h2>Photo and visibility</h2></div></div><div className="profile-photo-row"><div className="profile-photo-frame">{photoUrl ? <img src={photoUrl} alt="Your profile" /> : <span>{profile?.full_name?.slice(0, 1).toUpperCase() || '?'}</span>}</div><p>Upload a JPEG, PNG, or WEBP image up to 2 MB. The server re-encodes it and removes embedded photo metadata.</p></div><form className="profile-photo-form" onSubmit={savePhoto}><label htmlFor="profile-photo">Choose a photo</label><input id="profile-photo" name="photo" type="file" accept="image/jpeg,image/png,image/webp" required /><button className="button button-outline" disabled={busy === 'photo'}>{busy === 'photo' ? 'Uploading…' : profile?.profile_photo_url ? 'Change photo' : 'Upload photo'}</button></form>{profile?.profile_photo_url && <button className="text-button" onClick={removePhoto} disabled={busy === 'photo'}>Remove photo</button>}</section>

      <section className="profile-panel panel"><div className="profile-section-title"><div><span className="eyebrow">Account security</span><h2>Change password</h2></div></div><form className="profile-form" onSubmit={changePassword}><label>Current password<input type="password" name="current_password" autoComplete="current-password" required /></label><label>New password<input type="password" name="new_password" autoComplete="new-password" minLength="12" required /><small>At least 12 characters, including uppercase, lowercase, and a number.</small></label><label>Confirm new password<input type="password" name="confirm_password" autoComplete="new-password" minLength="12" required /></label><button className="button button-primary" disabled={busy === 'password'}>{busy === 'password' ? 'Updating…' : 'Change password'}</button>{passwordMessage && <p className="profile-helper" role="status">{passwordMessage}</p>}</form><p className="profile-helper">Changing your password signs out all active sessions. Sign in again using your new password.</p></section>
    </div>
  </main>
}
