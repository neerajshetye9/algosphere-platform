export interface AuthConfig {
  auth_mode: 'cognito' | 'local';
  use_cognito: boolean;
  cognito_region: string;
  cognito_user_pool_id: string;
  cognito_app_client_id: string;
  cognito_domain?: string;
  market_data_distribution_authorized?: boolean;
  market_data_provider?: string;
}

const KEYS = {
  idToken: 'algosphere_token',
  accessToken: 'algosphere_access_token',
  refreshToken: 'algosphere_refresh_token',
  expiresAt: 'algosphere_token_expires_at',
  authMode: 'algosphere_auth_mode',
  region: 'algosphere_cognito_region',
  clientId: 'algosphere_cognito_client_id',
} as const;

async function cognitoRpc(region: string, target: string, payload: Record<string, any>) {
  const endpoint = `https://cognito-idp.${region}.amazonaws.com/`;
  const res = await fetch(endpoint, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/x-amz-json-1.1',
      'X-Amz-Target': `AWSCognitoIdentityProviderService.${target}`,
    },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data.message || data.Message || data.__type || 'Cognito request failed';
    throw new Error(msg);
  }
  return data;
}

export function storeCognitoSession(
  region: string,
  clientId: string,
  authResult: { IdToken?: string; AccessToken?: string; RefreshToken?: string; ExpiresIn?: number }
) {
  if (typeof window === 'undefined') return;
  if (authResult.IdToken) {
    localStorage.setItem(KEYS.idToken, authResult.IdToken);
  }
  if (authResult.AccessToken) {
    localStorage.setItem(KEYS.accessToken, authResult.AccessToken);
  }
  if (authResult.RefreshToken) {
    localStorage.setItem(KEYS.refreshToken, authResult.RefreshToken);
  }
  const expiresInSec = Number(authResult.ExpiresIn || 3600);
  localStorage.setItem(KEYS.expiresAt, String(Date.now() + expiresInSec * 1000));
  localStorage.setItem(KEYS.authMode, 'cognito');
  localStorage.setItem(KEYS.region, region);
  localStorage.setItem(KEYS.clientId, clientId);
}

export function clearCognitoStorage() {
  if (typeof window === 'undefined') return;
  Object.values(KEYS).forEach((k) => localStorage.removeItem(k));
}

export async function cognitoSignIn(region: string, clientId: string, email: string, password: string) {
  const res = await cognitoRpc(region, 'InitiateAuth', {
    AuthFlow: 'USER_PASSWORD_AUTH',
    ClientId: clientId,
    AuthParameters: {
      USERNAME: email,
      PASSWORD: password,
    },
  });
  if (res.ChallengeName) {
    throw new Error(`Additional Cognito challenge required (${res.ChallengeName}). Complete it via Cognito Hosted UI.`);
  }
  if (!res.AuthenticationResult?.IdToken) {
    throw new Error('Cognito did not return an ID token');
  }
  storeCognitoSession(region, clientId, res.AuthenticationResult);
  return res.AuthenticationResult;
}

export async function cognitoSignUp(
  region: string,
  clientId: string,
  email: string,
  password: string,
  fullName: string
) {
  return cognitoRpc(region, 'SignUp', {
    ClientId: clientId,
    Username: email,
    Password: password,
    UserAttributes: [
      { Name: 'email', Value: email },
      { Name: 'name', Value: fullName },
    ],
  });
}

export async function cognitoConfirmSignUp(
  region: string,
  clientId: string,
  email: string,
  confirmationCode: string
) {
  return cognitoRpc(region, 'ConfirmSignUp', {
    ClientId: clientId,
    Username: email,
    ConfirmationCode: confirmationCode.trim(),
  });
}

let _refreshInFlight: Promise<string | null> | null = null;

export async function refreshCognitoTokenIfNeeded(force: boolean = false): Promise<string | null> {
  if (typeof window === 'undefined') return null;
  const token = localStorage.getItem(KEYS.idToken);
  const mode = localStorage.getItem(KEYS.authMode);
  if (mode !== 'cognito') return token;

  const expiresAt = Number(localStorage.getItem(KEYS.expiresAt) || 0);
  const needsRefresh = force || !token || (expiresAt > 0 && Date.now() > expiresAt - 60_000);
  if (!needsRefresh) return token;

  const refreshToken = localStorage.getItem(KEYS.refreshToken);
  const region = localStorage.getItem(KEYS.region);
  const clientId = localStorage.getItem(KEYS.clientId);
  if (!refreshToken || !region || !clientId) {
    return token;
  }

  if (_refreshInFlight) return _refreshInFlight;
  _refreshInFlight = (async () => {
    try {
      const res = await cognitoRpc(region, 'InitiateAuth', {
        AuthFlow: 'REFRESH_TOKEN_AUTH',
        ClientId: clientId,
        AuthParameters: { REFRESH_TOKEN: refreshToken },
      });
      if (res.AuthenticationResult?.IdToken) {
        storeCognitoSession(region, clientId, res.AuthenticationResult);
        return res.AuthenticationResult.IdToken as string;
      }
      return null;
    } catch {
      clearCognitoStorage();
      return null;
    } finally {
      _refreshInFlight = null;
    }
  })();
  return _refreshInFlight;
}

export async function cognitoSignOut(): Promise<void> {
  if (typeof window === 'undefined') return;
  const mode = localStorage.getItem(KEYS.authMode);
  const accessToken = localStorage.getItem(KEYS.accessToken);
  const region = localStorage.getItem(KEYS.region);
  try {
    if (mode === 'cognito' && accessToken && region) {
      await cognitoRpc(region, 'GlobalSignOut', { AccessToken: accessToken });
    }
  } catch {
    // Best-effort global revoke; always clear local tokens
  } finally {
    clearCognitoStorage();
  }
}
