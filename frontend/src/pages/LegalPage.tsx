import { useEffect, type ReactNode } from 'react';
import { NavLink } from 'react-router-dom';

const contactEmail = 'grievance@eko.co.in';
const linkClass = 'font-medium text-primary underline underline-offset-4';

function PrivacyPolicy() {
  return (
    <>
      <p>Eko NADIA is a workspace for managing social accounts, campaigns, leads, and reports.</p>
      <h2>Information we handle</h2>
      <p>
        NADIA handles account and workspace details, connected Facebook Page and Instagram account information,
        posts and comments, campaign and engagement metrics, and responses people submit through Meta lead forms.
        Lead responses may include names, contact information, and answers to form questions.
      </p>
      <h2>How we use and share information</h2>
      <p>
        NADIA uses this information to operate connected accounts, report performance, manage content and leads,
        and support authorized workspace users. Connected account operations exchange data with Meta.
        Where AI features are enabled, relevant workspace content may be processed by the configured AI provider.
      </p>
      <h2>Access, retention, and requests</h2>
      <p>
        Workspace access is role-based, and NADIA stores connected-account access tokens encrypted.
        Retention depends on the data and the workflow that collected it. Disconnecting an account removes
        the token and fetched account data covered by the disconnect workflow. Lead records and other
        workspace data may require a separate request.
      </p>
      <p>
        See the <NavLink className={linkClass} to="/data-deletion">Data Deletion Instructions</NavLink> for
        requests about your information. Eko also publishes its <a className={linkClass} href="https://eko.in/privacy-policy">company privacy policy</a>.
      </p>
    </>
  );
}

function TermsOfService() {
  return (
    <>
      <p>These terms cover use of Eko NADIA, Eko’s social analytics and campaign workspace.</p>
      <h2>Authorized use</h2>
      <p>
        Use only workspaces, social accounts, ad accounts, and customer information you are authorized to access.
        Keep your credentials secure and tell your workspace administrator if you suspect unauthorized access.
      </p>
      <h2>Content, campaigns, and leads</h2>
      <p>
        Review content, targeting, budgets, and AI-generated suggestions before acting on them.
        Follow applicable law, your organization’s policies, and Meta’s terms when using Meta integrations.
        Handle lead information only for authorized business purposes.
      </p>
      <h2>Third-party services</h2>
      <p>
        Connected features depend on access granted by Meta and may change when permissions are withdrawn or
        Meta changes its services. Contact your workspace administrator for help with access and integrations.
      </p>
    </>
  );
}

function DataDeletion() {
  return (
    <>
      <h2>Disconnect a social account</h2>
      <p>
        Ask your workspace administrator to disconnect the Facebook Page or Instagram account in NADIA.
        This removes the saved token and fetched Page or Instagram data covered by the disconnect.
        Remove NADIA from the account’s Meta settings separately to revoke Meta’s authorization.
      </p>
      <h2>Request deletion of your data</h2>
      <p>
        Email Eko at <a className={linkClass} href={`mailto:${contactEmail}?subject=NADIA%20data%20deletion%20request`}>{contactEmail}</a> with
        the subject “NADIA data deletion request”. Include the platform, the relevant account or Page name if known,
        and which data you want removed. For a lead-form submission, include the campaign or form name and approximate
        submission date if you know them. Keep passwords, verification codes, and access tokens out of your request.
      </p>
      <p>
        Eko may ask for information to verify your request and identify the records. If Meta provides a
        confirmation code and status link for an Instagram deletion request, use that link to check its status.
      </p>
    </>
  );
}

const pages = {
  'privacy-policy': { title: 'Privacy Policy', content: <PrivacyPolicy /> },
  'terms-of-service': { title: 'Terms of Service', content: <TermsOfService /> },
  'data-deletion': { title: 'Data Deletion Instructions', content: <DataDeletion /> },
} satisfies Record<string, { title: string; content: ReactNode }>;

export default function LegalPage({ page }: { page: keyof typeof pages }) {
  const { title, content } = pages[page];

  useEffect(() => {
    document.title = `${title} - Eko NADIA`;
  }, [title]);

  return (
    <main className="min-h-screen bg-surface-canvas p-5 text-text-primary sm:p-10">
      <div className="mx-auto max-w-3xl rounded-xl border border-border-strong bg-surface-card p-5 shadow-card sm:p-10">
        <header className="mb-8 flex flex-wrap items-center justify-between gap-4">
          <span className="font-semibold text-primary">Eko NADIA</span>
          <NavLink className={linkClass} to="/login">Sign in</NavLink>
        </header>
        <article className="space-y-4 text-base leading-relaxed text-text-secondary [&_h2]:pt-3 [&_h2]:text-xl [&_h2]:font-semibold [&_h2]:text-text-primary">
          <h1 className="text-3xl font-bold text-text-primary sm:text-4xl">{title}</h1>
          {content}
        </article>
        <nav aria-label="Legal pages" className="mt-10 flex flex-wrap gap-x-6 gap-y-3 border-t border-border-strong pt-5">
          {Object.entries(pages).map(([path, item]) => (
            <NavLink className={linkClass} key={path} to={`/${path}`}>{item.title}</NavLink>
          ))}
        </nav>
      </div>
    </main>
  );
}
