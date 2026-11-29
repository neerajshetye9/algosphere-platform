'use client';

import React from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { BarChart2, Cpu, History, Wallet, PieChart } from 'lucide-react';

export default function MobileBottomNav() {
  const pathname = usePathname();

  const items = [
    { name: 'Terminal', href: '/dashboard', icon: BarChart2 },
    { name: 'Strategy', href: '/strategies', icon: Cpu },
    { name: 'Backtest', href: '/backtest', icon: History },
    { name: 'Portfolio', href: '/portfolio', icon: Wallet },
    { name: 'Analytics', href: '/analytics', icon: PieChart },
  ];

  return (
    <nav className="md:hidden fixed bottom-0 left-0 right-0 z-50 bg-[#151922] border-t border-[#2A3040] px-2 py-1.5 flex items-center justify-around shadow-2xl pb-[max(0.5rem,env(safe-area-inset-bottom))]">
      {items.map((item) => {
        const Icon = item.icon;
        const isActive = pathname === item.href;
        return (
          <Link
            key={item.name}
            href={item.href}
            className={`flex flex-col items-center justify-center py-1 px-3 rounded-lg text-[10px] transition-colors ${
              isActive
                ? 'text-blue-400 font-semibold bg-blue-500/10'
                : 'text-gray-400 hover:text-gray-200'
            }`}
          >
            <Icon className={`w-4 h-4 mb-0.5 ${isActive ? 'text-blue-400' : 'text-gray-400'}`} />
            <span>{item.name}</span>
          </Link>
        );
      })}
    </nav>
  );
}
