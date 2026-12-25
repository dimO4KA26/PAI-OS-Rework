import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { motion } from 'framer-motion'
import {
  FileImage,
  Link2,
  LoaderCircle,
  Mic,
  NotebookPen,
  Square,
  Type,
  Upload,
} from 'lucide-react'
import { api } from '../api/endpoints'
import { useInvalidateCaptureQueries } from '../api/queries'
import { triggerHaptic } from '../api/telegram'
import { useToast } from '../context/useToast'
import {
  formatFileSize,
  getCaptureErrorMessage,
  validateCaptureLink,
  validateUploadFile,
} from '../lib/capture'
import { cn } from '../lib/cn'
import { BottomSheet } from './BottomSheet'

type CaptureMode = 'text' | 'link' | 'photo' | 'voice'
type TextKind = 'task' | 'note'
type LinkKind = 'link' | 'video'

interface CaptureSheetProps {
  open: boolean
  onClose: () => void
}

const MODES: ReadonlyArray<{ id: CaptureMode; label: string; icon: typeof Type }> = [
  { id: 'text', label: 'Текст', icon: Type },
  { id: 'link', label: 'Ссылка', icon: Link2 },
  { id: 'photo', label: 'Фото', icon: FileImage },
  { id: 'voice', label: 'Голос', icon: Mic },
]

function audioFile(blob: Blob): File {
  const mime = blob.type.split(';', 1)[0].toLowerCase()
  const extensions: Record<string, string> = {
    'audio/ogg': '.ogg',
    'audio/mpeg': '.mp3',
    'audio/mp4': '.m4a',
    'audio/x-m4a': '.m4a',
    'audio/wav': '.wav',
    'audio/x-wav': '.wav',
    'audio/webm': '.webm',
    'audio/aac': '.aac',
    'audio/opus': '.opus',
  }
  return new File([blob], `voice${extensions[mime] ?? '.webm'}`, { type: blob.type })
}

function formatRecordingTime(seconds: number): string {
  const minutes = Math.floor(seconds / 60)
  const rest = seconds % 60
  return `${String(minutes).padStart(2, '0')}:${String(rest).padStart(2, '0')}`
}

