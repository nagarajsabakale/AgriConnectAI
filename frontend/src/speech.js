export const SPEECH_LANGUAGE_TAGS = Object.freeze({
  en: 'en-IN',
  kn: 'kn-IN',
  hi: 'hi-IN',
})

export function speechLanguageTag(language) {
  return SPEECH_LANGUAGE_TAGS[language] || SPEECH_LANGUAGE_TAGS.en
}

export function appendTranscript(currentText, transcript) {
  const existing = String(currentText || '')
  const recognized = String(transcript || '').trim()
  if (!recognized) return existing
  if (!existing) return recognized
  return `${existing}${/\s$/.test(existing) ? '' : ' '}${recognized}`
}

export function selectSpeechVoice(voices, languageTag) {
  const normalizedTag = String(languageTag || '').toLowerCase()
  const available = Array.isArray(voices) ? voices : []
  return available.find((voice) => String(voice.lang || '').toLowerCase() === normalizedTag)
    || available.find((voice) => String(voice.lang || '').toLowerCase().startsWith(`${normalizedTag.split('-')[0]}-`))
    || available.find((voice) => String(voice.lang || '').toLowerCase() === normalizedTag.split('-')[0])
    || null
}

export function recognitionErrorMessage(error) {
  const messages = {
    'not-allowed': 'Microphone access was denied. Allow microphone access in your browser settings and try again.',
    'service-not-allowed': 'The browser speech recognition service is unavailable or blocked.',
    'audio-capture': 'No microphone was found. Connect a microphone and try again.',
    network: 'Speech recognition needs a network connection or its recognition service is unavailable.',
    'no-speech': 'No speech was detected. Try speaking a little closer to the microphone.',
    aborted: 'Listening was cancelled.',
  }
  return messages[error] || 'Speech recognition could not start. You can still type your question.'
}
