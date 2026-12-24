/** Browser Web Speech API helpers (free, zero backend changes, no auto-submit). */
export type VoiceLang = 'en-IN' | 'hi-IN'

type RecognitionInstance = {
  lang: string
  interimResults: boolean
  maxAlternatives: number
  continuous: boolean
  onresult: ((ev: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null
  onerror: ((ev: { error?: string }) => void) | null
  onend: (() => void) | null
  start: () => void
  stop: () => void
  abort: () => void
}

type RecognitionCtor = new () => RecognitionInstance

function recognitionCtor(): RecognitionCtor | null {
  if (typeof window === 'undefined') return null
  const w = window as unknown as { SpeechRecognition?: RecognitionCtor; webkitSpeechRecognition?: RecognitionCtor }
  return w.SpeechRecognition || w.webkitSpeechRecognition || null
}

export const supportsSpeechInput = (): boolean => recognitionCtor() !== null
export const supportsSpeechOutput = (): boolean =>
  typeof window !== 'undefined' && 'speechSynthesis' in window && typeof SpeechSynthesisUtterance !== 'undefined'

export function voiceErrorMessage(code?: string): string {
  switch (code) {
    case 'not-allowed':
    case 'service-not-allowed':
      return 'Microphone permission denied. Allow mic access in your browser settings to use voice input.'
    case 'no-speech':
      return 'No speech detected. Try speaking again or type your message.'
    case 'audio-capture':
      return 'No microphone found. Check your audio device.'
    case 'network':
      return 'Speech recognition network error. Try again or type your message.'
    case 'aborted':
      return ''
    default:
      return 'Voice input could not complete. Please type your message instead.'
  }
}

export function startRecognition(
  lang: VoiceLang,
  onTranscript: (text: string) => void,
  onError: (message: string) => void,
  onEnd: () => void,
): RecognitionInstance | null {
  const Ctor = recognitionCtor()
  if (!Ctor) {
    onError('Voice input is not supported in this browser. Try Chrome or Edge, or type your message.')
    return null
  }
  const rec = new Ctor()
  rec.lang = lang
  rec.interimResults = false
  rec.maxAlternatives = 1
  rec.continuous = false
  rec.onresult = ev => {
    const transcript = ev.results?.[0]?.[0]?.transcript?.trim() || ''
    if (transcript) onTranscript(transcript)
  }
  rec.onerror = ev => {
    const msg = voiceErrorMessage(ev?.error)
    if (msg) onError(msg)
  }
  rec.onend = onEnd
  try {
    rec.start()
    return rec
  } catch {
    onError('Could not start microphone. Please try again.')
    return null
  }
}

export function stopSpeaking(): void {
  if (supportsSpeechOutput()) window.speechSynthesis.cancel()
}

export function speakText(text: string, lang: VoiceLang): boolean {
  if (!supportsSpeechOutput() || !text.trim()) return false
  window.speechSynthesis.cancel()
  const utter = new SpeechSynthesisUtterance(text.replace(/[\r\n]+/g, ' ').trim())
  utter.lang = lang
  utter.rate = 1
  const voices = window.speechSynthesis.getVoices()
  const match = voices.find(v => v.lang.toLowerCase() === lang.toLowerCase())
    || voices.find(v => v.lang.toLowerCase().startsWith(lang.slice(0, 2)))
  if (match) utter.voice = match
  window.speechSynthesis.speak(utter)
  return true
}
