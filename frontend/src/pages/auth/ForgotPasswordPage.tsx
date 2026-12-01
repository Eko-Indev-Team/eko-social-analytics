import { useState, type FormEvent } from 'react';
import { Link, Navigate } from 'react-router-dom';
import { useAuth } from '@/app/AuthContext';
import { Button } from '@/components/ui/Button';
import { Field, TextInput } from '@/components/ui/Controls';
import { Notice } from '@/components/ui/Misc';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useT } from '@/i18n/I18nContext';
import { ApiError } from '@/lib/api/client';
import { authService } from '@/services/auth';
import { AuthLayout } from '@/features/auth/AuthLayout';

/** "Forgot password": always ends with the same message, whether or not the address has an account. */
export default function ForgotPasswordPage() {
  const t = useT();
  useDocumentTitle(t('Forgot password'));
  const { status } = useAuth();
  const demo = status === 'demo';
  const [email, setEmail] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [sent, setSent] = useState(false);

  if (status === 'authenticated') return <Navigate to="/dashboard" replace />;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (submitting || demo) return;
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.trim())) return setError(t('Enter your work email.'));
    setSubmitting(true);
    setError(null);
    try {
      await authService.forgotPassword(email.trim());
      setSent(true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) setError(t('Too many tries. Please wait a few minutes.'));
      else setError(err instanceof Error ? err.message : t('Something went wrong. Please try again.'));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthLayout
      title={t('Reset your password')}
      subtitle={t('Enter your work email and we will send you a link to choose a new password.')}
      footer={
        <Link to="/login" className="text-primary font-semibold hover:underline">
          {t('Back to sign in')}
        </Link>
      }
    >
      {demo && (
        <Notice tone="demo" title={t('Demo mode has no accounts')} className="mb-4">
          {t('Password reset needs the SocialBoard server.')}
        </Notice>
      )}
      {sent ? (
        <Notice tone="info" title={t('Check your email')}>
          {t("If an account exists for that email, we've sent a link to reset the password. It expires in 30 minutes.")}
        </Notice>
      ) : (
        <form onSubmit={submit} className="space-y-4" noValidate>
          <Field label={t('Work email')} htmlFor="forgot-email" required>
            <TextInput id="forgot-email" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} disabled={submitting || demo} autoFocus />
          </Field>
          {error && (
            <p className="text-body-sm text-error font-medium" role="alert">
              {error}
            </p>
          )}
          <Button type="submit" variant="primary" size="md" className="w-full" loading={submitting} disabled={demo}>
            {submitting ? t('Sending…') : t('Send reset link')}
          </Button>
        </form>
      )}
    </AuthLayout>
  );
}
