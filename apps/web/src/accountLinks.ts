export type AccountLink = { purpose: 'invite' | 'reset'; token: string };

/** Invite and reset links carry their token in the fragment (#invite=… / #reset=…), which browsers never send to the server. */
export function readAccountLink(hash: string): AccountLink | null {
  const match = /^#(invite|reset)=([A-Za-z0-9_-]{43})$/.exec(hash);
  return match ? { purpose: match[1] as AccountLink['purpose'], token: match[2] } : null;
}