export function CaptureSheet({ open, onClose }: CaptureSheetProps) {
  const [mode, setMode] = useState<CaptureMode>('text')
  const [textKind, setTextKind] = useState<TextKind>('task')
  const [linkKind, setLinkKind] = useState<LinkKind>('link')
  const [text, setText] = useState('')
  const [link, setLink] = useState('')
  const [caption, setCaption] = useState('')
  const [photo, setPhoto] = useState<File | null>(null)
  const [audio, setAudio] = useState<Blob | null>(null)
  const [recording, setRecording] = useState(false)
  const [recordSeconds, setRecordSeconds] = useState(0)
  const [formError, setFormError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const recorderRef = useRef<MediaRecorder | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const chunksRef = useRef<Blob[]>([])
  const invalidateCaptureQueries = useInvalidateCaptureQueries()
  const { showToast } = useToast()

  const releaseRecorder = useCallback(() => {
    const recorder = recorderRef.current
    if (recorder && recorder.state !== 'inactive') {
      recorder.onstop = null
      recorder.stop()
    }
    recorderRef.current = null
    streamRef.current?.getTracks().forEach((track) => track.stop())
    streamRef.current = null
    chunksRef.current = []
  }, [])

  const cancelRecording = useCallback(() => {
    releaseRecorder()
    setRecording(false)
    setRecordSeconds(0)
    setAudio(null)
  }, [releaseRecorder])

  useEffect(() => {
    if (open) return
    releaseRecorder()
    setMode('text')
    setTextKind('task')
    setLinkKind('link')
    setText('')
    setLink('')
    setCaption('')
    setPhoto(null)
    setAudio(null)
    setRecording(false)
    setRecordSeconds(0)
    setFormError(null)
    setSubmitting(false)
    if (fileInputRef.current) fileInputRef.current.value = ''
  }, [open, releaseRecorder])

  useEffect(() => {
    return () => releaseRecorder()
  }, [releaseRecorder])

  useEffect(() => {
    if (!recording) return
    const timer = window.setInterval(() => setRecordSeconds((value) => value + 1), 1000)
    return () => window.clearInterval(timer)
  }, [recording])

  const requestClose = () => {
    if (!submitting) onClose()
  }

  const selectMode = (nextMode: CaptureMode) => {
    if (submitting || nextMode === mode) return
    if (mode === 'voice') cancelRecording()
    setMode(nextMode)
    setCaption('')
    setFormError(null)
  }

  const startRecording = async () => {
    setFormError(null)
    setAudio(null)
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setFormError('Браузер не поддерживает запись голоса. Откройте Mini App в современном Telegram.')
      return
    }
    releaseRecorder()
    let stream: MediaStream | null = null
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const candidates = ['audio/webm;codecs=opus', 'audio/ogg;codecs=opus', 'audio/mp4']
      const mimeType = candidates.find((candidate) => MediaRecorder.isTypeSupported(candidate))
      const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined)
      streamRef.current = stream
      recorderRef.current = recorder
      chunksRef.current = []
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) chunksRef.current.push(event.data)
      }
      recorder.onstop = () => {
        const type = recorder.mimeType || mimeType || 'audio/webm'
        const blob = new Blob(chunksRef.current, { type })
        stream?.getTracks().forEach((track) => track.stop())
        if (streamRef.current === stream) streamRef.current = null
        if (recorderRef.current === recorder) recorderRef.current = null
        chunksRef.current = []
        setRecording(false)
        if (blob.size > 0) setAudio(blob)
        else setFormError('Не удалось записать голос. Попробуйте ещё раз')
      }
      recorder.start()
      setRecordSeconds(0)
      setRecording(true)
      triggerHaptic('light')
    } catch {
      stream?.getTracks().forEach((track) => track.stop())
      streamRef.current = null
      recorderRef.current = null
      setRecording(false)
      setFormError('Не удалось получить доступ к микрофону. Разрешите запись в настройках Telegram.')
    }
  }

  const stopRecording = () => {
    const recorder = recorderRef.current
    if (recorder && recorder.state !== 'inactive') recorder.stop()
    else {
      releaseRecorder()
      setRecording(false)
    }
  }

  const handlePhotoChange = (file: File | null) => {
    setFormError(null)
    const error = validateUploadFile('photo', file)
    if (error) {
      setPhoto(null)
      setFormError(error)
      if (fileInputRef.current) fileInputRef.current.value = ''
      return
    }
    setPhoto(file)
  }

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    if (submitting) return
    setSubmitting(true)
    setFormError(null)

    try {
      let error: string | null = null
      let successMessage = 'Запись сохранена'

      if (mode === 'text') {
        const cleaned = text.trim()
        if (!cleaned) error = 'Введите текст'
        else if (textKind === 'task' && cleaned.length > 512) {
          error = 'Название задачи не должно быть длиннее 512 символов'
        }
        if (!error) {
          if (textKind === 'task') {
            await api.createTask({ title: cleaned, due_source: 'manual' })
            successMessage = 'Задача добавлена в «Чем заняться»'
          } else {
            await api.createCapture({ source: 'text', text: cleaned })
            successMessage = 'Заметка отправлена на обработку'
          }
        }
      } else if (mode === 'link') {
        error = validateCaptureLink(link, linkKind)
        if (!error) {
          await api.createCapture({
            source: linkKind,
            url: link.trim(),
            text: caption.trim() || null,
          })
          successMessage = linkKind === 'video' ? 'Видео отправлено на обработку' : 'Ссылка сохранена'
        }
      } else {
        const file = mode === 'photo' ? photo : audio ? audioFile(audio) : null
        error = validateUploadFile(mode, file)
        if (!error && file) {
          await api.uploadCapture(mode, file, caption)
          successMessage = mode === 'photo' ? 'Фото отправлено на обработку' : 'Голос отправлен на транскрипцию'
        }
      }

      if (error) {
        setFormError(error)
        triggerHaptic('error')
        return
      }

      await invalidateCaptureQueries()
      triggerHaptic('success')
      showToast({ message: successMessage, variant: 'success' })
      onClose()
    } catch (cause) {
      setFormError(getCaptureErrorMessage(cause))
      triggerHaptic('error')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <BottomSheet
      open={open}
      onClose={requestClose}
      title="Быстрое добавление"
      description="Запись отправится на реальный backend"
    >
      <div
        role="tablist"
        aria-label="Режим быстрого добавления"
        className="grid grid-cols-4 gap-1 rounded-2xl border border-[#232832] bg-[#0D0F12] p-1"
      >
        {MODES.map((item) => {
          const Icon = item.icon
          const active = mode === item.id
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={active}
              disabled={submitting}
              onClick={() => selectMode(item.id)}
              className={cn(
                'relative flex items-center justify-center gap-1.5 rounded-xl px-1 py-2.5 text-xs font-medium transition-colors',
                active ? 'text-[#0D0F12]' : 'text-[#9CA3AF] hover:text-[#F3F4F6]',
              )}
            >
              {active && (
                <motion.span
                  layoutId="capture-mode-indicator"
                  transition={{ type: 'spring', stiffness: 420, damping: 34 }}
                  className="absolute inset-0 rounded-xl bg-[#34D399]"
                />
              )}
              <Icon className="relative z-10 h-3.5 w-3.5" />
              <span className="relative z-10">{item.label}</span>
            </button>
          )
        })}
      </div>

      <form onSubmit={(event) => void handleSubmit(event)} className="mt-4 space-y-4">
        {mode === 'text' && (
          <div className="space-y-3">
            <div className="flex gap-2">
              <ChoiceButton
                active={textKind === 'task'}
                label="Задача"
                icon={NotebookPen}
                onClick={() => setTextKind('task')}
              />
              <ChoiceButton
                active={textKind === 'note'}
                label="Заметка"
                icon={Type}
                onClick={() => setTextKind('note')}
              />
            </div>
            <label className="block text-xs font-medium text-[#9CA3AF]" htmlFor="capture-text">
              {textKind === 'task' ? 'Что нужно сделать?' : 'Текст заметки'}
            </label>
            <textarea
              id="capture-text"
              value={text}
              maxLength={textKind === 'task' ? 512 : 20_000}
              disabled={submitting}
              onChange={(event) => {
                setText(event.target.value)
                setFormError(null)
              }}
              placeholder={textKind === 'task' ? 'Например, подготовить отчёт' : 'Запишите мысль или идею…'}
              rows={4}
              className="w-full resize-none rounded-2xl border border-[#232832] bg-[#0D0F12] px-3.5 py-3 text-sm leading-relaxed text-[#F3F4F6] placeholder-[#9CA3AF] focus:border-[#34D399]"
            />
          </div>
        )}

        {mode === 'link' && (
          <div className="space-y-3">
            <div className="flex gap-2">
              <ChoiceButton
                active={linkKind === 'link'}
                label="Обычная ссылка"
                icon={Link2}
                onClick={() => setLinkKind('link')}
              />
              <ChoiceButton
                active={linkKind === 'video'}
                label="Видео"
                icon={Type}
                onClick={() => setLinkKind('video')}
              />
            </div>
            <label className="block text-xs font-medium text-[#9CA3AF]" htmlFor="capture-link">
              Ссылка
            </label>
            <input
              id="capture-link"
              type="url"
              inputMode="url"
              value={link}
              maxLength={2048}
              disabled={submitting}
              onChange={(event) => {
                setLink(event.target.value)
                setFormError(null)
              }}
              placeholder="https://…"
              className="w-full rounded-2xl border border-[#232832] bg-[#0D0F12] px-3.5 py-3 text-sm text-[#F3F4F6] placeholder-[#9CA3AF] focus:border-[#34D399]"
            />
            <label className="block text-xs font-medium text-[#9CA3AF]" htmlFor="capture-link-caption">
              Комментарий (необязательно)
            </label>
            <textarea
              id="capture-link-caption"
              value={caption}
              maxLength={20_000}
              disabled={submitting}
              onChange={(event) => setCaption(event.target.value)}
              placeholder="Почему сохраняете эту ссылку?"
              rows={2}
              className="w-full resize-none rounded-2xl border border-[#232832] bg-[#0D0F12] px-3.5 py-3 text-sm text-[#F3F4F6] placeholder-[#9CA3AF] focus:border-[#34D399]"
            />
          </div>
        )}

        {mode === 'photo' && (
          <div className="space-y-3">
            <input
              ref={fileInputRef}
              type="file"
              accept="image/jpeg,image/png,image/webp,image/gif,image/heic,image/heif"
              disabled={submitting}
              onChange={(event) => handlePhotoChange(event.target.files?.[0] ?? null)}
              className="w-full rounded-2xl border border-[#232832] bg-[#0D0F12] px-3 py-3 text-xs text-[#9CA3AF] file:mr-3 file:rounded-xl file:border-0 file:bg-[#34D399]/15 file:px-3 file:py-2 file:text-xs file:font-semibold file:text-[#34D399]"
            />
            {photo && (
              <div className="flex items-center gap-3 rounded-2xl border border-[#34D399]/25 bg-[#34D399]/8 p-3">
                <FileImage className="h-5 w-5 shrink-0 text-[#34D399]" />
                <div className="min-w-0">
                  <p className="truncate text-xs font-medium text-[#F3F4F6]">{photo.name}</p>
                  <p className="num mt-0.5 text-[11px] text-[#9CA3AF]">{formatFileSize(photo.size)}</p>
                </div>
              </div>
            )}
            <CaptionInput
              id="capture-photo-caption"
              value={caption}
              disabled={submitting}
              onChange={setCaption}
            />
          </div>
        )}

        {mode === 'voice' && (
          <div className="space-y-3">
            <div className="rounded-2xl border border-[#232832] bg-[#0D0F12] p-4 text-center">
              <span className={cn('mx-auto flex h-12 w-12 items-center justify-center rounded-2xl', recording ? 'bg-[#F87171]/15 text-[#F87171]' : 'bg-[#34D399]/12 text-[#34D399]')}>
                <Mic className={cn('h-5 w-5', recording && 'animate-pulse')} />
              </span>
              <p className="mt-3 text-sm font-semibold text-[#F3F4F6]">
                {recording ? 'Идёт запись…' : audio ? 'Голос готов к отправке' : 'Запишите голос'
                }
              </p>
              <p className="num mt-1 text-xs text-[#9CA3AF]">
                {recording || audio ? formatRecordingTime(recordSeconds) : 'Микрофон используется только после вашего нажатия'}
              </p>
              <button
                type="button"
                disabled={submitting}
                onClick={() => {
                  if (recording) stopRecording()
                  else if (audio) cancelRecording()
                  else void startRecording()
                }}
                className={cn(
                  'mt-4 inline-flex items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-xs font-semibold transition-colors disabled:opacity-50',
                  recording
                    ? 'bg-[#F87171]/15 text-[#F87171]'
                    : 'bg-[#34D399]/15 text-[#34D399] hover:bg-[#34D399]/25',
                )}
              >
                {recording ? <Square className="h-3.5 w-3.5" /> : audio ? <Upload className="h-3.5 w-3.5" /> : <Mic className="h-3.5 w-3.5" />}
                {recording ? 'Остановить' : audio ? 'Перезаписать' : 'Начать запись'}
              </button>
            </div>
            <CaptionInput
              id="capture-voice-caption"
              value={caption}
              disabled={submitting}
              onChange={setCaption}
            />
          </div>
        )}

        {formError && (
          <p role="alert" className="rounded-xl border border-[#F87171]/25 bg-[#F87171]/8 px-3 py-2.5 text-xs leading-relaxed text-[#F87171]">
            {formError}
          </p>
        )}

        <button
          type="submit"
          disabled={submitting}
          className="flex w-full items-center justify-center gap-2 rounded-2xl bg-[#34D399] px-4 py-3.5 text-sm font-bold text-[#0D0F12] transition-transform hover:bg-[#4ADE80] active:scale-[0.99] disabled:opacity-50"
        >
          {submitting ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
          {submitting ? 'Сохраняем…' : mode === 'text' && textKind === 'task' ? 'Добавить задачу' : 'Сохранить'}
        </button>
      </form>
    </BottomSheet>
  )
}

function ChoiceButton({
  active,
  label,
  icon: Icon,
  onClick,
}: {
  active: boolean
  label: string
  icon: typeof Type
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        'inline-flex items-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-medium transition-colors',
        active
          ? 'border-[#34D399]/55 bg-[#34D399]/12 text-[#34D399]'
          : 'border-[#232832] bg-[#0D0F12] text-[#9CA3AF] hover:text-[#F3F4F6]',
      )}
    >
      <Icon className="h-3.5 w-3.5" />
      {label}
    </button>
  )
}

function CaptionInput({
  id,
  value,
  disabled,
  onChange,
}: {
  id: string
  value: string
  disabled: boolean
  onChange: (value: string) => void
}) {
  return (
    <div>
      <label className="block text-xs font-medium text-[#9CA3AF]" htmlFor={id}>
        Комментарий (необязательно)
      </label>
      <textarea
        id={id}
        value={value}
        maxLength={20_000}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        placeholder="Добавьте контекст…"
        rows={2}
        className="mt-1.5 w-full resize-none rounded-2xl border border-[#232832] bg-[#0D0F12] px-3.5 py-3 text-sm text-[#F3F4F6] placeholder-[#9CA3AF] focus:border-[#34D399]"
      />
    </div>
  )
}
