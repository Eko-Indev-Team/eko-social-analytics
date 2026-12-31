import { useId, useRef, useState, type ReactNode } from 'react';
import { Icon } from '@/components/ui/Icon';
import { cn } from '@/lib/format';
import { useT } from '@/i18n/I18nContext';

/**
 * Drag-and-drop (or click) upload area. Shows the file (picture or video poster) once chosen, a progress bar while it
 * uploads, and a short error. `accept` lists MIME types; files of other types are refused here before any upload.
 */
export function MediaDrop({
  label,
  hint,
  accept,
  maxBytes,
  kind,
  src,
  progress,
  error,
  compact,
  disabled,
  onFile,
  onRemove,
  children,
}: {
  label: string;
  hint?: string;
  accept: string[];
  maxBytes: number;
  kind: 'image' | 'video';
  src?: string | null;
  progress?: number | null;
  error?: string | null;
  compact?: boolean;
  disabled?: boolean;
  onFile: (file: File) => void;
  onRemove?: () => void;
  children?: ReactNode;
}) {
  const t = useT();
  const input = useRef<HTMLInputElement>(null);
  const id = useId();
  const [over, setOver] = useState(false);
  const [local, setLocal] = useState<string | null>(null);
  const mb = Math.round(maxBytes / 1048576);

  const take = (file: File | undefined) => {
    setLocal(null);
    if (!file) return;
    if (!accept.includes(file.type)) return setLocal(kind === 'video' ? t('Upload an MP4 or MOV video.') : t('Use a JPEG, PNG or WebP picture.'));
    if (file.size > maxBytes) return setLocal(t('That file is too large (max {mb} MB).', { mb }));
    onFile(file);
  };
  const shown = local ?? error ?? null;
  const uploading = progress !== null && progress !== undefined && progress < 1;

  return (
    <div className="space-y-1.5">
      <div
        onDragOver={(e) => {
          e.preventDefault();
          if (!disabled) setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          if (!disabled) take(e.dataTransfer.files?.[0]);
        }}
        className={cn(
          'relative overflow-hidden rounded-2xl border-2 border-dashed transition-all duration-300',
          compact ? 'h-32' : 'h-52',
          over ? 'border-fuchsia-400 bg-fuchsia-500/10 scale-[1.01]' : src ? 'border-transparent' : 'border-border-strong hover:border-sky-400/70',
          disabled && 'opacity-60',
        )}
      >
        {src ? (
          <>
            {kind === 'video' ? (
              <video src={src} className="absolute inset-0 h-full w-full object-cover bg-black" muted playsInline preload="metadata" controls aria-label={label} />
            ) : (
              <img src={src} alt={label} className="absolute inset-0 h-full w-full object-cover" />
            )}
            {children}
            <div className="absolute right-2 top-2 flex gap-1.5">
              <button
                type="button"
                disabled={disabled}
                onClick={() => input.current?.click()}
                className="h-8 w-8 rounded-full bg-black/55 text-white backdrop-blur grid place-items-center hover:bg-black/75 transition-colors"
                aria-label={t('Replace')}
                title={t('Replace')}
              >
                <Icon name="swap_horiz" className="text-[1.1rem]" />
              </button>
              {onRemove && (
                <button
                  type="button"
                  disabled={disabled}
                  onClick={onRemove}
                  className="h-8 w-8 rounded-full bg-black/55 text-white backdrop-blur grid place-items-center hover:bg-rose-600/90 transition-colors"
                  aria-label={t('Remove')}
                  title={t('Remove')}
                >
                  <Icon name="delete" className="text-[1.1rem]" />
                </button>
              )}
            </div>
          </>
        ) : (
          <button
            type="button"
            disabled={disabled}
            onClick={() => input.current?.click()}
            className="absolute inset-0 flex flex-col items-center justify-center gap-1.5 px-3 text-center text-text-tertiary hover:text-text-primary transition-colors"
          >
            <span
              className={cn(
                'grid place-items-center rounded-2xl text-white shadow-lg transition-transform duration-300',
                compact ? 'h-9 w-9' : 'h-12 w-12',
                over ? 'scale-110' : '',
                kind === 'video' ? 'bg-gradient-to-br from-rose-400 via-fuchsia-500 to-purple-600' : 'bg-gradient-to-br from-sky-400 to-indigo-500',
              )}
            >
              <Icon name={kind === 'video' ? 'movie' : 'add_photo_alternate'} className={compact ? 'text-[1.2rem]' : 'text-[1.6rem]'} />
            </span>
            <span className="text-body-sm font-semibold text-text-primary">{label}</span>
            {!compact && <span className="text-[0.6875rem]">{hint ?? t('Drag a file here, or click to choose.')}</span>}
          </button>
        )}
        {uploading && (
          <div className="absolute inset-x-0 bottom-0 bg-black/55 px-3 py-2 backdrop-blur" role="status">
            <div className="flex items-center justify-between text-[0.6875rem] text-white font-semibold">
              <span>{t('Uploading…')}</span>
              <span>{Math.round((progress ?? 0) * 100)}%</span>
            </div>
            <div className="mt-1 h-1.5 rounded-full bg-white/20 overflow-hidden">
              <div className="h-full rounded-full bg-gradient-to-r from-sky-400 via-fuchsia-400 to-amber-300 transition-[width] duration-300" style={{ width: `${Math.round((progress ?? 0) * 100)}%` }} />
            </div>
          </div>
        )}
      </div>
      <input id={id} ref={input} type="file" accept={accept.join(',')} className="sr-only" aria-label={label} disabled={disabled} onChange={(e) => take(e.target.files?.[0])} />
      {shown ? (
        <p className="text-[0.75rem] text-error" role="alert">
          {shown}
        </p>
      ) : (
        !compact && <p className="text-[0.6875rem] text-text-tertiary">{kind === 'video' ? t('MP4 or MOV, up to {mb} MB, 1 second to 241 minutes.', { mb }) : t('JPEG, PNG or WebP, up to {mb} MB.', { mb })}</p>
      )}
    </div>
  );
}
