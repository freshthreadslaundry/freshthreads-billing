// The future web and mobile clients share this customer API contract.
// Demo access never creates an authenticated session or requests customer data.
export class PortalError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}
async function request(path, options = {}) {
  const response = await fetch(new URL(`./api/customer/v1${path}`, import.meta.url), {
    credentials: 'same-origin', cache: 'no-store', ...options,
    headers: { 'Content-Type': 'application/json', ...options.headers }
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    if (payload.message) throw new PortalError(payload.message, response.status);
    throw new PortalError(response.status === 401 ? 'Please sign in to view your account.' :
      'Customer login is not available yet. Please contact our team or explore the sample account.', response.status);
  }
  return response.status === 204 ? null : response.json();
}
export const portalApi = {
  config: () => request('/config'),
  verifyWidget: accessToken => request('/auth/msg91', { method: 'POST', body: JSON.stringify({ accessToken }) }),
  updateProfile: profile => request('/profile', { method: 'PATCH', body: JSON.stringify(profile) }),
  account: () => request('/account'),
  logout: () => request('/auth/logout', { method: 'POST', body: '{}' })
};
export async function sampleAccount() {
  const { demoAccount } = await import('./portal-demo.js');
  return structuredClone(demoAccount);
}
