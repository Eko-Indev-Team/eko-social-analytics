import { forwardRef, useState, type InputHTMLAttributes } from 'react';
import { TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { useT } from '@/i18n/I18nContext';

/** A password field with a show / hide eye, so people can check what they typed. */
export const PasswordInput = forwardRef<HTMLInputElement, Omit<InputHTMLAttributes<HTMLInputElement>, 'type'>>(function PasswordInput(props, ref) {
  const t = useT();
  const [shown, setShown] = useState(false);
  return (
    <div className="relative">
      <TextInput ref={ref} {...props} type={shown ? 'text' : 'password'} className="pr-10" />
      <button
        type="button"
        onClick={() => setShown((s) => !s)}
        disabled={props.disabled}
        aria-label={shown ? t('Hide password') : t('Show password')}
        aria-pressed={shown}
        className="absolute right-1 top-1/2 -translate-y-1/2 h-7 w-8 rounded-md flex items-center justify-center text-text-tertiary hover:text-text-primary disabled:opacity-50"
      >
        <Icon name={shown ? 'visibility_off' : 'visibility'} className="text-[1.05rem]" />
      </button>
    </div>
  );
});
