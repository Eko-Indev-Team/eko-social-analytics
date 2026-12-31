import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { cn } from '@/lib/format';
import { useT } from '@/i18n/I18nContext';
import { MediaDrop } from './MediaDrop';

export interface VideoLimits {
  videoTypes: string[];
  maxVideoBytes: number;
  imageTypes: string[];
  maxImageBytes: number;
}

/**
 * Single video ad: the video, and its thumbnail (the picture shown before it plays): upload one, or scrub the video and
 * use a frame of it (drawn in the browser, sent as a JPEG).
 */
export function VideoEditor({
  videoSrc,
  thumbnailSrc,
  progress,
  error,
  limits,
  disabled,
  onVideo,
  onRemoveVideo,
  onThumbnail,
  onRemoveThumbnail,
}: {
  videoSrc: string | null;
  thumbnailSrc: string | null;
  progress?: number | null;
  error?: string | null;
  limits: VideoLimits;
  disabled?: boolean;
  onVideo: (file: File) => void;
  onRemoveVideo?: () => void;
  onThumbnail: (file: Blob, contentType: string) => void;
  onRemoveThumbnail?: () => void;
}) {
  const t = useT();
  const scrub = useRef<HTMLVideoElement>(null);
  const [duration, setDuration] = useState(0);
  const [at, setAt] = useState(0);
  const [frameError, setFrameError] = useState<string | null>(null);
  useEffect(() => {
    setAt(0);
    setDuration(0);
  }, [videoSrc]);

  const captureFrame = () => {
    setFrameError(null);
    const v = scrub.current;
    if (!v || !v.videoWidth) return setFrameError(t('The video is still loading. Try again in a moment.'));
    try {
      const canvas = document.createElement('canvas');
      canvas.width = v.videoWidth;
      canvas.height = v.videoHeight;
      const ctx = canvas.getContext('2d');
      if (!ctx) throw new Error('no canvas');
      ctx.drawImage(v, 0, 0, canvas.width, canvas.height);
      canvas.toBlob((blob) => (blob ? onThumbnail(blob, 'image/jpeg') : setFrameError(t('Could not use this frame. Upload a picture instead.'))), 'image/jpeg', 0.9);
    } catch {
      setFrameError(t('Could not use this frame. Upload a picture instead.'));
    }
  };

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
      <div className="space-y-2">
        <p className="text-label-sm font-semibold text-text-primary flex items-center gap-1.5">
          <Icon name="movie" className="text-fuchsia-400" /> {t('Video')}
        </p>
        <MediaDrop
          kind="video"
          label={t('Choose a video')}
          accept={limits.videoTypes}
          maxBytes={limits.maxVideoBytes}
          src={videoSrc}
          progress={progress}
          error={error}
          disabled={disabled}
          onFile={onVideo}
          onRemove={onRemoveVideo}
        />
      </div>
      <div className="space-y-2">
        <p className="text-label-sm font-semibold text-text-primary flex items-center gap-1.5">
          <Icon name="image" className="text-sky-400" /> {t('Thumbnail')}
        </p>
        <MediaDrop
          kind="image"
          compact
          label={t('Upload a thumbnail')}
          accept={limits.imageTypes}
          maxBytes={limits.maxImageBytes}
          src={thumbnailSrc}
          disabled={disabled}
          onFile={(f) => onThumbnail(f, f.type)}
          onRemove={onRemoveThumbnail}
        />
        <div className={cn('rounded-2xl border border-border-strong bg-surface-card-subtle p-3 space-y-2 transition-opacity', !videoSrc && 'opacity-50')}>
          <p className="text-[0.75rem] font-semibold text-text-secondary">{t('…or pick a frame from the video')}</p>
          {videoSrc ? (
            <>
              <video
                ref={scrub}
                src={videoSrc}
                {...(videoSrc.startsWith('blob:') ? {} : { crossOrigin: 'use-credentials' as const })}
                muted
                playsInline
                preload="auto"
                className="w-full h-24 rounded-lg object-cover bg-black"
                onLoadedMetadata={(e) => setDuration(e.currentTarget.duration || 0)}
                aria-label={t('Frame preview')}
              />
              <input
                type="range"
                min={0}
                max={Math.max(duration, 0.1)}
                step={0.1}
                value={at}
                aria-label={t('Frame position')}
                disabled={disabled || !duration}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  setAt(v);
                  if (scrub.current) scrub.current.currentTime = v;
                }}
                className="w-full accent-fuchsia-500"
              />
              <Button size="xs" icon="photo_camera" disabled={disabled} onClick={captureFrame}>
                {t('Use this frame')}
              </Button>
            </>
          ) : (
            <p className="text-[0.6875rem] text-text-tertiary">{t('Choose a video first.')}</p>
          )}
          {frameError && (
            <p className="text-[0.75rem] text-error" role="alert">
              {frameError}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
