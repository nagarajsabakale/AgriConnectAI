import test from 'node:test'
import assert from 'node:assert/strict'

import {
  appendTranscript,
  recognitionErrorMessage,
  selectSpeechVoice,
  speechLanguageTag,
} from '../src/speech.js'

test('maps supported assistant languages to Indian BCP-47 tags', () => {
  assert.equal(speechLanguageTag('en'), 'en-IN')
  assert.equal(speechLanguageTag('kn'), 'kn-IN')
  assert.equal(speechLanguageTag('hi'), 'hi-IN')
  assert.equal(speechLanguageTag('unsupported'), 'en-IN')
})

test('appends recognized speech without discarding or merging typed text', () => {
  assert.equal(appendTranscript('What is the price?', 'tomato today'), 'What is the price? tomato today')
  assert.equal(appendTranscript('A typed question  ', 'a spoken addition'), 'A typed question  a spoken addition')
  assert.equal(appendTranscript('', '  spoken question  '), 'spoken question')
  assert.equal(appendTranscript('Keep this', '  '), 'Keep this')
})

test('prefers an exact voice, then a same-language voice, and never an unrelated voice', () => {
  const voices = [
    { name: 'Hindi fallback', lang: 'hi-IN' },
    { name: 'English Australia', lang: 'en-AU' },
    { name: 'English India', lang: 'en-IN' },
  ]
  assert.equal(selectSpeechVoice(voices, 'en-IN').name, 'English India')
  assert.equal(selectSpeechVoice(voices, 'en-GB').name, 'English Australia')
  assert.equal(selectSpeechVoice(voices, 'kn-IN'), null)
})

test('recognition errors produce concise fallback messages', () => {
  assert.match(recognitionErrorMessage('not-allowed'), /Microphone access was denied/)
  assert.match(recognitionErrorMessage('network'), /network connection/)
  assert.match(recognitionErrorMessage('start-failed'), /still type/)
})
