'use client';

import React, { useState } from 'react';
import { useRouter } from 'next/navigation';
import Link from 'next/link';
import { TrendingUp, Lock, Mail, User, ShieldAlert, ArrowRight, AlertCircle } from 'lucide-react';
import { api, setAuthToken } from '@/lib/api';

export default function LoginPage() {
  const router = useRouter();
  const [isRegister, setIsRegister] = useState(false);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [fullName, setFullName] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);

    try {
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
    setEmail('trader.demo@algosphere.io');
    setPassword('DemoPassword123!');
    setFullName('Demo Quant Trader');
    setError(null);
    setLoading(true);

    try {
      // Attempt login, if not found then register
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
        
        {/* Header */}
        <div className="text-center mb-6">
          <div className="w-12 h-12 rounded-xl bg-blue-600 flex items-center justify-center mx-auto mb-3 shadow-lg shadow-blue-500/20">
            <TrendingUp className="w-7 h-7 text-white" />
          </div>
          <h2 className="text-xl sm:text-2xl font-bold text-white tracking-wide">
            {isRegister ? 'Create AlgoSphere Account' : 'Welcome to AlgoSphere'}
          </h2>
          <p className="text-xs text-gray-400 mt-1">
            {isRegister
              ? 'Register to access paper-trading terminal and backtesting engine.'
              : 'Sign in to access your virtual trading workspace.'}
          </p>
        </div>

        {/* Paper Trading Notice */}
        <div className="mb-5 p-2.5 rounded-lg bg-amber-500/10 border border-amber-500/30 flex items-center space-x-2 text-amber-400 text-xs">
          <ShieldAlert className="w-4 h-4 shrink-0" />
          <span>Paper trading & quantitative simulation environment.</span>
        </div>

        {error && (
          <div className="mb-4 p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-400 text-xs flex items-center space-x-2">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          {isRegister && (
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
                className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg pl-9 pr-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500"
              />
            </div>
          </div>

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
                minLength={6}
                className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg pl-9 pr-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500"
              />
            </div>
          </div>

          <button
            type="submit"
            disabled={loading}
            className="w-full py-2.5 rounded-lg bg-blue-600 hover:bg-blue-700 text-white font-semibold text-xs sm:text-sm shadow-md transition disabled:opacity-50 flex items-center justify-center space-x-2"
          >
            <span>{loading ? 'Processing...' : isRegister ? 'Register & Start' : 'Sign In'}</span>
            <ArrowRight className="w-4 h-4" />
          </button>
        </form>

        {/* Demo Fast Login */}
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

        {/* Switch Register/Login */}
        <div className="mt-4 text-center">
          <button
            onClick={() => {
              setIsRegister(!isRegister);
              setError(null);
            }}
            className="text-xs text-blue-400 hover:text-blue-300 font-medium"
          >
            {isRegister
              ? 'Already registered? Sign in here'
              : "Don't have an account? Create one"}
          </button>
        </div>

      </div>
    </div>
  );
}
