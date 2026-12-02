'use client';

import React, { useState, useEffect } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { 
  TrendingUp, BarChart2, ShieldAlert, Cpu, History, 
  Wallet, PieChart, LogOut, User as UserIcon, RefreshCw 
} from 'lucide-react';
import { api, getAuthToken, removeAuthToken } from '@/lib/api';
import { cognitoSignOut } from '@/lib/cognito';

export default function Navbar() {
  const pathname = usePathname();
  const router = useRouter();
  const [user, setUser] = useState<any>(null);
  const [portfolio, setPortfolio] = useState<any>(null);

  useEffect(() => {
    const token = getAuthToken();
    if (token) {
      api.getMe()
        .then(setUser)
        .catch(() => {
          removeAuthToken();
          setUser(null);
        });

      api.getPortfolio()
        .then(setPortfolio)
        .catch(() => {});
    }
  }, [pathname]);

  const handleLogout = async () => {
    await cognitoSignOut();
    removeAuthToken();
    setUser(null);
    router.push('/login');
  };

  const navLinks = [
    { name: 'Terminal', href: '/dashboard', icon: BarChart2 },
    { name: 'Strategy Builder', href: '/strategies', icon: Cpu },
    { name: 'Backtesting', href: '/backtest', icon: History },
    { name: 'Portfolio', href: '/portfolio', icon: Wallet },
    { name: 'Analytics', href: '/analytics', icon: PieChart },
  ];

  return (
    <header className="sticky top-0 z-50 bg-[#0B0E14]/95 backdrop-blur border-b border-[#2A3040]">
      <div className="mx-auto max-w-[1680px] px-3 sm:px-5 lg:px-7">
        <div className="flex h-[60px] items-center justify-between">
          
          {/* Logo & Paper Trading Badge */}
          <div className="flex items-center space-x-3">
            <Link href="/" className="flex items-center space-x-2 text-white font-bold tracking-wider text-base">
              <div className="w-8 h-8 rounded-lg bg-blue-600 flex items-center justify-center shadow-lg shadow-blue-500/20">
                <TrendingUp className="w-5 h-5 text-white" />
              </div>
              <span className="bg-gradient-to-r from-blue-300 to-indigo-200 bg-clip-text text-transparent font-extrabold text-base tracking-tight">
                AlgoSphere
              </span>
            </Link>

            <div className="hidden sm:flex items-center space-x-1.5 px-2.5 py-0.5 rounded-full bg-amber-500/10 border border-amber-500/30 text-amber-400 text-xs font-medium">
              <ShieldAlert className="w-3.5 h-3.5" />
              <span>PAPER TRADING ONLY</span>
            </div>
          </div>

          {/* Desktop Navigation Links */}
          <nav className="hidden md:flex items-center gap-1">
            {navLinks.map((link) => {
              const Icon = link.icon;
              const isActive = pathname === link.href;
              return (
                <Link
                  key={link.name}
                  href={link.href}
                  className={`flex items-center gap-1.5 rounded-md px-3 py-2 text-xs font-medium transition-colors ${
                    isActive
                      ? 'bg-blue-600/15 text-blue-400 border border-blue-500/20'
                      : 'text-gray-400 hover:text-white hover:bg-[#1E2430]'
                  }`}
                >
                  <Icon className="w-3.5 h-3.5" />
                  <span>{link.name}</span>
                </Link>
              );
            })}
          </nav>

          {/* User & Capital Information */}
          <div className="flex items-center space-x-3">
            {portfolio && (
              <div className="hidden lg:flex flex-col text-right">
                <span className="text-[10px] text-gray-400 tracking-wider uppercase">Virtual Cash</span>
                <span className="text-xs font-mono font-bold text-emerald-400">
                  ₹{Number(portfolio.available_cash).toLocaleString('en-IN', { maximumFractionDigits: 2 })}
                </span>
              </div>
            )}

            {user ? (
              <div className="flex items-center space-x-2 pl-2 border-l border-[#2A3040]">
                <div className="hidden sm:flex flex-col text-right">
                  <span className="text-xs font-semibold text-gray-200">{user.full_name}</span>
                  <span className="text-[10px] text-gray-500">{user.email}</span>
                </div>
                <button
                  onClick={handleLogout}
                  title="Logout"
                  className="p-1.5 rounded-md bg-[#1E2430] text-gray-400 hover:text-rose-400 hover:bg-[#2A3040] transition"
                >
                  <LogOut className="w-4 h-4" />
                </button>
              </div>
            ) : (
              <div className="flex items-center space-x-2">
                <Link
                  href="/login"
                  className="px-3 py-1.5 rounded-md bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold shadow-sm transition"
                >
                  Sign In
                </Link>
              </div>
            )}
          </div>

        </div>
      </div>
    </header>
  );
}
