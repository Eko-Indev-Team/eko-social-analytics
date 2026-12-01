import { useEffect, useMemo, useRef, useState } from 'react';
import { Button } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { Notice } from '@/components/ui/Misc';
import { useT } from '@/i18n/I18nContext';
import type { StudioOptions } from '@/types/adStudio';

/**
 * Step "Picture": choose the ad picture now; it is uploaded to the draft right after the draft is saved.
 * (The picture can also be added or replaced later on the draft.) Used as-is: no text is drawn onto it.
 */
export function PictureStep({ options, file, onChange }: { options: StudioOptions; file: File | null; onChange: (file: File | null) => void }) {
  const t = useT();
  const input = useRef<HTMLInputElement>(null);
  const caps = options.capabilities;
  const [error, setError] = useState<string | null>(null);
  const preview = useMemo(() => (file && typeof URL.createObjectURL === 'function' ? URL.createObjectURL(file) : null), [file]);
  useEffect(() => () => void (preview && URL.revokeObjectURL?.(preview)), [preview]);
  const mb = Math.round(caps.maxImageBytes / 1048576);

  const pick = (f: File | undefined) => {
    setError(null);
    if (!f) return;
    if (!caps.acceptedImageTypes.includes(f.type)) return setError(t('Use a JPEG, PNG or WebP picture.'));
    if (f.size > caps.maxImageBytes) return setError(t('The picture is too large (max {mb} MB).', { mb }));
    onChange(f);
  };

  return (
    <div className="space-y-4">
      {!caps.imageUpload && <Notice tone="warning">{t('Picture upload is not set up on this server. You can save the draft without one.')}</Notice>}
      <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_16rem]">
        {preview ? (
          <img src={preview} alt={t('Ad picture')} className="w-full max-h-80 rounded-xl object-contain bg-surface-card-subtle border border-border-strong" />
        ) : (
          <button
            type="button"
            disabled={!caps.imageUpload}
            onClick={() => input.current?.click()}
            className="h-56 rounded-xl border-2 border-dashed border-border-strong flex flex-col items-center justify-center gap-1.5 text-text-tertiary hover:text-text-primary hover:border-slate-500 transition-colors disabled:opacity-60"
          >
            <Icon name="add_photo_alternate" className="text-[2.5rem]" />
            <span className="text-body-sm font-semibold">{file ? file.name : t('Choose a picture')}</span>
            <span className="text-[0.6875rem]">{t('JPEG, PNG or WebP, up to {mb} MB.', { mb })}</span>
          </button>
        )}
        <div className="space-y-3 text-body-sm text-text-secondary">
          <p>{t('Used as-is: no text is drawn onto it.')}</p>
          <p>{t('A real photo of a village kiosk or a CSP agent at work does best.')}</p>
          <div className="flex flex-wrap gap-2">
            <input
              ref={input}
              type="file"
              accept={caps.acceptedImageTypes.join(',')}
              className="sr-only"
              aria-label={t('Choose a picture')}
              onChange={(e) => pick(e.target.files?.[0])}
            />
            <Button size="xs" icon="upload" disabled={!caps.imageUpload} onClick={() => input.current?.click()}>
              {file ? t('Replace picture') : t('Choose a picture')}
            </Button>
            {file && (
              <Button size="xs" variant="ghost" icon="delete" onClick={() => onChange(null)}>
                {t('Remove')}
              </Button>
            )}
          </div>
          {file && <p className="text-[0.75rem] text-text-tertiary truncate">{file.name}</p>}
          {error && (
            <p className="text-[0.75rem] text-error" role="alert">
              {error}
            </p>
          )}
          <p className="text-[0.75rem] text-text-tertiary">{t('Optional now, but a picture is needed before publishing to Meta.')}</p>
        </div>
      </div>
    </div>
  );
}
