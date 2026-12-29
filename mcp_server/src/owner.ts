export interface SignedInUser {
  id: string;
  email?: string | undefined;
  emailVerified: boolean;
  /** Google Workspace domain; missing for personal accounts. */
  hostedDomain?: string | undefined;
}

export function mapGoogleUser(user: { subject: string; profile: Record<string, unknown> }): SignedInUser {
  const { email, email_verified, hd } = user.profile;
  return {
    id: user.subject,
    email: typeof email === "string" ? email : undefined,
    emailVerified: email_verified === true,
    hostedDomain: typeof hd === "string" ? hd : undefined,
  };
}

/** Anyone with a Google account can finish the sign-in, so every resume tool also asks this.
 *  Google only vouches for who controls an address when it is @gmail.com or a Workspace one. */
export function isOwner(user: SignedInUser | undefined, ownerEmail: string | undefined): boolean {
  const owner = ownerEmail?.trim().toLowerCase();
  const email = user?.email?.toLowerCase();
  if (!owner || !email || !user?.emailVerified) return false;
  return email === owner && (email.endsWith("@gmail.com") || Boolean(user.hostedDomain));
}
