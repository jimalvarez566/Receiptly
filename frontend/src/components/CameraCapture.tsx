import { useEffect, useRef, useState } from 'react'

interface Props {
  onPhoto: (file: File) => void
  onClose: () => void
}

/** Live webcam view with take, retake and use, for devices without a camera app. */
export function CameraCapture({ onPhoto, onClose }: Props) {
  const videoRef = useRef<HTMLVideoElement>(null)
  const [stream, setStream] = useState<MediaStream | null>(null)
  const [photo, setPhoto] = useState<{ file: File; url: string } | null>(null)
  const [error, setError] = useState<string | null>(null)

  // Ask for the camera while this is on screen, and turn it off when it isn't.
  useEffect(() => {
    let closed = false
    let opened: MediaStream | null = null
    navigator.mediaDevices
      .getUserMedia({
        video: { facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1080 } },
      })
      .then((s) => {
        opened = s
        if (closed) s.getTracks().forEach((t) => t.stop())
        else setStream(s)
      })
      .catch((err: DOMException) => {
        if (closed) return
        setError(
          err.name === 'NotAllowedError'
            ? 'Camera access was blocked. Allow it in your browser’s site settings, then try again.'
            : err.name === 'NotFoundError'
              ? 'No camera was found on this device.'
              : 'The camera could not be started. Another app may be using it.',
        )
      })
    return () => {
      closed = true
      opened?.getTracks().forEach((t) => t.stop())
    }
  }, [])

  useEffect(() => {
    if (videoRef.current) videoRef.current.srcObject = stream
  }, [stream, photo])

  useEffect(() => () => { if (photo) URL.revokeObjectURL(photo.url) }, [photo])

  const take = () => {
    const video = videoRef.current
    if (!video?.videoWidth) return
    const canvas = document.createElement('canvas')
    canvas.width = video.videoWidth
    canvas.height = video.videoHeight
    canvas.getContext('2d')?.drawImage(video, 0, 0)
    canvas.toBlob(
      (blob) => {
        if (!blob) return
        const file = new File([blob], `camera-${Date.now()}.jpg`, { type: 'image/jpeg' })
        setPhoto({ file, url: URL.createObjectURL(blob) })
      },
      'image/jpeg',
      0.92,
    )
  }

  const primary = 'rounded bg-[#e5e5e5] px-4 py-2 text-sm font-medium text-[#0a0a0a] disabled:opacity-40'
  const secondary = 'rounded border border-[#262626] px-4 py-2 text-sm text-[#e5e5e5] hover:border-[#404040]'

  return (
    <div className="rounded border border-[#262626] bg-[#111111] p-3">
      {error ? (
        <p role="alert" className="px-2 py-8 text-center text-sm text-red-400">{error}</p>
      ) : photo ? (
        <img src={photo.url} alt="Photo you just took" className="w-full rounded" />
      ) : (
        <>
          <video ref={videoRef} autoPlay playsInline muted className="w-full rounded bg-black aspect-video" />
          <p className="mt-2 text-xs text-[#737373]">
            Fill the frame with the receipt, in good light, and hold it still.
          </p>
        </>
      )}
      <div className="mt-3 flex gap-2">
        {photo ? (
          <>
            <button type="button" className={primary} onClick={() => onPhoto(photo.file)}>Use photo</button>
            <button type="button" className={secondary} onClick={() => setPhoto(null)}>Retake</button>
          </>
        ) : (
          !error && (
            <button type="button" className={primary} onClick={take} disabled={!stream}>Capture</button>
          )
        )}
        <button type="button" className={secondary} onClick={onClose}>Cancel</button>
      </div>
    </div>
  )
}
