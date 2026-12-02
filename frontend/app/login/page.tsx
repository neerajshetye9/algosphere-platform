'use client';

import React, { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { TrendingUp, Lock, Mail, User, ShieldAlert, ArrowRight, AlertCircle, CheckCircle2, KeyRound } from 'lucide-react';
import { api, setAuthToken } from '@/lib/api';
import {
  AuthConfig,
  cognitoConfirmSignUp,
  cognitoSignIn,
  cognitoSignUp,
} from '@/lib/cognito';

export default function LoginPage() {
  const router = useRouter();
  const [authConfig, setAuthConfig] = useState<AuthConfig | null>(null);
  const [isRegister, setIsRegister] = useState(false);
  const [awaitingVerification, setAwaitingVerification] = useState(false);
  const [verificationCode, setVerificationCode] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [fullName, setFullName] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  useEffect(() => {
    api.getAuthConfig()
      .then((cfg: AuthConfig) => setAuthConfig(cfg))
      .catch(() => setAuthConfig(null));
  }, []);

  const isCognito = Boolean(
    authConfig?.use_cognito && authConfig?.cognito_app_client_id && authConfig?.cognito_region
  );

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setInfo(null);
    setLoading(true);

    try {
      if (isCognito && authConfig) {
        if (awaitingVerification) {
          await cognitoConfirmSignUp(
            authConfig.cognito_region,
            authConfig.cognito_app_client_id,
            email,
            verificationCode
          );
          await cognitoSignIn(
            authConfig.cognito_region,
            authConfig.cognito_app_client_id,
            email,
            password
          );
          router.push('/dashboard');
          return;
        }

        if (isRegister) {
          const signUpRes = await cognitoSignUp(
            authConfig.cognito_region,
            authConfig.cognito_app_client_id,
            email,
            password,
            fullName
          );
          if (signUpRes.UserConfirmed) {
            await cognitoSignIn(
              authConfig.cognito_region,
              authConfig.cognito_app_client_id,
              email,
              password
            );
            router.push('/dashboard');
          } else {
            setAwaitingVerification(true);
            setInfo('Verification code sent to your email. Enter it below to confirm your Cognito account.');
          }
          return;
        }

        await cognitoSignIn(
          authConfig.cognito_region,
          authConfig.cognito_app_client_id,
          email,
          password
        );
        router.push('/dashboard');
        return;
      }

      // Local development authentication flow
      let res;
      if (isRegister) {
        res = await api.register({
          email,
          password,
          full_name: fullName,
        });
      } else {
        res = await api.login({
          email,
          password,
        });
      }

      if (res && res.access_token) {
        if (typeof window !== 'undefined') {
          localStorage.setItem('algosphere_auth_mode', 'local');
        }
        setAuthToken(res.access_token);
        router.push('/dashboard');
      }
    } catch (err: any) {
      setError(err.message || 'Authentication failed. Please verify credentials.');
    } finally {
      setLoading(false);
    }
  };

  const handleDemoLogin = async () => {
    if (isCognito) return;
    setEmail('trader.demo@algosphere.io');
    setPassword('DemoPassword123!');
    setFullName('Demo Quant Trader');
    setError(null);
    setLoading(true);

    try {
      let res;
      try {
        res = await api.login({
          email: 'trader.demo@algosphere.io',
          password: 'DemoPassword123!',
        });
      } catch {
        res = await api.register({
          email: 'trader.demo@algosphere.io',
          password: 'DemoPassword123!',
          full_name: 'Demo Quant Trader',
        });
      }

      if (res && res.access_token) {
        if (typeof window !== 'undefined') {
          localStorage.setItem('algosphere_auth_mode', 'local');
        }
        setAuthToken(res.access_token);
        router.push('/dashboard');
      }
    } catch (err: any) {
      setError(err.message || 'Demo login failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-[85vh] flex items-center justify-center px-4 sm:px-6 lg:px-8 py-12">
      <div className="w-full max-w-md bg-[#151922] border border-[#2A3040] rounded-2xl p-6 sm:p-8 shadow-2xl">
        <div className="text-center mb-6">
          <div className="w-12 h-12 rounded-xl bg-blue-600 flex items-center justify-center mx-auto mb-3 shadow-lg shadow-blue-500/20">
            <TrendingUp className="w-7 h-7 text-white" />
          </div>
          <h2 className="text-xl sm:text-2xl font-bold text-white tracking-wide">
            {awaitingVerification
              ? 'Verify Your Email'
              : isRegister
              ? 'Create AlgoSphere Account'
              : 'Welcome to AlgoSphere'}
          </h2>
          <p className="text-xs text-gray-400 mt-1">
            {isCognito
              ? `Authenticated via Amazon Cognito (${authConfig?.cognito_region})`
              : 'Sign in to access your virtual trading workspace.'}
          </p>
        </div>

        <div className="mb-5 p-2.5 rounded-lg bg-amber-500/10 border border-amber-500/30 flex items-center space-x-2 text-amber-400 text-xs">
          <ShieldAlert className="w-4 h-4 shrink-0" />
          <span>Paper trading & quantitative simulation environment.</span>
        </div>

        {info && (
          <div className="mb-4 p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 text-xs flex items-center space-x-2">
            <CheckCircle2 className="w-4 h-4 shrink-0" />
            <span>{info}</span>
          </div>
        )}

        {error && (
          <div className="mb-4 p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-400 text-xs flex items-center space-x-2">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          {isRegister && !awaitingVerification && (
            <div>
              <label className="block text-xs font-medium text-gray-300 mb-1">Full Name</label>
              <div className="relative">
                <User className="w-4 h-4 text-gray-500 absolute left-3 top-3" />
                <input
                  type="text"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="e.g. Neeraj Shetye"
                  required
                  className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg pl-9 pr-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500"
                />
              </div>
            </div>
          )}

          <div>
            <label className="block text-xs font-medium text-gray-300 mb-1">Email Address</label>
            <div className="relative">
              <Mail className="w-4 h-4 text-gray-500 absolute left-3 top-3" />
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="name@example.com"
                required
                disabled={awaitingVerification}
                className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg pl-9 pr-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500 disabled:opacity-60"
              />
            </div>
          </div>

          {!awaitingVerification && (
            <div>
              <label className="block text-xs font-medium text-gray-300 mb-1">Password</label>
              <div className="relative">
                <Lock className="w-4 h-4 text-gray-500 absolute left-3 top-3" />
                <input
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="••••••••"
                  required
                  minLength={isCognito ? 8 : 6}
                  className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg pl-9 pr-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500"
                />
              </div>
            </div>
          )}

          {awaitingVerification && (
            <div>
              <label className="block text-xs font-medium text-gray-300 mb-1">Email Verification Code</label>
              <div className="relative">
                <KeyRound className="w-4 h-4 text-gray-500 absolute left-3 top-3" />
                <input
                  type="text"
                  value={verificationCode}
                  onChange={(e) => setVerificationCode(e.target.value)}
                  placeholder="Enter 6-digit code"
                  required
                  className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg pl-9 pr-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500"
                />
              </div>
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full py-2.5 rounded-lg bg-blue-600 hover:bg-blue-700 text-white font-semibold text-xs sm:text-sm shadow-md transition disabled:opacity-50 flex items-center justify-center space-x-2"
          >
            <span>
              {loading
                ? 'Processing...'
                : awaitingVerification
                ? 'Confirm & Sign In'
                : isRegister
                ? 'Register & Start'
                : 'Sign In'}
            </span>
            <ArrowRight className="w-4 h-4" />
          </button>
        </form>

        {!isCognito && (
          <div className="mt-5 pt-4 border-t border-[#2A3040]">
            <button
              onClick={handleDemoLogin}
              disabled={loading}
              type="button"
              className="w-full py-2 rounded-lg bg-[#1E2430] hover:bg-[#2A3040] text-gray-200 text-xs font-medium border border-[#2A3040] transition"
            >
              ⚡ One-Click Instant Demo Login (₹10,00,000 Capital)
            </button>
          </div>
        )}

        <div className="mt-4 text-center">
          <button
            onClick={() => {
              setAwaitingVerification(false);
              setIsRegister(!isRegister);
              setError(null);
              setInfo(null);
            }}
            className="text-xs text-blue-400 hover:text-blue-300 font-medium"
          >
            {isRegister ? 'Already registered? Sign in here' : "Don't have an account? Create one"}
          </button>
        </div>
      </div>
    </div>
  );
}
