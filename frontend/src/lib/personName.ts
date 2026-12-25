/**
 * A person's name as NADIA shows it. Accounts made without a name stored the email's local part
 * (for example "asha.verma"), which reads like a username: turn that into "Asha Verma".
 * A real name ("Asha Verma", "Asha") is left as it is.
 */
export function readableName(name: string | null | undefined): string {
  const raw = (name ?? '').trim().replace(/\s+/g, ' ');
  if (!raw) return '';
  const local = raw.includes('@') ? raw.split('@')[0] : raw;
  if (local.includes(' ')) return local;
  // Dots, underscores and an all-lowercase word mark a username; a hyphen alone does not ("Anne-Marie").
  const usernameLike = local !== raw || /[._]/.test(local) || local === local.toLowerCase();
  if (!usernameLike) return local;
  const parts = local.split(/[._-]+/).filter(Boolean);
  return parts.length ? parts.map((p) => p[0].toUpperCase() + p.slice(1)).join(' ') : local;
}

/** The first word of a person's readable name, for greetings ("Hi Asha"). */
export function firstNameOf(name: string | null | undefined): string {
  return readableName(name).split(' ')[0];
}
