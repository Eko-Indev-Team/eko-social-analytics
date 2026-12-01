import { useEffect, useState, type FormEvent } from 'react';
import { Link, Navigate, useLocation } from 'react-router-dom';
import { useAuth } from '@/app/AuthContext';
import { Button, LinkButton } from '@/components/ui/Button';
import { Field, TextInput } from '@/components/ui/Controls';
import { Notice } from '@/components/ui/Misc';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useT } from '@/i18n/I18nContext';
import { ApiError } from '@/lib/api/client';
import { authService } from '@/services/auth';
import { AuthLayout } from '@/features/auth/AuthLayout';

const MIN_LENGTH = 12;

type LinkState = 'checking' | 'valid' | 'invalid';

/** Sets a new password from an emailed link (/reset-password?token=…). Never signs in: the user signs in afterwards. */
export default function ResetPasswordPage() {
  const t = useT();
  useDocumentTitle(t('Choose a new password'));
  const { status } = useAuth();
  const location = useLocation();
  // Read once, then drop the token from the address bar so it does not linger in history or screenshots.
  const [token] = useState(() => new URLSearchParams(location.search).get('token') ?? new URLSearchParams(location.hash.replace(/^#/, '')).get('token') ?? '');
  const [linkState, setLinkState] = useState<LinkState>(token ? 'checking' : 'invalid');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [done, setDone] = useState(false);

  useEffect(() => {
    if (token && typeof window !== 'undefined' && window.location.search.includes('token=')) {
      window.history.replaceState(window.history.state, '', window.location.pathname);
    }
  }, [token]);

  useEffect(() => {
    if (status === 'demo' || !token) return;
    let alive = true;
    authService.checkResetToken(token).then(
      (r) => alive && setLinkState(r.valid ? 'valid' : 'invalid'),
      () => alive && setLinkState('invalid'),
    );
    return () => {
      alive = false;
    };
  }, [status, token]);

  if (status === 'demo') return <Navigate to="/login" replace />;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    if (password.length < MIN_LENGTH) return setError(t('Use at least {count} characters for the password.', { count: MIN_LENGTH }));
    if (password !== confirm) return setError(t('The passwords do not match.'));
    setSubmitting(true);
    setError(null);
    try {
      await authService.resetPassword(token, password);
      setDone(true);
    } catch (err) {
      if (err instanceof ApiError && err.code === 'reset_token_invalid') setLinkState('invalid');
      else if (err instanceof ApiError && err.status === 429) setError(t('Too many tries. Please wait a few minutes.'));
      else setError(err instanceof Error ? err.message : t('Could not change the password. Please try again.'));
    } finally {
      setPassword('');
      setConfirm('');
      setSubmitting(false);
    }
  };

  return (
    <AuthLayout
      title={t('Choose a new password')}
      subtitle={t('Pick a password you do not use anywhere else.')}
      footer={
        <Link to="/login" className="text-primary font-semibold hover:underline">
          {t('Back to sign in')}
        </Link>
      }
    >
      {done ? (
        <div className="space-y-4">
          <Notice tone="info" title={t('Password changed')}>
            {t('Your password was changed and every session was signed out. Sign in with your new password.')}
          </Notice>
          <LinkButton to="/login" variant="primary" size="md" className="w-full">
            {t('Sign in')}
          </LinkButton>
        </div>
      ) : linkState === 'invalid' ? (
        <div className="space-y-4">
          <Notice tone="warning" title={t('This link has expired')}>
            {t('Reset links work once and expire after 30 minutes. Request a new one.')}
          </Notice>
          <Link to="/forgot-password" className="text-primary font-semibold hover:underline text-body-sm">
            {t('Request a new link')}
          </Link>
        </div>
      ) : linkState === 'checking' ? (
        <p className="text-body-sm text-text-secondary" role="status">
          {t('Checking your link…')}
        </p>
      ) : (
        <form onSubmit={submit} className="space-y-4" noValidate>
          <Field label={t('New password')} htmlFor="reset-password" required>
            <TextInput id="reset-password" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} disabled={submitting} autoFocus />
          </Field>
          <Field label={t('Confirm new password')} htmlFor="reset-confirm" required>
            <TextInput id="reset-confirm" type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} disabled={submitting} />
          </Field>
          <ul className="list-disc pl-5 text-[0.6875rem] text-text-tertiary space-y-0.5">
            <li>{t('At least {count} characters.', { count: MIN_LENGTH })}</li>
            <li>{t('Not too repetitive, and not a common password.')}</li>
            <li>{t('Must not contain your name or email.')}</li>
          </ul>
          {error && (
            <p className="text-body-sm text-error font-medium" role="alert">
              {error}
            </p>
          )}
          <Button type="submit" variant="primary" size="md" className="w-full" loading={submitting}>
            {submitting ? t('Saving…') : t('Set new password')}
          </Button>
        </form>
      )}
    </AuthLayout>
  );
}
